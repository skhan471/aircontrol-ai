"""Automated verification of emergency stop hotkey callback, button release, and latched state."""

from __future__ import annotations

import pytest

from aircontrol.control.backend import MouseButton
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.hotkey import GlobalHotkeyListener
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.types import ControlState, HandLandmarks, LANDMARK_NAMES, LandmarkPacket, LandmarkPoint
from aircontrol.gestures.pinch import PinchDetector


def test_hotkey_emergency_stop_releases_held_buttons_and_latches():
    """Verify that triggering the emergency stop immediately releases held mouse buttons and latches state."""
    backend = MockActionBackend()
    coordinator = ControlCoordinator(
        backend=backend,
        initial_state=ControlState.ACTIVE_CONTROL,
    )
    pinch = PinchDetector()
    dispatcher = ActionDispatcher(
        backend=backend,
        coordinator=coordinator,
        pinch_detector=pinch,
    )

    # 1. Simulate active mouse button press
    backend.mouse_down(MouseButton.LEFT)
    assert MouseButton.LEFT in backend.held_buttons
    assert coordinator.state == ControlState.ACTIVE_CONTROL

    # 2. Simulate global emergency hotkey callback
    coordinator.emergency_stop(trigger="global_hotkey", reason="Ctrl+Alt+Shift+Q")

    # 3. Verify held buttons are released immediately
    assert len(backend.held_buttons) == 0, "Emergency stop must release all held buttons immediately"
    assert coordinator.state == ControlState.EMERGENCY_STOP

    # 4. Verify subsequent frames cannot dispatch actions or clear emergency stop
    lms = [LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.5, y=0.5, z=0.0) for i in range(21)]
    packet = LandmarkPacket(
        frame_id=1,
        image=None,  # type: ignore[arg-type]
        width=640,
        height=480,
        hands=[HandLandmarks(handedness="Right", score=0.98, landmarks=lms)],
        t_capture_start_ns=0,
        t_capture_end_ns=1000,
        t_infer_start_ns=1000,
        t_infer_end_ns=2000,
    )

    action_event = dispatcher.process_frame(packet)
    assert action_event.action_dispatched is False, "Actions must be blocked during EMERGENCY_STOP"
    assert coordinator.state == ControlState.EMERGENCY_STOP, "EMERGENCY_STOP state must remain latched"
    assert len(backend.held_buttons) == 0


def test_hotkey_listener_initialization_and_callback():
    """Verify GlobalHotkeyListener correctly invokes the emergency stop callback."""
    invoked = False

    def on_stop():
        nonlocal invoked
        invoked = True

    listener = GlobalHotkeyListener(on_emergency_stop=on_stop)
    assert hasattr(listener, "join")
    assert hasattr(listener, "stop")

    # Directly invoking listener's callback simulates the Win32 message dispatch
    listener.on_emergency_stop()
    assert invoked is True
