"""In-memory mock action backend for deterministic unit testing and non-Windows hosts."""

from __future__ import annotations

import threading
from typing import Any, List, Optional, Tuple
from aircontrol.control.backend import ActionBackend, MouseButton


class MockActionBackend(ActionBackend):
    """Mock backend that logs all cursor and button events in-memory for testing."""

    def __init__(
        self,
        screen_size: Tuple[int, int] = (1920, 1080),
        screen_bounds: Optional[Tuple[int, int, int, int]] = None,
    ) -> None:
        self._commit_lock = threading.RLock()
        self._safety_gate = None
        self._screen_size = screen_size
        self._screen_bounds = screen_bounds or (0, 0, screen_size[0], screen_size[1])
        self.cursor_pos: Tuple[int, int] = (screen_size[0] // 2, screen_size[1] // 2)
        self.held_buttons: set[MouseButton] = set()
        self.events: List[Tuple[Any, ...]] = []

    def get_screen_size(self) -> Tuple[int, int]:
        return self._screen_size

    def get_screen_bounds(self) -> Tuple[int, int, int, int]:
        return self._screen_bounds

    def move_cursor(self, x: int, y: int) -> None:
        with self._commit_lock:
            if not self.is_input_permitted():
                return
            self.cursor_pos = (x, y)
            self.events.append(("move", x, y))

    def mouse_down(self, button: MouseButton = MouseButton.LEFT) -> None:
        with self._commit_lock:
            if not self.is_input_permitted():
                return
            self.held_buttons.add(button)
            self.events.append(("mouse_down", button.value, self.cursor_pos[0], self.cursor_pos[1]))

    def mouse_up(self, button: MouseButton = MouseButton.LEFT) -> None:
        with self._commit_lock:
            if not self.is_input_permitted():
                return
            self.held_buttons.discard(button)
            self.events.append(("mouse_up", button.value, self.cursor_pos[0], self.cursor_pos[1]))

    def is_button_down(self, button: MouseButton = MouseButton.LEFT) -> bool:
        """Check if a button is currently tracked as held."""
        with self._commit_lock:
            return button in self.held_buttons

    def click(self, button: MouseButton = MouseButton.LEFT) -> None:
        with self._commit_lock:
            if not self.is_input_permitted():
                return
            self.mouse_down(button)
            self.mouse_up(button)
            self.events.append(("click", button.value, self.cursor_pos[0], self.cursor_pos[1]))

    def scroll(self, dx: int, dy: int) -> None:
        with self._commit_lock:
            if not self.is_input_permitted():
                return
            self.events.append(("scroll", dx, dy))

    def release_all(self) -> None:
        with self._commit_lock:
            released = list(self.held_buttons)
            self.held_buttons.clear()
            self.events.append(("release_all", [b.value for b in released]))

    def clear(self) -> None:
        """Clear recorded events log."""
        with self._commit_lock:
            self.events.clear()
            self.held_buttons.clear()
