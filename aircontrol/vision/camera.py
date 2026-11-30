"""Threaded webcam frame capture with hardware timestamps, bounded retries, and explicit error recovery."""

from __future__ import annotations

import platform
import threading
import time
from typing import Any, Dict, List, Optional, Set
import cv2
import numpy as np

from aircontrol.core.config import CameraConfig
from aircontrol.core.logger import get_logger
from aircontrol.core.queue import DropOldestQueue
from aircontrol.core.types import FramePacket

logger = get_logger("vision.camera")

_ACTIVE_CAMERA_INDICES: Set[int] = set()
_ACTIVE_CAMERAS_LOCK = threading.Lock()


def list_available_cameras(max_test: int = 4, exclude_index: Optional[int] = None) -> List[int]:
    """Probe system for available camera device indices without deadlocking active devices."""
    available: List[int] = []
    backend = cv2.CAP_DSHOW if platform.system() == "Windows" else cv2.CAP_ANY

    with _ACTIVE_CAMERAS_LOCK:
        active_now = set(_ACTIVE_CAMERA_INDICES)

    for idx in range(max_test):
        if (exclude_index is not None and idx == exclude_index) or (idx in active_now):
            # Active streaming device is already verified; skip concurrent DirectShow open
            available.append(idx)
            continue
        try:
            cap = cv2.VideoCapture(idx, backend)
            if cap is not None and cap.isOpened():
                ret, _ = cap.read()
                if ret:
                    available.append(idx)
                cap.release()
                # Yield time for Windows DirectShow COM teardown
                time.sleep(0.10)
        except Exception as e:
            logger.debug(f"Probe exception for camera {idx}: {e}")

    logger.info(f"Available camera indices detected: {available}")
    return available


class VideoCaptureThread(threading.Thread):
    """Dedicated background worker thread for capturing camera frames without UI stalling."""

    def __init__(
        self,
        config: CameraConfig,
        output_queue: DropOldestQueue[FramePacket],
        force_synthetic: bool = False,
        enable_synthetic_fallback: bool = False,
    ) -> None:
        super().__init__(name="VideoCaptureThread", daemon=True)
        self.config = config
        self.output_queue = output_queue
        self._force_synthetic = force_synthetic or (self.config.device_index < 0)

        self._stop_event = threading.Event()
        self._restart_event = threading.Event()
        self._cap: Optional[cv2.VideoCapture] = None
        self._frame_id: int = 0
        self._is_connected: bool = False
        self._consecutive_read_failures: int = 0
        self._last_error: Optional[str] = None
        self._actual_settings: Dict[str, Any] = {}
        self._lock = threading.Lock()

    @property
    def actual_settings(self) -> Dict[str, Any]:
        """Dictionary of actual settings read back from camera hardware."""
        with self._lock:
            return dict(self._actual_settings)

    @property
    def is_synthetic(self) -> bool:
        """True if the thread is explicitly operating in synthetic/simulation mode."""
        return self._force_synthetic or self.config.device_index < 0

    @property
    def is_connected(self) -> bool:
        """True if physical camera is currently connected and delivering frames."""
        with self._lock:
            return self._is_connected

    @property
    def last_error(self) -> Optional[str]:
        """Last reported hardware or communication error message."""
        with self._lock:
            return self._last_error

    def stop(self) -> None:
        """Signal thread to terminate and release camera resources."""
        self._stop_event.set()

    def reconnect(self) -> None:
        """Trigger explicit reconnection to the currently selected camera."""
        with self._lock:
            self._restart_event.set()

    def change_camera(self, new_index: int, force_synthetic: bool = False) -> None:
        """Change camera device index or mode dynamically."""
        with self._lock:
            old_index = self.config.device_index
            self.config.device_index = new_index
            self._force_synthetic = force_synthetic
            with _ACTIVE_CAMERAS_LOCK:
                _ACTIVE_CAMERA_INDICES.discard(old_index)
            self._restart_event.set()

    def reconfigure(
        self,
        new_config: CameraConfig,
        force_synthetic: Optional[bool] = None,
    ) -> None:
        """Update camera resolution, target FPS, exposure, and device index dynamically."""
        with self._lock:
            old_index = self.config.device_index
            self.config = new_config.model_copy(deep=True)
            if force_synthetic is None:
                self._force_synthetic = self.config.device_index < 0
            else:
                self._force_synthetic = force_synthetic or (self.config.device_index < 0)
            with _ACTIVE_CAMERAS_LOCK:
                _ACTIVE_CAMERA_INDICES.discard(old_index)
            self._restart_event.set()

    def _open_camera(self, max_attempts: int = 5, retry_delay_s: float = 0.5) -> bool:
        """Attempt to open physical camera device with bounded retries.

        Never silently falls back to synthetic mode during normal operation.
        """
        if self._cap is not None:
            self._cap.release()
            self._cap = None
            with _ACTIVE_CAMERAS_LOCK:
                _ACTIVE_CAMERA_INDICES.discard(self.config.device_index)

        if self.is_synthetic:
            with self._lock:
                self._is_connected = True
                self._last_error = None
            logger.info("VideoCaptureThread configured in explicit SYNTHETIC mode.")
            return True

        backend = cv2.CAP_DSHOW if (platform.system() == "Windows" and self.config.backend == "DSHOW") else cv2.CAP_ANY

        for attempt in range(1, max_attempts + 1):
            if self._stop_event.is_set():
                return False

            logger.info(
                f"Opening camera device={self.config.device_index} with backend={backend} (Attempt {attempt}/{max_attempts})"
            )
            cap = cv2.VideoCapture(self.config.device_index, backend)

            if cap.isOpened():
                # Apply configured FOURCC before resolution and FPS negotiation
                req_fourcc = (self.config.fourcc or "MJPG").strip().upper()
                fourcc_fn = getattr(cv2, "VideoWriter_fourcc")
                if len(req_fourcc) == 4:
                    cap.set(cv2.CAP_PROP_FOURCC, fourcc_fn(*req_fourcc))

                # Set dimensions, target FPS, and buffer size
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.config.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.config.height)
                cap.set(cv2.CAP_PROP_FPS, self.config.target_fps)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, self.config.buffer_size)

                # DirectShow media format pin negotiation: on Windows cv2.CAP_DSHOW, setting width/height/fps
                # re-enumerates driver media types and silently resets FOURCC to the default YUY2 pin format.
                # Re-applying CAP_PROP_FOURCC after dimensions and FPS ensures the requested codec (e.g. MJPG) is locked in.
                if len(req_fourcc) == 4:
                    cap.set(cv2.CAP_PROP_FOURCC, fourcc_fn(*req_fourcc))

                # Configure exposure
                if self.config.exposure is not None:
                    try:
                        # DirectShow: 0.25 is manual mode
                        cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)
                        cap.set(cv2.CAP_PROP_EXPOSURE, float(self.config.exposure))
                    except Exception as e:
                        logger.warning(f"Could not configure manual exposure to {self.config.exposure}: {e}")
                else:
                    try:
                        # Safe automatic exposure default (0.75 in DirectShow enables auto exposure)
                        cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.75)
                    except Exception as e:
                        logger.warning(f"Could not enable auto-exposure: {e}")

                # Read back actual settings from driver
                actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                actual_fps = cap.get(cv2.CAP_PROP_FPS)
                fourcc_val = int(cap.get(cv2.CAP_PROP_FOURCC))
                fourcc_str = (
                    "".join([chr((fourcc_val >> 8 * i) & 0xFF) for i in range(4)])
                    if fourcc_val > 0
                    else "UNKNOWN"
                )
                actual_exp = cap.get(cv2.CAP_PROP_EXPOSURE)
                actual_auto_exp = cap.get(cv2.CAP_PROP_AUTO_EXPOSURE)

                self._actual_settings = {
                    "width": actual_w,
                    "height": actual_h,
                    "fps": actual_fps,
                    "requested_fourcc": req_fourcc,
                    "fourcc": fourcc_str,
                    "exposure": actual_exp,
                    "auto_exposure": actual_auto_exp,
                }

                logger.info(
                    f"Camera Settings: Resolution requested {self.config.width}x{self.config.height} -> actual {actual_w}x{actual_h} | "
                    f"FPS requested {self.config.target_fps} -> actual {actual_fps} | "
                    f"FOURCC actual '{fourcc_str}' | "
                    f"Exposure requested {self.config.exposure} -> actual exp={actual_exp}, auto_exp={actual_auto_exp}"
                )

                # Warmup read to verify DirectShow filter negotiation
                warmup_success = False
                for _ in range(10):
                    ret, test_frame = cap.read()
                    if ret and test_frame is not None and test_frame.size > 0:
                        warmup_success = True
                        break
                    time.sleep(0.05)

                if warmup_success:
                    self._cap = cap
                    with _ACTIVE_CAMERAS_LOCK:
                        _ACTIVE_CAMERA_INDICES.add(self.config.device_index)
                    with self._lock:
                        self._is_connected = True
                        self._consecutive_read_failures = 0
                        self._last_error = None
                    logger.info(
                        f"Successfully connected to camera {self.config.device_index} ({actual_w}x{actual_h})"
                    )
                    return True

                cap.release()
                logger.warning(f"Camera opened but warmup frame read failed on attempt {attempt}")

            time.sleep(retry_delay_s)

        err_msg = f"Failed to open camera device {self.config.device_index} after {max_attempts} attempts."
        with _ACTIVE_CAMERAS_LOCK:
            _ACTIVE_CAMERA_INDICES.discard(self.config.device_index)
        with self._lock:
            self._is_connected = False
            self._last_error = err_msg
        logger.error(err_msg)
        return False

    def _generate_synthetic_frame(self) -> np.ndarray:
        """Generate a simulated camera frame for explicit testing/simulation mode."""
        w, h = self.config.width, self.config.height
        frame = np.zeros((h, w, 3), dtype=np.uint8)
        frame[:, :] = (30, 30, 30)

        t = time.perf_counter()
        cx = int(w * 0.5 + np.sin(t * 1.5) * (w * 0.25))
        cy = int(h * 0.5 + np.cos(t * 1.5) * (h * 0.2))
        cv2.circle(frame, (cx, cy), 20, (0, 200, 255), -1)
        cv2.putText(
            frame,
            "AirControl AI Synthetic Stream (Explicit Mode)",
            (20, 40),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (200, 200, 200),
            1,
            cv2.LINE_AA,
        )
        return frame

    def run(self) -> None:
        """Main camera acquisition loop with bounded error recovery."""
        logger.info("Starting VideoCaptureThread run loop")
        self._open_camera()

        target_interval_s = 1.0 / max(1, self.config.target_fps)

        while not self._stop_event.is_set():
            if self._restart_event.is_set():
                self._restart_event.clear()
                self._open_camera()
                target_interval_s = 1.0 / max(1, self.config.target_fps)

            if self.is_synthetic:
                t_start = time.perf_counter_ns()
                frame = self._generate_synthetic_frame()
                t_end = time.perf_counter_ns()
                time.sleep(target_interval_s)
            else:
                if self._cap is None or not self._cap.isOpened():
                    # Attempt controlled reconnection with backoff
                    logger.info("Camera not connected. Pausing before reconnection attempt...")
                    time.sleep(1.0)
                    if not self._stop_event.is_set():
                        self._open_camera(max_attempts=1)
                    continue

                t_start = time.perf_counter_ns()
                ret, frame = self._cap.read()
                t_end = time.perf_counter_ns()

                if not ret or frame is None or frame.size == 0:
                    self._consecutive_read_failures += 1
                    logger.warning(
                        f"Transient camera read failure ({self._consecutive_read_failures} consecutive frames)"
                    )
                    if self._consecutive_read_failures >= 5:
                        err_msg = f"Camera device {self.config.device_index} disconnected or read timed out."
                        with self._lock:
                            self._is_connected = False
                            self._last_error = err_msg
                        logger.error(err_msg)
                        if self._cap is not None:
                            self._cap.release()
                            self._cap = None
                        time.sleep(0.5)
                    else:
                        time.sleep(0.02)
                    continue
                else:
                    self._consecutive_read_failures = 0
                    if not self._is_connected:
                        with self._lock:
                            self._is_connected = True
                            self._last_error = None

            self._frame_id += 1
            h, w = frame.shape[:2]
            packet = FramePacket(
                frame_id=self._frame_id,
                image=frame,
                width=w,
                height=h,
                t_capture_start_ns=t_start,
                t_capture_end_ns=t_end,
            )

            # Push to bounded drop-oldest queue (never blocks)
            self.output_queue.put(packet)

        if self._cap is not None:
            self._cap.release()
            self._cap = None
        with _ACTIVE_CAMERAS_LOCK:
            _ACTIVE_CAMERA_INDICES.discard(self.config.device_index)
        logger.info("VideoCaptureThread stopped and camera released cleanly")
