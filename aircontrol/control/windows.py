"""Windows operating system input control backend with multi-monitor virtual desktop SendInput."""

from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
import sys
import threading
from typing import Tuple

from aircontrol.control.backend import ActionBackend, MouseButton
from aircontrol.core.logger import get_logger

logger = get_logger("control.windows")

# Win32 Constants for Multi-Monitor Virtual Screen Bounds
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SM_CXSCREEN = 0
SM_CYSCREEN = 1

# SendInput Constants
INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("u", INPUT_UNION),
    ]


_DPI_INITIALIZED: bool = False


def init_process_dpi_awareness() -> bool:
    """Configure per-monitor DPI awareness once before creating UI windows or screen coords."""
    global _DPI_INITIALIZED
    if sys.platform != "win32" or _DPI_INITIALIZED:
        return True

    _DPI_INITIALIZED = True
    try:
        # Preferred on Windows 10 (1703+) & Windows 11: Per-Monitor V2 context (-4)
        context_v2 = ctypes.c_void_p(-4)
        if hasattr(ctypes.windll.user32, "SetProcessDpiAwarenessContext"):
            ret = ctypes.windll.user32.SetProcessDpiAwarenessContext(context_v2)
            if ret != 0:
                logger.info("Per-Monitor DPI awareness (V2) successfully configured via SetProcessDpiAwarenessContext.")
                return True
    except Exception as e:
        logger.debug(f"SetProcessDpiAwarenessContext not available, falling back: {e}")

    try:
        # Fallback to Shcore.SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE = 2) on Windows 8.1+
        hr = ctypes.windll.shcore.SetProcessDpiAwareness(2)
        if hr == 0:
            logger.info("Per-Monitor DPI awareness (V1) enabled via Shcore.SetProcessDpiAwareness.")
            return True
    except Exception:
        pass

    try:
        # Fallback to SetProcessDPIAware (user32.dll on Vista+)
        ret = ctypes.windll.user32.SetProcessDPIAware()
        if ret != 0:
            logger.info("Legacy Per-Process DPI awareness enabled.")
            return True
    except Exception as e:
        logger.warning(f"Could not configure process DPI awareness: {e}")

    return False


class WindowsActionBackend(ActionBackend):
    """Windows action backend using SendInput with multi-monitor virtual desktop coordinates."""

    def __init__(self) -> None:
        init_process_dpi_awareness()
        self._commit_lock = threading.RLock()
        self._safety_gate = None
        self._user32 = ctypes.windll.user32
        self._held_buttons: set[MouseButton] = set()

        # Register atexit as supplementary protection against hung clicks
        atexit.register(self.release_all)

    def get_screen_bounds(self) -> Tuple[int, int, int, int]:
        """Obtain virtual desktop bounding rectangle (origin_x, origin_y, width, height) in pixels.

        Supports negative monitor origins (e.g. secondary monitor to the left or top).
        """
        vx = self._user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = self._user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = self._user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        vh = self._user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)

        # Fallback to primary screen metrics if virtual screen values are unpopulated
        if vw <= 0 or vh <= 0:
            vx, vy = 0, 0
            vw = self._user32.GetSystemMetrics(SM_CXSCREEN)
            vh = self._user32.GetSystemMetrics(SM_CYSCREEN)

        return (vx, vy, max(1, vw), max(1, vh))

    def get_screen_size(self) -> Tuple[int, int]:
        """Obtain total virtual desktop resolution (width, height) in pixels."""
        _, _, vw, vh = self.get_screen_bounds()
        return (vw, vh)

    def _to_normalized_virtual_coords(self, x: int, y: int) -> Tuple[int, int]:
        """Map absolute virtual screen pixel coordinates to normalized SendInput range [0, 65535]."""
        vx, vy, vw, vh = self.get_screen_bounds()

        # Clamp pixels within virtual desktop bounds
        clamped_x = max(vx, min(vx + vw - 1, x))
        clamped_y = max(vy, min(vy + vh - 1, y))

        norm_x = int(round(((clamped_x - vx) * 65535.0) / max(1.0, float(vw - 1))))
        norm_y = int(round(((clamped_y - vy) * 65535.0) / max(1.0, float(vh - 1))))

        return (
            max(0, min(65535, norm_x)),
            max(0, min(65535, norm_y)),
        )

    def _send_mouse_event(self, flags: int, dx: int = 0, dy: int = 0, mouse_data: int = 0) -> None:
        """Issue input injection via Windows SendInput API."""
        inp = INPUT()
        inp.type = INPUT_MOUSE
        inp.u.mi.dx = dx
        inp.u.mi.dy = dy
        inp.u.mi.mouseData = mouse_data
        inp.u.mi.dwFlags = flags
        inp.u.mi.time = 0
        inp.u.mi.dwExtraInfo = 0

        res = self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        if res != 1:
            logger.debug(f"SendInput returned {res} (GetLastError: {ctypes.windll.kernel32.GetLastError()})")

    def move_cursor(self, x: int, y: int) -> None:
        """Set absolute cursor position across virtual desktop bounds."""
        with self._commit_lock:
            if not self.is_input_permitted():
                return
            norm_x, norm_y = self._to_normalized_virtual_coords(x, y)
            self._send_mouse_event(
                MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                dx=norm_x,
                dy=norm_y,
            )

    def mouse_down(self, button: MouseButton = MouseButton.LEFT) -> None:
        """Dispatch mouse button press."""
        with self._commit_lock:
            if not self.is_input_permitted():
                return
            self._held_buttons.add(button)
            flag = (
                MOUSEEVENTF_LEFTDOWN
                if button == MouseButton.LEFT
                else (MOUSEEVENTF_RIGHTDOWN if button == MouseButton.RIGHT else MOUSEEVENTF_MIDDLEDOWN)
            )
            self._send_mouse_event(flag)

    def mouse_up(self, button: MouseButton = MouseButton.LEFT) -> None:
        """Dispatch mouse button release."""
        with self._commit_lock:
            if not self.is_input_permitted():
                return
            self._held_buttons.discard(button)
            flag = (
                MOUSEEVENTF_LEFTUP
                if button == MouseButton.LEFT
                else (MOUSEEVENTF_RIGHTUP if button == MouseButton.RIGHT else MOUSEEVENTF_MIDDLEUP)
            )
            self._send_mouse_event(flag)

    def click(self, button: MouseButton = MouseButton.LEFT) -> None:
        """Dispatch discrete mouse click."""
        with self._commit_lock:
            if not self.is_input_permitted():
                return
            self.mouse_down(button)
            self.mouse_up(button)

    def scroll(self, dx: int, dy: int) -> None:
        """Dispatch vertical and horizontal scroll wheel events."""
        with self._commit_lock:
            if not self.is_input_permitted():
                return
            if dy != 0:
                self._send_mouse_event(MOUSEEVENTF_WHEEL, mouse_data=int(dy * 120))
            if dx != 0:
                self._send_mouse_event(MOUSEEVENTF_HWHEEL, mouse_data=int(dx * 120))

    def release_all(self) -> None:
        """Fail-safe release of all held buttons."""
        try:
            with self._commit_lock:
                for btn in list(self._held_buttons):
                    self._held_buttons.discard(btn)
                    flag = (
                        MOUSEEVENTF_LEFTUP
                        if btn == MouseButton.LEFT
                        else (MOUSEEVENTF_RIGHTUP if btn == MouseButton.RIGHT else MOUSEEVENTF_MIDDLEUP)
                    )
                    self._send_mouse_event(flag)
                self._held_buttons.clear()
                # As defense in depth, issue UP flags for all standard buttons
                self._send_mouse_event(MOUSEEVENTF_LEFTUP | MOUSEEVENTF_RIGHTUP | MOUSEEVENTF_MIDDLEUP)
                logger.info("Safety release completed: all mouse buttons cleared.")
        except Exception as e:
            logger.error(f"Error executing release_all in WindowsActionBackend: {e}")
