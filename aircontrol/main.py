"""AirControl AI application entry point."""

from __future__ import annotations

import argparse
import multiprocessing
from pathlib import Path
import sys
from typing import Optional, Sequence, Set, Tuple
from PySide6.QtWidgets import QApplication

from aircontrol.core.config import AppConfig
from aircontrol.core.logger import configure_logging, get_logger
from aircontrol.core.power_guard import enforce_ac_perf_preflight
from aircontrol.core.settings_store import UserSettings, UserSettingsStore
from aircontrol.evaluation.tasks import TASK_MODES
from aircontrol.ui.main_window import MainWindow

logger = get_logger("main")


class _TrackExplicitAction(argparse.Action):
    """argparse Action that records explicitly passed option destinations on namespace._explicit_args."""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        explicit: Set[str] = getattr(namespace, "_explicit_args", set())
        explicit.add(self.dest)
        setattr(namespace, "_explicit_args", explicit)


class _TrackExplicitStoreTrue(argparse.Action):
    """argparse store_true Action that records explicitly passed flags on namespace._explicit_args."""

    def __init__(self, option_strings, dest, default=False, required=False, help=None):
        super().__init__(
            option_strings=option_strings,
            dest=dest,
            nargs=0,
            const=True,
            default=default,
            required=required,
            help=help,
        )

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, True)
        explicit: Set[str] = getattr(namespace, "_explicit_args", set())
        explicit.add(self.dest)
        setattr(namespace, "_explicit_args", explicit)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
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
        action=_TrackExplicitAction,
        help="Preset configuration (default: m3_pinch_aware)",
    )
    parser.add_argument("--camera", type=int, default=0, action=_TrackExplicitAction, help="Camera device index (default: 0, -1 for synthetic)")
    parser.add_argument("--exposure", type=float, default=None, action=_TrackExplicitAction, help="Camera exposure value (device dependent)")
    parser.add_argument("--anchor", choices=["INDEX_MCP", "INDEX_TIP", "MIDDLE_MCP", "WRIST", "PALM_CENTROID"], default=None, action=_TrackExplicitAction, help="Override cursor anchor")
    parser.add_argument("--latch", choices=["true", "false"], default=None, action=_TrackExplicitAction, help="Override pinch-onset target latching (true/false)")
    parser.add_argument("--fc-min", type=float, default=None, action=_TrackExplicitAction, help="Override filter minimum cutoff frequency (Hz)")
    parser.add_argument("--beta", type=float, default=None, action=_TrackExplicitAction, help="Override filter speed sensitivity coefficient")
    parser.add_argument("--d-cutoff", type=float, default=None, action=_TrackExplicitAction, help="Override filter derivative cutoff frequency (Hz)")
    parser.add_argument("--width", type=int, default=640, action=_TrackExplicitAction, help="Camera capture width (default: 640)")
    parser.add_argument("--height", type=int, default=480, action=_TrackExplicitAction, help="Camera capture height (default: 480)")
    parser.add_argument("--fps", type=int, default=30, action=_TrackExplicitAction, help="Target framerate (default: 30)")
    parser.add_argument("--queue-size", type=int, default=None, action=_TrackExplicitAction, help="Pipeline frame queue size between camera capture and worker (default: 3)")
    parser.add_argument("--fourcc", type=str, default="MJPG", action=_TrackExplicitAction, help="Preferred camera FOURCC codec (default: MJPG)")
    parser.add_argument(
        "--task-mode",
        choices=list(TASK_MODES),
        default=None,
        action=_TrackExplicitAction,
        help="Run standardized interaction task protocol with ground-truth JSONL logging",
    )
    parser.add_argument("--task-seed", type=int, default=42, action=_TrackExplicitAction, help="Random seed for reproducible task targets (default: 42)")
    parser.add_argument("--session-tag", type=str, default=None, action=_TrackExplicitAction, help="Session label tag (e.g. session_A for tuning, session_B for held-out evaluation)")
    parser.add_argument("--output", type=str, default=None, action=_TrackExplicitAction, help="Explicit output JSONL file path for session recording")
    parser.add_argument("--mock-backend", action=_TrackExplicitStoreTrue, help="Force MockActionBackend without OS injection")
    parser.add_argument("--synthetic", action=_TrackExplicitStoreTrue, help="Force synthetic video generator")
    parser.add_argument("--debug", action=_TrackExplicitStoreTrue, help="Enable verbose debug logging")
    parser.add_argument("--multi-attempt", action=_TrackExplicitStoreTrue, help="Enable multi-attempt acquisition mode in task protocol")
    parser.add_argument("--calibration-file", type=str, default=None, action=_TrackExplicitAction, help="Path to 9-point reachability calibration JSON")
    parser.add_argument(
        "--target-stage",
        choices=["STAGE_A", "STAGE_B", "STAGE_C"],
        default=None,
        action=_TrackExplicitAction,
        help="Optional staged full-screen validation stage for TARGET_ACQUISITION (STAGE_A=80px radius, STAGE_B=48px radius, STAGE_C=32px/16px radii)",
    )
    parser.add_argument(
        "--shadow-intent",
        action=_TrackExplicitStoreTrue,
        help="Enable Candidate 3 learned intent in observation-only shadow mode (0%% dispatch authority)",
    )
    parser.add_argument(
        "--shadow-model",
        type=str,
        default=None,
        action=_TrackExplicitAction,
        help="Path to learned intent model for shadow or canary mode (default: models/learned_intent_candidate3.json)",
    )
    parser.add_argument(
        "--intent-mode",
        choices=["rule", "shadow", "learned_canary"],
        default=None,
        action=_TrackExplicitAction,
        help="Explicit opt-in intent arbitration mode: 'rule' (default baseline rollback), 'shadow' (Phase 1 observation-only), or 'learned_canary' (Phase 2 Safety-Veto + Active-Closing canary)",
    )
    parser.add_argument(
        "--record",
        action=_TrackExplicitStoreTrue,
        default=False,
        help="Explicitly enable/confirm session recording to JSONL (recording is active by default)",
    )
    parser.add_argument(
        "--target-frames",
        type=int,
        default=None,
        action=_TrackExplicitAction,
        help="Target number of frames to process/record before completing (e.g. 100000 or 50000)",
    )
    parser.add_argument(
        "--auto-stop",
        action=_TrackExplicitStoreTrue,
        default=False,
        help="Automatically stop and cleanly exit when target frames are reached",
    )
    parser.add_argument(
        "--require-ac-perf",
        action=_TrackExplicitStoreTrue,
        default=False,
        help="Opt-in fail-fast Windows WMI guard: exit non-zero before opening camera/recording if PowerOnline=False or CPU clock <= 1000 MHz",
    )
    parser.add_argument(
        "--ignore-user-settings",
        action=_TrackExplicitStoreTrue,
        default=False,
        help="Ignore persisted user settings.json and run strictly from hardcoded safe defaults + explicit CLI flags (recommended for scripted benchmark runs)",
    )
    parser.add_argument(
        "--settings-file",
        type=str,
        default=None,
        action=_TrackExplicitAction,
        help="Optional path override for user settings JSON file",
    )
    ns = parser.parse_args(argv)
    if not hasattr(ns, "_explicit_args"):
        setattr(ns, "_explicit_args", set())
    return ns


def resolve_runtime_config(
    args: argparse.Namespace,
    settings_store: Optional[UserSettingsStore] = None,
) -> Tuple[AppConfig, UserSettings, Optional[Path], bool, UserSettingsStore]:
    """Resolve runtime configuration enforcing strict precedence:

    Hardcoded Safe Defaults < settings.json (unless --ignore-user-settings) < Explicit CLI Arguments.
    """
    explicit: Set[str] = set(getattr(args, "_explicit_args", set()))
    if settings_store is None:
        settings_path = Path(args.settings_file) if getattr(args, "settings_file", None) else None
        settings_store = UserSettingsStore(path=settings_path)

    # Layer 1 & 2: Hardcoded Safe Defaults < settings.json (when not ignored)
    if getattr(args, "ignore_user_settings", False):
        persisted = UserSettings()
    else:
        persisted = settings_store.load()

    # Determine effective preset (CLI overrides settings.json overrides safe default)
    effective_preset = args.preset if "preset" in explicit else persisted.preset
    effective_settings = persisted.model_copy(deep=True)
    effective_settings.preset = effective_preset

    config = effective_settings.to_app_config()

    # Layer 3: Explicit CLI overrides (always highest precedence)
    if "anchor" in explicit and args.anchor:
        config.mapping.anchor = args.anchor
    if "latch" in explicit and args.latch is not None:
        config.gesture.latch_enabled = (args.latch.lower() == "true")
    if "fc_min" in explicit and args.fc_min is not None:
        config.filters.fc_min = args.fc_min
    if "beta" in explicit and args.beta is not None:
        config.filters.beta = args.beta
    if "d_cutoff" in explicit and args.d_cutoff is not None:
        config.filters.d_cutoff = args.d_cutoff
    if "exposure" in explicit and args.exposure is not None:
        config.camera.exposure = args.exposure
        effective_settings.exposure_mode = "manual"
        effective_settings.manual_exposure = max(-13, min(0, int(round(args.exposure))))
    if "fourcc" in explicit and args.fourcc:
        config.camera.fourcc = args.fourcc.strip().upper()
    elif args.fourcc:
        config.camera.fourcc = args.fourcc.strip().upper()

    if "shadow_intent" in explicit and args.shadow_intent:
        config.intent.shadow_mode = True
        if "intent_mode" not in explicit and config.intent.mode == "rule":
            config.intent.mode = "shadow"
            effective_settings.intent_mode = "shadow"
    if "shadow_model" in explicit and args.shadow_model:
        config.intent.shadow_model_path = args.shadow_model
        effective_settings.intent_model_path = args.shadow_model
    if "intent_mode" in explicit and args.intent_mode is not None:
        config.intent.mode = args.intent_mode
        effective_settings.intent_mode = args.intent_mode
        if args.intent_mode == "shadow":
            config.intent.shadow_mode = True
        elif args.intent_mode == "rule":
            config.intent.shadow_mode = False
            logger.info("Intent mode explicitly set to 'rule' (deterministic baseline rollback).")
        elif args.intent_mode == "learned_canary":
            config.intent.shadow_mode = False
            logger.info(
                "Phase 2 Gated Canary opt-in enabled (--intent-mode learned_canary): "
                "Safety-Veto + Active-Closing arbitration active with fail-closed fallback."
            )

    if "synthetic" in explicit and args.synthetic:
        config.camera.device_index = -1
        effective_settings.camera_index = -1
    elif "camera" in explicit:
        config.camera.device_index = args.camera
        effective_settings.camera_index = args.camera

    if "width" in explicit:
        config.camera.width = args.width
        effective_settings.camera_width = args.width
    if "height" in explicit:
        config.camera.height = args.height
        effective_settings.camera_height = args.height
    if "fps" in explicit:
        config.camera.target_fps = args.fps
        effective_settings.camera_fps = args.fps
    if "queue_size" in explicit and args.queue_size is not None:
        config.camera.queue_size = args.queue_size

    if "calibration_file" in explicit and args.calibration_file:
        calibration_path: Optional[Path] = Path(args.calibration_file)
        effective_settings.calibration_file = args.calibration_file
        config.mapping.calibration_file = args.calibration_file
    elif effective_settings.calibration_file:
        calibration_path = Path(effective_settings.calibration_file)
    else:
        calibration_path = None

    effective_require_ac_perf = (
        True if ("require_ac_perf" in explicit and args.require_ac_perf) else bool(effective_settings.require_ac_perf)
    )
    effective_settings.require_ac_perf = effective_require_ac_perf

    return config, effective_settings, calibration_path, effective_require_ac_perf, settings_store


def main(argv: Optional[Sequence[str]] = None) -> int:
    multiprocessing.freeze_support()
    args = parse_args(argv)

    import logging
    log_level = logging.DEBUG if args.debug else logging.INFO
    configure_logging(level=log_level)

    config, effective_settings, calibration_path, effective_require_ac_perf, settings_store = resolve_runtime_config(args)

    if effective_require_ac_perf:
        ok, _, preflight_msg = enforce_ac_perf_preflight()
        if not ok:
            logger.error(preflight_msg)
            print(preflight_msg, file=sys.stderr)
            return 2
        logger.info(preflight_msg)

    logger.info("Initializing AirControl AI Desktop Application...")

    # Configure per-monitor DPI awareness before creating Qt widgets or initializing screens
    if sys.platform == "win32":
        from aircontrol.control.windows import init_process_dpi_awareness
        init_process_dpi_awareness()

    if args.mock_backend:
        import os
        os.environ["AIRCONTROL_MOCK_BACKEND"] = "1"

    app = QApplication(sys.argv)
    app.setApplicationName("AirControl AI")
    app.setOrganizationName("AirControl")

    window = MainWindow(
        config=config,
        task_mode=args.task_mode,
        task_seed=args.task_seed,
        session_tag=args.session_tag,
        output_path=Path(args.output) if args.output else None,
        multi_attempt=args.multi_attempt,
        calibration_file=calibration_path,
        validation_stage=args.target_stage,
        target_frames=args.target_frames,
        auto_stop=args.auto_stop,
        settings_store=settings_store,
        require_ac_perf=effective_require_ac_perf,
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
