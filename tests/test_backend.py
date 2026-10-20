"""Unit tests for ActionBackend, MockActionBackend, and ControlCoordinator."""

from aircontrol.control.backend import MouseButton
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.types import ControlState


def test_mock_backend_cursor_movement():
    backend = MockActionBackend(screen_size=(1920, 1080))
    assert backend.get_screen_size() == (1920, 1080)
    assert backend.cursor_pos == (960, 540)

    backend.move_cursor(500, 300)
    assert backend.cursor_pos == (500, 300)
    assert ("move", 500, 300) in backend.events


def test_mock_backend_buttons_and_release():
    backend = MockActionBackend()
    backend.mouse_down(MouseButton.LEFT)
    assert MouseButton.LEFT in backend.held_buttons

    backend.mouse_down(MouseButton.RIGHT)
    assert MouseButton.RIGHT in backend.held_buttons

    backend.mouse_up(MouseButton.LEFT)
    assert MouseButton.LEFT not in backend.held_buttons
    assert MouseButton.RIGHT in backend.held_buttons

    # Safety release all
    backend.release_all()
    assert len(backend.held_buttons) == 0


def test_coordinator_safe_startup_and_arming():
    backend = MockActionBackend()
    coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.DISABLED)
    assert coordinator.state == ControlState.DISABLED

    state_transitions = []
    coordinator.register_state_callback(lambda s: state_transitions.append(s))

    # Arm control
    assert coordinator.arm_control() is True
    assert coordinator.state == ControlState.ACTIVE_CONTROL
    assert state_transitions == [ControlState.ACTIVE_CONTROL]

    # Disarm control
    coordinator.disarm_control()
    assert coordinator.state == ControlState.DISABLED


def test_coordinator_emergency_stop_lifecycle():
    backend = MockActionBackend()
    backend.mouse_down(MouseButton.LEFT)
    coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)

    # Emergency stop triggers immediate button release
    coordinator.emergency_stop()
    assert coordinator.state == ControlState.EMERGENCY_STOP
    assert len(backend.held_buttons) == 0

    # Arming should be rejected while emergency stop is active
    assert coordinator.arm_control() is False
    assert coordinator.state == ControlState.EMERGENCY_STOP

    # Reset returns to safe DISABLED state
    coordinator.reset_emergency_stop()
    assert coordinator.state == ControlState.DISABLED

    # Can now be safely re-armed
    assert coordinator.arm_control() is True
    assert coordinator.state == ControlState.ACTIVE_CONTROL


def test_coordinator_auto_suspension_on_tracking_loss():
    backend = MockActionBackend()
    backend.mouse_down(MouseButton.LEFT)
    coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)

    # Tracking loss auto-suspends and clears active drags
    coordinator.handle_tracking_loss()
    assert coordinator.state == ControlState.SUSPENDED
    assert len(backend.held_buttons) == 0

    # Tracking restored returns to ACTIVE_CONTROL
    coordinator.handle_tracking_restored()
    assert coordinator.state == ControlState.ACTIVE_CONTROL
