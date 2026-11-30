"""Unit and integration tests for Milestone 4 Step 4: Controlled Evaluation & Trial Bootstrap CIs."""

from __future__ import annotations

from pathlib import Path
import pytest

from aircontrol.core.config import AppConfig
from aircontrol.evaluation.tasks import InteractionTaskRunner, compute_shannon_fitts_id
from aircontrol.recording.session import SessionRecorder
from scripts.evaluate_ablation import create_pipeline_for_preset, make_synthetic_packet
from scripts.evaluate_milestone4 import (
    M4_PRESETS,
    bootstrap_trial_ci,
    evaluate_human_task_jsonl_session,
    inspect_physical_human_task_sessions,
    run_evaluation,
    run_synthetic_interaction_benchmark,
    validate_human_task_jsonl_schema,
    _screen_to_norm_anchor,
)


def test_fitts_shannon_id_formula() -> None:
    """Verify Shannon formulation ID = log2(D/W + 1)."""
    assert compute_shannon_fitts_id(0.0, 64.0) == pytest.approx(0.0)
    assert compute_shannon_fitts_id(64.0, 64.0) == pytest.approx(1.0)
    assert compute_shannon_fitts_id(192.0, 64.0) == pytest.approx(2.0)


def test_bootstrap_trial_ci_uses_trial_units() -> None:
    """Verify trial-level bootstrap confidence interval calculation and metadata."""
    trials = [420.0, 440.0, 460.0, 480.0, 500.0, 520.0, 540.0, 560.0]
    ci = bootstrap_trial_ci(trials, n_boot=1000, confidence=0.95, seed=42)
    assert ci["sampling_unit"] == "trial"
    assert ci["n_trials"] == len(trials)
    assert ci["mean"] == pytest.approx(490.0)
    assert ci["ci_lower"] < ci["mean"] < ci["ci_upper"]


def test_synthetic_benchmark_distinguishes_dwell_vs_intent_gated_full() -> None:
    """Verify m4_full suppresses false dwell activations during rapid finger flexing that affect m4_dwell."""
    sum_dwell, _ = run_synthetic_interaction_benchmark("m4_dwell", seed=42)
    sum_full, _ = run_synthetic_interaction_benchmark("m4_full", seed=42)

    assert sum_dwell["evidence_type"] == "SYNTHETIC"
    assert sum_full["evidence_type"] == "SYNTHETIC"
    assert sum_dwell["target_acquisition_time_ms"]["n_trials"] >= 20
    assert sum_full["target_acquisition_time_ms"]["n_trials"] >= 20
    # m4_full suppresses distractor false activations via GESTURE_TRANSITION gating
    assert sum_full["total_distractor_false_activations"] < sum_dwell["total_distractor_false_activations"]
    assert sum_full["total_distractor_false_activations"] == 0


@pytest.mark.skipif(
    not Path("logs/session_20261019_185033.jsonl").is_file(),
    reason="Git-ignored local physical logs/ not present in clean checkout",
)
def test_full_evaluation_artifacts_and_frozen_m3_sha256(tmp_path: Path) -> None:
    """Verify run_evaluation generates JSON, CSV, Markdown table, and PNG plot while preserving frozen m3_pinch_aware.

    Handles both states:
    - When physical recordings are present in logs/: protocol status is COMPLETED with qualifying sessions.
    - When physical recordings are absent (isolated test below): protocol status is PENDING.
    """
    fig_dir = tmp_path / "figures"
    payload = run_evaluation(logs_dir=Path("logs"), figures_dir=fig_dir, seed=42)

    assert payload["presets_evaluated"] == M4_PRESETS
    assert payload["confidence_interval_methodology"]["adjacent_frames_bootstrapped"] is False
    assert payload["physical_replay_observational"]["frozen_m3_pinch_aware_verified"] is True
    assert (fig_dir / "m4_comparison.png").is_file()
    assert Path("logs/milestone4_evaluation_results.json").is_file()
    assert Path("logs/milestone4_trials.csv").is_file()
    assert Path("logs/milestone4_comparison_table.md").is_file()

    proto_status = payload["physical_human_interaction_protocol"]["status"]
    assert proto_status in ("COMPLETED", "PENDING")
    if proto_status == "COMPLETED":
        for p in M4_PRESETS:
            assert len(payload["physical_human_interaction_protocol"]["recorded_sessions_by_preset"][p]) >= 2
        # Check integrity matrix rendered in Markdown comparison table
        md_text = Path("logs/milestone4_comparison_table.md").read_text(encoding="utf-8")
        assert "Physical Data Integrity Matrix" in md_text
        assert "Held-Out Paired Differences" in md_text


def test_evaluation_protocol_status_is_pending_when_recordings_missing(tmp_path: Path) -> None:
    """Isolated regression test: protocol status is strictly PENDING when physical human sessions are absent."""
    empty_logs = tmp_path / "empty_logs"
    empty_logs.mkdir()
    res = inspect_physical_human_task_sessions(empty_logs)
    assert res["status"] == "PENDING"
    assert all(len(res["recorded_sessions_by_preset"][p]) == 0 for p in M4_PRESETS)


def _record_synthetic_task_mode_all_fixture(
    out_path: Path,
    preset: str,
    task_seed: int,
    session_tag: str,
) -> Path:
    """Create a synthetic JSONL fixture exercising InteractionTaskRunner(task_mode='ALL') + SessionRecorder."""
    cfg = AppConfig.from_preset(preset)
    screen_size = (1920, 1080)
    disp, _, _ = create_pipeline_for_preset(preset, screen_size=screen_size, arm_control=True)
    rec = SessionRecorder(
        config=cfg,
        file_path=out_path,
        source="camera",  # Fixture validating camera-session JSONL schema in isolated tmp_path
        camera_resolution=(640, 480),
        requested_fps=30,
        actual_fps=29.5,
        actual_fourcc="MJPG",
        session_tag=session_tag,
        task_mode="ALL",
        task_seed=task_seed,
    )
    runner = InteractionTaskRunner(
        task_mode="ALL",
        screen_size=screen_size,
        random_seed=task_seed,
        event_sink=rec.record_task_event,
        target_acquisition_trials=20,
    )

    t_now = 1.0
    frame_id = 1
    while not runner.is_finished:
        trial = runner.current_trial
        assert trial is not None
        tx, ty = trial.target_pos
        nx, ny = _screen_to_norm_anchor(float(tx), float(ty), screen_size=screen_size)

        # Use 25 Hz (dt=0.04s) for target-selection trials so OneEuroFilter2D settles inside target radius,
        # and 2 Hz (dt=0.50s) for long timed trials (HOLD_STILL, SLOW_TRACE, DISTRACTORS) to keep test fast.
        dt = 0.04 if trial.requires_click else 0.50
        elapsed = t_now - (trial.start_timestamp_s or t_now)
        settle_time = 0.60 if preset in ("m4_precision", "m4_pinch_lock") else 0.36
        if trial.requires_click and elapsed >= settle_time:
            # Trigger intentional pinch selection (on TARGET_ACQ_20 simulate a miss outside radius to test missed_clicks)
            if trial.trial_id == "TARGET_ACQ_20":
                nx_miss, ny_miss = _screen_to_norm_anchor(float(tx + 150.0), float(ty), screen_size=screen_size)
                # Move cursor outside target radius before pinching
                for _ in range(4):
                    pkt_m = make_synthetic_packet(frame_id, nx_miss, ny_miss, pinch_dist=0.52, has_hand=True, timestamp_ns=int(t_now * 1e9))
                    disp.process_frame(pkt_m, timestamp_s=t_now)
                    frame_id += 1
                    t_now += dt
                pkt = make_synthetic_packet(frame_id, nx_miss, ny_miss, pinch_dist=0.16, has_hand=True, timestamp_ns=int(t_now * 1e9))
            else:
                pkt = make_synthetic_packet(frame_id, nx, ny, pinch_dist=0.16, has_hand=True, timestamp_ns=int(t_now * 1e9))
            ev = disp.process_frame(pkt, timestamp_s=t_now)
            t_info, _ = runner.step(
                timestamp_s=t_now,
                cursor_pos=ev.cursor_pos,
                has_hand=True,
                gesture_name=ev.gesture_name,
                action_dispatched=ev.action_dispatched,
                is_pinch_transition=True,
            )
            rec.record_frame(pkt, ev, task_info=t_info)
            frame_id += 1
            t_now += dt
            # Release pinch on next frame
            pkt_rel = make_synthetic_packet(frame_id, nx, ny, pinch_dist=0.52, has_hand=True, timestamp_ns=int(t_now * 1e9))
            ev_rel = disp.process_frame(pkt_rel, timestamp_s=t_now)
            rec.record_frame(pkt_rel, ev_rel, task_info=t_info)
        else:
            pkt = make_synthetic_packet(frame_id, nx, ny, pinch_dist=0.52, has_hand=True, timestamp_ns=int(t_now * 1e9))
            ev = disp.process_frame(pkt, timestamp_s=t_now)
            t_info, _ = runner.step(
                timestamp_s=t_now,
                cursor_pos=ev.cursor_pos,
                has_hand=True,
                gesture_name=ev.gesture_name,
                action_dispatched=ev.action_dispatched,
                is_pinch_transition=False,
            )
            rec.record_frame(pkt, ev, task_info=t_info)

        frame_id += 1
        t_now += dt

    rec.close()
    return out_path


def test_jsonl_schema_and_evaluation_pipeline_with_synthetic_fixtures(tmp_path: Path) -> None:
    """Milestone 4.1 Items 6 & 7: Validate JSONL schema, trial metrics, and paired uncertainty
    estimates (including held-out Session B separation) on synthetic fixtures in tmp_path."""
    for preset in M4_PRESETS:
        for seed, tag in [(42, "session_A"), (43, "session_B")]:
            out_file = tmp_path / f"session_physical_{preset}_{tag[-1]}.jsonl"
            _record_synthetic_task_mode_all_fixture(out_file, preset=preset, task_seed=seed, session_tag=tag)
            header, frames, events = SessionRecorder.load_jsonl(out_file)
            valid, errs = validate_human_task_jsonl_schema(header, frames, events)
            assert valid is True, f"Schema validation failed for {out_file.name}: {errs}"
            assert header["session_tag"] == tag
            assert header["holdout_role"] == ("held_out_evaluation" if tag == "session_B" else "tuning_development")

            ev_res = evaluate_human_task_jsonl_session(out_file)
            assert ev_res["schema_valid"] is True
            assert ev_res["acquisition_time_ms"]["n_trials"] >= 25
            assert ev_res["fitts_acquisition_time_ms"]["n_trials"] == 19  # 19 successes + 1 miss = 20 Fitts trials
            assert ev_res["missed_clicks_total"] >= 1
            assert ev_res["completion_rate_pct"]["mean"] is not None
            assert ev_res["fitts_throughput_bits_s"]["mean"] > 0.0
            assert ev_res["stationary_jitter_rms_px"]["n_trials"] == 3
            assert ev_res["slow_trace_rms_px"]["n_trials"] == 1
            assert ev_res["false_activations_per_min"] is not None

    inspected = inspect_physical_human_task_sessions(tmp_path)
    assert inspected["status"] == "COMPLETED"
    for p in ("m4_rule_intent", "m4_dwell", "m4_full"):
        pair_key = f"{p}_vs_m3_pinch_aware"
        assert pair_key in inspected["paired_comparisons_all_sessions"]
        assert pair_key in inspected["paired_comparisons_held_out_session_B"]
        pair_b = inspected["paired_comparisons_held_out_session_B"][pair_key]
        assert pair_b["holdout_only"] is True
        assert pair_b["matched_trial_count"] == 35  # 3 HOLD_STILL + 1 SLOW_TRACE + 10 PINCH_ON_TARGET + 1 DISTRACTORS + 20 TARGET_ACQ


def test_all_four_presets_preview_mock_mode_ui_and_hud_verification(monkeypatch, tmp_path: Path) -> None:
    """Milestone 4.1 Item 3: Verify all 4 presets in preview/mock mode (MockActionBackend) for
    intent display, dwell progress ring, pinch priority, cancellation, repeat lockout,
    tracking-loss handling, and emergency-stop behavior."""
    monkeypatch.setenv("AIRCONTROL_MOCK_BACKEND", "1")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import numpy as np
    from PySide6.QtWidgets import QApplication
    from aircontrol.control.mock import MockActionBackend
    from aircontrol.core.types import ControlState, LatencyMetrics
    from aircontrol.ui.main_window import MainWindow
    from aircontrol.vision.overlay import draw_telemetry_hud

    _app = QApplication.instance() or QApplication([])

    for preset in M4_PRESETS:
        cfg = AppConfig.from_preset(preset)
        cfg.camera.device_index = -1
        backend = MockActionBackend(screen_size=(1920, 1080))
        out_path = tmp_path / f"preview_{preset}.jsonl"
        win = MainWindow(config=cfg, action_backend=backend, output_path=out_path)
        try:
            assert win.coordinator.state == ControlState.DISABLED
            win.coordinator.arm_control()
            assert win.coordinator.state == ControlState.ACTIVE_CONTROL

            # 1. Stationary dwell accumulation & HUD progress ring check
            base_img = np.zeros((480, 640, 3), dtype=np.uint8)
            metrics = LatencyMetrics(fps=29.5)
            ae_mid = None
            dwell_clicked = False
            for i in range(28):
                t_s = 1.0 + i * (1.0 / 30.0)
                pkt = make_synthetic_packet(i + 1, 0.50, 0.50, pinch_dist=0.50, has_hand=True, timestamp_ns=int(t_s * 1e9))
                ae = win.dispatcher.process_frame(pkt, timestamp_s=t_s)
                if i == 12:
                    ae_mid = ae
                if ae.gesture_name == "DWELL_CLICK":
                    dwell_clicked = True

            assert ae_mid is not None
            if preset in ("m4_rule_intent", "m4_full", "m4_precision", "m4_pinch_lock", "m4_calibrated"):
                assert ae_mid.intent_state == "STATIONARY"
            else:
                assert ae_mid.intent_state is None

            if preset in ("m4_dwell", "m4_full", "m4_precision"):
                assert 0.3 < ae_mid.dwell_progress < 0.8
                assert dwell_clicked is True
                # Verify HUD draws the circular dwell progress ring around the hand anchor
                hud_with_ring = draw_telemetry_hud(
                    base_img.copy(),
                    metrics=metrics,
                    control_state=ControlState.ACTIVE_CONTROL,
                    packet=pkt,
                    action_event=ae_mid,
                    preset_name=preset,
                )
                hud_zero_ring = draw_telemetry_hud(
                    base_img.copy(),
                    metrics=metrics,
                    control_state=ControlState.ACTIVE_CONTROL,
                    packet=pkt,
                    action_event=None,
                    preset_name=preset,
                )
                assert not np.array_equal(hud_with_ring, hud_zero_ring)

                # 2. Repeat lockout check: continuing to hold stationary must NOT fire a second dwell click
                clicks_before = len([e for e in backend.events if e[0] == "click"])
                for i in range(28, 60):
                    t_s = 1.0 + i * (1.0 / 30.0)
                    pkt_hold = make_synthetic_packet(i + 1, 0.50, 0.50, pinch_dist=0.50, has_hand=True, timestamp_ns=int(t_s * 1e9))
                    ae_hold = win.dispatcher.process_frame(pkt_hold, timestamp_s=t_s)
                    assert ae_hold.gesture_name != "DWELL_CLICK"
                assert len([e for e in backend.events if e[0] == "click"]) == clicks_before
            else:
                assert ae_mid.dwell_progress == 0.0
                assert dwell_clicked is False

            # 3. Tracking-loss handling (>150ms transitions to SUSPENDED and resets dwell/filter)
            for j in range(8):
                t_loss = 4.0 + j * (1.0 / 30.0)
                pkt_no_hand = make_synthetic_packet(100 + j, 0.50, 0.50, pinch_dist=0.50, has_hand=False, timestamp_ns=int(t_loss * 1e9))
                ae_loss = win.dispatcher.process_frame(pkt_no_hand, timestamp_s=t_loss)
            assert win.coordinator.state == ControlState.SUSPENDED
            assert ae_loss.dwell_progress == 0.0

            # 4. Emergency-stop behavior
            win.coordinator.emergency_stop(trigger="test", reason="preview_mock_estop")
            assert win.coordinator.state == ControlState.EMERGENCY_STOP
            assert len(backend.held_buttons) == 0
            pkt_after = make_synthetic_packet(200, 0.55, 0.55, pinch_dist=0.15, has_hand=True, timestamp_ns=int(5.0 * 1e9))
            ae_after = win.dispatcher.process_frame(pkt_after, timestamp_s=5.0)
            assert ae_after.action_dispatched is False
            assert ae_after.control_state == ControlState.EMERGENCY_STOP
        finally:
            win.shutdown()


@pytest.mark.hardware
def test_live_webcam_preview_mock_mode_all_four_presets(tmp_path: Path) -> None:
    """Milestone 4.1 Item 3 (Hardware): Open actual physical webcam (camera 0, MJPG) in preview/mock mode
    and verify live frame capture, landmark detector execution, HUD rendering, and E-stop safety across all 4 presets."""
    import time
    from aircontrol.control.mock import MockActionBackend
    from aircontrol.core.config import CameraConfig
    from aircontrol.core.queue import DropOldestQueue
    from aircontrol.core.types import ControlState, LatencyMetrics
    from aircontrol.vision.camera import VideoCaptureThread, list_available_cameras
    from aircontrol.vision.detector import HandLandmarkDetector
    from aircontrol.vision.overlay import draw_landmarks_on_image, draw_telemetry_hud

    cams = list_available_cameras(max_test=2)
    if not cams:
        pytest.skip("No physical camera device detected on this system.")

    cam_q = DropOldestQueue(maxsize=1)
    cam_cfg = CameraConfig(device_index=cams[0], width=640, height=480, target_fps=30, fourcc="MJPG")
    cam = VideoCaptureThread(config=cam_cfg, output_queue=cam_q, force_synthetic=False)
    detector = HandLandmarkDetector()
    time.sleep(0.5)
    cam.start()
    try:
        t0 = time.perf_counter()
        while not cam.is_connected and (time.perf_counter() - t0) < 10.0:
            time.sleep(0.05)
        assert cam.is_connected, f"Failed to connect to physical camera {cams[0]}: {cam.last_error}"
        assert not cam.is_synthetic

        # Capture live physical camera frames and run preview/mock pipeline for each of the 4 presets
        for preset in M4_PRESETS:
            disp, coord, backend = create_pipeline_for_preset(preset, screen_size=(1920, 1080), arm_control=True)
            assert isinstance(backend, MockActionBackend)
            frame_pkt = cam_q.get(timeout=3.0)
            assert frame_pkt.image is not None and frame_pkt.image.shape == (480, 640, 3)

            lm_pkt = detector.detect(frame_pkt)
            ae = disp.process_frame(lm_pkt)
            canvas = draw_landmarks_on_image(lm_pkt.image, lm_pkt.hands)
            hud = draw_telemetry_hud(
                canvas,
                metrics=LatencyMetrics(fps=15.0),
                control_state=coord.state,
                packet=lm_pkt,
                action_event=ae,
                preset_name=preset,
            )
            assert hud.shape == (480, 640, 3)

            # Verify emergency-stop latching and button release on live camera stream
            coord.emergency_stop(trigger="hardware_preview_test", reason=f"verify_{preset}")
            assert coord.state == ControlState.EMERGENCY_STOP
            assert len(backend.held_buttons) == 0
    finally:
        cam.stop()
        cam.join(timeout=2.0)
        detector.close()


def test_all_application_presets_registered_in_evaluation_pipeline() -> None:
    """Milestone 4.4.1 Regression Test: Prevent silent omission of presets from evaluation tables.

    Verifies that all M3/M4 presets defined in AppConfig / PresetName are registered in
    M4_PRESETS, tested in synthetic benchmarks, discovered during session audits, and
    represented in the generated Markdown comparison tables.
    """
    from scripts.evaluate_milestone4 import (
        M4_PRESETS,
        format_markdown_comparison_table,
    )

    expected_evaluated_presets = [
        "m3_pinch_aware",
        "m4_rule_intent",
        "m4_dwell",
        "m4_full",
        "m4_precision",
        "m4_pinch_lock",
    ]

    for p in expected_evaluated_presets:
        assert p in M4_PRESETS, f"Preset '{p}' is missing from scripts.evaluate_milestone4.M4_PRESETS!"
        # Verify preset can be instantiated from AppConfig
        cfg = AppConfig.from_preset(p)
        assert cfg.preset == p

    # Verify Markdown comparison table formatter renders every preset in M4_PRESETS
    dummy_synthetic = {
        p: {
            "target_acquisition_time_ms": {"mean": 1000.0, "ci_lower": 950.0, "ci_upper": 1050.0},
            "fitts_throughput_bits_s": {"mean": 2.5, "ci_lower": 2.3, "ci_upper": 2.7},
            "target_success_rate_pct": {"mean": 100.0},
            "hold_still_jitter_rms_px": {"mean": 15.0},
            "total_distractor_false_activations": 0,
            "unintended_clicks_per_min": 0.0,
        }
        for p in M4_PRESETS
    }
    dummy_replay = {
        "sessions": {
            "test_session.jsonl": {
                "presets": {
                    p: {
                        "frames_with_tracking": 100,
                        "total_frames": 100,
                        "pinch_click_frames": 1,
                        "dwell_click_frames": 0,
                        "intent_state_counts": {},
                        "frozen_baseline_sha256_matched": None,
                    }
                    for p in M4_PRESETS
                }
            }
        }
    }
    dummy_human = {
        "status": "COMPLETED",
        "note": "Unit test verification",
        "evaluated_sessions_by_preset": {
            p: [
                {
                    "session_file": f"session_{p}_A.jsonl",
                    "session_tag": "session_A",
                    "holdout_role": "tuning_development",
                    "task_seed": 42,
                    "observed_fps": 17.5,
                    "hand_presence_ratio": 0.95,
                    "stationary_jitter_rms_px": {"mean": 20.0, "ci_lower": 15.0, "ci_upper": 25.0},
                    "false_activations_per_min": 0.0,
                    "missed_clicks_per_trial": {"mean": 0.0, "ci_lower": 0.0, "ci_upper": 0.0},
                    "overshoot_px": {"mean": 5.0, "ci_lower": 3.0, "ci_upper": 7.0},
                    "target_success_count": 34,
                    "target_trials_count": 34,
                    "target_pinch_selections": 34,
                    "target_dwell_selections": 0,
                    "target_timeout_count": 0,
                    "fitts_throughput_bits_s": {"mean": 3.0},
                }
            ]
            for p in M4_PRESETS
        },
        "excluded_sessions": [],
        "paired_comparisons_held_out_session_B": {},
    }

    md_table = format_markdown_comparison_table(dummy_synthetic, dummy_replay, dummy_human)

    for p in M4_PRESETS:
        assert f"`{p}`" in md_table, f"Preset '{p}' was omitted from generated comparison markdown table!"

