"""Tests for Milestone 2.1 Safety Hardening: tracking-loss grace periods, reacquisition guard,
emergency stop latching, structured transition events, and guaranteed button releases.
"""

from __future__ import annotations

import time
import pytest

from aircontrol.control.backend import MouseButton
from aircontrol.control.coordinator import ControlCoordinator, StateTransitionEvent
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
)
from aircontrol.gestures.pinch import PinchDetector


def make_packet(
    frame_id: int,
    has_hand: bool = True,
    thumb_tip: tuple[float, float, float] = (0.5, 0.45, 0.0),
    index_tip: tuple[float, float, float] = (0.5, 0.45, 0.0),
    timestamp_ns: int = 1_000_000,
) -> LandmarkPacket:
    """Helper to generate LandmarkPacket with specified hand state and geometry."""
    hands = []
    if has_hand:
        lms = [LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.5, y=0.5, z=0.0) for i in range(21)]
        lms[0] = LandmarkPoint(index=0, name="WRIST", x=0.5, y=0.8, z=0.0)
        tz = thumb_tip[2] if len(thumb_tip) > 2 else 0.0
        iz = index_tip[2] if len(index_tip) > 2 else 0.0
        lms[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=thumb_tip[0], y=thumb_tip[1], z=tz)
        lms[5] = LandmarkPoint(index=5, name="INDEX_FINGER_MCP", x=0.5, y=0.5, z=0.0)
        lms[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=index_tip[0], y=index_tip[1], z=iz)
        lms[9] = LandmarkPoint(index=9, name="MIDDLE_FINGER_MCP", x=0.5, y=0.5, z=0.0)
        hands.append(HandLandmarks(handedness="Right", score=0.99, landmarks=lms))

    import numpy as np
    dummy_img = np.zeros((480, 640, 3), dtype=np.uint8)

    return LandmarkPacket(
        frame_id=frame_id,
        t_capture_start_ns=timestamp_ns,
        t_capture_end_ns=timestamp_ns + 5_000_000,
        t_infer_start_ns=timestamp_ns + 6_000_000,
        t_infer_end_ns=timestamp_ns + 15_000_000,
        image=dummy_img,
        hands=hands,
        width=640,
        height=480,
    )


class TestTrackingGracePeriod:
    """Validates monotonic tracking loss grace period (<150ms preserved, >=150ms suspended)."""

    def test_dropout_within_grace_preserves_state_and_holds(self):
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, grace_period_s=0.150)
        coord.arm_control()

        # Closed pinch (simulating user dragging or holding a click)
        closed_packet = make_packet(1, has_hand=True, thumb_tip=(0.5, 0.5, 0.0), index_tip=(0.5, 0.51, 0.0))
        pinch = PinchDetector(press_threshold=0.28, release_threshold=0.38)
        dispatcher = ActionDispatcher(backend=backend, coordinator=coord, pinch_detector=pinch)

        # 1. Establish pinch hold
        evt = dispatcher.process_frame(closed_packet)
        assert backend.is_button_down(MouseButton.LEFT)
        assert coord.state == ControlState.ACTIVE_CONTROL

        # 2. Simulate 4 frames of tracking dropout at 30fps (33.3ms intervals = 100ms total < 150ms)
        t_base = 1000.0
        missing_packet = make_packet(2, has_hand=False)

        for i, dt in enumerate([0.0, 0.033, 0.066, 0.100], start=2):
            missing_packet.frame_id = i
            # In dispatcher, actions are suppressed during grace
            dispatcher_evt = dispatcher.process_frame(missing_packet, timestamp_s=t_base + dt)
            assert coord.state == ControlState.ACTIVE_CONTROL
            assert coord.is_in_grace_period
            assert dispatcher_evt.gesture_name == "TRACKING_GRACE"
            assert not dispatcher_evt.action_dispatched
            # Held mouse button must NOT have been released
            assert backend.is_button_down(MouseButton.LEFT)

        # 3. Hand reappears within grace period at dt = 120ms
        hand_reappeared = make_packet(6, has_hand=True, thumb_tip=(0.5, 0.5), index_tip=(0.5, 0.51))
        dispatcher.process_frame(hand_reappeared, timestamp_s=t_base + 0.120)
        assert coord.state == ControlState.ACTIVE_CONTROL
        assert not coord.is_in_grace_period
        assert backend.is_button_down(MouseButton.LEFT)

    def test_dropout_exceeding_grace_triggers_suspension_and_release(self):
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, grace_period_s=0.150)
        coord.arm_control()

        # Hold left mouse button
        backend.mouse_down(MouseButton.LEFT)
        assert backend.is_button_down(MouseButton.LEFT)

        t_base = 500.0
        # Onset of tracking loss
        coord.update_tracking(has_hand=False, timestamp_s=t_base)
        assert coord.state == ControlState.ACTIVE_CONTROL

        # Frame at 100ms (< 150ms) -> Still active
        coord.update_tracking(has_hand=False, timestamp_s=t_base + 0.100)
        assert coord.state == ControlState.ACTIVE_CONTROL
        assert backend.is_button_down(MouseButton.LEFT)

        # Frame at 151ms (>= 150ms) -> Must suspend and release all buttons
        evt = coord.update_tracking(has_hand=False, timestamp_s=t_base + 0.151)
        assert coord.state == ControlState.SUSPENDED
        assert not backend.is_button_down(MouseButton.LEFT)
        assert evt is not None
        assert evt.new_state == ControlState.SUSPENDED
        assert evt.trigger == "tracking_loss"


class TestReacquisitionGuard:
    """Validates 300ms continuous open-hand requirement before re-allowing active clicks."""

    def test_closed_pinch_reentry_does_not_rearm_clicks(self):
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.SUSPENDED, reacquisition_hold_s=0.300)

        t_base = 200.0
        # User re-enters frame with fingers already closed in a pinch
        coord.update_tracking(has_hand=True, is_pinch_open=False, timestamp_s=t_base)
        assert coord.state == ControlState.SUSPENDED

        # Stays closed for 400ms -> Still SUSPENDED! Closed hand cannot re-arm
        coord.update_tracking(has_hand=True, is_pinch_open=False, timestamp_s=t_base + 0.400)
        assert coord.state == ControlState.SUSPENDED

    def test_open_hand_must_persist_300ms_continuously(self):
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.SUSPENDED, reacquisition_hold_s=0.300)

        t_base = 100.0
        # Frame 1: Open hand enters
        coord.update_tracking(has_hand=True, is_pinch_open=True, timestamp_s=t_base)
        assert coord.state == ControlState.SUSPENDED

        # Frame 2: 150ms later (open)
        coord.update_tracking(has_hand=True, is_pinch_open=True, timestamp_s=t_base + 0.150)
        assert coord.state == ControlState.SUSPENDED

        # Frame 3: 200ms in, user accidentally closes fingers -> resets reacquisition timer!
        coord.update_tracking(has_hand=True, is_pinch_open=False, timestamp_s=t_base + 0.200)
        assert coord.state == ControlState.SUSPENDED

        # Frame 4: User opens fingers again at 250ms
        coord.update_tracking(has_hand=True, is_pinch_open=True, timestamp_s=t_base + 0.250)
        assert coord.state == ControlState.SUSPENDED

        # Frame 5: 250ms + 200ms = 450ms (only 200ms open since reset) -> Still SUSPENDED
        coord.update_tracking(has_hand=True, is_pinch_open=True, timestamp_s=t_base + 0.450)
        assert coord.state == ControlState.SUSPENDED

        # Frame 6: 250ms + 301ms = 551ms (>300ms open since reset) -> Transitions to ACTIVE_CONTROL!
        evt = coord.update_tracking(has_hand=True, is_pinch_open=True, timestamp_s=t_base + 0.551)
        assert coord.state == ControlState.ACTIVE_CONTROL
        assert evt is not None
        assert evt.trigger == "tracking_restored"


class TestEmergencyStopAndBypass:
    """Validates emergency stop latching, immediate release bypass, and structured logging."""

    def test_estop_latches_until_explicit_reset(self):
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend)
        coord.arm_control()
        assert coord.state == ControlState.ACTIVE_CONTROL

        # Trigger emergency stop
        coord.emergency_stop(trigger="test_hotkey", reason="test_latched")
        assert coord.state == ControlState.EMERGENCY_STOP

        # Attempt to arm control directly -> Must be rejected!
        armed = coord.arm_control()
        assert not armed
        assert coord.state == ControlState.EMERGENCY_STOP

        # Explicit reset to safe DISABLED state
        reset_ok = coord.reset_emergency_stop()
        assert reset_ok
        assert coord.state == ControlState.DISABLED

        # Now arming is permitted
        assert coord.arm_control()
        assert coord.state == ControlState.ACTIVE_CONTROL

    def test_immediate_bypass_on_disarm_and_exception(self):
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend)
        coord.arm_control()

        # Hold mouse button
        backend.mouse_down(MouseButton.LEFT)
        assert backend.is_button_down(MouseButton.LEFT)

        # Pipeline exception immediately suspends and releases all buttons
        coord.handle_pipeline_exception(RuntimeError("Camera lost"))
        assert coord.state == ControlState.SUSPENDED
        assert not backend.is_button_down(MouseButton.LEFT)

    def test_structured_transition_event_callback(self):
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend)
        events: list[StateTransitionEvent] = []
        coord.register_state_callback(events.append)

        coord.arm_control(trigger="test_arm", reason="user_click")
        coord.emergency_stop(trigger="global_hotkey", reason="Ctrl+Alt+Shift+Q")
        coord.reset_emergency_stop(trigger="reset_button", reason="user_reset")

        assert len(events) == 3
        assert events[0].old_state == ControlState.DISABLED
        assert events[0].new_state == ControlState.ACTIVE_CONTROL
        assert events[0].trigger == "test_arm"

        assert events[1].old_state == ControlState.ACTIVE_CONTROL
        assert events[1].new_state == ControlState.EMERGENCY_STOP
        assert events[1].trigger == "global_hotkey"

        assert events[2].old_state == ControlState.EMERGENCY_STOP
        assert events[2].new_state == ControlState.DISABLED
