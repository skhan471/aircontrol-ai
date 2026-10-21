"""Abstract ActionBackend interface for OS-independent input injection."""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
import threading
from typing import Callable, Optional, Tuple


class MouseButton(enum.Enum):
    """Supported mouse button identifiers."""
    LEFT = "LEFT"
    RIGHT = "RIGHT"
    MIDDLE = "MIDDLE"


class ActionBackend(ABC):
    """Abstract interface decoupling gesture control logic from host operating system APIs."""

    _commit_lock: threading.RLock
    _safety_gate: Optional[Callable[[], bool]] = None

    def set_safety_gate(self, gate: Optional[Callable[[], bool]]) -> None:
        """Attach an atomic safety-epoch gate consulted immediately before committing OS input."""
        self._safety_gate = gate

    def is_input_permitted(self) -> bool:
        """Return True if no safety gate is attached or if the active safety epoch permits input."""
        gate = getattr(self, "_safety_gate", None)
        return True if gate is None else bool(gate())

    @abstractmethod
    def get_screen_size(self) -> Tuple[int, int]:
        """Return the primary display (width, height) in pixels."""
        ...

    @abstractmethod
    def get_screen_bounds(self) -> Tuple[int, int, int, int]:
        """Return the virtual desktop bounds (origin_x, origin_y, width, height) in pixels."""
        ...

    @abstractmethod
    def move_cursor(self, x: int, y: int) -> None:
        """Set absolute cursor position on the screen."""
        ...

    @abstractmethod
    def mouse_down(self, button: MouseButton = MouseButton.LEFT) -> None:
        """Press and hold the designated mouse button."""
        ...

    @abstractmethod
    def mouse_up(self, button: MouseButton = MouseButton.LEFT) -> None:
        """Release the designated mouse button."""
        ...

    @abstractmethod
    def click(self, button: MouseButton = MouseButton.LEFT) -> None:
        """Dispatch a discrete mouse click (down then up)."""
        ...

    @abstractmethod
    def scroll(self, dx: int, dy: int) -> None:
        """Dispatch horizontal and vertical scroll wheel deltas."""
        ...

    @abstractmethod
    def release_all(self) -> None:
        """Emergency release of all currently depressed mouse buttons."""
        ...
