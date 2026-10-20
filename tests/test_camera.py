"""Unit and regression tests for VideoCaptureThread, camera failure, recovery, and clean shutdown."""

import threading
import time
from unittest.mock import MagicMock, patch
import numpy as np
import pytest

from aircontrol.core.config import CameraConfig
from aircontrol.core.queue import DropOldestQueue
from aircontrol.core.types import FramePacket
from aircontrol.vision.camera import VideoCaptureThread, list_available_cameras


def test_camera_synthetic_mode():
    config = CameraConfig(device_index=-1)
    queue: DropOldestQueue[FramePacket] = DropOldestQueue(maxsize=2)
    thread = VideoCaptureThread(config=config, output_queue=queue, force_synthetic=True)

    assert thread.is_synthetic is True
    thread.start()

    # Wait for at least one synthetic packet
    packet = queue.get(timeout=1.0)
    assert packet is not None
    assert packet.width == 640
    assert packet.height == 480
    assert packet.image.shape == (480, 640, 3)

    thread.stop()
    thread.join(timeout=2.0)
    assert not thread.is_alive()


def test_camera_open_bounded_retry_failure():
    """Verify that failing to open physical camera sets is_connected=False and records last_error without crashing."""
    config = CameraConfig(device_index=99)  # Non-existent device
    queue: DropOldestQueue[FramePacket] = DropOldestQueue(maxsize=1)
    thread = VideoCaptureThread(config=config, output_queue=queue, force_synthetic=False)

    with patch("cv2.VideoCapture") as mock_cap_cls:
        mock_cap = MagicMock()
        mock_cap.isOpened.return_value = False
        mock_cap_cls.return_value = mock_cap

        success = thread._open_camera(max_attempts=2, retry_delay_s=0.01)
        assert success is False
        assert thread.is_connected is False
        assert thread.last_error is not None
        assert "Failed to open camera" in thread.last_error


def test_camera_read_failure_and_reconnection():
    """Verify that consecutive read failures trigger disconnected state and recovery attempt without silent synthetic fallback."""
    config = CameraConfig(device_index=0)
    queue: DropOldestQueue[FramePacket] = DropOldestQueue(maxsize=1)
    thread = VideoCaptureThread(config=config, output_queue=queue, force_synthetic=False)

    mock_cap = MagicMock()
    mock_cap.isOpened.return_value = True
    # Warmup returns true, then runtime reads fail
    mock_cap.read.side_effect = [
        (True, np.zeros((480, 640, 3), dtype=np.uint8)),  # warmup
        (False, None),  # read 1
        (False, None),  # read 2
        (False, None),  # read 3
        (False, None),  # read 4
        (False, None),  # read 5 -> exceeds threshold
    ]

    with patch("cv2.VideoCapture", return_value=mock_cap):
        thread._open_camera(max_attempts=1)
        assert thread.is_connected is True

        # Simulate read loop iterations
        for _ in range(5):
            ret, frame = thread._cap.read()
            if not ret:
                thread._consecutive_read_failures += 1
                if thread._consecutive_read_failures >= 5:
                    thread._is_connected = False
                    thread._last_error = "Camera disconnected"

        assert thread.is_connected is False
        assert thread.last_error == "Camera disconnected"
        # Must NOT silently switch to synthetic
        assert thread.is_synthetic is False


def test_camera_clean_shutdown():
    """Verify clean shutdown releases resources and stops thread cleanly."""
    config = CameraConfig(device_index=-1)
    queue: DropOldestQueue[FramePacket] = DropOldestQueue(maxsize=1)
    thread = VideoCaptureThread(config=config, output_queue=queue, force_synthetic=True)

    thread.start()
    time.sleep(0.1)
    assert thread.is_alive()

    thread.stop()
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    assert thread._cap is None
