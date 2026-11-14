"""AirControl AI application entry point."""

from __future__ import annotations

import argparse
import sys
from PySide6.QtWidgets import QApplication

from aircontrol.core.config import AppConfig
from aircontrol.core.logger import configure_logging, get_logger
from aircontrol.evaluation.tasks import TASK_MODES
from aircontrol.ui.main_window import MainWindow

logger = get_logger("main")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AirControl AI Desktop Interface")
    parser.add_argument(
        "--preset",
        choices=[
            "m2_default",
            "baseline_raw",
            "m3_fixed",
            "m3_one_euro",
            "m3_pinch_aware",
            "m4_rule_intent",
            "m4_dwell",
            "m4_full",
            "m4_precision",
            "m4_pinch_lock",
            "m4_calibrated",
        ],
        default="m3_pinch_aware",
        help="Preset configuration (default: m3_pinch_aware)",
    )
    parser.add_argument("--camera", type=int, default=0, help="Camera device index (default: 0, -1 for synthetic)")
    parser.add_argument("--exposure", type=float, default=None, help="Camera exposure value (device dependent)")
    parser.add_argument("--anchor", choices=["INDEX_MCP", "INDEX_TIP", "MIDDLE_MCP", "WRIST", "PALM_CENTROID"], default=None, help="Override cursor anchor")
    parser.add_argument("--latch", choices=["true", "false"], default=None, help="Override pinch-onset target latching (true/false)")
    parser.add_argument("--fc-min", type=float, default=None, help="Override filter minimum cutoff frequency (Hz)")
    parser.add_argument("--beta", type=float, default=None, help="Override filter speed sensitivity coefficient")
    parser.add_argument("--d-cutoff", type=float, default=None, help="Override filter derivative cutoff frequency (Hz)")
    parser.add_argument("--width", type=int, default=640, help="Camera capture width (default: 640)")
    parser.add_argument("--height", type=int, default=480, help="Camera capture height (default: 480)")
    parser.add_argument("--fps", type=int, default=30, help="Target framerate (default: 30)")
    parser.add_argument("--queue-size", type=int, default=None, help="Pipeline frame queue size between camera capture and worker (default: 2)")
    parser.add_argument("--fourcc", type=str, default="MJPG", help="Preferred camera FOURCC codec (default: MJPG)")
    parser.add_argument(
        "--task-mode",
        choices=list(TASK_MODES),
        default=None,
        help="Run standardized interaction task protocol with ground-truth JSONL logging",
    )
    parser.add_argument("--task-seed", type=int, default=42, help="Random seed for reproducible task targets (default: 42)")
    parser.add_argument("--session-tag", type=str, default=None, help="Session label tag (e.g. session_A for tuning, session_B for held-out evaluation)")
    parser.add_argument("--output", type=str, default=None, help="Explicit output JSONL file path for session recording")
    parser.add_argument("--mock-backend", action="store_true", help="Force MockActionBackend without OS injection")
    parser.add_argument("--synthetic", action="store_true", help="Force synthetic video generator")
    parser.add_argument("--debug", action="store_true", help="Enable verbose debug logging")
    parser.add_argument("--multi-attempt", action="store_true", help="Enable multi-attempt acquisition mode in task protocol")
    parser.add_argument("--calibration-file", type=str, default=None, help="Path to 9-point reachability calibration JSON")
    parser.add_argument(
        "--target-stage",
        choices=["STAGE_A", "STAGE_B", "STAGE_C"],
        default=None,
        help="Optional staged full-screen validation stage for TARGET_ACQUISITION (STAGE_A=80px radius, STAGE_B=48px radius, STAGE_C=32px/16px radii)",
    )
    parser.add_argument(
        "--shadow-intent",
        action="store_true",
        help="Enable Candidate 3 learned intent in observation-only shadow mode (0%% dispatch authority)",
    )
    parser.add_argument(
        "--shadow-model",
        type=str,
        default=None,
        help="Path to learned intent model for shadow mode (default: models/learned_intent_candidate3.json)",
    )
    parser.add_argument(
        "--record",
        action="store_true",
        default=False,
        help="Explicitly enable/confirm session recording to JSONL (recording is active by default)",
    )
    parser.add_argument(
        "--target-frames",
        type=int,
        default=None,
        help="Target number of frames to process/record before completing (e.g. 100000 or 50000)",
    )
    parser.add_argument(
        "--auto-stop",
        action="store_true",
        default=False,
        help="Automatically stop and cleanly exit when target frames are reached",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    import logging
    log_level = logging.DEBUG if args.debug else logging.INFO
    configure_logging(level=log_level)

    logger.info("Initializing AirControl AI Desktop Application...")

    # Configure per-monitor DPI awareness before creating Qt widgets or initializing screens
    if sys.platform == "win32":
        from aircontrol.control.windows import init_process_dpi_awareness
        init_process_dpi_awareness()

    # Construct configuration from preset and CLI overrides
    config = AppConfig()
    if args.preset:
        config = config.apply_preset(args.preset)

    if args.anchor:
        config.mapping.anchor = args.anchor
    if args.latch is not None:
        config.gesture.latch_enabled = (args.latch.lower() == "true")
    if args.fc_min is not None:
        config.filters.fc_min = args.fc_min
    if args.beta is not None:
        config.filters.beta = args.beta
    if args.d_cutoff is not None:
        config.filters.d_cutoff = args.d_cutoff
    if args.exposure is not None:
        config.camera.exposure = args.exposure
    if args.fourcc:
        config.camera.fourcc = args.fourcc.strip().upper()

    if args.shadow_intent:
        config.intent.shadow_mode = True
    if args.shadow_model:
        config.intent.shadow_model_path = args.shadow_model

    config.camera.device_index = -1 if args.synthetic else args.camera
    config.camera.width = args.width
    config.camera.height = args.height
    config.camera.target_fps = args.fps
    if args.queue_size is not None:
        config.camera.queue_size = args.queue_size

    if args.mock_backend:
        import os
        os.environ["AIRCONTROL_MOCK_BACKEND"] = "1"

    app = QApplication(sys.argv)
    app.setApplicationName("AirControl AI")
    app.setOrganizationName("AirControl")

    from pathlib import Path
    window = MainWindow(
        config=config,
        task_mode=args.task_mode,
        task_seed=args.task_seed,
        session_tag=args.session_tag,
        output_path=Path(args.output) if args.output else None,
        multi_attempt=args.multi_attempt,
        calibration_file=Path(args.calibration_file) if args.calibration_file else None,
        validation_stage=args.target_stage,
        target_frames=args.target_frames,
        auto_stop=args.auto_stop,
    )
    if args.task_mode:
        window.showMaximized()
    else:
        window.show()

    # Graceful terminal termination (SIGINT / Ctrl+C) with telemetry flush
    import signal
    from PySide6.QtCore import QTimer

    def sigint_handler(*_):
        logger.info("Received interrupt signal (SIGINT). Initiating graceful shutdown...")
        window.close()

    try:
        signal.signal(signal.SIGINT, sigint_handler)
    except Exception as e:
        logger.debug(f"Could not attach signal handler: {e}")

    # Wake Python interpreter periodically so Ctrl+C signals are handled promptly
    sig_timer = QTimer()
    sig_timer.timeout.connect(lambda: None)
    sig_timer.start(200)

    logger.info("AirControl AI application event loop running")
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
