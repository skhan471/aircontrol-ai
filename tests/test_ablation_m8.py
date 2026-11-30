"""Fast deterministic unit tests for Milestone 8 Step 8.1 ablation & statistical evaluation."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
import re
from typing import Any, Dict, List


from aircontrol.core.config import AppConfig
from aircontrol.evaluation.ablation_m8 import (
    ABLATION_CONFIGS,
    EVIDENCE_TYPE_OPEN_LOOP,
    _latex_escape,
    build_ablation_app_config,
    render_ablation_html,
    run_and_export_m8_ablation,
    run_m8_ablation,
)
from aircontrol.evaluation.statistics_m8 import (
    cliffs_delta,
    evaluate_paired_comparison_family,
    holm_bonferroni_adjust,
    paired_bootstrap_ci,
    wilcoxon_signed_rank_paired,
)
from aircontrol.intent.shadow import ACCEPTED_CANDIDATE3_SHA256
from scripts.run_m8_ablation import main as cli_main


# ---------------------------------------------------------------------------
# 1. Pure-NumPy Non-Parametric Statistics Tests (statistics_m8.py)
# ---------------------------------------------------------------------------

def test_wilcoxon_exact_and_normal_monotonic_improvement() -> None:
    # Exact DP path (n_nonzero = 12 <= 20, untied)
    x_small = [10.0 + i * 0.5 for i in range(12)]
    y_small = [val - (2.0 + 0.1 * i) for i, val in enumerate(x_small)]
    res_small = wilcoxon_signed_rank_paired(x_small, y_small)
    assert res_small["status"] == "ok"
    assert res_small["method"] == "exact"
    assert res_small["n_paired"] == 12
    assert res_small["n_nonzero"] == 12
    assert res_small["p_value"] < 0.001
    assert res_small["rank_biserial_r"] == -1.0
    assert res_small["rank_biserial_magnitude"] == "large"

    # Normal approx path (n_nonzero = 30 > 20)
    x_large = [20.0 + i * 0.3 for i in range(30)]
    y_large = [val - (3.5 + 0.05 * i) for i, val in enumerate(x_large)]
    res_large = wilcoxon_signed_rank_paired(x_large, y_large)
    assert res_large["status"] == "ok"
    assert res_large["method"] == "normal_approx_tie_corrected"
    assert res_large["p_value"] < 0.001
    assert res_large["rank_biserial_r"] == -1.0

    cd = cliffs_delta(x_large, y_large)
    assert cd["delta"] < -0.474
    assert cd["magnitude"] == "large"

    boot = paired_bootstrap_ci(x_large, y_large, n_resamples=2000, seed=42)
    assert boot["mean_delta"] < 0.0
    assert boot["mean_ci_upper"] < 0.0
    assert boot["median_ci_upper"] < 0.0


def test_wilcoxon_ties_and_insufficient_n_and_nan_filtering() -> None:
    # All-zero paired ties
    x_tie = [5.0, 6.0, 7.0, 8.0, 9.0]
    res_tie = wilcoxon_signed_rank_paired(x_tie, list(x_tie))
    assert res_tie["status"] == "all_ties"
    assert res_tie["p_value"] == 1.0
    assert res_tie["rank_biserial_r"] == 0.0
    assert cliffs_delta(x_tie, x_tie)["delta"] == 0.0

    # Partial non-zero ties -> uses tie-corrected normal approx
    res_partial = wilcoxon_signed_rank_paired(
        [10.0, 10.0, 10.0, 10.0, 10.0, 10.0],
        [8.0, 8.0, 8.0, 8.0, 8.0, 8.0],
    )
    assert res_partial["status"] == "ok"
    assert res_partial["method"] == "normal_approx_tie_corrected"
    assert res_partial["rank_biserial_r"] == -1.0

    # Insufficient sample sizes (N=0, N=1) and NaN/None filtering
    assert wilcoxon_signed_rank_paired([], [])["status"] == "insufficient_n"
    assert wilcoxon_signed_rank_paired([1.0], [0.5])["status"] == "insufficient_n"

    res_nan = wilcoxon_signed_rank_paired(
        [None, math.nan, 10.0, 12.0, math.inf, 14.0],
        [1.0, 2.0, 7.0, math.nan, 3.0, 11.0],
    )
    assert res_nan["status"] == "ok"
    assert res_nan["n_paired"] == 2
    assert res_nan["rank_biserial_r"] == -1.0

    boot_empty = paired_bootstrap_ci([None, math.nan], [1.0, 2.0], n_resamples=100, seed=42)
    assert boot_empty["n_paired"] == 0
    assert boot_empty["mean_delta"] is None


def test_holm_bonferroni_exact_step_down_and_monotonicity() -> None:
    assert holm_bonferroni_adjust([]) == []
    # Reference step-down example:
    # Sorted raw: (0: 0.001)*4=0.004, (2: 0.03)*3=0.09, (1: 0.04)*2=0.08 -> max(0.09,0.08)=0.09, (3: 0.20)*1=0.20
    raw = [0.001, 0.04, 0.03, 0.20]
    adj = holm_bonferroni_adjust(raw)
    assert adj == [0.004, 0.09, 0.09, 0.20]
    # Clamping at 1.0 and order preservation
    assert holm_bonferroni_adjust([0.6, 0.4]) == [0.8, 0.8]


def test_bootstrap_ci_seed_determinism() -> None:
    x = [10.0, 12.5, 11.0, 15.0, 9.5, 14.0, 13.2, 16.4, 8.8, 12.1]
    y = [7.0, 9.1, 10.4, 11.2, 7.8, 10.0, 11.0, 12.9, 6.2, 9.5]
    b1 = paired_bootstrap_ci(x, y, n_resamples=1500, seed=42)
    b2 = paired_bootstrap_ci(x, y, n_resamples=1500, seed=42)
    assert b1 == b2
    assert b1["mean_ci_lower"] <= b1["mean_delta"] <= b1["mean_ci_upper"]
    assert b1["median_ci_lower"] <= b1["median_delta"] <= b1["median_ci_upper"]

    fam = evaluate_paired_comparison_family(
        family_name="test_fam",
        metric_name="jitter",
        comparisons=[("C1", "C2", x, y), ("C2", "C3", y, y)],
        n_resamples=500,
        seed=42,
    )
    assert len(fam) == 2
    assert fam[0]["significant_holm_0_05"] is True
    assert fam[1]["status"] == "all_ties"
    assert fam[1]["significant_holm_0_05"] is False


# ---------------------------------------------------------------------------
# 2. End-to-End 6-Configuration Ablation Ladder & Multi-Format Exporter Tests
# ---------------------------------------------------------------------------

def _make_hand_landmarks(
    mcp_x: float,
    mcp_y: float,
    pinch_gap: float = 0.14,
    tip_jitter_x: float = 0.0,
    tip_jitter_y: float = 0.0,
) -> List[List[float]]:
    """Construct a geometrically plausible 21-landmark hand for deterministic replay testing.

    Palm scale (WRIST [0] -> MIDDLE_MCP [9]) is ~0.20 normalized units so
    pinch_ratio = dist(THUMB_TIP[4], INDEX_TIP[8]) / palm_scale is ~0.70 when open
    and ~0.12 when pinched (`pinch_gap=0.024`).
    """
    pts: List[List[float]] = [[mcp_x, mcp_y + 0.18, 0.0, 1.0, 1.0] for _ in range(21)]
    # Wrist [0]
    pts[0] = [mcp_x, mcp_y + 0.20, 0.0, 1.0, 1.0]
    # Thumb chain [1..4]
    pts[1] = [mcp_x - 0.05, mcp_y + 0.14, 0.0, 1.0, 1.0]
    pts[2] = [mcp_x - 0.08, mcp_y + 0.08, 0.0, 1.0, 1.0]
    pts[3] = [mcp_x - 0.07, mcp_y + 0.02, 0.0, 1.0, 1.0]
    # Index MCP [5] .. Tip [8]
    pts[5] = [mcp_x, mcp_y, 0.0, 1.0, 1.0]
    pts[6] = [mcp_x + 0.005, mcp_y - 0.05, 0.0, 1.0, 1.0]
    pts[7] = [mcp_x + 0.008, mcp_y - 0.09, 0.0, 1.0, 1.0]
    ix = mcp_x + 0.01 + tip_jitter_x
    iy = mcp_y - 0.12 + tip_jitter_y
    pts[8] = [ix, iy, 0.0, 1.0, 1.0]
    # Thumb tip positioned at `pinch_gap` horizontally from Index tip
    pts[4] = [ix - pinch_gap, iy, 0.0, 1.0, 1.0]
    # Middle MCP [9] .. Tip [12] (distance [0]->[9] = 0.20)
    pts[9] = [mcp_x + 0.04, mcp_y, 0.0, 1.0, 1.0]
    pts[10] = [mcp_x + 0.04, mcp_y - 0.06, 0.0, 1.0, 1.0]
    pts[11] = [mcp_x + 0.04, mcp_y - 0.11, 0.0, 1.0, 1.0]
    pts[12] = [mcp_x + 0.04, mcp_y - 0.15, 0.0, 1.0, 1.0]
    # Ring [13..16] & Pinky [17..20]
    for base, dx in ((13, 0.08), (17, 0.12)):
        pts[base] = [mcp_x + dx, mcp_y + 0.01, 0.0, 1.0, 1.0]
        pts[base + 1] = [mcp_x + dx, mcp_y - 0.04, 0.0, 1.0, 1.0]
        pts[base + 2] = [mcp_x + dx, mcp_y - 0.08, 0.0, 1.0, 1.0]
        pts[base + 3] = [mcp_x + dx, mcp_y - 0.11, 0.0, 1.0, 1.0]
    return pts


def _write_synthetic_ablation_session(path: Path) -> Path:
    """Create a compact (~90 frame, ~3s) valid JSONL session with 3 paired task trials."""
    t0_ns = 1_700_000_000_000_000_000
    dt_ns = 33_333_333  # ~30 FPS

    records: List[Dict[str, Any]] = [
        {
            "type": "header",
            "session_id": path.stem,
            "session_tag": "m8_unit_synth",
            "preset": "m4_calibrated",
            "camera_width": 640,
            "camera_height": 480,
            "config": AppConfig.from_preset("m4_calibrated").model_dump(),
        }
    ]

    frame_id = 0

    def _emit_frame(mcp_x: float, mcp_y: float, pinch_gap: float, tip_jx: float = 0.0, tip_jy: float = 0.0) -> int:
        nonlocal frame_id
        frame_id += 1
        ts_ns = t0_ns + frame_id * dt_ns
        lms = _make_hand_landmarks(mcp_x, mcp_y, pinch_gap=pinch_gap, tip_jitter_x=tip_jx, tip_jitter_y=tip_jy)
        records.append({
            "type": "frame",
            "frame_id": frame_id,
            "control_state": "ACTIVE_CONTROL",
            "has_tracking": True,
            "handedness": "Right",
            "confidence": 0.96,
            "timestamps": {
                "capture_start_ns": ts_ns - 2_000_000,
                "capture_end_ns": ts_ns - 1_500_000,
                "infer_start_ns": ts_ns - 1_200_000,
                "infer_end_ns": ts_ns - 400_000,
                "dispatch_end_ns": ts_ns,
            },
            "landmarks_2d": lms,
            "cursor_screen": [int(mcp_x * 1920), int(mcp_y * 1080)],
        })
        return ts_ns

    # Trial 1: HOLD_STILL (30 frames) with alternating high-frequency sensor jitter
    records.append({
        "type": "task_event",
        "event_subtype": "trial_start",
        "trial_id": "HOLD_01",
        "task_name": "HOLD_STILL",
        "timestamp_ns": t0_ns + dt_ns,
    })
    last_ns = t0_ns
    for k in range(30):
        sign = 1.0 if (k % 2 == 0) else -1.0
        # Raw index tip jitters strongly; MCP jitters slightly
        last_ns = _emit_frame(
            mcp_x=0.50 + sign * 0.0025,
            mcp_y=0.50 - sign * 0.0020,
            pinch_gap=0.14,
            tip_jx=sign * 0.015,
            tip_jy=-sign * 0.012,
        )
    records.append({
        "type": "task_event",
        "event_subtype": "trial_end",
        "trial_id": "HOLD_01",
        "task_name": "HOLD_STILL",
        "timestamp_ns": last_ns,
    })

    # Trial 2: PINCH_ON_TARGET (30 frames) — smooth approach + clean stationary pinch + release
    t2_start = last_ns + dt_ns
    records.append({
        "type": "task_event",
        "event_subtype": "trial_start",
        "trial_id": "PINCH_01",
        "task_name": "PINCH_ON_TARGET",
        "timestamp_ns": t2_start,
    })
    for k in range(30):
        frac = min(1.0, k / 12.0)
        mx = 0.38 + 0.14 * frac
        my = 0.45 + 0.05 * frac
        # Pinch held during frames 18..21, open otherwise
        gap = 0.022 if 18 <= k <= 21 else 0.14
        # Simulate slight tip dip during pinch closure
        tjx = 0.008 if 16 <= k <= 21 else 0.0
        last_ns = _emit_frame(mx, my, pinch_gap=gap, tip_jx=tjx, tip_jy=0.0)
    records.append({
        "type": "task_event",
        "event_subtype": "trial_end",
        "trial_id": "PINCH_01",
        "task_name": "PINCH_ON_TARGET",
        "timestamp_ns": last_ns,
    })

    # Trial 3: DISTRACTORS (30 frames) — rapid ballistic sweep with brief accidental pinch
    t3_start = last_ns + dt_ns
    records.append({
        "type": "task_event",
        "event_subtype": "trial_start",
        "trial_id": "DIST_01",
        "task_name": "DISTRACTORS",
        "timestamp_ns": t3_start,
    })
    for k in range(30):
        mx = 0.25 + 0.50 * (k / 29.0)
        my = 0.55 - 0.15 * (k / 29.0)
        gap = 0.022 if 14 <= k <= 16 else 0.14
        last_ns = _emit_frame(mx, my, pinch_gap=gap)
    records.append({
        "type": "task_event",
        "event_subtype": "trial_end",
        "trial_id": "DIST_01",
        "task_name": "DISTRACTORS",
        "timestamp_ns": last_ns,
    })

    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


def test_ablation_configs_preserve_frozen_defaults() -> None:
    assert len(ABLATION_CONFIGS) == 6
    assert [c.config_id for c in ABLATION_CONFIGS] == ["C1", "C2", "C3", "C4", "C5", "C6"]

    for spec in ABLATION_CONFIGS:
        cfg, _ = build_ablation_app_config(spec)
        assert cfg.preset == spec.preset
        assert cfg.intent.mode == spec.intent_mode

    # Global AppConfig defaults remain strictly frozen
    default_cfg = AppConfig()
    assert default_cfg.intent.enabled is False
    assert default_cfg.intent.mode == "rule"
    assert default_cfg.intent.shadow_mode is False


def test_latex_escape_single_pass_no_double_escaping() -> None:
    raw = r"a\b & c% $d #e _f {g} ~h ^i <j>k"
    esc = _latex_escape(raw)
    assert r"\textbackslash{}" in esc
    # Ensure braces inside \textbackslash{} were NOT escaped into \{\}
    assert r"\textbackslash\{\}" not in esc
    assert r"\&" in esc
    assert r"\%" in esc
    assert r"\$" in esc
    assert r"\#" in esc
    assert r"\_" in esc
    assert r"\{" in esc and r"\}" in esc
    assert r"\textasciitilde{}" in esc
    assert r"\textasciicircum{}" in esc
    assert r"\textless{}" in esc and r"\textgreater{}" in esc


def test_end_to_end_6_config_ablation_and_5_format_exports(tmp_path: Path) -> None:
    session_path = _write_synthetic_ablation_session(tmp_path / "synth_m8_session.jsonl")
    out_dir = tmp_path / "out_reports"

    res = run_and_export_m8_ablation(
        session_paths=[session_path],
        output_dir=out_dir,
        tag="unit_smoke",
        calibration_file=None,
        seed=42,
        n_resamples=300,
    )

    # All 7 artifact files written and non-empty
    for artifact in (
        res.json_path,
        res.summary_csv_path,
        res.units_csv_path,
        res.stats_csv_path,
        res.markdown_path,
        res.latex_path,
        res.html_path,
    ):
        assert artifact.is_file(), f"Missing exported file: {artifact}"
        assert artifact.stat().st_size > 100

    rep = res.report_data
    assert rep["evidence_type"] == EVIDENCE_TYPE_OPEN_LOOP
    assert "OFFLINE OPEN-LOOP REPLAY ABLATION" in rep["evidence_disclaimer"]
    assert rep["provenance"]["candidate3_sha256"] == ACCEPTED_CANDIDATE3_SHA256
    assert rep["provenance"]["candidate3_sha256_verified"] is True
    assert rep["config_order"] == ["C1", "C2", "C3", "C4", "C5", "C6"]

    # Every configuration has 3 paired units and zero stuck/unauthorized OS buttons
    for cid in rep["config_order"]:
        cs = rep["config_summaries"][cid]
        assert cs["total_units"] == 3
        assert cs["total_frames"] == 90
        assert cs["os_button_balance"]["held_buttons_total"] == 0
        assert cs["os_button_balance"]["unauthorized_mouse_down"] == 0
        assert cs["os_button_balance"]["zero_stuck_and_unauth"] is True

    # Filtered rungs (C2-C6) reduce stationary jitter compared to raw unfiltered C1
    c1_jitter = rep["config_summaries"]["C1"]["stationary_jitter_rms_px_mean"]
    c4_jitter = rep["config_summaries"]["C4"]["stationary_jitter_rms_px_mean"]
    c6_jitter = rep["config_summaries"]["C6"]["stationary_jitter_rms_px_mean"]
    assert c1_jitter is not None and c4_jitter is not None and c6_jitter is not None
    assert c4_jitter < c1_jitter
    assert c6_jitter < c1_jitter

    # C6 exercises the learned_canary arbiter and records micro-timing telemetry
    c6_lat = rep["config_summaries"]["C6"]["latency"]
    assert c6_lat["classifier_ms_mean"] is not None
    assert c6_lat["arbiter_overhead_ms_mean"] is not None

    # CSV row integrity
    with res.summary_csv_path.open("r", encoding="utf-8") as fh:
        summary_rows = list(csv.DictReader(fh))
    assert len(summary_rows) == 6
    with res.units_csv_path.open("r", encoding="utf-8") as fh:
        unit_rows = list(csv.DictReader(fh))
    assert len(unit_rows) == 6 * 3  # 6 configs x 3 trials

    # Offline HTML verification: zero external http/https URLs + @media print present
    html_text = res.html_path.read_text(encoding="utf-8")
    assert "http://" not in html_text.lower()
    assert "https://" not in html_text.lower()
    assert "@media print" in html_text
    assert EVIDENCE_TYPE_OPEN_LOOP in html_text

    # HTML escaping check on adversarial session filename metadata
    rep_copy = json.loads(json.dumps(rep))
    rep_copy["provenance"]["sessions"][0]["filename"] = '<script>alert("xss")</script>.jsonl'
    escaped_html = render_ablation_html(rep_copy)
    assert "<script>" not in escaped_html
    assert "&lt;script&gt;" in escaped_html

    # IEEE LaTeX booktabs verification
    tex_text = res.latex_path.read_text(encoding="utf-8")
    assert r"\begin{table*}" in tex_text
    assert r"\toprule" in tex_text
    assert r"\midrule" in tex_text
    assert r"\bottomrule" in tex_text
    assert r"$\rightarrow$" in tex_text
    # Ensure no unescaped '%' outside comment lines
    for line in tex_text.splitlines():
        if line.lstrip().startswith("%"):
            continue
        assert re.search(r"(?<!\\)%", line) is None, f"Unescaped % in LaTeX line: {line}"

    # Seed determinism check on repeated run_m8_ablation
    rep2 = run_m8_ablation(
        session_paths=[session_path],
        calibration_file=None,
        seed=42,
        n_resamples=300,
    )
    assert rep["statistics"] == rep2["statistics"]


def test_cli_runner_success_and_missing_file_error(tmp_path: Path) -> None:
    session_path = _write_synthetic_ablation_session(tmp_path / "cli_synth.jsonl")
    out_dir = tmp_path / "cli_out"

    rc_ok = cli_main([
        "--sessions", str(session_path),
        "--seed", "42",
        "--resamples", "200",
        "--output-dir", str(out_dir),
        "--tag", "cli_test",
    ])
    assert rc_ok == 0
    assert (out_dir / "m8_ablation_cli_test.json").is_file()
    assert (out_dir / "m8_ablation_cli_test.tex").is_file()
    assert (out_dir / "m8_ablation_cli_test.html").is_file()

    rc_err = cli_main([
        "--sessions", str(tmp_path / "does_not_exist.jsonl"),
        "--output-dir", str(out_dir),
    ])
    assert rc_err == 1
