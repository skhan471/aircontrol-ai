"""Step 0 regression tests closing Milestone 3.1 engineering gaps before Milestone 4 features."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import threading
import time
from typing import Tuple

import numpy as np
import pytest

from aircontrol.control.backend import MouseButton
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig, CameraConfig
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
    LatencyMetrics,
)
from aircontrol.evaluation.tasks import InteractionTaskRunner
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.recording.replay import DeterministicReplayer
from aircontrol.recording.session import SessionRecorder
from aircontrol.vision.camera import VideoCaptureThread
from aircontrol.vision.overlay import draw_telemetry_hud
from scripts.benchmark_milestone2 import evaluate_benchmark_validity
from scripts.evaluate_ablation import benchmark_physical_session


def _make_hand_packet(
    frame_id: int,
    x: float = 0.5,
    y: float = 0.5,
    pinch_dist: float = 0.45,
    ts_ns: int = 1_000_000_000,
    has_hand: bool = True,
) -> LandmarkPacket:
    dummy_img = np.zeros((480, 640, 3), dtype=np.uint8)
    if not has_hand:
        return LandmarkPacket(
            frame_id=frame_id,
            image=dummy_img,
            width=640,
            height=480,
            hands=[],
            t_capture_start_ns=ts_ns - 2_000_000,
            t_capture_end_ns=ts_ns - 1_000_000,
            t_infer_start_ns=ts_ns - 500_000,
            t_infer_end_ns=ts_ns,
        )
    palm_scale = 0.20
    lms = []
    for i in range(21):
        lx, ly = x, y
        if i == 0:
            ly = y + palm_scale
        elif i == 4:
            lx = x - (pinch_dist * palm_scale * 0.5)
        elif i == 8:
            lx = x + (pinch_dist * palm_scale * 0.5)
        lms.append(
            LandmarkPoint(
                index=i,
                name=LANDMARK_NAMES[i],
                x=lx,
                y=ly,
                z=0.0,
                visibility=1.0,
                presence=1.0,
            )
        )
    hand = HandLandmarks(handedness="Right", score=0.99, landmarks=lms)
    return LandmarkPacket(
        frame_id=frame_id,
        image=dummy_img,
        width=640,
        height=480,
        hands=[hand],
        t_capture_start_ns=ts_ns - 2_000_000,
        t_capture_end_ns=ts_ns - 1_000_000,
        t_infer_start_ns=ts_ns - 500_000,
        t_infer_end_ns=ts_ns,
    )


class BlockingMockActionBackend(MockActionBackend):
    """MockActionBackend that deliberately blocks during cursor/button operations to test concurrency."""

    def __init__(self, block_duration_s: float = 0.35, screen_size: Tuple[int, int] = (1920, 1080)) -> None:
        super().__init__(screen_size=screen_size)
        self.block_duration_s = block_duration_s
        self.in_move_event = threading.Event()
        self.in_mouse_down_event = threading.Event()
        self.block_move = False
        self.block_mouse_down = False

    def move_cursor(self, x: int, y: int) -> None:
        if self.block_move:
            self.in_move_event.set()
            time.sleep(self.block_duration_s)
        super().move_cursor(x, y)

    def mouse_down(self, button: MouseButton = MouseButton.LEFT) -> None:
        if self.block_mouse_down:
            self.in_mouse_down_event.set()
            time.sleep(self.block_duration_s)
        super().mouse_down(button)


class TestStep0Regressions:
    """Comprehensive Step 0 regression suite (0.1 through 0.6)."""

    def test_0_1_1_same_preset_replay_automatic_detection(self, tmp_path: Path):
        """Step 0.1.1: Replayer automatically detects header preset when preset=None."""
        cfg = AppConfig.from_preset("m3_pinch_aware")
        session_file = tmp_path / "same_preset.jsonl"
        rec = SessionRecorder(config=cfg, file_path=session_file)
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        disp = ActionDispatcher(backend=backend, coordinator=coord)

        pkt = _make_hand_packet(1, x=0.45, y=0.55, ts_ns=1_000_000_000)
        ae = disp.process_frame(pkt, timestamp_s=1.0)
        rec.record_frame(pkt, ae)
        rec.close()

        replayer = DeterministicReplayer()  # preset=None -> auto-detect from header
        summary = replayer.replay_session(session_file)
        assert summary.recorded_preset == "m3_pinch_aware"
        assert summary.preset_used == "m3_pinch_aware"
        assert summary.is_cross_preset_ablation is False
        assert summary.is_deterministic is True

    def test_0_1_2_cross_preset_replay_identification(self, tmp_path: Path):
        """Step 0.1.2: Replayer explicitly flags cross-preset ablation when preset differs from header."""
        cfg = AppConfig.from_preset("m3_pinch_aware")
        session_file = tmp_path / "cross_preset.jsonl"
        rec = SessionRecorder(config=cfg, file_path=session_file)
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        disp = ActionDispatcher(backend=backend, coordinator=coord)

        pkt = _make_hand_packet(1, x=0.45, y=0.55, ts_ns=1_000_000_000)
        ae = disp.process_frame(pkt, timestamp_s=1.0)
        rec.record_frame(pkt, ae)
        rec.close()

        replayer = DeterministicReplayer(preset="m3_one_euro")
        summary = replayer.replay_session(session_file)
        assert summary.recorded_preset == "m3_pinch_aware"
        assert summary.preset_used == "m3_one_euro"
        assert summary.is_cross_preset_ablation is True

    def test_0_1_3_and_0_6_physical_session_masking_and_hold_still_jitter(self, tmp_path: Path):
        """Step 0.1.3 & 0.6: Primary stationary jitter uses only explicitly labelled HOLD_STILL trials."""
        cfg = AppConfig.from_preset("m3_pinch_aware")
        # 1. Session WITHOUT HOLD_STILL labels must report None for still_displacement_rms_px
        unlabelled_file = tmp_path / "unlabelled.jsonl"
        rec1 = SessionRecorder(config=cfg, file_path=unlabelled_file)
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        disp = ActionDispatcher(backend=backend, coordinator=coord)
        for i in range(15):
            ts_ns = (i + 1) * 33_333_333
            pkt = _make_hand_packet(i + 1, x=0.5, y=0.5, ts_ns=ts_ns)
            ae = disp.process_frame(pkt, timestamp_s=ts_ns / 1e9)
            rec1.record_frame(pkt, ae)
        rec1.close()

        res_unlabelled = benchmark_physical_session(unlabelled_file)
        for preset in ("baseline_raw", "m2_default", "m3_fixed", "m3_one_euro", "m3_pinch_aware"):
            assert res_unlabelled[preset]["stationary_source"] == "NO_HOLD_STILL_TRIALS"
            assert res_unlabelled[preset]["stationary_pairs_evaluated"] == 0
            assert res_unlabelled[preset]["still_displacement_rms_px"] is None

        # 2. Session WITH HOLD_STILL labels must evaluate all presets on identical HOLD_STILL segments
        labelled_file = tmp_path / "labelled_hold_still.jsonl"
        rec2 = SessionRecorder(config=cfg, file_path=labelled_file)
        rng = np.random.default_rng(99)
        for i in range(20):
            ts_ns = (i + 1) * 33_333_333
            jx = float(rng.normal(0.0, 0.003))
            jy = float(rng.normal(0.0, 0.003))
            pkt = _make_hand_packet(i + 1, x=0.5 + jx, y=0.5 + jy, ts_ns=ts_ns)
            ae = disp.process_frame(pkt, timestamp_s=ts_ns / 1e9)
            t_info = (
                {"task_name": "HOLD_STILL", "trial_id": "HOLD_STILL_01", "human_intent_label": "STATIONARY"}
                if 2 <= i < 14
                else {"task_name": "DISTRACTORS", "trial_id": "DISTRACTORS_01", "human_intent_label": "MOVING"}
            )
            rec2.record_frame(pkt, ae, task_info=t_info)
        rec2.close()

        res_labelled = benchmark_physical_session(labelled_file)
        counts = set()
        for preset in ("baseline_raw", "m2_default", "m3_fixed", "m3_one_euro", "m3_pinch_aware"):
            assert res_labelled[preset]["stationary_source"] == "EXPLICIT_HOLD_STILL_TRIALS"
            assert res_labelled[preset]["still_displacement_rms_px"] is not None
            counts.add(res_labelled[preset]["stationary_pairs_evaluated"])
        # All presets evaluated on exact same number of HOLD_STILL pairs (frames 2..13 -> 11 pairs)
        assert counts == {11}
        assert res_labelled["m3_pinch_aware"]["still_displacement_rms_px"] < res_labelled["m2_default"]["still_displacement_rms_px"]

    def test_0_1_4_ieee754_float_precision_preservation(self, tmp_path: Path):
        """Step 0.1.4: JSONL recording preserves full IEEE-754 float precision without 5-decimal rounding."""
        session_file = tmp_path / "precision.jsonl"
        rec = SessionRecorder(file_path=session_file)
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        disp = ActionDispatcher(backend=backend, coordinator=coord)

        exact_x = 0.5123456789012345
        exact_y = 0.4987654321098765
        pkt = _make_hand_packet(1, x=exact_x, y=exact_y, ts_ns=1_000_000_000)
        ae = disp.process_frame(pkt, timestamp_s=1.0)
        rec.record_frame(pkt, ae)
        rec.close()

        _, frames, _ = SessionRecorder.load_jsonl(session_file)
        assert len(frames) == 1
        saved_lm5 = frames[0]["landmarks_2d"][5]
        assert saved_lm5[0] == exact_x
        assert saved_lm5[1] == exact_y

    def test_0_1_5_status_bar_update_reachability(self, monkeypatch):
        """Step 0.1.5: MainWindow._on_frame_ready updates statusBar text across operational states."""
        monkeypatch.setenv("AIRCONTROL_MOCK_BACKEND", "1")
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from aircontrol.ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])
        cfg = AppConfig.from_preset("m3_pinch_aware")
        cfg.camera.device_index = -1
        win = MainWindow(config=cfg, action_backend=MockActionBackend())
        try:
            pkt = _make_hand_packet(1, x=0.5, y=0.5, ts_ns=1_000_000_000)
            ae = win.dispatcher.process_frame(pkt, timestamp_s=1.0)
            metrics = LatencyMetrics(fps=29.5)
            img = np.zeros((480, 640, 3), dtype=np.uint8)

            win._on_frame_ready(img, pkt, metrics, ae)
            msg_normal = win.statusBar.currentMessage()
            assert "Software Latency:" in msg_normal
            assert "Gesture:" in msg_normal

            win.coordinator.emergency_stop()
            win._on_frame_ready(img, pkt, metrics, ae)
            msg_estop = win.statusBar.currentMessage()
            assert "EMERGENCY STOP ENGAGED" in msg_estop
        finally:
            win.shutdown()

    def test_0_1_6_and_0_2_estop_locking_and_blocked_backend_latency(self):
        """Step 0.1.6 & 0.2: Emergency-stop state transition completes < 200ms under blocked backend
        and an in-flight mouse_down cannot inject delayed OS input or leave a button held."""
        backend = BlockingMockActionBackend(block_duration_s=0.35)
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        assert type(coord._lock).__name__ == "RLock" or "RLock" in str(type(coord._lock))

        disp = ActionDispatcher(backend=backend, coordinator=coord, latch_enabled=False)

        # Warm up with open hand
        p_open = _make_hand_packet(1, x=0.5, y=0.5, pinch_dist=0.50, ts_ns=1_000_000_000)
        disp.process_frame(p_open, timestamp_s=1.0)

        # Block inside mouse_down for 350ms when pinch-down occurs
        backend.block_mouse_down = True
        p_pinch = _make_hand_packet(2, x=0.5, y=0.5, pinch_dist=0.12, ts_ns=1_033_000_000)

        worker_done = threading.Event()
        worker_ae = []

        def run_blocked_dispatch():
            ae = disp.process_frame(p_pinch, timestamp_s=1.033)
            worker_ae.append(ae)
            worker_done.set()

        t_worker = threading.Thread(target=run_blocked_dispatch)
        t_worker.start()

        # Wait until ActionDispatcher is actively blocked inside backend.mouse_down
        assert backend.in_mouse_down_event.wait(timeout=1.0)

        # Trigger emergency stop from another thread while mouse_down is blocked
        t0 = time.perf_counter()
        coord.emergency_stop(trigger="concurrent_hotkey", reason="blocked_backend_test")
        t_estop_elapsed_ms = (time.perf_counter() - t0) * 1000.0
        events_at_estop = list(backend.events)

        # State transition must complete well under 200ms even though mouse_down blocks for 350ms
        assert coord.state == ControlState.EMERGENCY_STOP
        assert coord.last_state_transition_latency_ms < 200.0
        assert t_estop_elapsed_ms < 200.0
        assert coord.last_button_release_latency_ms >= coord.last_state_transition_latency_ms
        assert events_at_estop[-1][0] == "release_all"

        # Wait for in-flight dispatch thread to finish
        assert worker_done.wait(timeout=2.0)
        t_worker.join(timeout=1.0)

        # Verify NO delayed mouse_down or other OS input was injected after emergency_stop's release_all!
        assert backend.events == events_at_estop
        assert backend.events[-1][0] == "release_all"
        assert len(backend.held_buttons) == 0
        assert len(worker_ae) == 1
        assert worker_ae[0].action_dispatched is False
        assert worker_ae[0].control_state == ControlState.EMERGENCY_STOP

        # Subsequent frame after emergency stop must not admit any new action
        backend.block_mouse_down = False
        events_before = len(backend.events)
        p_after = _make_hand_packet(3, x=0.6, y=0.6, pinch_dist=0.12, ts_ns=1_066_000_000)
        ae_after = disp.process_frame(p_after, timestamp_s=1.066)
        assert ae_after.action_dispatched is False
        assert ae_after.control_state == ControlState.EMERGENCY_STOP
        assert len(backend.events) == events_before
        assert len(backend.held_buttons) == 0

    def test_m4_1_no_delayed_os_input_after_estop_under_blocked_move_and_click(self):
        """Milestone 4.1 Item 2: Verify that when move_cursor is blocked in an in-flight worker thread
        and emergency_stop() executes, neither the delayed move_cursor nor a subsequent mouse_down/click
        can be injected into the backend after emergency_stop's release_all()."""
        backend = BlockingMockActionBackend(block_duration_s=0.35)
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        disp = ActionDispatcher(backend=backend, coordinator=coord, latch_enabled=False)

        # Frame 1: warm up with open hand and hold left button to verify immediate release on E-stop
        p_open = _make_hand_packet(1, x=0.4, y=0.4, pinch_dist=0.50, ts_ns=1_000_000_000)
        disp.process_frame(p_open, timestamp_s=1.0)
        backend.mouse_down(MouseButton.LEFT)
        assert MouseButton.LEFT in backend.held_buttons

        # Frame 2: block inside move_cursor (with a simultaneous pinch-down ready to fire next)
        backend.block_move = True
        p_move_pinch = _make_hand_packet(2, x=0.7, y=0.7, pinch_dist=0.12, ts_ns=1_033_000_000)

        worker_done = threading.Event()
        worker_ae = []

        def run_blocked_move():
            ae = disp.process_frame(p_move_pinch, timestamp_s=1.033)
            worker_ae.append(ae)
            worker_done.set()

        t_worker = threading.Thread(target=run_blocked_move)
        t_worker.start()

        assert backend.in_move_event.wait(timeout=1.0)
        pos_before_estop = backend.cursor_pos

        # Trigger E-stop while worker is stalled in move_cursor
        t0 = time.perf_counter()
        coord.emergency_stop(trigger="hotkey", reason="m4_1_blocked_move_audit")
        estop_ms = (time.perf_counter() - t0) * 1000.0
        events_at_estop = list(backend.events)

        assert coord.state == ControlState.EMERGENCY_STOP
        assert estop_ms < 200.0
        assert len(backend.held_buttons) == 0
        assert events_at_estop[-1][0] == "release_all"

        # Wait for stalled move_cursor worker to wake up and finish
        assert worker_done.wait(timeout=2.0)
        t_worker.join(timeout=1.0)

        # Crucial assertion: ZERO events appended after release_all, cursor did NOT jump to (0.7, 0.7),
        # and mouse_down did NOT fire!
        assert backend.events == events_at_estop
        assert backend.cursor_pos == pos_before_estop
        assert len(backend.held_buttons) == 0
        assert worker_ae[0].action_dispatched is False
        assert worker_ae[0].control_state == ControlState.EMERGENCY_STOP

    def test_0_1_7_frozen_m3_pinch_aware_exact_output_equivalence(self):
        """Step 0.1.7: Verify 100% exact semantic equivalence of frozen m3_pinch_aware on recorded sessions."""
        expected_hashes = {
            "logs/session_20261019_185033.jsonl": (1147, "bc208596cc369ec23a2c2c624dacd5c577fb7398d8e4030872708aaa1f164073"),
            "logs/session_20261020_144134.jsonl": (2817, "f74f0fd80e4dfec7192776ac5b6350a0502ccd43a94cc047817db7adda50b1cb"),
        }
        for rel_path, (exp_frames, exp_sha256) in expected_hashes.items():
            path = Path(rel_path)
            if not path.is_file():
                pytest.skip(f"Recorded session {rel_path} not present")
            replayer = DeterministicReplayer(preset="m3_pinch_aware")
            summary = replayer.replay_session(path)
            assert summary.total_frames == exp_frames
            assert summary.gesture_match_rate == 1.0
            assert summary.cursor_match_rate == 1.0
            trace = []
            for comp in summary.comparisons:
                ae = comp.action_event
                trace.append({
                    "frame_id": comp.frame_id,
                    "cursor_pos": list(ae.cursor_pos),
                    "raw_screen_pos": list(ae.raw_screen_pos),
                    "filtered_screen_pos": list(ae.filtered_screen_pos),
                    "gesture_name": ae.gesture_name,
                    "pinch_event": ae.pinch_event.name,
                    "pinch_distance": round(ae.pinch_distance, 12),
                    "scroll_dy": ae.scroll_dy,
                    "control_state": ae.control_state.value,
                    "action_dispatched": ae.action_dispatched,
                })
            digest = hashlib.sha256(json.dumps(trace, sort_keys=True).encode("utf-8")).hexdigest()
            assert digest == exp_sha256

    def test_0_3_tracking_loss_grace_at_14hz_and_30hz_and_stale_frame_guard(self):
        """Step 0.3 & 0.5.1: Verify 150ms monotonic tracking-loss deadline at 14Hz and 30Hz,
        stale frame rejection, and button release across all safety transitions."""
        for fps in (14.0, 30.0):
            dt = 1.0 / fps
            backend = MockActionBackend()
            coord = ControlCoordinator(
                backend=backend,
                initial_state=ControlState.ACTIVE_CONTROL,
                grace_period_s=0.150,
                reacquisition_hold_s=0.300,
            )
            backend.mouse_down(MouseButton.LEFT)
            assert MouseButton.LEFT in backend.held_buttons

            # Frame 0: valid hand at t=10.0
            coord.update_tracking(has_hand=True, is_pinch_open=False, timestamp_s=10.0)
            assert coord.state == ControlState.ACTIVE_CONTROL

            # Missing hand onset at t=10.0 + dt
            t_loss_onset = 10.0 + dt
            coord.update_tracking(has_hand=False, timestamp_s=t_loss_onset)
            assert coord.state == ControlState.ACTIVE_CONTROL
            assert coord.is_in_grace_period is True
            assert coord.missing_frame_count == 1

            # Inject a stale out-of-order frame with has_hand=True at t <= t_loss_onset:
            # Must NOT reset the tracking-loss grace timer!
            coord.update_tracking(has_hand=True, timestamp_s=t_loss_onset - 0.010)
            assert coord.is_in_grace_period is True

            # Step forward until elapsed >= 0.150s
            step_idx = 2
            while True:
                t_curr = 10.0 + step_idx * dt
                elapsed = t_curr - t_loss_onset
                coord.update_tracking(has_hand=False, timestamp_s=t_curr)
                if elapsed >= 0.150:
                    assert coord.state == ControlState.SUSPENDED
                    assert len(backend.held_buttons) == 0
                    break
                else:
                    assert coord.state == ControlState.ACTIVE_CONTROL
                    assert coord.is_in_grace_period is True
                step_idx += 1

    def test_0_4_interaction_task_runner_modes_and_label_separation(self, tmp_path: Path):
        """Step 0.4: Verify HOLD_STILL, SLOW_TRACE, PINCH_ON_TARGET, and DISTRACTORS task modes
        and strict separation of human-task labels from inferred gesture states."""
        for mode, expected_trials in [
            ("HOLD_STILL", 3),
            ("SLOW_TRACE", 1),
            ("PINCH_ON_TARGET", 10),
            ("DISTRACTORS", 1),
        ]:
            session_file = tmp_path / f"task_{mode.lower()}.jsonl"
            rec = SessionRecorder(file_path=session_file)
            runner = InteractionTaskRunner(
                task_mode=mode,
                screen_size=(1920, 1080),
                random_seed=42,
                event_sink=rec.record_task_event,
            )
            assert len(runner.trials) == expected_trials

            t_s = 1.0
            while not runner.is_finished:
                trial = runner.current_trial
                assert trial is not None
                if mode == "PINCH_ON_TARGET":
                    # Move to target and click
                    t_info, hud = runner.step(
                        timestamp_s=t_s,
                        cursor_pos=trial.target_pos,
                        has_hand=True,
                        gesture_name="PINCH_CLICK",
                        action_dispatched=True,
                        is_pinch_transition=True,
                    )
                else:
                    t_info, hud = runner.step(
                        timestamp_s=t_s,
                        cursor_pos=trial.target_pos,
                        has_hand=True,
                        gesture_name="HOVER",
                        action_dispatched=True,
                        is_pinch_transition=False,
                    )
                assert t_info is not None
                assert t_info["label_source"] == "human_task_protocol"
                assert t_info["human_intent_label"] in ("STATIONARY", "MOVING", "GESTURE_TRANSITION")
                assert hud is not None
                t_s += 5.0

            rec.close()
            _, _, events = SessionRecorder.load_jsonl(session_file)
            task_events = [e for e in events if e.get("type") == "task_event"]
            trial_starts = [e for e in task_events if e.get("event_subtype") == "trial_start"]
            trial_ends = [e for e in task_events if e.get("event_subtype") == "trial_end"]
            assert len(trial_starts) == expected_trials
            assert len(trial_ends) == expected_trials

    def test_0_5_outstanding_instrumentation_checks(self, tmp_path: Path, monkeypatch):
        """Step 0.5: Verify low-FPS banner, FOURCC order, camera metadata, benchmark <80% invalidation,
        queue_wait_ms, loop_ms, and consistent pipeline latency definitions."""
        # 1. Low-camera-FPS warning banner
        base_img = np.zeros((480, 640, 3), dtype=np.uint8)
        low_fps_metrics = LatencyMetrics(fps=14.2)
        high_fps_metrics = LatencyMetrics(fps=29.8)
        hud_low = draw_telemetry_hud(base_img, metrics=low_fps_metrics, low_fps_threshold=20.0)
        hud_high = draw_telemetry_hud(base_img, metrics=high_fps_metrics, low_fps_threshold=20.0)
        # Top-right region where low-FPS warning banner is rendered must differ
        assert not np.array_equal(hud_low[10:45, 320:635], hud_high[10:45, 320:635])

        # 2. --fourcc MJPG applied before resolution/FPS negotiation without forcing if rejected
        import cv2
        set_order = []

        class DummyCap:
            def isOpened(self):
                return True

            def set(self, prop_id, val):
                set_order.append((prop_id, val))
                return True

            def get(self, prop_id):
                if prop_id == cv2.CAP_PROP_FRAME_WIDTH:
                    return 640
                if prop_id == cv2.CAP_PROP_FRAME_HEIGHT:
                    return 480
                if prop_id == cv2.CAP_PROP_FPS:
                    return 15.0
                if prop_id == cv2.CAP_PROP_FOURCC:
                    # Simulate camera rejecting MJPG and negotiating YUY2
                    return cv2.VideoWriter_fourcc(*"YUY2")
                return 0.0

            def read(self):
                return True, np.zeros((480, 640, 3), dtype=np.uint8)

            def release(self):
                pass

        monkeypatch.setattr(cv2, "VideoCapture", lambda idx, backend=None: DummyCap())
        from aircontrol.core.queue import DropOldestQueue
        cam_cfg = CameraConfig(device_index=0, width=640, height=480, target_fps=30, fourcc="MJPG")
        cam_thread = VideoCaptureThread(config=cam_cfg, output_queue=DropOldestQueue(maxsize=1))
        assert cam_thread._open_camera(max_attempts=1) is True
        prop_ids = [p[0] for p in set_order]
        assert prop_ids.index(cv2.CAP_PROP_FOURCC) < prop_ids.index(cv2.CAP_PROP_FRAME_WIDTH)
        assert prop_ids.index(cv2.CAP_PROP_FOURCC) < prop_ids.index(cv2.CAP_PROP_FPS)
        assert cam_thread.actual_settings["requested_fourcc"] == "MJPG"
        assert cam_thread.actual_settings["fourcc"] == "YUY2"
        assert cam_thread.actual_settings["fps"] == 15.0

        # 3. Benchmark invalidation when hand presence < 80%
        valid_79, msg_79, pct_79 = evaluate_benchmark_validity(790, 1000, synthetic=False)
        assert valid_79 is False
        assert "INVALID" in msg_79
        assert pct_79 == pytest.approx(79.0)
        valid_80, msg_80, _ = evaluate_benchmark_validity(800, 1000, synthetic=False)
        assert valid_80 is True
        assert msg_80 == "VALID"

        # 4. queue_wait_ms, loop_ms, pipeline_ms, and valid JSONL header/footer
        session_file = tmp_path / "inst.jsonl"
        rec = SessionRecorder(file_path=session_file, actual_fps=15.0, actual_fourcc="YUY2")
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        disp = ActionDispatcher(backend=backend, coordinator=coord)

        pkt = LandmarkPacket(
            frame_id=1,
            image=base_img,
            width=640,
            height=480,
            hands=[],
            t_capture_start_ns=100_000_000,
            t_capture_end_ns=110_000_000,
            t_infer_start_ns=112_500_000,
            t_infer_end_ns=130_000_000,
        )
        assert pkt.capture_latency_ms == pytest.approx(10.0)
        assert pkt.queue_wait_ms == pytest.approx(2.5)
        assert pkt.inference_latency_ms == pytest.approx(17.5)
        assert pkt.software_pipeline_latency_ms == pytest.approx(20.0)

        ae = disp.process_frame(pkt, timestamp_s=0.132)
        rec.record_frame(pkt, ae, loop_ms=23.45)
        rec.update_camera_metadata(actual_fps=14.8, actual_fourcc="YUY2", camera_resolution=(640, 480))
        rec.close()

        header, frames, events = SessionRecorder.load_jsonl(session_file)
        assert header["type"] == "session_header"
        assert header["actual_fps"] == 15.0
        assert header["actual_fourcc"] == "YUY2"
        assert any(e.get("type") == "session_end" for e in events)
        assert any(e.get("type") == "camera_metadata" and e.get("actual_fourcc") == "YUY2" for e in events)
        lat = frames[0]["latency_ms"]
        assert lat["capture_ms"] == pytest.approx(10.0)
        assert lat["queue_wait_ms"] == pytest.approx(2.5)
        assert lat["infer_ms"] == pytest.approx(17.5)
        assert lat["dispatch_ms"] == pytest.approx(2.0)
        assert lat["pipeline_ms"] == pytest.approx(22.0)
        assert lat["loop_ms"] == pytest.approx(23.45)
