"""Deterministic Regression Tests for Milestone 4.4.3.4 Controlled Diagnostic Sequence Fixes.

Validates:
1. DIAGNOSTIC_HOVER completes with SUCCESS on >= 3.0s hover; completes with TIMEOUT (not COMPLETED) if unachieved.
2. Unintended clicks during DIAGNOSTIC_HOVER increment false_clicks_count and do NOT cause premature MISS.
3. DIAGNOSTIC_DWELL completes with SUCCESS via 1.0s dwell timer (requires_click=False).
4. Unintended clicks during DIAGNOSTIC_DWELL increment false_clicks_count and do NOT cause premature MISS.
5. DIAGNOSTIC_DWELL completes with TIMEOUT (not COMPLETED) if dwell timer unachieved after 10.0s.
6. Temporary tracking loss decays dwell progress smoothly without instant resetting.
7. DIAGNOSTIC_PINCH strictly requires pinch click; succeeds inside, records miss outside, times out if unclicked.
8. SessionRecorder collision resolution preserves existing physical recordings when --session-out path exists.
9. Bit-level immutability of preserved diagnostic physical session 1.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import pytest

from aircontrol.evaluation.tasks import InteractionTaskRunner
from aircontrol.recording.session import SessionRecorder
from aircontrol.core.config import AppConfig


class TestDiagnosticHoverStateMachine:
    """Validate DIAGNOSTIC_HOVER state transitions and failure classifications."""

    def test_diagnostic_hover_success(self):
        """Holding cursor inside target for 3.0s completes with SUCCESS."""
        runner = InteractionTaskRunner(task_mode="DIAGNOSTIC_HOVER", screen_size=(1920, 1080))
        trial = runner.trials[0]
        assert trial.requires_click is False

        now_s = 100.0
        dt = 0.05  # 20 FPS
        for _ in range(65):  # 3.25 seconds
            now_s += dt
            runner.step(
                timestamp_s=now_s,
                cursor_pos=(960, 540),
                has_hand=True,
                gesture_name="HOVER",
                action_dispatched=False,
            )
            if runner.is_finished:
                break

        assert runner.is_finished is True
        assert trial.outcome == "SUCCESS"
        assert trial.eventual_success is True
        assert trial.selection_gesture == "HOVER_STABILIZE"

    def test_diagnostic_hover_timeout_not_completed(self):
        """Hovering outside target expires at 10.0s with TIMEOUT, NOT COMPLETED."""
        runner = InteractionTaskRunner(task_mode="DIAGNOSTIC_HOVER", screen_size=(1920, 1080))
        trial = runner.trials[0]

        now_s = 100.0
        dt = 0.05
        # 10.2 seconds outside target (target at 960, 540, radius 80px, cursor at 500, 540)
        for _ in range(205):
            now_s += dt
            runner.step(
                timestamp_s=now_s,
                cursor_pos=(500, 540),
                has_hand=True,
                gesture_name="HOVER",
                action_dispatched=False,
            )
            if runner.is_finished:
                break

        assert runner.is_finished is True
        assert trial.outcome == "TIMEOUT"  # Must NOT be "COMPLETED"
        assert trial.eventual_success is False
        assert trial.total_time_in_target_s == 0.0

    def test_diagnostic_hover_false_click_does_not_abort_as_miss(self):
        """Unintended clicks during DIAGNOSTIC_HOVER count as false clicks and do not terminate trial."""
        runner = InteractionTaskRunner(task_mode="DIAGNOSTIC_HOVER", screen_size=(1920, 1080))
        trial = runner.trials[0]

        now_s = 100.0
        dt = 0.05
        # Feed 1.0s hover
        for _ in range(20):
            now_s += dt
            runner.step(now_s, (960, 540), True, "HOVER", False)

        # Unintended click outside target
        now_s += dt
        runner.step(now_s, (400, 400), True, "PINCH_CLICK", True, is_pinch_transition=True)
        assert runner.is_finished is False
        assert trial.outcome is None
        assert trial.false_clicks_count == 1
        assert trial.missed_clicks_count == 0

        # Continue hovering inside target to complete 3.0s
        for _ in range(45):
            now_s += dt
            runner.step(now_s, (960, 540), True, "HOVER", False)
            if runner.is_finished:
                break

        assert runner.is_finished is True
        assert trial.outcome == "SUCCESS"
        assert trial.false_clicks_count == 1


class TestDiagnosticDwellStateMachine:
    """Validate DIAGNOSTIC_DWELL state transitions and isolation from pinch click triggers."""

    def test_diagnostic_dwell_requires_click_is_false(self):
        runner = InteractionTaskRunner(task_mode="DIAGNOSTIC_DWELL", screen_size=(1920, 1080))
        trial = runner.trials[0]
        assert trial.requires_click is False

    def test_diagnostic_dwell_success(self):
        """Continuous dwell of 1.0s inside target completes with SUCCESS."""
        runner = InteractionTaskRunner(task_mode="DIAGNOSTIC_DWELL", screen_size=(1920, 1080))
        trial = runner.trials[0]

        now_s = 200.0
        dt = 0.05
        for _ in range(25):  # 1.25s
            now_s += dt
            runner.step(now_s, (960, 540), True, "HOVER", False)
            if runner.is_finished:
                break

        assert runner.is_finished is True
        assert trial.outcome == "SUCCESS"
        assert trial.selection_gesture == "DIAGNOSTIC_DWELL_CONFIRM"

    def test_diagnostic_dwell_unintended_click_does_not_abort_as_miss(self):
        """Critical regression test: User pinches outside target; trial does NOT abort as MISS."""
        runner = InteractionTaskRunner(task_mode="DIAGNOSTIC_DWELL", screen_size=(1920, 1080))
        trial = runner.trials[0]

        now_s = 200.0
        dt = 0.05
        # Frame 1: Hover approach outside target
        now_s += dt
        runner.step(now_s, (500, 500), True, "HOVER", False)

        # Frame 2: Accidental pinch click outside target
        now_s += dt
        runner.step(now_s, (500, 500), True, "PINCH_CLICK", True, is_pinch_transition=True)
        assert runner.is_finished is False
        assert trial.outcome is None
        assert trial.false_clicks_count == 1
        assert trial.missed_clicks_count == 0

        # Now move into target and dwell for 1.0s
        for _ in range(25):
            now_s += dt
            runner.step(now_s, (960, 540), True, "HOVER", False)
            if runner.is_finished:
                break

        assert runner.is_finished is True
        assert trial.outcome == "SUCCESS"
        assert trial.false_clicks_count == 1

    def test_diagnostic_dwell_timeout_not_completed(self):
        """Failing to dwell for 1.0s before 10.0s expires results in TIMEOUT, NOT COMPLETED."""
        runner = InteractionTaskRunner(task_mode="DIAGNOSTIC_DWELL", screen_size=(1920, 1080))
        trial = runner.trials[0]

        now_s = 200.0
        dt = 0.05
        # Cursor wanders outside target for 10.1s
        for _ in range(205):
            now_s += dt
            runner.step(now_s, (600, 600), True, "HOVER", False)
            if runner.is_finished:
                break

        assert runner.is_finished is True
        assert trial.outcome == "TIMEOUT"
        assert trial.eventual_success is False

    def test_diagnostic_dwell_tracking_loss_grace_decay(self):
        """Temporary tracking dropout decays dwell progress without instant wipeout."""
        runner = InteractionTaskRunner(task_mode="DIAGNOSTIC_DWELL", screen_size=(1920, 1080))
        trial = runner.trials[0]

        now_s = 200.0
        dt = 0.05
        # Frame 0 initializes timestamp; 12 subsequent frames give 12 * 0.05 = 0.6s dwell
        for _ in range(13):
            now_s += dt
            runner.step(now_s, (960, 540), True, "HOVER", False)

        assert runner._diagnostic_dwell_accum_s == pytest.approx(0.6, abs=1e-2)

        # 2 frames (100ms) tracking dropout
        for _ in range(2):
            now_s += dt
            runner.step(now_s, (960, 540), False, "HOVER", False)

        # Dwell progress decayed by 2 * 0.05 * 1.5 = 0.15s -> ~0.45s remaining
        assert runner._diagnostic_dwell_accum_s == pytest.approx(0.45, abs=1e-2)
        assert runner.is_finished is False

        # Resume dwell for 12 frames (0.6s) -> 0.45 + 0.6 = 1.05s >= 1.0s -> SUCCESS
        for _ in range(12):
            now_s += dt
            runner.step(now_s, (960, 540), True, "HOVER", False)
            if runner.is_finished:
                break

        assert runner.is_finished is True
        assert trial.outcome == "SUCCESS"


class TestDiagnosticPinchStateMachine:
    """Validate DIAGNOSTIC_PINCH requires a physical pinch click."""

    def test_diagnostic_pinch_requires_click_is_true(self):
        runner = InteractionTaskRunner(task_mode="DIAGNOSTIC_PINCH", screen_size=(1920, 1080))
        trial = runner.trials[0]
        assert trial.requires_click is True

    def test_diagnostic_pinch_timeout(self):
        """Hovering inside target without clicking expires with TIMEOUT."""
        runner = InteractionTaskRunner(task_mode="DIAGNOSTIC_PINCH", screen_size=(1920, 1080))
        trial = runner.trials[0]

        now_s = 300.0
        dt = 0.05
        for _ in range(205):  # 10.25s
            now_s += dt
            runner.step(now_s, (960, 540), True, "HOVER", False)
            if runner.is_finished:
                break

        assert runner.is_finished is True
        assert trial.outcome == "TIMEOUT"
        assert trial.eventual_success is False


class TestSessionRecorderCollisionResolution:
    """Verify that specifying an existing session output file never clobbers physical evidence."""

    def test_existing_file_preserved_and_incremental_path_generated(self, tmp_path):
        target = tmp_path / "test_session.jsonl"
        target.write_text('{"type": "original_evidence"}\n', encoding="utf-8")
        orig_hash = hashlib.sha256(target.read_bytes()).hexdigest()

        # Initialize SessionRecorder pointing to existing target
        cfg = AppConfig()
        recorder = SessionRecorder(file_path=target, config=cfg)
        recorder.close()

        # 1. Verify original file was NOT overwritten
        assert target.is_file()
        assert hashlib.sha256(target.read_bytes()).hexdigest() == orig_hash

        # 2. Verify recorder redirected to collision-safe path
        expected_redirect = tmp_path / "test_session_01.jsonl"
        assert recorder.session_file_path == expected_redirect
        assert expected_redirect.is_file()


class TestDiagnosticArtifactsPreservation:
    """Verify bit-level preservation of session_diagnostic_central_run1.jsonl."""

    @pytest.mark.skipif(
        not Path("logs/session_diagnostic_central_run1.jsonl").is_file(),
        reason="Git-ignored local diagnostic run1 log not present in clean checkout",
    )
    def test_diagnostic_run1_sha256(self):
        p = Path("logs/session_diagnostic_central_run1.jsonl")
        assert p.is_file()
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        assert h == "f9e1e423641fe988698da39815f02a705570719bdd8fcbe1c1db4020d263defb"

    @pytest.mark.skipif(
        not Path("logs/backups/m4_4_3_4/session_diagnostic_central_run1.jsonl").is_file(),
        reason="Git-ignored local diagnostic run1 backup not present in clean checkout",
    )
    def test_diagnostic_run1_backup_sha256(self):
        p = Path("logs/backups/m4_4_3_4/session_diagnostic_central_run1.jsonl")
        assert p.is_file()
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        assert h == "f9e1e423641fe988698da39815f02a705570719bdd8fcbe1c1db4020d263defb"

    @pytest.mark.skipif(
        not (
            Path("logs/session_diagnostic_central_run2.jsonl").is_file()
            and Path("logs/session_diagnostic_central_run2_01.jsonl").is_file()
        ),
        reason="Git-ignored local diagnostic run2 logs not present in clean checkout",
    )
    def test_diagnostic_run2_and_run2_01_sha256(self):
        p2 = Path("logs/session_diagnostic_central_run2.jsonl")
        p2_01 = Path("logs/session_diagnostic_central_run2_01.jsonl")
        assert p2.is_file()
        assert p2_01.is_file()
        assert hashlib.sha256(p2.read_bytes()).hexdigest() == "fc84d87c0d01675279d2bab45c053690d663a0e4b4bfaa5afd7e46a1bcfff120"
        assert hashlib.sha256(p2_01.read_bytes()).hexdigest() == "e3d0a5f828c0cbbe0bab4407ec6b9b22c993e9ba213a8f60ec76212cc13f5732"

    @pytest.mark.skipif(
        not (
            Path("logs/session_diagnostic_central_run3.jsonl").is_file()
            and Path("logs/backups/m4_central_diagnostic_verified/session_diagnostic_central_run3.jsonl").is_file()
        ),
        reason="Git-ignored local diagnostic run3 logs not present in clean checkout",
    )
    def test_diagnostic_run3_and_backup_sha256(self):
        p3 = Path("logs/session_diagnostic_central_run3.jsonl")
        p3_bak = Path("logs/backups/m4_central_diagnostic_verified/session_diagnostic_central_run3.jsonl")
        manifest = Path("configs/central_diagnostic_baseline_manifest.json")
        assert p3.is_file()
        assert p3_bak.is_file()
        assert manifest.is_file()
        expected_sha = "698945d187163ea4b7ac3d68c2ae74eea70ad2971314c1dd01b393ed809cbc31"
        assert hashlib.sha256(p3.read_bytes()).hexdigest() == expected_sha
        assert hashlib.sha256(p3_bak.read_bytes()).hexdigest() == expected_sha


class TestDiagnosticModeEvaluator:
    """Validate --diagnostic-mode evaluator against actual JSONL schema and physical recordings."""

    @pytest.mark.skipif(
        not (
            Path("logs/session_diagnostic_central_run2.jsonl").is_file()
            and Path("logs/session_diagnostic_central_run2_01.jsonl").is_file()
        ),
        reason="Git-ignored local diagnostic run2 logs not present in clean checkout",
    )
    def test_evaluate_real_diagnostic_recordings(self):
        from scripts.evaluate_milestone4 import evaluate_diagnostic_jsonl_session

        r2 = evaluate_diagnostic_jsonl_session(Path("logs/session_diagnostic_central_run2.jsonl"))
        assert r2["valid"] is True
        assert r2["parsed_records_count"] == 502
        assert r2["malformed_lines_count"] == 0
        assert r2["outcome_counts"]["SUCCESS"] == 0
        assert r2["outcome_counts"]["TIMEOUT"] == 2
        assert r2["outcome_counts"]["MISS"] == 1
        trials_r2 = {t["trial_id"]: t for t in r2["trials"]}
        assert trials_r2["DIAG_HOVER_01"]["outcome"] == "TIMEOUT"
        assert trials_r2["DIAG_HOVER_01"]["min_dist_to_target_px"] == pytest.approx(209.31, abs=0.05)
        assert trials_r2["DIAG_HOVER_01"]["target_entries_count"] == 0
        assert trials_r2["DIAG_HOVER_01"]["tracking_loss_episodes"] == 1
        assert trials_r2["DIAG_DWELL_01"]["outcome"] == "TIMEOUT"
        assert trials_r2["DIAG_DWELL_01"]["min_dist_to_target_px"] == pytest.approx(109.62, abs=0.05)
        assert trials_r2["DIAG_DWELL_01"]["dwell_duration_s"] is None  # Explicitly unavailable in pre-instrumentation log
        assert trials_r2["DIAG_PINCH_01"]["outcome"] == "MISS"
        assert trials_r2["DIAG_PINCH_01"]["clicks_dispatched_count"] == 1
        assert trials_r2["DIAG_PINCH_01"]["clicks_inside_target_count"] == 0
        assert trials_r2["DIAG_PINCH_01"]["selection_pos"] == [704, 574]
        assert trials_r2["DIAG_PINCH_01"]["selection_error_px"] == pytest.approx(258.25, abs=0.05)

        r2_01 = evaluate_diagnostic_jsonl_session(Path("logs/session_diagnostic_central_run2_01.jsonl"))
        assert r2_01["valid"] is True
        assert r2_01["parsed_records_count"] == 855
        assert r2_01["outcome_counts"]["SUCCESS"] == 0
        assert r2_01["outcome_counts"]["TIMEOUT"] == 2
        assert r2_01["outcome_counts"]["MISS"] == 1
        trials_r2_01 = {t["trial_id"]: t for t in r2_01["trials"]}
        assert trials_r2_01["DIAG_HOVER_01"]["outcome"] == "TIMEOUT"
        assert trials_r2_01["DIAG_HOVER_01"]["min_dist_to_target_px"] == pytest.approx(137.75, abs=0.05)
        assert trials_r2_01["DIAG_DWELL_01"]["outcome"] == "TIMEOUT"
        assert trials_r2_01["DIAG_DWELL_01"]["min_dist_to_target_px"] == pytest.approx(139.27, abs=0.05)
        assert trials_r2_01["DIAG_PINCH_01"]["outcome"] == "MISS"
        assert trials_r2_01["DIAG_PINCH_01"]["selection_pos"] == [764, 598]
        assert trials_r2_01["DIAG_PINCH_01"]["selection_error_px"] == pytest.approx(204.40, abs=0.05)

    def test_evaluator_handles_malformed_lines_and_fails_on_no_trials(self, tmp_path):
        from scripts.evaluate_milestone4 import (
            evaluate_diagnostic_jsonl_session,
            format_diagnostic_mode_report,
            main as eval_main,
        )

        # 1. Session with malformed lines + valid trial_start/trial_end
        valid_with_garbage = tmp_path / "session_diagnostic_central_run2_garbage.jsonl"
        valid_with_garbage.write_text(
            '{"type": "session_header", "session_id": "s1", "preset": "m4_calibrated", "task_mode": "DIAGNOSTIC_CENTRAL"}\n'
            'THIS_IS_MALFORMED_JSON_LINE\n'
            '{"type": "task_event", "event_subtype": "trial_start", "trial_id": "DIAG_DWELL_01", "task_name": "DIAGNOSTIC_DWELL", "target_pos": [960, 540], "target_width_px": 160.0, "timestamp_s": 10.0}\n'
            '{"type": "frame", "has_tracking": true, "cursor_screen": [960, 540], "task_info": {"trial_id": "DIAG_DWELL_01", "task_name": "DIAGNOSTIC_DWELL", "dist_to_target_px": 0.0, "is_on_target": true, "diagnostic_dwell_accum_s": 1.0}}\n'
            '{"type": "task_event", "event_subtype": "trial_end", "trial_id": "DIAG_DWELL_01", "task_name": "DIAGNOSTIC_DWELL", "outcome": "SUCCESS", "acquisition_time_s": 1.0, "target_entries_count": 1, "total_time_in_target_s": 1.0, "diagnostic_dwell_accum_s": 1.0, "frames_total": 20, "frames_tracked": 20, "tracking_loss_episodes": 0}\n',
            encoding="utf-8",
        )
        res = evaluate_diagnostic_jsonl_session(valid_with_garbage)
        assert res["valid"] is True
        assert res["malformed_lines_count"] == 1
        assert res["outcome_counts"]["SUCCESS"] == 1
        assert res["trials"][0]["dwell_duration_s"] == pytest.approx(1.0)
        report = format_diagnostic_mode_report([res])
        assert "1.00s" in report

        # 2. Session with no trial records must return nonzero exit code (never silently succeed)
        no_trials_file = tmp_path / "session_diagnostic_empty_trials.jsonl"
        no_trials_file.write_text(
            '{"type": "session_header", "session_id": "s2", "preset": "m4_calibrated"}\n'
            '{"type": "frame", "has_tracking": false}\n',
            encoding="utf-8",
        )
        code = eval_main(["--diagnostic-mode", "--sessions", str(no_trials_file)])
        assert code != 0

        # 3. Empty logs directory must return nonzero exit code
        empty_dir = tmp_path / "empty_logs"
        empty_dir.mkdir()
        code_empty = eval_main(["--diagnostic-mode", "--logs-dir", str(empty_dir)])
        assert code_empty != 0

    def test_cli_module_and_direct_script_invocations(self, tmp_path: Path):
        import subprocess
        import sys

        synthetic_diag = tmp_path / "session_diagnostic_central_run2.jsonl"
        synthetic_diag.write_text(
            '{"type": "session_header", "session_id": "cli_diag", "preset": "m4_calibrated", "task_mode": "DIAGNOSTIC_CENTRAL"}\n'
            '{"type": "task_event", "event_subtype": "trial_start", "trial_id": "DIAG_HOVER_01", "task_name": "DIAGNOSTIC_HOVER", "target_pos": [960, 540], "target_width_px": 160.0, "timestamp_s": 1.0}\n'
            '{"type": "task_event", "event_subtype": "trial_end", "trial_id": "DIAG_HOVER_01", "task_name": "DIAGNOSTIC_HOVER", "outcome": "SUCCESS", "acquisition_time_s": 3.0, "target_entries_count": 1, "total_time_in_target_s": 3.0, "frames_total": 30, "frames_tracked": 30, "tracking_loss_episodes": 0}\n'
            '{"type": "task_event", "event_subtype": "trial_start", "trial_id": "DIAG_DWELL_01", "task_name": "DIAGNOSTIC_DWELL", "target_pos": [960, 540], "target_width_px": 160.0, "timestamp_s": 5.0}\n'
            '{"type": "task_event", "event_subtype": "trial_end", "trial_id": "DIAG_DWELL_01", "task_name": "DIAGNOSTIC_DWELL", "outcome": "SUCCESS", "acquisition_time_s": 1.0, "target_entries_count": 1, "total_time_in_target_s": 1.0, "diagnostic_dwell_accum_s": 1.0, "frames_total": 20, "frames_tracked": 20, "tracking_loss_episodes": 0}\n'
            '{"type": "task_event", "event_subtype": "trial_start", "trial_id": "DIAG_PINCH_01", "task_name": "DIAGNOSTIC_PINCH", "target_pos": [960, 540], "target_width_px": 160.0, "timestamp_s": 8.0}\n'
            '{"type": "task_event", "event_subtype": "trial_end", "trial_id": "DIAG_PINCH_01", "task_name": "DIAGNOSTIC_PINCH", "outcome": "SUCCESS", "acquisition_time_s": 1.5, "target_entries_count": 1, "total_time_in_target_s": 0.5, "clicks_dispatched_count": 1, "clicks_inside_target_count": 1, "selection_pos": [960, 540], "selection_error_px": 0.0, "frames_total": 20, "frames_tracked": 20, "tracking_loss_episodes": 0}\n',
            encoding="utf-8",
        )

        entrypoints = (
            [sys.executable, "-m", "scripts.evaluate_milestone4"],
            [sys.executable, "scripts/evaluate_milestone4.py"],
        )
        for entry in entrypoints:
            proc = subprocess.run(
                [*entry, "--diagnostic-mode", "--logs-dir", str(tmp_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0
            assert "session_diagnostic_central_run2.jsonl" in proc.stdout
            assert "DIAG_HOVER_01" in proc.stdout
            assert "DIAG_DWELL_01" in proc.stdout
            assert "DIAG_PINCH_01" in proc.stdout

        # Also validate default logs/ discovery when local physical diagnostic recordings exist
        if (
            Path("logs/session_diagnostic_central_run2.jsonl").is_file()
            and Path("logs/session_diagnostic_central_run2_01.jsonl").is_file()
        ):
            for entry in entrypoints:
                proc_local = subprocess.run(
                    [*entry, "--diagnostic-mode"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert proc_local.returncode == 0
                assert "session_diagnostic_central_run2.jsonl" in proc_local.stdout
                assert "session_diagnostic_central_run2_01.jsonl" in proc_local.stdout

    def test_viewport_screen_aligned_target_and_hud_suppression(self):
        import numpy as np
        from aircontrol.vision.overlay import draw_telemetry_hud
        from aircontrol.core.types import ControlState

        canvas = np.zeros((480, 640, 3), dtype=np.uint8)
        overlay_info = {
            "task_name": "DIAGNOSTIC_HOVER",
            "trial_id": "DIAG_HOVER_01",
            "trial_progress": "1/3",
            "target_pos": (960, 540),
            "target_width_px": 160.0,
            "screen_size": (1920, 1080),
            "remaining_s": 9.0,
            "is_on_target": False,
            "hover_accum_s": 0.0,
            "dwell_progress": 0.0,
            "render_in_viewport": True,
        }
        out = draw_telemetry_hud(
            canvas,
            metrics=None,
            control_state=ControlState.ACTIVE_CONTROL,
            packet=None,
            action_event=None,
            task_overlay=overlay_info,
        )
        # Center of 640x480 canvas (320, 240) must remain black (no offset decoy circle drawn on camera image)
        assert np.all(out[240, 320] == 0)

    @pytest.mark.skipif(
        not Path("logs/session_diagnostic_central_run3.jsonl").is_file(),
        reason="Git-ignored local diagnostic run3 log not present in clean checkout",
    )
    def test_evaluate_diagnostic_run3_verified_success(self):
        from scripts.evaluate_milestone4 import evaluate_diagnostic_jsonl_session

        r3 = evaluate_diagnostic_jsonl_session(Path("logs/session_diagnostic_central_run3.jsonl"))
        assert r3["valid"] is True
        assert r3["parsed_records_count"] == 509
        assert r3["malformed_lines_count"] == 0
        assert r3["outcome_counts"]["SUCCESS"] == 3
        assert r3["outcome_counts"]["MISS"] == 0
        assert r3["outcome_counts"]["TIMEOUT"] == 0
        assert r3["outcome_counts"]["INCOMPLETE"] == 0

        trials_r3 = {t["trial_id"]: t for t in r3["trials"]}
        assert trials_r3["DIAG_HOVER_01"]["outcome"] == "SUCCESS"
        assert trials_r3["DIAG_HOVER_01"]["total_time_in_target_s"] == pytest.approx(3.03, abs=0.02)
        assert trials_r3["DIAG_HOVER_01"]["tracking_loss_episodes"] == 0

        assert trials_r3["DIAG_DWELL_01"]["outcome"] == "SUCCESS"
        assert trials_r3["DIAG_DWELL_01"]["dwell_duration_s"] == pytest.approx(1.01, abs=0.02)
        assert trials_r3["DIAG_DWELL_01"]["tracking_loss_episodes"] == 0

        assert trials_r3["DIAG_PINCH_01"]["outcome"] == "SUCCESS"
        assert trials_r3["DIAG_PINCH_01"]["clicks_dispatched_count"] == 1
        assert trials_r3["DIAG_PINCH_01"]["clicks_inside_target_count"] == 1
        assert trials_r3["DIAG_PINCH_01"]["selection_pos"] == [984, 533]
        assert trials_r3["DIAG_PINCH_01"]["selection_error_px"] == pytest.approx(25.00, abs=0.05)
        assert trials_r3["DIAG_PINCH_01"]["tracking_loss_episodes"] == 0

        sm = r3["stage_metrics"]
        assert sm["trials_count"] == 3
        assert sm["successful_selections"] == 3
        assert sm["success_rate_pct"] == 100.0
        assert sm["miss_count"] == 0
        assert sm["timeout_count"] == 0
        assert sm["target_entry_rate_pct"] == 100.0
        assert sm["tracking_loss_episodes"] == 0
        assert sm["unreachable_targets"] == []


class TestFullScreenCoordinateAlignmentAndStagedValidation:
    """Verify full-screen coordinate alignment (center, 4 corners, 4 edges), DPI scaling,
    window resizing/maximized behavior, and staged TARGET_ACQUISITION validation.
    """

    def test_fullscreen_overlay_alignment_across_center_corners_and_edges(self):
        from PySide6.QtWidgets import QApplication, QMainWindow
        from PySide6.QtCore import QPoint
        from aircontrol.ui.viewport import TaskTargetOverlayLayer, resolve_widget_local_target

        app = QApplication.instance() or QApplication([])
        win = QMainWindow()
        dpr = max(1.0, float(win.devicePixelRatioF()))
        # Position window across primary screen client area (or full 1920x1080 physical span in offscreen QPA)
        screen = win.screen() or app.primaryScreen()
        avail = screen.availableGeometry()
        if avail.width() * dpr < 1920 or avail.height() * dpr < 900:
            win.setGeometry(0, 0, int(round(1920.0 / dpr)), int(round(1080.0 / dpr)))
        else:
            win.setGeometry(avail)
        overlay = TaskTargetOverlayLayer(win)
        overlay.setGeometry(win.rect())

        # 9 representative positions: Center, 4 Corners, 4 Edges
        grid_positions = [
            (960, 540),   # Center
            (240, 200),   # Top-Left
            (960, 200),   # Top-Center
            (1680, 200),  # Top-Right
            (1680, 540),  # Middle-Right (over MetricsDashboard area!)
            (1680, 880),  # Bottom-Right (over MetricsDashboard area!)
            (960, 880),   # Bottom-Center
            (240, 880),   # Bottom-Left
            (240, 540),   # Middle-Left
        ]

        for tx, ty in grid_positions:
            cx, cy, rad_logical, inside = resolve_widget_local_target(
                overlay,
                target_pos_phys=(tx, ty),
                target_width_phys=160.0,
            )
            assert inside is True, f"Target {(tx, ty)} should lie inside full-screen TaskTargetOverlayLayer"
            # Round-trip physical coordinate check: map widget-local (cx, cy) back to global physical pixels
            global_pt = overlay.mapToGlobal(QPoint(cx, cy))
            phys_x = global_pt.x() * dpr
            phys_y = global_pt.y() * dpr
            # Quantization to integer logical pixels is at most 0.5 logical px (<= 1.0 physical px at 150% DPI)
            assert abs(phys_x - tx) <= 1.5, f"X mismatch at {(tx, ty)}: got {phys_x}"
            assert abs(phys_y - ty) <= 1.5, f"Y mismatch at {(tx, ty)}: got {phys_y}"
            assert rad_logical >= 6

        # Verify resize updates TaskTargetOverlayLayer geometry cleanly
        win.resize(1000, 700)
        overlay.setGeometry(win.rect())
        assert overlay.width() == 1000
        assert overlay.height() == 700

    def test_staged_target_acquisition_generation_and_strict_dispatch(self):
        # Stage A: 9 large targets (160 px width / 80 px radius)
        runner_a = InteractionTaskRunner(
            task_mode="TARGET_ACQUISITION",
            screen_size=(1920, 1080),
            validation_stage="STAGE_A",
        )
        assert len(runner_a.trials) == 9
        assert all(t.target_width_px == 160.0 for t in runner_a.trials)
        positions_a = [t.target_pos for t in runner_a.trials]
        assert (960, 540) in positions_a
        assert (240, 200) in positions_a
        assert (1680, 880) in positions_a

        # Stage B: 9 medium targets (96 px width / 48 px radius)
        runner_b = InteractionTaskRunner(
            task_mode="TARGET_ACQUISITION",
            screen_size=(1920, 1080),
            validation_stage="STAGE_B",
        )
        assert len(runner_b.trials) == 9
        assert all(t.target_width_px == 96.0 for t in runner_b.trials)

        # Stage C: 18 small targets (64 px and 32 px widths / 32 px and 16 px radii)
        runner_c = InteractionTaskRunner(
            task_mode="TARGET_ACQUISITION",
            screen_size=(1920, 1080),
            validation_stage="STAGE_C",
        )
        assert len(runner_c.trials) == 18
        assert [t.target_width_px for t in runner_c.trials[:9]] == [64.0] * 9
        assert [t.target_width_px for t in runner_c.trials[9:]] == [32.0] * 9

        # Default (None): standard 24-trial Fitts' Law specification remains unchanged
        runner_default = InteractionTaskRunner(
            task_mode="TARGET_ACQUISITION",
            screen_size=(1920, 1080),
            validation_stage=None,
        )
        assert len(runner_default.trials) == 24

        # Verify TARGET_ACQUISITION requires action_dispatched=True for PINCH_CLICK
        first_target = runner_a.trials[0].target_pos
        # Undispatched PINCH_CLICK inside target must NOT complete the trial
        runner_a.step(
            timestamp_s=100.5,
            cursor_pos=first_target,
            has_hand=True,
            gesture_name="PINCH_CLICK",
            action_dispatched=False,
        )
        assert runner_a._current_idx == 0  # Still on trial 0
        assert runner_a.trials[0].outcome is None

        # Dispatched PINCH_CLICK inside target completes trial 0 as SUCCESS
        runner_a.step(
            timestamp_s=100.6,
            cursor_pos=first_target,
            has_hand=True,
            gesture_name="PINCH_CLICK",
            action_dispatched=True,
        )
        assert runner_a._current_idx == 1
        assert runner_a.trials[0].outcome == "SUCCESS"

    @pytest.mark.skipif(
        not (
            Path("logs/session_fullscreen_stageA_run1.jsonl").is_file()
            and Path("logs/backups/m4_fullscreen_stageA/session_fullscreen_stageA_run1.jsonl").is_file()
        ),
        reason="Git-ignored local Stage A run1 logs not present in clean checkout",
    )
    def test_stageA_run1_preservation_and_trial09_carryover_bounce_fix(self):
        import json

        p = Path("logs/session_fullscreen_stageA_run1.jsonl")
        p_bak = Path("logs/backups/m4_fullscreen_stageA/session_fullscreen_stageA_run1.jsonl")
        assert p.is_file()
        assert p_bak.is_file()
        expected_sha = "c3861a2e674162e4f5f7657505c194a83309197efd4545ebf16592a9d2e030e6"
        assert hashlib.sha256(p.read_bytes()).hexdigest() == expected_sha
        assert hashlib.sha256(p_bak.read_bytes()).hexdigest() == expected_sha

        records = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
        runner = InteractionTaskRunner(
            task_mode="TARGET_ACQUISITION",
            screen_size=(1920, 1080),
            validation_stage="STAGE_A",
        )
        # Replay all recorded frames from trial 1 start (rec=74) through rec=575
        for rec in records[74:576]:
            if rec.get("type") != "frame":
                continue
            ts_s = rec["timestamps"]["dispatch_end_ns"] * 1e-9
            cur = tuple(rec["cursor_screen"])
            runner.step(
                timestamp_s=ts_s,
                cursor_pos=(int(cur[0]), int(cur[1])),
                has_hand=bool(rec["has_tracking"]),
                gesture_name=str(rec["gesture"]),
                action_dispatched=bool(rec["action_dispatched"]),
            )
            if runner.is_finished:
                break

        assert runner.is_finished is True
        assert all(t.outcome == "SUCCESS" for t in runner.trials)
        t9 = runner.trials[8]
        assert t9.trial_id == "TARGET_ACQ_STAGE_A_09"
        assert t9.outcome == "SUCCESS"
        assert t9.selection_pos == (255, 561)
        assert t9.selection_error_px == pytest.approx(25.81, abs=0.05)


class TestReadinessAndSafetyControls:
    """Verify trial timer readiness guard and safety controls (emergency stop, disarm, tracking loss, release_all)."""

    def test_safety_controls_and_tracking_loss_suspension(self):
        from aircontrol.control.backend import MouseButton
        from aircontrol.control.coordinator import ControlCoordinator
        from aircontrol.control.mock import MockActionBackend
        from aircontrol.core.types import ControlState

        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, grace_period_s=0.150)
        assert coord.state == ControlState.DISABLED

        # Arm control
        coord.arm_control()
        assert coord.state == ControlState.ACTIVE_CONTROL

        # Simulate tracking loss exceeding grace_period_s -> SUSPENDED and releases mouse buttons
        backend.mouse_down(MouseButton.LEFT)
        assert backend.is_button_down(MouseButton.LEFT) is True
        coord.update_tracking(has_hand=False, timestamp_s=10.0)
        coord.update_tracking(has_hand=False, timestamp_s=10.20)
        assert coord.state == ControlState.SUSPENDED
        assert backend.is_button_down(MouseButton.LEFT) is False

        # Disarm -> DISABLED and releases mouse buttons
        coord.arm_control()
        backend.mouse_down(MouseButton.LEFT)
        coord.disarm_control()
        assert coord.state == ControlState.DISABLED
        assert backend.is_button_down(MouseButton.LEFT) is False

        # Emergency stop -> EMERGENCY_STOP and releases mouse buttons
        coord.arm_control()
        backend.mouse_down(MouseButton.LEFT)
        coord.emergency_stop(trigger="test_hotkey", reason="test_latched")
        assert coord.state == ControlState.EMERGENCY_STOP
        assert backend.is_button_down(MouseButton.LEFT) is False



