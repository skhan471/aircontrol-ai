"""Integration and unit tests for ActionDispatcher, safety gating, latching, and session recording."""

from pathlib import Path
import time
import numpy as np
import pytest

from aircontrol.control.backend import MouseButton
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher, ActionEvent
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.types import (
    ControlState,
    FramePacket,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
)
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.recording.session import SessionRecorder


def create_packet(
    frame_id: int,
    anchor_x: float = 0.5,
    anchor_y: float = 0.5,
    thumb_x: float = 0.40,
    thumb_y: float = 0.40,
    index_x: float = 0.55,
    index_y: float = 0.40,
    has_hand: bool = True,
) -> LandmarkPacket:
    """Helper creating a LandmarkPacket with mock hand landmarks."""
    hands = []
    if has_hand:
        landmarks = [LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=anchor_x, y=anchor_y, z=0.0) for i in range(21)]
        landmarks[0] = LandmarkPoint(index=0, name="WRIST", x=0.5, y=0.8, z=0.0)      # Wrist (palm scale ~0.3)
        landmarks[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=thumb_x, y=thumb_y, z=0.0)
        landmarks[5] = LandmarkPoint(index=5, name="INDEX_FINGER_MCP", x=anchor_x, y=anchor_y, z=0.0)  # Index MCP
        landmarks[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=index_x, y=index_y, z=0.0)
        landmarks[9] = LandmarkPoint(index=9, name="MIDDLE_FINGER_MCP", x=0.5, y=0.5, z=0.0)      # Middle MCP

        hands.append(HandLandmarks(handedness="Right", score=0.99, landmarks=landmarks))

    return LandmarkPacket(
        frame_id=frame_id,
        t_capture_start_ns=1000,
        t_capture_end_ns=2000,
        t_infer_start_ns=3000,
        t_infer_end_ns=4000,
        image=np.zeros((480, 640, 3), dtype=np.uint8),
        hands=hands,
        width=640,
        height=480,
    )


def test_safe_startup_gating():
    backend = MockActionBackend(screen_size=(1920, 1080))
    coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.DISABLED)
    dispatcher = ActionDispatcher(backend=backend, coordinator=coordinator)

    packet = create_packet(frame_id=1, anchor_x=0.5, anchor_y=0.5)
    evt = dispatcher.process_frame(packet)

    assert evt.control_state == ControlState.DISABLED
    assert evt.action_dispatched is False
    # Mock backend should have received zero events
    assert len(backend.events) == 0


def test_active_control_cursor_movement_and_click():
    backend = MockActionBackend(screen_size=(1920, 1080))
    coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.DISABLED)
    dispatcher = ActionDispatcher(backend=backend, coordinator=coordinator)

    coordinator.arm_control()
    assert coordinator.state == ControlState.ACTIVE_CONTROL

    # 1. Hover frame
    packet_hover = create_packet(frame_id=1, anchor_x=0.5, anchor_y=0.5, thumb_x=0.40, index_x=0.55)
    evt_hover = dispatcher.process_frame(packet_hover)

    assert evt_hover.action_dispatched is True
    assert evt_hover.gesture_name == "HOVER"
    assert len(backend.events) == 1
    assert backend.events[0][0] == "move"

    # 2. Pinch Down (Thumb & Index close: dist = 0.05 / 0.3 = 0.167 < 0.28)
    backend.clear()
    packet_pinch = create_packet(frame_id=2, anchor_x=0.5, anchor_y=0.5, thumb_x=0.48, index_x=0.52)
    evt_pinch = dispatcher.process_frame(packet_pinch)

    assert evt_pinch.pinch_event == PinchEvent.PINCH_DOWN
    assert evt_pinch.gesture_name == "PINCH_CLICK"
    # Backend should receive move + mouse_down
    event_types = [e[0] for e in backend.events]
    assert "mouse_down" in event_types
    assert MouseButton.LEFT in backend.held_buttons


def test_pinch_onset_target_latching():
    backend = MockActionBackend(screen_size=(1920, 1080))
    coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
    dispatcher = ActionDispatcher(
        backend=backend,
        coordinator=coordinator,
        latch_radius_px=25,
        latch_timeout_s=0.30,
    )

    # Frame 1: Pinch onset at anchor (0.5, 0.5)
    p1 = create_packet(frame_id=1, anchor_x=0.5, anchor_y=0.5, thumb_x=0.48, index_x=0.52)
    e1 = dispatcher.process_frame(p1)
    assert e1.pinch_event == PinchEvent.PINCH_DOWN
    latched_pos = e1.cursor_pos

    # Frame 2: Slight anchor wobble during click (e.g. 0.503, 0.502 -> ~4 pixels on screen)
    p2 = create_packet(frame_id=2, anchor_x=0.503, anchor_y=0.502, thumb_x=0.48, index_x=0.52)
    e2 = dispatcher.process_frame(p2)
    assert e2.pinch_event == PinchEvent.PINCH_HOLD
    # Latch should hold cursor EXACTLY at original click position!
    assert e2.cursor_pos == latched_pos

    # Frame 3: Deliberate drag beyond latch deadzone (anchor_x=0.60 -> ~200px jump)
    p3 = create_packet(frame_id=3, anchor_x=0.60, anchor_y=0.50, thumb_x=0.48, index_x=0.52)
    e3 = dispatcher.process_frame(p3)
    assert e3.pinch_event == PinchEvent.PINCH_HOLD
    # Latch broken for deliberate dragging
    assert e3.cursor_pos != latched_pos


def test_tracking_loss_auto_release_during_click():
    backend = MockActionBackend(screen_size=(1920, 1080))
    # Test tracking loss auto-release when grace threshold is expired (grace_period_s=0.0)
    coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL, grace_period_s=0.0)
    dispatcher = ActionDispatcher(backend=backend, coordinator=coordinator)

    # Click down
    p_down = create_packet(frame_id=1, thumb_x=0.48, index_x=0.52)
    dispatcher.process_frame(p_down)
    assert MouseButton.LEFT in backend.held_buttons

    # Tracking lost on next frame (no hand detected)
    p_lost = create_packet(frame_id=2, has_hand=False)
    evt_lost = dispatcher.process_frame(p_lost)

    # Must release mouse button
    assert MouseButton.LEFT not in backend.held_buttons
    event_types = [e[0] for e in backend.events]
    assert "release_all" in event_types or "mouse_up" in event_types


def test_emergency_stop_lifecycle_and_safety():
    backend = MockActionBackend(screen_size=(1920, 1080))
    coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
    dispatcher = ActionDispatcher(backend=backend, coordinator=coordinator)

    # Mouse down
    p_down = create_packet(frame_id=1, thumb_x=0.48, index_x=0.52)
    dispatcher.process_frame(p_down)
    assert MouseButton.LEFT in backend.held_buttons

    # Emergency stop triggered
    coordinator.emergency_stop()
    assert coordinator.state == ControlState.EMERGENCY_STOP
    assert len(backend.held_buttons) == 0

    # Subsequent frames must NOT dispatch any actions
    backend.clear()
    p_next = create_packet(frame_id=2, thumb_x=0.48, index_x=0.52)
    evt_next = dispatcher.process_frame(p_next)
    assert evt_next.action_dispatched is False
    assert len(backend.events) == 0


def test_session_recorder_json_persistence(tmp_path: Path):
    backend = MockActionBackend()
    coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
    dispatcher = ActionDispatcher(backend=backend, coordinator=coordinator)
    recorder = SessionRecorder()

    p = create_packet(frame_id=10, anchor_x=0.5, anchor_y=0.5)
    evt = dispatcher.process_frame(p)
    recorder.record_frame(p, evt)

    frame_records = [r for r in recorder.records if r.get("type") == "frame"]
    assert len(frame_records) == 1
    assert frame_records[0]["frame_id"] == 10
    assert frame_records[0]["gesture"] == "HOVER"

    json_file = tmp_path / "test_session.json"
    recorder.save_json(json_file)
    assert json_file.exists()

    loaded = SessionRecorder.load_json(json_file)
    loaded_frames = [r for r in loaded if r.get("type") == "frame"]
    assert len(loaded_frames) == 1
    assert loaded_frames[0]["frame_id"] == 10
    assert loaded_frames[0]["gesture"] == "HOVER"
