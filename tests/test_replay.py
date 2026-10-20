"""Tests for streaming JSONL session recording and deterministic replay harness."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import pytest

from aircontrol.control.coordinator import StateTransitionEvent
from aircontrol.control.dispatcher import ActionDispatcher, ActionEvent
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
)
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.recording.replay import DeterministicReplayer
from aircontrol.recording.session import SessionRecorder, load_jsonl


def make_test_packet(frame_id: int, thumb_y: float = 0.50, index_y: float = 0.50) -> LandmarkPacket:
    lms = [LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.5, y=0.5, z=0.0) for i in range(21)]
    lms[0] = LandmarkPoint(index=0, name="WRIST", x=0.5, y=0.8, z=0.0)
    lms[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=0.5, y=thumb_y, z=0.0)
    lms[5] = LandmarkPoint(index=5, name="INDEX_FINGER_MCP", x=0.5, y=0.5, z=0.0)
    lms[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=0.5, y=index_y, z=0.0)

    import numpy as np
    dummy_img = np.zeros((480, 640, 3), dtype=np.uint8)

    return LandmarkPacket(
        frame_id=frame_id,
        t_capture_start_ns=frame_id * 33_333_333,
        t_capture_end_ns=frame_id * 33_333_333 + 5_000_000,
        t_infer_start_ns=frame_id * 33_333_333 + 6_000_000,
        t_infer_end_ns=frame_id * 33_333_333 + 15_000_000,
        image=dummy_img,
        hands=[HandLandmarks(handedness="Right", score=0.98, landmarks=lms)],
        width=640,
        height=480,
    )


class TestSessionRecorderAndReplay:
    """Validates streaming JSONL output and deterministic replay execution."""

    def test_streaming_jsonl_header_and_records(self, tmp_path: Path):
        session_file = tmp_path / "test_session.jsonl"
        config = AppConfig()
        recorder = SessionRecorder(file_path=session_file, config=config)

        # 1. Record frames and state transitions
        for i in range(1, 11):
            packet = make_test_packet(i, thumb_y=0.50, index_y=0.50 + i * 0.01)
            action_evt = ActionEvent(
                frame_id=i,
                timestamp_ns=packet.t_infer_end_ns,
                cursor_pos=(960, 540),
                raw_screen_pos=(960, 540),
                pinch_event=PinchEvent.NONE,
                pinch_distance=0.45,
                coordinate_representation="pixel_2d",
                scroll_dy=0,
                control_state=ControlState.DISABLED,
                action_dispatched=False,
                gesture_name="HOVER",
            )
            recorder.record_frame(packet, action_evt)

        # Record a state transition
        recorder.record_state_transition(
            StateTransitionEvent(
                timestamp_ns=time.perf_counter_ns(),
                old_state=ControlState.DISABLED,
                new_state=ControlState.ACTIVE_CONTROL,
                trigger="ui_arm",
                reason="test_arm",
            )
        )

        recorder.close()

        # 2. Inspect serialized JSONL contents
        assert session_file.exists()
        header, frame_records, event_records = load_jsonl(session_file)

        assert header["type"] == "session_header"
        assert header["schema_version"] in ("2.1", "3.0")
        assert header["preset"] == "m2_default"
        assert len(frame_records) == 10
        state_records = [r for r in event_records if r.get("type") == "state_transition"]
        assert len(state_records) == 1
        assert state_records[0]["new_state"] == "ACTIVE_CONTROL"

    def test_interrupted_truncated_jsonl_handling(self, tmp_path: Path):
        """Validates that a half-written/corrupted line at EOF does not prevent loading valid earlier records."""
        session_file = tmp_path / "truncated.jsonl"
        header = {"type": "session_header", "schema_version": "2.1", "preset": "m2_default", "config": {}}
        valid_record = {"type": "frame", "frame_id": 1, "has_tracking": True, "action": {"cursor_pos": [100, 100], "gesture_name": "HOVER"}}

        with open(session_file, "w", encoding="utf-8") as f:
            f.write(json.dumps(header) + "\n")
            f.write(json.dumps(valid_record) + "\n")
            # Incomplete line cut off midway
            f.write('{"type": "frame", "frame_id": 2, "has_tracking": tr')

        loaded_header, frames, _ = load_jsonl(session_file)
        assert loaded_header["schema_version"] == "2.1"
        assert len(frames) == 1
        assert frames[0]["frame_id"] == 1

    def test_deterministic_replayer_exact_match(self, tmp_path: Path):
        session_file = tmp_path / "deterministic.jsonl"
        config = AppConfig()
        recorder = SessionRecorder(file_path=session_file, config=config)

        # Run dispatcher generating real actions
        backend = MockActionBackend()
        from aircontrol.control.coordinator import ControlCoordinator
        coord = ControlCoordinator(backend=backend)
        coord.arm_control()

        pinch = PinchDetector()
        dispatcher = ActionDispatcher(backend=backend, coordinator=coord, pinch_detector=pinch)

        for i in range(1, 20):
            # Alternating closed and open pinch
            index_y = 0.51 if i < 10 else 0.65
            packet = make_test_packet(i, thumb_y=0.50, index_y=index_y)
            evt = dispatcher.process_frame(packet)
            recorder.record_frame(packet, evt)

        recorder.close()

        # Replay with same default configuration
        replayer = DeterministicReplayer()
        summary = replayer.replay_session(session_file)

        assert summary.total_frames == 19
        assert summary.is_deterministic
        assert summary.gesture_match_rate == 1.0
        assert summary.cursor_match_rate == 1.0

    def test_replay_with_preset_override_detects_differences(self, tmp_path: Path):
        session_file = tmp_path / "ablation_replay.jsonl"
        config = AppConfig().apply_preset("m2_default")
        recorder = SessionRecorder(file_path=session_file, config=config)

        backend = MockActionBackend()
        from aircontrol.control.coordinator import ControlCoordinator
        coord = ControlCoordinator(backend=backend)
        coord.arm_control()
        pinch = PinchDetector(press_threshold=0.28, release_threshold=0.38)
        dispatcher = ActionDispatcher(backend=backend, coordinator=coord, pinch_detector=pinch)

        # Record frames hovering in the hysteresis band
        for i in range(1, 15):
            # Distance sits right at 0.32 (within hysteresis)
            packet = make_test_packet(i, thumb_y=0.50, index_y=0.52 if i == 1 else 0.59)
            evt = dispatcher.process_frame(packet)
            recorder.record_frame(packet, evt)

        recorder.close()

        # Replay using baseline_raw preset override (which has no hysteresis)
        replayer = DeterministicReplayer(preset="baseline_raw")
        summary = replayer.replay_session(session_file)

        assert summary.total_frames == 14
        # Because baseline_raw releases at 0.28 immediately instead of holding to 0.38,
        # discrepancies in gesture recognition must be detected
        assert summary.gesture_match_count < summary.total_frames
        assert summary.gesture_match_rate < 1.0

    def test_synthetic_motion_session_fixture_deterministic(self):
        """Validates that tests/fixtures/synthetic_motion_session.jsonl achieves 100% deterministic replay."""
        fixture_path = Path("tests/fixtures/synthetic_motion_session.jsonl")
        assert fixture_path.exists(), f"Fixture {fixture_path} does not exist"

        replayer = DeterministicReplayer(preset="m2_default")
        summary = replayer.replay_session(fixture_path)

        assert summary.total_frames >= 100
        assert summary.is_deterministic is True
        assert summary.gesture_match_rate == 1.0
        assert summary.cursor_match_rate == 1.0

    def test_synthetic_motion_session_ablation_divergence(self):
        """Validates quantified divergence between m2_default and baseline_raw on synthetic fixture."""
        fixture_path = Path("tests/fixtures/synthetic_motion_session.jsonl")
        assert fixture_path.exists(), f"Fixture {fixture_path} does not exist"

        replayer = DeterministicReplayer(preset="baseline_raw")
        summary = replayer.replay_session(fixture_path)

        assert summary.total_frames >= 100
        assert summary.is_deterministic is False
        # Target latching absence causes cursor mismatch; hysteresis absence causes gesture mismatch
        assert summary.cursor_match_rate < 0.50
        assert summary.gesture_match_rate < 1.0
