"""Regression tests for shutdown lifecycle, concurrency, hotkey cleanup, and resource safety."""

from __future__ import annotations

import os
import sys
import time
import pytest
import numpy as np

from PySide6.QtWidgets import QApplication

from aircontrol.control.hotkey import GlobalHotkeyListener
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.queue import DropOldestQueue
from aircontrol.core.types import FramePacket
from aircontrol.ui.main_window import MainWindow, PipelineWorker
from aircontrol.vision.detector import HandLandmarkDetector


@pytest.fixture(scope="session")
def qapp():
    """Ensure a single persistent QApplication instance exists for GUI tests."""
    app = QApplication.instance()
    if app is None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        app = QApplication([])
    return app


def test_global_hotkey_listener_lifecycle():
    """Verify GlobalHotkeyListener has join(), stops cleanly, and is idempotent."""
    callback_invoked = False

    def on_estop():
        nonlocal callback_invoked
        callback_invoked = True

    listener = GlobalHotkeyListener(on_emergency_stop=on_estop)

    # 1. Attribute check
    assert hasattr(listener, "join"), "GlobalHotkeyListener must have join() method"
    assert hasattr(listener, "stop"), "GlobalHotkeyListener must have stop() method"

    # 2. Join before start should be a safe no-op
    listener.join(timeout=0.1)

    # 3. Start and stop cycle
    if sys.platform == "win32":
        listener.start()
        # Regardless of whether hotkey was occupied by another process, stop and join must succeed
        listener.stop()
        listener.join(timeout=1.0)

        # 4. Idempotent repeated stop and join
        listener.stop()
        listener.join(timeout=0.5)
        assert listener._running is False
    else:
        assert listener.start() is False
        listener.stop()
        listener.join(timeout=0.1)


def test_detector_detect_after_close_safe():
    """Verify HandLandmarkDetector does not raise RuntimeError if detect() is called after close()."""
    detector = HandLandmarkDetector()
    detector.close()

    # Create dummy frame packet
    img = np.zeros((480, 640, 3), dtype=np.uint8)
    t_now = time.perf_counter_ns()
    packet = FramePacket(
        frame_id=1,
        image=img,
        width=640,
        height=480,
        t_capture_start_ns=t_now - 10_000_000,
        t_capture_end_ns=t_now,
    )

    # Calling detect() on a closed detector must return safely with 0 hands, not raise
    result = detector.detect(packet)
    assert result.has_hand is False
    assert len(result.hands) == 0

    # Idempotent repeated close
    detector.close()
    assert detector._is_closed is True


def test_main_window_shutdown_idempotency(qapp):
    """Verify MainWindow.shutdown() cleanly stops all threads and can be called repeatedly."""
    os.environ["AIRCONTROL_MOCK_BACKEND"] = "1"
    config = AppConfig()
    config.camera.device_index = -1  # Force simulated camera

    window = MainWindow(config=config, action_backend=MockActionBackend())
    assert window._is_shut_down is False

    # First shutdown call
    window.shutdown()
    assert window._is_shut_down is True
    assert window.worker.isRunning() is False
    assert window.capture_thread.is_alive() is False

    # Second shutdown call must be idempotent and safe
    window.shutdown()
    assert window._is_shut_down is True


def test_main_window_partial_init_shutdown(qapp):
    """Verify shutdown() executes safely even if an object was only partially initialized."""
    class PartialWindow:
        def __init__(self):
            self._is_shut_down = False
            # Only coordinator is set, other attributes missing
            self.action_backend = MockActionBackend()

    partial_obj = PartialWindow()
    # Call MainWindow.shutdown on this partial instance
    MainWindow.shutdown(partial_obj)
    assert partial_obj._is_shut_down is True


def test_pipeline_worker_clean_stop(qapp):
    """Verify PipelineWorker stops within timeout and is not destroyed while running."""
    queue = DropOldestQueue(maxsize=2)
    detector = HandLandmarkDetector()
    from aircontrol.control.coordinator import ControlCoordinator
    coord = ControlCoordinator(backend=MockActionBackend())

    worker = PipelineWorker(
        frame_queue=queue,
        detector=detector,
        coordinator=coord,
    )
    worker.start()
    assert worker.isRunning() is True

    # Stop worker
    worker.stop()
    finished = worker.wait(2000)
    assert finished is True, "PipelineWorker should finish within 2.0s"
    assert worker.isRunning() is False

    detector.close()


def test_repeated_startup_shutdown_cycles(qapp):
    """Verify 5 consecutive startup and shutdown cycles execute without thread leaks or errors."""
    os.environ["AIRCONTROL_MOCK_BACKEND"] = "1"
    config = AppConfig()
    config.camera.device_index = -1

    for cycle in range(1, 6):
        window = MainWindow(config=config, action_backend=MockActionBackend())
        qapp.processEvents()
        time.sleep(0.05)
        window.shutdown()
        assert window.worker.isRunning() is False
        assert window.capture_thread.is_alive() is False


def test_main_window_shutdown_resets_dispatcher_after_worker_wait():
    """Verify MainWindow.shutdown() disarms/releases OS input immediately, joins worker,
    and only then calls dispatcher.reset_for_camera_reconnect() so an in-flight final
    frame cannot observe an unlogged mid-flight filter/pinch reset (G2-6 replay parity).
    """
    call_order = []

    class _SpyCoordinator:
        def disarm_control(self, **kwargs):
            call_order.append("coordinator.disarm_control")

    class _SpyBackend:
        def release_all(self):
            call_order.append("action_backend.release_all")

    class _SpyCapture:
        def stop(self):
            call_order.append("capture_thread.stop")

        def join(self, timeout=2.0):
            call_order.append("capture_thread.join")

    class _SpyWorker:
        def stop(self):
            call_order.append("worker.stop")

        def isRunning(self):
            return True

        def wait(self, ms=2000):
            call_order.append("worker.wait")
            return True

    class _SpyDispatcher:
        def reset_for_camera_reconnect(self):
            call_order.append("dispatcher.reset_for_camera_reconnect")

    class _SpyDetector:
        def close(self):
            call_order.append("detector.close")

    class _SpyHotkey:
        def stop(self):
            call_order.append("hotkey_listener.stop")

        def join(self, timeout=1.0):
            call_order.append("hotkey_listener.join")

    class _SpyRecorder:
        def close(self):
            call_order.append("recorder.close")

    class _SpyWindow:
        def __init__(self):
            self._is_shut_down = False
            self.coordinator = _SpyCoordinator()
            self.action_backend = _SpyBackend()
            self.capture_thread = _SpyCapture()
            self.worker = _SpyWorker()
            self.dispatcher = _SpyDispatcher()
            self.detector = _SpyDetector()
            self.hotkey_listener = _SpyHotkey()
            self.recorder = _SpyRecorder()

    spy = _SpyWindow()
    MainWindow.shutdown(spy)

    assert spy._is_shut_down is True
    assert call_order.index("coordinator.disarm_control") < call_order.index("worker.stop")
    assert call_order.index("action_backend.release_all") < call_order.index("worker.stop")
    assert call_order.index("worker.wait") < call_order.index("dispatcher.reset_for_camera_reconnect"), (
        f"dispatcher reset must occur AFTER worker.wait(); observed order: {call_order}"
    )
    assert call_order.index("dispatcher.reset_for_camera_reconnect") < call_order.index("recorder.close")
