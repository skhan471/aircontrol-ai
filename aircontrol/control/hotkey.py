"""System-wide Win32 global emergency hotkey listener (Ctrl+Alt+Shift+Q)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import threading
import time
from typing import Callable, Optional

from aircontrol.core.logger import get_logger

logger = get_logger("control.hotkey")

# Win32 Constants
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

# Target hotkey: Ctrl + Alt + Shift + Q
HOTKEY_ID = 0xACE1
DEFAULT_MODIFIERS = MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT
DEFAULT_VK = 0x51  # 'Q' key


class GlobalHotkeyListener:
    """System-wide background hotkey monitor using Win32 RegisterHotKey.

    Executes in a dedicated background thread with an independent Win32 message queue,
    allowing emergency stop triggers to succeed even when another window or game has focus.
    """

    def __init__(
        self,
        on_emergency_stop: Callable[[], None],
        modifiers: int = DEFAULT_MODIFIERS,
        vk: int = DEFAULT_VK,
        hotkey_id: int = HOTKEY_ID,
    ) -> None:
        self.on_emergency_stop = on_emergency_stop
        self.modifiers = modifiers
        self.vk = vk
        self.hotkey_id = hotkey_id

        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._registered: bool = False
        self._registration_error: Optional[int] = None
        self._running: bool = False
        self._ready_event = threading.Event()

    @property
    def is_registered(self) -> bool:
        """True if the global hotkey was successfully registered with the OS."""
        return self._registered

    @property
    def registration_error(self) -> Optional[int]:
        """Win32 error code if registration failed."""
        return self._registration_error

    def start(self) -> bool:
        """Start global hotkey listener thread and wait for registration handshake."""
        if sys.platform != "win32":
            logger.warning("Global Win32 hotkey is only supported on Windows.")
            return False

        if self._running:
            return self._registered

        self._running = True
        self._ready_event.clear()
        self._thread = threading.Thread(
            target=self._run_message_loop,
            name="Win32GlobalHotkeyThread",
            daemon=True,
        )
        self._thread.start()

        # Wait up to 1.5s for registration handshake
        self._ready_event.wait(timeout=1.5)
        return self._registered

    def _run_message_loop(self) -> None:
        """Dedicated thread running Win32 message queue for RegisterHotKey."""
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        self._thread_id = kernel32.GetCurrentThreadId()

        # Register system-wide hotkey associated with this thread's message queue
        success = user32.RegisterHotKey(
            None,
            self.hotkey_id,
            self.modifiers,
            self.vk,
        )

        if success:
            self._registered = True
            logger.info("Global emergency hotkey 'Ctrl+Alt+Shift+Q' successfully registered with Windows.")
        else:
            self._registration_error = kernel32.GetLastError()
            self._registered = False
            logger.error(
                f"Failed to register global hotkey (Win32 Error: {self._registration_error}). "
                "Another application may already occupy Ctrl+Alt+Shift+Q."
            )

        self._ready_event.set()

        if not self._registered:
            self._running = False
            return

        # Win32 message retrieval loop
        msg = wintypes.MSG()
        while self._running:
            # GetMessage blocks until a message arrives for this thread
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                # WM_QUIT (0) or error (-1) received
                break

            if msg.message == WM_HOTKEY and msg.wParam == self.hotkey_id:
                logger.warning("GLOBAL EMERGENCY HOTKEY DETECTED (Ctrl+Alt+Shift+Q)! Invoking emergency stop...")
                try:
                    self.on_emergency_stop()
                except Exception as e:
                    logger.exception(f"Error executing emergency stop callback: {e}")

            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        # Cleanup on exit
        user32.UnregisterHotKey(None, self.hotkey_id)
        self._registered = False
        logger.info("Global emergency hotkey unregistered.")

    def join(self, timeout: Optional[float] = None) -> None:
        """Wait for the background hotkey listener thread to terminate."""
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def stop(self) -> None:
        """Post WM_QUIT to message loop and wait for thread to exit."""
        if not self._running:
            return

        self._running = False
        if self._thread_id and sys.platform == "win32":
            user32 = ctypes.windll.user32
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

        self.join(timeout=1.0)
