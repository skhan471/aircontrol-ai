"""Headless unit, CLI, and offscreen Qt tests for Milestone 7 Step 7.2:
One-Click Session & Paired A/B Report Exporter (`report_export.py` & `report_export_dialog.py`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from unittest.mock import patch
import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["AIRCONTROL_MOCK_BACKEND"] = "1"

from PySide6.QtWidgets import QApplication, QDialog

from aircontrol.control.backend import MouseButton
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.settings_store import UserSettingsStore
from aircontrol.core.types import ControlState
from aircontrol.evaluation.report_export import (
    export_session_report,
    main as report_cli_main,
)
from aircontrol.intent.arbiter import ARBITER_TELEMETRY_SCHEMA_VERSION
from aircontrol.intent.shadow import ACCEPTED_CANDIDATE3_SHA256
from aircontrol.ui.main_window import MainWindow
from aircontrol.ui.report_export_dialog import ReportExportDialog


@pytest.fixture(scope="session")
def qapp():
    """Ensure a single persistent offscreen QApplication instance exists."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


def _write_synthetic_session(
    path: Path,
    *,
    preset: str = "m3_pinch_aware",
    intent_mode: str = "rule",
    session_tag: str = "synthetic_test",
    capture_dt_ms: float = 33.3,
    infer_ms: float = 12.0,
    include_arbiter: bool = False,
    include_tasks: bool = False,
    include_malformed: bool = False,
    n_frames: int = 20,
    frame_gap_at: int | None = None,
    fitts_acq_ms: float = 1800.0,
    distractor_false: int = 0,
) -> Path:
    """Create a realistic synthetic JSONL fixture exercising all report sections."""
    lines: list[str] = []
    header = {
        "type": "session_header",
        "session_id": f"sid-{session_tag}",
        "session_tag": session_tag,
        "created_at": "2026-11-28 15:00:00",
        "source": "camera",
        "preset": preset,
        "actual_fps": 30.0,
        "actual_fourcc": "MJPG",
        "camera_resolution": [640, 480],
        "config": {
            "camera": {"exposure": None, "queue_size": 3},
            "intent": {"enabled": preset != "m3_pinch_aware", "mode": intent_mode, "shadow_mode": False},
            "mapping": {"calibration_file": "configs/reachability_calibration_run3.json", "calibration_valid": True},
        },
    }
    lines.append(json.dumps(header))

    t_ns = 1_000_000_000_000
    step_ns = int(capture_dt_ms * 1_000_000)
    fid = 0
    for i in range(n_frames):
        fid += 1
        if frame_gap_at is not None and i == frame_gap_at:
            fid += 2  # inject a gap of 2 frames
        t_ns += step_ns

        ctrl = "ACTIVE_CONTROL" if i >= 2 else "DISABLED"
        has_trk = (i != 3)
        gest = "HOVER"
        p_evt = "NONE"
        act_disp = False

        if ctrl == "ACTIVE_CONTROL" and has_trk:
            if i == 5:
                gest, p_evt, act_disp = "PINCH_CLICK", "PINCH_DOWN", True
            elif i == 6:
                gest, p_evt, act_disp = "PINCH_DRAG", "PINCH_HOLD", True
            elif i == 7:
                gest, p_evt, act_disp = "PINCH_RELEASE", "PINCH_UP", True
            elif i == 9 and include_arbiter:
                gest, p_evt, act_disp = "HOVER", "PINCH_DOWN", False  # vetoed

        rec: dict = {
            "type": "frame",
            "frame_id": fid,
            "has_tracking": has_trk,
            "control_state": ctrl,
            "gesture": gest,
            "action_dispatched": act_disp,
            "cursor_screen": [500 + (i % 3), 400 + (i % 2)],
            "pinch": {"event": p_evt, "distance": 0.25 if p_evt != "NONE" else 0.50},
            "timestamps": {
                "capture_start_ns": t_ns - step_ns,
                "capture_end_ns": t_ns,
                "dispatch_end_ns": t_ns + int(infer_ms * 1_000_000),
            },
            "latency_ms": {
                "capture_ms": capture_dt_ms,
                "infer_ms": infer_ms,
                "queue_wait_ms": 0.12,
                "loop_ms": infer_ms + 0.6,
            },
        }
        if include_tasks and i >= 10:
            rec["task_info"] = {"trial_id": "HOLD_STILL_01", "task_name": "HOLD_STILL"}

        if include_arbiter:
            if not has_trk:
                dec, is_fb, fb_reason, veto, remap = "FALLBACK_ZERO_AUTHORITY", True, "tracking_lost", False, False
            elif ctrl != "ACTIVE_CONTROL":
                dec, is_fb, fb_reason, veto, remap = "SAFETY_LOCKOUT", True, "control_state_disabled", False, False
            elif i == 5:
                dec, is_fb, fb_reason, veto, remap = "ALLOW_CLICK", False, None, False, False
            elif i in (6, 7):
                dec, is_fb, fb_reason, veto, remap = "PRESERVE_DRAG", False, None, False, False
            elif i == 9:
                dec, is_fb, fb_reason, veto, remap = "VETO_CLICK", False, None, True, False
            else:
                dec, is_fb, fb_reason, veto, remap = "OBSERVE_HOVER", False, None, False, (i in (11, 12))

            rec["intent_arbiter"] = {
                "schema_version": ARBITER_TELEMETRY_SCHEMA_VERSION,
                "mode": "learned_canary",
                "model_version": "Candidate3-Phase2Canary",
                "model_sha256": ACCEPTED_CANDIDATE3_SHA256,
                "arbitration_decision": dec,
                "veto_click": veto,
                "veto_reason": "moving_transit_veto" if veto else "",
                "is_fallback": is_fb,
                "fallback_reason": fb_reason,
                "active_closing": {"static_hover_remapped": remap},
                "timing_ms": {
                    "feature_ms": 0.0005 if not is_fb else 0.0,
                    "classifier_ms": 0.0062 if not is_fb else 0.0,
                    "arbiter_overhead_ms": 0.0155 if not is_fb else 0.002,
                },
            }

        lines.append(json.dumps(rec))

    # Add a tracking-loss state transition
    lines.append(
        json.dumps(
            {
                "type": "state_transition",
                "timestamp_ns": t_ns + 1000,
                "old_state": "ACTIVE_CONTROL",
                "new_state": "SUSPENDED",
                "trigger": "tracking_loss",
                "reason": "tracking lost >= 150ms",
            }
        )
    )

    if include_tasks:
        lines.extend(
            [
                json.dumps(
                    {
                        "type": "task_event",
                        "event_subtype": "trial_end",
                        "trial_id": "TARGET_ACQ_01",
                        "task_name": "TARGET_ACQUISITION",
                        "outcome": "SUCCESS",
                        "acquisition_time_s": fitts_acq_ms / 1000.0,
                        "acquisition_time_ms": fitts_acq_ms,
                        "fitts_id": 3.0,
                        "target_width_px": 64.0,
                        "movement_distance_px": 448.0,
                        "selection_error_px": 10.5,
                        "max_overshoot_px": 12.0,
                        "missed_clicks_count": 0,
                        "false_clicks_count": 0,
                    }
                ),
                json.dumps(
                    {
                        "type": "task_event",
                        "event_subtype": "trial_end",
                        "trial_id": "TARGET_ACQ_02",
                        "task_name": "TARGET_ACQUISITION",
                        "outcome": "SUCCESS",
                        "acquisition_time_s": (fitts_acq_ms + 200.0) / 1000.0,
                        "acquisition_time_ms": fitts_acq_ms + 200.0,
                        "fitts_id": 2.5,
                        "target_width_px": 64.0,
                        "movement_distance_px": 298.0,
                        "selection_error_px": 15.2,
                        "max_overshoot_px": 40.0,
                        "missed_clicks_count": 0,
                        "false_clicks_count": 0,
                    }
                ),
                json.dumps(
                    {
                        "type": "task_event",
                        "event_subtype": "trial_end",
                        "trial_id": "HOLD_STILL_01",
                        "task_name": "HOLD_STILL",
                        "outcome": "COMPLETED",
                        "acquisition_time_s": 10.0,
                        "acquisition_time_ms": 10000.0,
                        "false_clicks_count": 1,
                    }
                ),
                json.dumps(
                    {
                        "type": "task_event",
                        "event_subtype": "trial_end",
                        "trial_id": "DISTRACTORS_01",
                        "task_name": "DISTRACTORS",
                        "outcome": "COMPLETED",
                        "acquisition_time_s": 30.0,
                        "acquisition_time_ms": 30000.0,
                        "false_clicks_count": distractor_false,
                    }
                ),
            ]
        )

    if include_malformed:
        lines.append("{truncated json line without closing brace")
        lines.append("[1, 2, 3]")  # valid JSON but non-dict record

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 1. Single-Session Export Tests (Rule-Only, Canary, Auto-Exposure, Resilience)
# ---------------------------------------------------------------------------


def test_single_session_rule_only_auto_exposure_and_malformed_resilience(tmp_path):
    log_path = _write_synthetic_session(
        tmp_path / "rule_slow_exposure.jsonl",
        preset="m3_pinch_aware",
        intent_mode="rule",
        capture_dt_ms=65.0,  # ~15.4 FPS -> DirectShow auto-exposure slowdown!
        infer_ms=13.5,       # < 25 ms -> zero CPU bottleneck
        include_arbiter=False,
        include_tasks=False,
        include_malformed=True,
        frame_gap_at=10,
    )

    out_dir = tmp_path / "reports"
    res = export_session_report(log_path, output_dir=out_dir, fmt="both")

    assert res.mode == "single"
    assert len(res.output_paths) == 2
    assert all(p.is_file() for p in res.output_paths)

    sess = res.report_data["session"]
    assert sess["provenance"]["malformed_lines"] == 2
    assert sess["provenance"]["total_frames"] == 20
    assert sess["pacing_and_exposure"]["auto_exposure_bottleneck"] is True
    assert sess["pacing_and_exposure"]["exposure_diagnostic_status"] == "WARN"
    assert sess["gate7_continuity"]["frame_id_gaps"] == 2
    assert sess["gate7_continuity"]["max_gap"] == 2
    assert sess["gate7_continuity"]["tracking_loss_suspensions"] == 1
    assert sess["canary_safety"]["present"] is False
    assert sess["task_metrics"]["present"] is False

    assert res.markdown_text is not None
    assert "DirectShow Auto-Exposure Bottleneck" in res.markdown_text
    assert "4. Canary Arbiter" not in res.markdown_text
    assert "5. Task & Usability" not in res.markdown_text

    assert res.html_text is not None
    assert "badge-warn" in res.html_text
    assert "@media print" in res.html_text


def test_single_session_canary_veto_remap_and_tasks(tmp_path):
    log_path = _write_synthetic_session(
        tmp_path / "canary_full.jsonl",
        preset="m4_calibrated",
        intent_mode="learned_canary",
        capture_dt_ms=33.3,  # ~30 FPS healthy
        infer_ms=11.5,
        include_arbiter=True,
        include_tasks=True,
        n_frames=24,
        fitts_acq_ms=1500.0,
        distractor_false=1,
    )

    res = export_session_report(log_path, output_dir=tmp_path / "out", fmt="both")
    sess = res.report_data["session"]

    assert sess["pacing_and_exposure"]["auto_exposure_bottleneck"] is False
    assert sess["pacing_and_exposure"]["exposure_diagnostic_status"] == "PASS"

    canary = sess["canary_safety"]
    assert canary["present"] is True
    assert canary["model_sha256_verified"] is True
    assert canary["zero_error_verified"] is True
    assert canary["decisions"]["ALLOW_CLICK"] == 1
    assert canary["decisions"]["VETO_CLICK"] == 1
    assert canary["decisions"]["PRESERVE_DRAG"] == 2
    assert canary["decisions"]["SAFETY_LOCKOUT"] == 2
    assert canary["decisions"]["FALLBACK_ZERO_AUTHORITY"] == 1
    assert canary["static_hover_remapped"] == 2
    assert canary["classifier_ms"]["mean"] == pytest.approx(0.0062, abs=1e-4)
    assert canary["os_button_audit"]["balanced_mouse_down_up"] is True
    assert canary["os_button_audit"]["mouse_down_count"] == 1
    assert canary["os_button_audit"]["mouse_up_count"] == 1

    tasks = sess["task_metrics"]
    assert tasks["present"] is True
    assert tasks["completion_rate_pct"] == 100.0
    assert tasks["fitts_trials"] == 2
    assert tasks["fitts_throughput_bits_s_mean"] > 1.0
    assert tasks["false_activations_by_task"]["HOLD_STILL"] == 1
    assert tasks["false_activations_by_task"]["DISTRACTORS"] == 1
    assert tasks["stationary_jitter_rms_px_mean"] is not None

    assert res.markdown_text is not None and "Canary Arbiter & Safety Accounting" in res.markdown_text
    assert res.html_text is not None and "Canary Arbiter &amp; Safety Accounting" in res.html_text


def test_html_zero_external_urls_and_strict_escaping(tmp_path):
    # Inject HTML/script payloads into session_tag and filename characters
    log_path = _write_synthetic_session(
        tmp_path / "session_a&b_quote.jsonl",
        session_tag='<script>alert("xss")</script>&"test"',
        include_arbiter=True,
        include_tasks=True,
    )
    res = export_session_report(log_path, output_dir=tmp_path / "html_out", fmt="html")
    assert len(res.output_paths) == 1
    assert res.output_paths[0].suffix == ".html"
    html_text = res.html_text or ""

    # Zero external http:// or https:// references (stylesheets, scripts, fonts, CDNs)
    assert re.search(r"https?://", html_text, re.IGNORECASE) is None
    assert "@media print" in html_text

    # Strict HTML escaping: raw <script> must never appear
    assert "<script>" not in html_text
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in html_text
    assert "session_a&amp;b_quote.jsonl" in html_text


# ---------------------------------------------------------------------------
# 2. Real Recorded Nov 28 Paired A/B Log Verification (Explicit Paths Only)
# ---------------------------------------------------------------------------


def test_real_recorded_nov28_paired_ab_export(tmp_path):
    arm_a = Path("logs/session_physical_m6_phase2_ab_rule_seed42_20261128_142517.jsonl")
    arm_b = Path("logs/session_physical_m6_phase2_ab_canary_seed42_20261128_144543.jsonl")
    if not (arm_a.is_file() and arm_b.is_file()):
        pytest.skip("Nov 28 physical closure logs not present in workspace")

    res = export_session_report(
        session_path=arm_a,
        compare_path=arm_b,
        output_dir=tmp_path / "real_ab",
        fmt="both",
        run_os_audit=True,
    )
    assert res.mode == "paired_ab"
    assert len(res.output_paths) == 2

    d_tasks = res.report_data["deltas_b_minus_a"]["tasks"]
    assert d_tasks is not None
    assert d_tasks["matched_trial_count"] == 39
    assert d_tasks["completion_rate_pct_delta"] == pytest.approx(11.77, abs=0.05)
    assert d_tasks["fitts_throughput_bits_s_delta"] == pytest.approx(0.2897, abs=0.002)
    assert d_tasks["distractors_false_clicks_delta"] == -3

    # Verify DirectShow auto-exposure diagnostic and Canary SHA/OS balance
    assert res.report_data["arm_a"]["pacing_and_exposure"]["auto_exposure_bottleneck"] is True
    assert res.report_data["arm_b"]["pacing_and_exposure"]["auto_exposure_bottleneck"] is True
    canary_b = res.report_data["arm_b"]["canary_safety"]
    assert canary_b["present"] is True
    assert canary_b["model_sha256_verified"] is True
    assert canary_b["classifier_ms"]["mean"] == pytest.approx(0.0056, abs=0.0005)
    assert canary_b["os_button_audit"]["mouse_down_count"] == 38
    assert canary_b["os_button_audit"]["mouse_up_count"] == 38
    assert canary_b["os_button_audit"]["balanced_mouse_down_up"] is True

    # Offline HTML safety check on real paired report
    assert res.html_text is not None
    assert re.search(r"https?://", res.html_text, re.IGNORECASE) is None


# ---------------------------------------------------------------------------
# 3. CLI Entrypoint Tests (`python -m aircontrol.evaluation.report_export`)
# ---------------------------------------------------------------------------


def test_cli_entrypoint_single_paired_and_error(tmp_path):
    arm_a = _write_synthetic_session(tmp_path / "arm_a.jsonl", preset="m4_calibrated", intent_mode="rule", include_tasks=True, fitts_acq_ms=2000.0, distractor_false=4)
    arm_b = _write_synthetic_session(tmp_path / "arm_b.jsonl", preset="m4_calibrated", intent_mode="learned_canary", include_arbiter=True, include_tasks=True, fitts_acq_ms=1500.0, distractor_false=1)
    out_dir = tmp_path / "cli_out"

    # In-process CLI call (single Markdown)
    rc1 = report_cli_main(["--session", str(arm_a), "--format", "md", "--output-dir", str(out_dir)])
    assert rc1 == 0
    assert (out_dir / "report_arm_a.md").is_file()

    # Subprocess module execution (paired A/B both formats)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "aircontrol.evaluation.report_export",
            "--session",
            str(arm_a),
            "--compare",
            str(arm_b),
            "--format",
            "both",
            "--output-dir",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "paired_ab" in proc.stdout
    assert (out_dir / "report_ab_arm_a_vs_arm_b.md").is_file()
    assert (out_dir / "report_ab_arm_a_vs_arm_b.html").is_file()

    # Missing file returns non-zero cleanly
    rc_err = report_cli_main(["--session", str(tmp_path / "does_not_exist.jsonl"), "--output-dir", str(out_dir)])
    assert rc_err != 0


# ---------------------------------------------------------------------------
# 4. Offscreen Qt Tests: ReportExportDialog & MainWindow Safe Disarm
# ---------------------------------------------------------------------------


def test_report_export_dialog_headless_single_paired_and_validation(qapp, tmp_path):
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    arm_a = _write_synthetic_session(logs_dir / "session_a.jsonl", include_tasks=True)
    arm_b = _write_synthetic_session(logs_dir / "session_b.jsonl", include_arbiter=True, include_tasks=True)
    out_dir = tmp_path / "exported"

    dialog = ReportExportDialog(default_logs_dir=logs_dir, run_os_audit=False)
    try:
        # Pre-filled with most recent .jsonl in logs_dir and starts in Single mode
        assert dialog.radio_single.isChecked() is True
        assert dialog.session_b_edit.isEnabled() is False
        assert Path(dialog.session_a_edit.text()).is_file()

        # Validation error on missing file
        dialog.session_a_edit.setText(str(logs_dir / "missing.jsonl"))
        assert dialog.start_export() is False
        assert "not found" in dialog.status_banner.text().lower()
        assert dialog.btn_open_folder.isEnabled() is False

        # Valid Single-Session export (runs on background QThread)
        dialog.session_a_edit.setText(str(arm_a))
        dialog.output_dir_edit.setText(str(out_dir))
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("both"))
        assert dialog.start_export() is True
        assert dialog.wait_for_export(10000) is True
        qapp.processEvents()

        assert dialog.last_result is not None
        assert dialog.last_result.mode == "single"
        assert len(dialog.last_result.output_paths) == 2
        assert all(p.is_file() for p in dialog.last_result.output_paths)
        assert dialog.btn_open_folder.isEnabled() is True
        assert "Export complete" in dialog.status_banner.text()

        # Switch to Paired A/B mode -> Arm B field enables; missing Arm B fails validation
        dialog.set_mode("paired")
        assert dialog.radio_paired.isChecked() is True
        assert dialog.session_b_edit.isEnabled() is True
        dialog.session_b_edit.setText("")
        assert dialog.start_export() is False
        assert "Arm B" in dialog.status_banner.text()

        # Valid Paired A/B export
        dialog.session_b_edit.setText(str(arm_b))
        assert dialog.start_export() is True
        assert dialog.wait_for_export(10000) is True
        qapp.processEvents()

        assert dialog.last_result is not None
        assert dialog.last_result.mode == "paired_ab"
        assert len(dialog.last_result.output_paths) == 2
        assert all(p.is_file() for p in dialog.last_result.output_paths)
    finally:
        dialog.close()
        dialog.deleteLater()
        qapp.processEvents()


def test_main_window_export_report_action_disarms_safely(qapp, tmp_path):
    store = UserSettingsStore(path=tmp_path / "settings.json")
    backend = MockActionBackend()
    config = AppConfig.from_preset("m3_pinch_aware")
    config.camera.device_index = -1

    window = MainWindow(config=config, action_backend=backend, settings_store=store)
    try:
        assert window.action_export_report is not None
        window.btn_arm.click()
        assert window.coordinator.state == ControlState.ACTIVE_CONTROL
        backend.mouse_down(MouseButton.LEFT)
        assert MouseButton.LEFT in backend.held_buttons

        observed_state_on_open = {}

        def _fake_exec(self_dialog):
            observed_state_on_open["state"] = window.coordinator.state
            observed_state_on_open["held"] = list(backend.held_buttons)
            return QDialog.DialogCode.Rejected

        with patch.object(ReportExportDialog, "exec", _fake_exec):
            window.action_export_report.trigger()

        assert observed_state_on_open["state"] == ControlState.DISABLED
        assert observed_state_on_open["held"] == []
        assert window.coordinator.state == ControlState.DISABLED
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()
