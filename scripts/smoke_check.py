"""Smoke check script running the AirControl AI pipeline to verify camera handshake and telemetry."""

import os
import sys
import time

# Headless platform mode for automated verification
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication
from aircontrol.core.config import AppConfig
from aircontrol.core.logger import configure_logging, get_logger
from aircontrol.ui.main_window import MainWindow

logger = get_logger("smoke_check")


def run_smoke_check() -> int:
    configure_logging()
    logger.info("Starting AirControl AI Milestone 1 Diagnostics & Smoke Check...")

    app = QApplication.instance() or QApplication(sys.argv)
    config = AppConfig()
    config.camera.target_fps = 30
    config.camera.device_index = 0

    window = MainWindow(config=config)
    window.show()

    processed_count = 0
    first_frame_time = None
    hand_detected_count = 0

    def on_frame(annotated_img, packet, metrics, action_event=None):
        nonlocal processed_count, first_frame_time, hand_detected_count
        if first_frame_time is None:
            first_frame_time = time.perf_counter()
            logger.info(
                f"Camera stream online! Frame Resolution: {packet.width}x{packet.height} | "
                f"Detector Backend: {window.detector.backend_type.upper()}"
            )
        processed_count += 1
        if packet.has_hand:
            hand_detected_count += 1

        if processed_count % 15 == 0 or processed_count == 1:
            hand_info = "No hand in view"
            gesture_info = f"Gesture: {action_event.gesture_name}" if action_event else ""
            if packet.has_hand and packet.primary_hand:
                h = packet.primary_hand
                hand_info = f"{h.handedness} Hand ({h.score:.0%}), Scale={h.palm_scale:.3f}"

            logger.info(
                f"[Telemetry] Frame: {packet.frame_id:4d} | FPS: {metrics.fps:4.1f} | "
                f"Software Latency: {packet.software_pipeline_latency_ms:4.1f}ms (Infer: {packet.inference_latency_ms:4.1f}ms) | "
                f"Read Wait: {packet.capture_latency_ms:4.1f}ms | {gesture_info} | {hand_info}"
            )

    window.worker.frame_ready.connect(on_frame)

    # Allow up to 10 seconds for camera handshake, then stream for 4 seconds
    start_time = time.perf_counter()
    timeout = 16.0

    while (time.perf_counter() - start_time) < timeout:
        app.processEvents()
        time.sleep(0.01)
        if first_frame_time is not None and (time.perf_counter() - first_frame_time) >= 4.0:
            break

    logger.info(
        f"Smoke Check Completed: Successfully processed {processed_count} frames "
        f"({hand_detected_count} with detected hand poses)."
    )
    window.close()
    return 0 if processed_count > 0 else 1


if __name__ == "__main__":
    sys.exit(run_smoke_check())
