"""Deterministic unit tests & synthetic 6-participant cohort verification (Milestone 8 Step 8.2)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import re
from typing import Any, Dict, List

from pydantic import ValidationError
import pytest

from aircontrol.core.config import AppConfig
from aircontrol.evaluation.cohort_m8 import (
    render_cohort_html,
    run_m8_cohort_aggregation,
)
from aircontrol.evaluation.study_protocol_m8 import (
    LIGHTING_CONDITIONS,
    MOVEMENT_SPEEDS,
    RECOMMENDED_MANUAL_EXPOSURE,
    StudyCellSpec,
    generate_study_manifest,
    load_study_manifest,
    save_study_manifest,
)
from aircontrol.intent.shadow import ACCEPTED_CANDIDATE3_SHA256, compute_file_sha256
from scripts.run_m8_cohort import main as cohort_cli_main
from tests.test_ablation_m8 import _make_hand_landmarks


# ---------------------------------------------------------------------------
# 1. Counterbalancing, Latin-Square Balance & Zero-PII Schema Tests
# ---------------------------------------------------------------------------

def test_latin_square_exact_balance_for_6_participants() -> None:
    m1 = generate_study_manifest(n_participants=6, seed=42)
    m2 = generate_study_manifest(n_participants=6, seed=42)

    assert m1.n_participants == 6
    assert m1.zero_pii_certified is True
    assert m1.candidate3_expected_sha256 == ACCEPTED_CANDIDATE3_SHA256
    assert len(m1.cells) == 36
    assert [c.model_dump() for c in m1.cells] == [c.model_dump() for c in m2.cells]

    bs = m1.balance_summary
    assert bs["total_cells"] == 36
    # Lighting: exact 12/12/12 overall and exact 2/2/2 at every (session, block) position
    assert bs["by_lighting"] == {
        "bright_daylight": 12,
        "dim_room": 12,
        "backlit_high_contrast": 12,
    }
    for pos_key, pos_counts in bs["by_lighting_position"].items():
        assert pos_counts == {
            "bright_daylight": 2,
            "dim_room": 2,
            "backlit_high_contrast": 2,
        }, f"Imbalanced Latin position {pos_key}: {pos_counts}"

    # Speed: exact 18/18 overall and 9/9 per session
    assert bs["by_speed"] == {"slow_deliberate": 18, "fast_ballistic": 18}
    assert bs["by_session"]["S1"]["slow_deliberate"] == 9
    assert bs["by_session"]["S1"]["fast_ballistic"] == 9
    assert bs["by_session"]["S2"]["slow_deliberate"] == 9
    assert bs["by_session"]["S2"]["fast_ballistic"] == 9

    # Arm order: exact 18/18 overall, 9/9 per session, 3/3 per (lighting, speed)
    assert bs["by_first_arm"] == {"rule": 18, "learned_canary": 18}
    assert bs["by_session"]["S1"]["rule_first"] == 9
    assert bs["by_session"]["S2"]["rule_first"] == 9
    for ls_key, ls_counts in bs["by_lighting_x_speed_arm"].items():
        assert ls_counts == {"total": 6, "rule_first": 3, "canary_first": 3}, (
            f"Imbalanced arm split in {ls_key}: {ls_counts}"
        )

    # Every participant covers all 6 unique (lighting, speed) pairs with exact 3/3 splits
    for pid, pstat in bs["by_participant"].items():
        assert pstat == {
            "total": 6,
            "slow_deliberate": 3,
            "fast_ballistic": 3,
            "rule_first": 3,
            "canary_first": 3,
        }
        p_cells = [c for c in m1.cells if c.participant_id == pid]
        unique_ls = {(c.lighting, c.speed) for c in p_cells}
        assert len(unique_ls) == 6

    # Pre-built CLI commands enforce isolation, AC perf guard, and manual DirectShow exposure
    for c in m1.cells:
        assert c.exposure_setting == RECOMMENDED_MANUAL_EXPOSURE[c.lighting]
        assert "calibration_preflight" in c.cli_commands
        assert "calibrate_reachability.py" in c.cli_commands["calibration_preflight"]
        for arm_idx, arm in enumerate(c.arm_order, start=1):
            cmd = c.cli_commands[f"arm_{arm_idx}_{arm}"]
            assert "--ignore-user-settings" in cmd
            assert "--require-ac-perf" in cmd
            assert f"--exposure {c.exposure_setting}" in cmd
            assert f"--intent-mode {arm}" in cmd
            assert "--preset m4_calibrated" in cmd
            assert "--queue-size 3" in cmd


def test_manifest_supports_5_to_8_participants_and_rejects_pii(tmp_path: Path) -> None:
    for n in (5, 6, 7, 8):
        m = generate_study_manifest(n_participants=n, seed=42)
        assert len(m.cells) == n * 6

    with pytest.raises(ValueError):
        generate_study_manifest(n_participants=4, seed=42)
    with pytest.raises(ValueError):
        generate_study_manifest(n_participants=9, seed=42)

    # Zero-PII enforcement: reject human names or extra PII keys
    with pytest.raises(ValidationError):
        StudyCellSpec(
            cell_id="P01_S1_B1",
            participant_id="Alice_Smith",
            session_index=1,
            block_index=1,
            lighting="bright_daylight",
            speed="slow_deliberate",
            arm_order=("rule", "learned_canary"),
            exposure_setting=-6,
            calibration_profile="configs/cal.json",
            task_seed=42,
        )

    with pytest.raises(ValidationError):
        StudyCellSpec(
            cell_id="P01_S1_B1",
            participant_id="P01",
            session_index=1,
            block_index=1,
            lighting="bright_daylight",
            speed="slow_deliberate",
            arm_order=("rule", "learned_canary"),
            exposure_setting=-6,
            calibration_profile="configs/cal.json",
            task_seed=42,
            email="participant@example.com",  # type: ignore[call-arg]
        )

    # Round-trip save & load
    m = generate_study_manifest(n_participants=6, seed=42)
    m_path = save_study_manifest(m, tmp_path / "manifest.json")
    loaded = load_study_manifest(m_path)
    assert loaded.study_id == m.study_id
    assert len(loaded.cells) == 36


# ---------------------------------------------------------------------------
# 2. Compact Synthetic Cell Generator for Fast Multi-Participant Tests
# ---------------------------------------------------------------------------

def _write_compact_cell_log(
    path: Path,
    noise_scale: float = 1.0,
    speed_scale: float = 1.0,
    fps: float = 30.0,
    gap_at_frame: int = -1,
    gap_size: int = 0,
) -> Path:
    """Write a compact 45-frame valid JSONL session with HOLD_STILL, PINCH_ON_TARGET, and DISTRACTORS."""
    t0_ns = 1_700_000_000_000_000_000
    dt_ns = int(round(1e9 / fps))
    cfg_dict = AppConfig.from_preset("m4_calibrated").model_dump()

    records: List[Dict[str, Any]] = [
        {
            "type": "header",
            "session_id": path.stem,
            "session_tag": path.stem,
            "preset": "m4_calibrated",
            "camera_width": 640,
            "camera_height": 480,
            "config": cfg_dict,
        }
    ]

    fid = 0
    step_idx = 0

    def _emit(mcp_x: float, mcp_y: float, pinch_gap: float, tip_jx: float = 0.0, tip_jy: float = 0.0) -> int:
        nonlocal fid, step_idx
        step_idx += 1
        fid += 1
        if gap_at_frame > 0 and step_idx == gap_at_frame:
            fid += gap_size
        ts_ns = t0_ns + step_idx * dt_ns
        lms = _make_hand_landmarks(mcp_x, mcp_y, pinch_gap=pinch_gap, tip_jitter_x=tip_jx, tip_jitter_y=tip_jy)
        records.append({
            "type": "frame",
            "frame_id": fid,
            "control_state": "ACTIVE_CONTROL",
            "has_tracking": True,
            "handedness": "Right",
            "confidence": 0.96,
            "timestamps": {
                "capture_start_ns": ts_ns - 3_000_000,
                "capture_end_ns": ts_ns - 2_000_000,
                "infer_start_ns": ts_ns - 1_500_000,
                "infer_end_ns": ts_ns - 500_000,
                "dispatch_end_ns": ts_ns,
            },
            "landmarks_2d": lms,
            "cursor_screen": [int(mcp_x * 1920), int(mcp_y * 1080)],
        })
        return ts_ns

    # Trial 1: HOLD_STILL (15 frames)
    records.append({
        "type": "task_event",
        "event_subtype": "trial_start",
        "trial_id": "HOLD_01",
        "task_name": "HOLD_STILL",
        "timestamp_ns": t0_ns + dt_ns,
    })
    last_ns = t0_ns
    for k in range(15):
        sign = 1.0 if (k % 2 == 0) else -1.0
        last_ns = _emit(
            mcp_x=0.50 + sign * 0.0020 * noise_scale,
            mcp_y=0.50 - sign * 0.0018 * noise_scale,
            pinch_gap=0.14,
            tip_jx=sign * 0.014 * noise_scale,
            tip_jy=-sign * 0.011 * noise_scale,
        )
    records.append({
        "type": "task_event",
        "event_subtype": "trial_end",
        "trial_id": "HOLD_01",
        "task_name": "HOLD_STILL",
        "timestamp_ns": last_ns,
    })

    # Trial 2: PINCH_ON_TARGET (15 frames)
    records.append({
        "type": "task_event",
        "event_subtype": "trial_start",
        "trial_id": "PINCH_01",
        "task_name": "PINCH_ON_TARGET",
        "timestamp_ns": last_ns + dt_ns,
    })
    for k in range(15):
        frac = min(1.0, k / 6.0)
        mx = 0.40 + 0.12 * frac * speed_scale
        my = 0.46 + 0.04 * frac
        gap = 0.022 if 9 <= k <= 11 else 0.14
        tjx = 0.009 * noise_scale if 8 <= k <= 11 else 0.0
        last_ns = _emit(mx, my, pinch_gap=gap, tip_jx=tjx, tip_jy=0.0)
    records.append({
        "type": "task_event",
        "event_subtype": "trial_end",
        "trial_id": "PINCH_01",
        "task_name": "PINCH_ON_TARGET",
        "timestamp_ns": last_ns,
    })

    # Trial 3: DISTRACTORS (15 frames)
    records.append({
        "type": "task_event",
        "event_subtype": "trial_start",
        "trial_id": "DIST_01",
        "task_name": "DISTRACTORS",
        "timestamp_ns": last_ns + dt_ns,
    })
    for k in range(15):
        mx = 0.25 + 0.40 * (k / 14.0) * min(1.3, speed_scale)
        my = 0.55 - 0.10 * (k / 14.0)
        gap = 0.022 if 7 <= k <= 8 else 0.14
        last_ns = _emit(mx, my, pinch_gap=gap)
    records.append({
        "type": "task_event",
        "event_subtype": "trial_end",
        "trial_id": "DIST_01",
        "task_name": "DISTRACTORS",
        "timestamp_ns": last_ns,
    })

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


def test_partial_manifest_missing_excluded_sha_mismatch_and_hw_warnings(tmp_path: Path) -> None:
    manifest = generate_study_manifest(n_participants=5, seed=42, study_id="compliance_audit_test")

    # Cell 0: valid clean log (30 FPS, 0 drops)
    log0 = _write_compact_cell_log(tmp_path / "logs" / "cell0.jsonl", fps=30.0)
    manifest.cells[0].jsonl_path = str(log0)
    manifest.cells[0].sha256 = compute_file_sha256(log0)
    manifest.cells[0].status = "completed"

    # Cell 1: valid log with DirectShow auto-exposure collapse (15 FPS) & Gate 7 drops (>5%)
    log1 = _write_compact_cell_log(tmp_path / "logs" / "cell1.jsonl", fps=15.0, gap_at_frame=10, gap_size=8)
    manifest.cells[1].jsonl_path = str(log1)
    manifest.cells[1].sha256 = compute_file_sha256(log1)
    manifest.cells[1].status = "completed"

    # Cell 2: SHA-256 mismatch (tampered/corrupted digest)
    log2 = _write_compact_cell_log(tmp_path / "logs" / "cell2.jsonl")
    manifest.cells[2].jsonl_path = str(log2)
    manifest.cells[2].sha256 = "0" * 64
    manifest.cells[2].status = "completed"

    # Cell 3: missing file on disk
    manifest.cells[3].jsonl_path = str(tmp_path / "logs" / "nonexistent.jsonl")
    manifest.cells[3].status = "completed"

    # Cell 4: protocol-excluded cell
    manifest.cells[4].status = "excluded"
    manifest.cells[4].exclusion_reason = "Operator paused mid-block"

    # Remaining 25 cells stay pending
    m_path = save_study_manifest(manifest, tmp_path / "partial_manifest.json")

    rep = run_m8_cohort_aggregation(m_path, seed=42, n_resamples=200)
    pc = rep["protocol_compliance"]
    assert pc["scheduled_cells"] == 30
    assert pc["valid_ingested_cells"] == 2
    assert pc["sha256_mismatch_cells"] == 1
    assert pc["missing_file_cells"] == 1
    assert pc["excluded_by_protocol_cells"] == 1
    assert pc["pending_cells"] == 25
    assert pc["auto_exposure_warning_cells"] == 1
    assert pc["gate7_drop_warning_cells"] == 1
    assert pc["os_safety_invariant_pass"] is True


def test_end_to_end_synthetic_6_participant_cohort_and_5_formats(tmp_path: Path) -> None:
    manifest = generate_study_manifest(
        n_participants=6,
        seed=42,
        study_id="synth_6p_m8_verification",
    )

    lighting_noise = {
        "bright_daylight": 0.90,
        "dim_room": 1.20,
        "backlit_high_contrast": 1.35,
    }
    speed_mult = {
        "slow_deliberate": 0.85,
        "fast_ballistic": 1.25,
    }

    # Populate all 36 cells across P01..P06 with per-participant & condition-dependent kinematics
    for cell in manifest.cells:
        p_num = int(cell.participant_id[1:])
        noise = lighting_noise[cell.lighting] * (0.85 + 0.08 * p_num)
        spd = speed_mult[cell.speed]
        log_path = tmp_path / "logs" / f"{cell.cell_id}.jsonl"
        _write_compact_cell_log(log_path, noise_scale=noise, speed_scale=spd, fps=30.0)
        # Store relative path to verify manifest-relative resolution
        cell.jsonl_path = f"logs/{cell.cell_id}.jsonl"
        cell.sha256 = compute_file_sha256(log_path)
        cell.status = "completed"

    m_path = save_study_manifest(manifest, tmp_path / "study_manifest_6p.json")
    out_dir = tmp_path / "cohort_exports"

    # Run via CLI entrypoint
    rc = cohort_cli_main([
        "--manifest", str(m_path),
        "--seed", "42",
        "--resamples", "300",
        "--tag", "synth_6p",
        "--output-dir", str(out_dir),
    ])
    assert rc == 0

    expected_files = (
        out_dir / "m8_cohort_synth_6p.json",
        out_dir / "m8_cohort_synth_6p_ablation_summary.csv",
        out_dir / "m8_cohort_synth_6p_participants.csv",
        out_dir / "m8_cohort_synth_6p_stratified.csv",
        out_dir / "m8_cohort_synth_6p_stats.csv",
        out_dir / "m8_cohort_synth_6p.md",
        out_dir / "m8_cohort_synth_6p.tex",
        out_dir / "m8_cohort_synth_6p.html",
    )
    for fpath in expected_files:
        assert fpath.is_file(), f"Missing cohort export: {fpath}"
        assert fpath.stat().st_size > 100

    rep = json.loads((out_dir / "m8_cohort_synth_6p.json").read_text(encoding="utf-8"))
    pc = rep["protocol_compliance"]
    assert pc["scheduled_cells"] == 36
    assert pc["valid_ingested_cells"] == 36
    assert pc["completion_rate_pct"] == 100.0
    assert pc["valid_participants_count"] == 6
    assert pc["valid_participant_ids"] == ["P01", "P02", "P03", "P04", "P05", "P06"]
    assert pc["os_safety_invariant_pass"] is True
    assert pc["total_os_held_buttons"] == 0
    assert pc["total_os_unauthorized_mouse_down"] == 0
    assert rep["manifest_meta"]["candidate3_sha256"] == ACCEPTED_CANDIDATE3_SHA256
    assert rep["manifest_meta"]["candidate3_sha256_verified"] is True

    # Participant-level primary stats use N=6 independent participants (anti-pseudo-replication)
    p_anc_jitter = rep["statistics"]["participant_level_primary"]["anchor_comparisons"]["stationary_jitter_rms_px"]
    c1_c6_p = next(r for r in p_anc_jitter if r["comparison"] == "C1->C6")
    assert c1_c6_p["n_paired"] == 6
    assert c1_c6_p["mean_delta"] < 0.0
    assert c1_c6_p["rank_biserial_r"] == -1.0

    # Unit-level sensitivity uses N=36 HOLD_STILL units across the 36 cells
    u_anc_jitter = rep["statistics"]["unit_level_sensitivity"]["anchor_comparisons"]["stationary_jitter_rms_px"]
    c1_c6_u = next(r for r in u_anc_jitter if r["comparison"] == "C1->C6")
    assert c1_c6_u["n_paired"] >= 36
    assert c1_c6_u["significant_holm_0_05"] is True

    # All 3 lighting and 2 speed strata populated across C1-C6
    for lt in LIGHTING_CONDITIONS:
        assert rep["stratified"]["lighting"][lt]["C6"]["cells_count"] == 12
    for sp in MOVEMENT_SPEEDS:
        assert rep["stratified"]["speed"][sp]["C6"]["cells_count"] == 18

    # CSV row integrity
    with (out_dir / "m8_cohort_synth_6p_participants.csv").open("r", encoding="utf-8") as fh:
        assert len(list(csv.DictReader(fh))) == 6 * 6  # 6 participants x 6 configs
    with (out_dir / "m8_cohort_synth_6p_stratified.csv").open("r", encoding="utf-8") as fh:
        assert len(list(csv.DictReader(fh))) == (3 + 2) * 6  # (3 lightings + 2 speeds) x 6 configs

    # Offline HTML checks: zero external URLs, @media print, strict HTML escaping
    html_text = (out_dir / "m8_cohort_synth_6p.html").read_text(encoding="utf-8")
    assert "http://" not in html_text.lower()
    assert "https://" not in html_text.lower()
    assert "@media print" in html_text

    rep_xss = json.loads(json.dumps(rep))
    rep_xss["manifest_meta"]["study_id"] = '<script>alert("xss")</script>'
    escaped_html = render_cohort_html(rep_xss)
    assert "<script>" not in escaped_html
    assert "&lt;script&gt;" in escaped_html

    # IEEE LaTeX checks
    tex_text = (out_dir / "m8_cohort_synth_6p.tex").read_text(encoding="utf-8")
    assert r"\begin{table*}" in tex_text
    assert r"\toprule" in tex_text
    assert r"\midrule" in tex_text
    assert r"\bottomrule" in tex_text
    assert r"$\rightarrow$" in tex_text
    for line in tex_text.splitlines():
        if line.lstrip().startswith("%"):
            continue
        assert re.search(r"(?<!\\)%", line) is None, f"Unescaped % in LaTeX: {line}"

    # Verify frozen defaults were never mutated
    cfg_default = AppConfig()
    assert cfg_default.intent.enabled is False
    assert cfg_default.intent.mode == "rule"
    assert cfg_default.intent.shadow_mode is False


def test_cli_init_manifest_mode_and_error_handling(tmp_path: Path) -> None:
    m_out = tmp_path / "generated_manifest.json"
    rc_ok = cohort_cli_main([
        "--init-manifest", str(m_out),
        "--participants", "6",
        "--seed", "42",
        "--study-id", "cli_init_check",
    ])
    assert rc_ok == 0
    assert m_out.is_file()
    loaded = load_study_manifest(m_out)
    assert loaded.study_id == "cli_init_check"
    assert len(loaded.cells) == 36

    # Invalid participant count returns non-zero cleanly
    rc_bad = cohort_cli_main([
        "--init-manifest", str(tmp_path / "bad.json"),
        "--participants", "3",
    ])
    assert rc_bad == 1

    # Missing manifest returns non-zero cleanly
    rc_missing = cohort_cli_main([
        "--manifest", str(tmp_path / "missing_manifest.json"),
        "--output-dir", str(tmp_path / "out"),
    ])
    assert rc_missing == 1
