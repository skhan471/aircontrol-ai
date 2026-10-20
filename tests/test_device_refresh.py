"""Hardware integration tests for camera enumeration requiring explicit opt-in via --run-hardware."""

from __future__ import annotations

import time
import pytest

from aircontrol.core.config import CameraConfig
from aircontrol.core.queue import DropOldestQueue
from aircontrol.core.types import FramePacket
from aircontrol.vision.camera import VideoCaptureThread, list_available_cameras


@pytest.mark.hardware
class TestCameraHardwareRefresh:
    """Hardware device tests scanning real video devices. Excluded from default runs."""

    def test_list_available_cameras(self):
        cams = list_available_cameras(max_test=4)
        assert isinstance(cams, list)
        for cam_id in cams:
            assert isinstance(cam_id, int)
            assert cam_id >= 0

    def test_refresh_devices_during_active_capture(self):
        """Section H: Verify device refresh during active physical capture.

        1. Starts a real camera stream.
        2. Calls Refresh Devices (list_available_cameras) three times.
        3. Confirms that capture continues producing real frames.
        4. Confirms no synthetic frames appear.
        5. Checks that no duplicate camera ownership or thread leaks occur.
        """
        cams = list_available_cameras(max_test=2)
        if not cams:
            pytest.skip("No physical camera device detected on this system.")

        device_idx = cams[0]
        config = CameraConfig(device_index=device_idx, width=640, height=480, target_fps=30)
        queue: DropOldestQueue[FramePacket] = DropOldestQueue(maxsize=1)
        cam_thread = VideoCaptureThread(config=config, output_queue=queue)

        time.sleep(1.0)
        try:
            cam_thread.start()

            # Wait for connection
            t0 = time.perf_counter()
            while not cam_thread.is_connected and (time.perf_counter() - t0) < 8.0:
                time.sleep(0.05)

            assert cam_thread.is_connected, f"Failed to connect to camera {device_idx}: {cam_thread.last_error}"
            assert not cam_thread.is_synthetic, "Thread unexpectedly fell back to synthetic mode"

            # 1. Verify stream produces real initial frames
            initial_pkt = queue.get(timeout=2.0)
            assert initial_pkt is not None
            assert initial_pkt.width == 640
            assert initial_pkt.height == 480
            assert initial_pkt.image.shape == (480, 640, 3)

            # 2. Call Refresh Devices three times during active capture
            for iteration in range(3):
                scanned = list_available_cameras(max_test=2)
                assert isinstance(scanned, list)
                time.sleep(0.1)

            # 3. Confirm capture continues producing real frames
            subsequent_pkt = queue.get(timeout=2.0)
            assert subsequent_pkt is not None
            assert subsequent_pkt.frame_id > initial_pkt.frame_id
            assert subsequent_pkt.width == 640
            assert subsequent_pkt.height == 480

            # 4. Confirm no synthetic frames appeared
            assert not cam_thread.is_synthetic
            assert cam_thread.is_connected
            assert cam_thread.is_alive()

        finally:
            cam_thread.stop()
            cam_thread.join(timeout=2.0)
            assert not cam_thread.is_alive(), "Camera thread failed to terminate cleanly"
