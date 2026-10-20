"""Smoke tests for PySide6 GUI window and pipeline worker integration."""

import os
import sys
import time
import pytest

# Ensure headless offscreen platform for automated test runs
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.types import ControlState
from aircontrol.ui.main_window import MainWindow


@pytest.fixture(scope="session")
def qapp():
    """Ensure a single persistent QApplication instance exists."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


def test_main_window_smoke(qapp):
    config = AppConfig()
    config.camera.target_fps = 30
    config.camera.device_index = -1  # Simulated camera

    window = MainWindow(config=config)
    assert window is not None
    assert "AirControl AI" in window.windowTitle()
    assert window.coordinator.state == ControlState.DISABLED
    assert isinstance(window.action_backend, MockActionBackend)

    # Verify UI elements
    assert window.viewport is not None
    assert window.dashboard is not None
    assert window.cam_combo is not None
    assert window.btn_arm is not None
    assert window.btn_estop is not None

    # Let worker process at least 2 synthetic frames
    time.sleep(0.3)
    qapp.processEvents()

    # Test emergency stop button click
    window.btn_estop.click()
    assert window.coordinator.state == ControlState.EMERGENCY_STOP
    assert "EMERGENCY STOP" in window.statusBar.currentMessage()

    # Let worker emit another frame during emergency stop to verify statusBar update
    time.sleep(0.15)
    qapp.processEvents()
    assert "EMERGENCY STOP ENGAGED (Actions Blocked)" in window.statusBar.currentMessage()

    # Test reset of emergency stop
    window.coordinator.reset_emergency_stop()
    assert window.coordinator.state == ControlState.DISABLED

    # Clean shutdown
    window.close()
