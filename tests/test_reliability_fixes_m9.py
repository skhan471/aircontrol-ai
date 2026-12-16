"""Regression tests for post-M9 reliability & safety hardening fixes.

Covers:
1. Fix 1 — Fail-closed HandLandmarkDetector guard (missing model must NEVER emit synthetic
   orbiting landmarks on a physical camera, and MainWindow must block ARM DESKTOP CONTROL).
2. Fix 2 — WindowsActionBackend SendInput return-value checks, ctypes.get_last_error(),
   SetCursorPos fallback, and HUD error badge surfacing.
3. Fix 3 — Single-frame deep-contact Z-depth clamp bypass (15 FPS quick-tap recovery while
   keeping soft 1-frame noise rejection and frozen m3_pinch_aware 100% untouched) plus
   m4_calibrated interactive default with AppConfig().intent safe defaults preserved.
"""

from __future__ import annotations

import math
import os
import time
from typing import List
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from aircontrol.control.windows import ERROR_ACCESS_DENIED, WindowsActionBackend
from aircontrol.core.config import AppConfig, TrackingConfig
from aircontrol.core.settings_store import UserSettings
from aircontrol.core.types import (
    ControlState,
    FramePacket,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPoint,
    Point3D,
)
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.main import parse_args
from aircontrol.ui.dashboard import MetricsDashboard
from aircontrol.ui.main_window import MainWindow
from aircontrol.vision.detector import HandLandmarkDetector


@pytest.fixture(scope="module")
def qapp():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["AIRCONTROL_MOCK_BACKEND"] = "1"
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_hand(d2d: float, dxy_3d: float, dz_3d: float) -> HandLandmarks:
    """Create realistic 21-landmark hand with controlled 2D distance and 3D XY/Z offsets."""
    w, h = 640.0, 480.0
    palm_px = 100.0
    wrist_x, wrist_y = 0.40, 0.70
    mid_mcp_x, mid_mcp_y = wrist_x, wrist_y - (palm_px / h)
    thumb_x, thumb_y = 0.35, 0.50
    index_x = thumb_x + (d2d * palm_px) / w
    index_y = thumb_y

    lms: List[LandmarkPoint] = []
    for i in range(21):
        if i == 0:
            x, y = wrist_x, wrist_y
        elif i == 4:
            x, y = thumb_x, thumb_y
        elif i == 8:
            x, y = index_x, index_y
        elif i == 9:
            x, y = mid_mcp_x, mid_mcp_y
        else:
            x, y = 0.42, 0.55
        lms.append(LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=x, y=y, z=0.0))

    palm_m = 0.08
    wlms: List[Point3D] = []
    for i in range(21):
        if i == 0:
            wlms.append(Point3D(0.0, 0.0, 0.0))
        elif i == 9:
            wlms.append(Point3D(0.0, -palm_m, 0.0))
        elif i == 4:
            wlms.append(Point3D(0.0, -0.05, 0.0))
        elif i == 8:
            wlms.append(Point3D(dxy_3d * palm_m, -0.05, dz_3d * palm_m))
        else:
            wlms.append(Point3D(0.02, -0.04, 0.0))

    return HandLandmarks(handedness="Right", score=0.95, landmarks=lms, world_landmarks=wlms)


# ---------------------------------------------------------------------------
# Fix 1: Fail-Closed Detector Guard
# ---------------------------------------------------------------------------


def test_detector_fail_closed_on_missing_model_suppresses_synthetic_hands(monkeypatch, tmp_path):
    """When models/hand_landmarker.task is missing on a real camera, emit 0 hands instead of fake orbit."""
    missing_model = tmp_path / "missing_hand_landmarker.task"
    monkeypatch.setenv("AIRCONTROL_HAND_MODEL", str(missing_model))

    detector = HandLandmarkDetector(TrackingConfig(), allow_synthetic_output=False)
    try:
        assert detector.backend_type == "mock"
        assert detector.init_error is not None
        assert "missing" in detector.init_error.lower()

        t_now = time.perf_counter_ns()
        pkt = FramePacket(
            frame_id=1,
            image=np.zeros((480, 640, 3), dtype=np.uint8),
            width=640,
            height=480,
            t_capture_start_ns=t_now - 5_000_000,
            t_capture_end_ns=t_now,
        )
        res_closed = detector.detect(pkt)
        assert res_closed.has_hand is False
        assert res_closed.hands == []

        # Explicitly switching to synthetic camera mode re-enables simulated landmarks cleanly
        detector.set_allow_synthetic_output(True)
        res_synth = detector.detect(pkt)
        assert res_synth.has_hand is True
        assert res_synth.primary_hand is not None
        assert len(res_synth.primary_hand.landmarks) == 21
    finally:
        detector.close()


def test_main_window_blocks_arm_when_detector_is_mock_on_physical_camera(qapp, monkeypatch, tmp_path):
    """MainWindow must refuse to ARM desktop control and show red HUD alert if detector fell back to mock."""
    missing_model = tmp_path / "missing_hand_landmarker.task"
    monkeypatch.setenv("AIRCONTROL_HAND_MODEL", str(missing_model))

    cfg = AppConfig.from_preset("m4_calibrated")
    cfg.camera.device_index = 0  # Physical camera index

    with patch("aircontrol.ui.main_window.VideoCaptureThread") as mock_cap_cls:
        mock_cap = MagicMock()
        mock_cap.is_synthetic = False
        mock_cap.is_connected = False
        mock_cap.last_error = None
        mock_cap.actual_settings = {}
        mock_cap_cls.return_value = mock_cap

        window = MainWindow(config=cfg)
        try:
            assert window.detector.backend_type == "mock"
            assert window.detector.allow_synthetic_output is False
            assert window.dashboard.detector_warning_active is True
            assert window.coordinator.state == ControlState.DISABLED

            # Clicking ARM must fail closed and stay DISABLED
            window.btn_arm.click()
            assert window.coordinator.state == ControlState.DISABLED
            assert "Cannot ARM" in window._status_bar.currentMessage()
        finally:
            window.shutdown()
            window.close()
            qapp.processEvents()


# ---------------------------------------------------------------------------
# Fix 2: Win32 SendInput Error Handling, SetCursorPos Fallback & HUD Alert
# ---------------------------------------------------------------------------


def test_windows_backend_sendinput_uipi_error_and_setcursorpos_fallback():
    """Verify SendInput failure captures GetLastError, tries SetCursorPos fallback, and clears on recovery."""
    fake_user32 = MagicMock()
    fake_user32.GetSystemMetrics.side_effect = lambda idx: {76: 0, 77: 0, 78: 1920, 79: 1080}.get(idx, 0)
    fake_user32.SendInput.return_value = 0
    fake_user32.SetCursorPos.return_value = True

    backend = WindowsActionBackend(user32=fake_user32, error_log_interval_s=0.0)

    # Case A: SendInput fails with Win32 Error 5 (UIPI), SetCursorPos fallback recovers cursor move
    with (
        patch("aircontrol.control.windows.sys.platform", "win32"),
        patch("aircontrol.control.windows.ctypes.set_last_error"),
        patch("aircontrol.control.windows.ctypes.get_last_error", return_value=ERROR_ACCESS_DENIED),
    ):
        backend.move_cursor(640, 360)

    assert backend.send_input_failures == 1
    assert backend.set_cursor_pos_fallbacks == 1
    assert backend.last_input_error_code == ERROR_ACCESS_DENIED
    assert backend.last_input_error is not None
    assert "error 5" in backend.last_input_error.lower()
    assert "SetCursorPos fallback" in backend.last_input_error
    fake_user32.SetCursorPos.assert_called_once_with(640, 360)

    # Case B: Both SendInput and SetCursorPos fail (total UIPI block)
    fake_user32.SetCursorPos.return_value = False
    with (
        patch("aircontrol.control.windows.sys.platform", "win32"),
        patch("aircontrol.control.windows.ctypes.set_last_error"),
        patch("aircontrol.control.windows.ctypes.get_last_error", return_value=ERROR_ACCESS_DENIED),
    ):
        backend.move_cursor(800, 400)

    assert backend.send_input_failures == 2
    assert backend.last_input_error_code == ERROR_ACCESS_DENIED
    assert backend.last_input_error is not None
    assert "Cursor move blocked" in backend.last_input_error

    # Case C: Healthy SendInput clears error state automatically
    fake_user32.SendInput.return_value = 1
    with (
        patch("aircontrol.control.windows.sys.platform", "win32"),
        patch("aircontrol.control.windows.ctypes.set_last_error"),
    ):
        backend.move_cursor(960, 540)

    assert backend.last_input_error_code == 0
    assert backend.last_input_error is None


def test_dashboard_surfaces_and_clears_os_input_warning_badge(qapp):
    """MetricsDashboard must clearly display and clear OS input failure warnings."""
    dash = MetricsDashboard()
    assert dash.input_warning_active is False

    dash.set_input_error("Cursor move blocked: Win32 error 5 (Access Denied / UIPI)")
    assert dash.input_warning_active is True
    assert "OS INPUT ERROR" in dash.input_warning_badge.text()
    assert "error 5" in dash.input_warning_badge.text().lower()

    dash.set_input_error(None)
    assert dash.input_warning_active is False
    assert dash.input_warning_badge.text() == ""

    dash.close()
    dash.deleteLater()
    qapp.processEvents()


# ---------------------------------------------------------------------------
# Fix 3: Pinch 1-Frame Deep-Contact Z-Clamp Bypass & m4_calibrated Default
# ---------------------------------------------------------------------------


def test_pinch_single_frame_deep_contact_clamps_monocular_z_while_rejecting_soft_spikes():
    """Fast 15-FPS deep fingertip taps fire on frame 1; soft 2D noise and frozen M3 stay unchanged."""
    det_m4 = PinchDetector(press_threshold=0.32, release_threshold=0.40, depth_consistency_enabled=True)
    open_hand = _make_hand(d2d=0.60, dxy_3d=0.55, dz_3d=0.10)
    det_m4.update(open_hand, 640, 480)

    # Soft 1-frame 2D noise (d2d=0.24 > 0.208, dxy=0.15 > 0.12) MUST still be rejected on frame 1
    soft_spike = _make_hand(d2d=0.24, dxy_3d=0.15, dz_3d=0.35)
    ev_soft, dist_soft = det_m4.update(soft_spike, 640, 480)
    assert ev_soft == PinchEvent.NONE
    assert dist_soft > 0.32

    # Reset and verify crisp 1-frame deep fingertip contact (d2d=0.18 <= 0.208, dxy=0.08 <= 0.12, dz=0.45)
    det_m4.reset()
    det_m4.update(open_hand, 640, 480)
    deep_tap = _make_hand(d2d=0.18, dxy_3d=0.08, dz_3d=0.45)
    ev_deep, dist_deep = det_m4.update(deep_tap, 640, 480)
    assert ev_deep == PinchEvent.PINCH_DOWN
    assert dist_deep == pytest.approx(math.hypot(0.08, 0.25), abs=1e-3)

    # Frozen m3_pinch_aware (depth_consistency_enabled=False) remains 100% untouched
    det_m3 = PinchDetector(press_threshold=0.28, release_threshold=0.38, depth_consistency_enabled=False)
    det_m3.update(open_hand, 640, 480)
    ev_m3, dist_m3 = det_m3.update(deep_tap, 640, 480)
    assert ev_m3 == PinchEvent.NONE
    assert dist_m3 == pytest.approx(math.hypot(0.08, 0.45), abs=1e-3)


def test_interactive_default_preset_is_m4_calibrated_while_appconfig_intent_stays_safe():
    """Option B: interactive CLI/UserSettings default to m4_calibrated while AppConfig().intent stays frozen."""
    assert parse_args([]).preset == "m4_calibrated"
    assert UserSettings().preset == "m4_calibrated"
    assert UserSettings().intent_mode == "rule"

    cfg_default = AppConfig()
    assert cfg_default.intent.enabled is False
    assert cfg_default.intent.mode == "rule"
    assert cfg_default.intent.shadow_mode is False
