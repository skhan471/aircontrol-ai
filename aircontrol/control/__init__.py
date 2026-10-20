"""OS-independent control interfaces, coordinators, and platform backends."""

from aircontrol.control.backend import ActionBackend, MouseButton
from aircontrol.control.mock import MockActionBackend
from aircontrol.control.windows import WindowsActionBackend, init_process_dpi_awareness
from aircontrol.control.hotkey import GlobalHotkeyListener
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.dispatcher import ActionDispatcher, ActionEvent

from aircontrol.control.filter import FixedLowPassFilter2D, OneEuroFilter2D

__all__ = [
    "ActionBackend",
    "MouseButton",
    "MockActionBackend",
    "WindowsActionBackend",
    "init_process_dpi_awareness",
    "GlobalHotkeyListener",
    "ControlCoordinator",
    "CoordinateMapper",
    "ActionDispatcher",
    "ActionEvent",
    "OneEuroFilter2D",
    "FixedLowPassFilter2D",
]
