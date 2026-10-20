"""Windows live OS integration tests requiring explicit opt-in via --run-windows-live."""

from __future__ import annotations

import sys
import pytest

from aircontrol.control.backend import MouseButton
from aircontrol.control.windows import WindowsActionBackend, init_process_dpi_awareness


@pytest.mark.windows_live
class TestWindowsLiveBackend:
    """Live Windows tests executing real OS API calls. Excluded from default test runs."""

    def test_dpi_awareness_initialization(self):
        if sys.platform != "win32":
            pytest.skip("Windows only")
        # Should execute without raising exceptions
        init_process_dpi_awareness()

    def test_virtual_screen_bounds_validity(self):
        if sys.platform != "win32":
            pytest.skip("Windows only")
        backend = WindowsActionBackend()
        vx, vy, vw, vh = backend.get_screen_bounds()
        assert vw > 0
        assert vh > 0
        # Multi-monitor bounds check: origin x and y can be negative or zero
        assert isinstance(vx, int)
        assert isinstance(vy, int)

    def test_safe_release_all_execution(self):
        if sys.platform != "win32":
            pytest.skip("Windows only")
        backend = WindowsActionBackend()
        # Ensure release_all executes cleanly and clears held button tracking
        backend.release_all()
        assert len(backend._held_buttons) == 0
