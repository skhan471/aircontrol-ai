"""Primary PySide6 application window integrating camera, vision pipeline, and telemetry."""

from __future__ import annotations

import collections
import time
from typing import Deque, List, Optional
import numpy as np

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

import os
import sys
from pathlib import Path

from aircontrol.control.backend import ActionBackend
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher, ActionEvent
from aircontrol.control.filter import FixedLowPassFilter2D, OneEuroFilter2D
from aircontrol.control.hotkey import GlobalHotkeyListener
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.control.windows import WindowsActionBackend, init_process_dpi_awareness
from aircontrol.core.config import AppConfig
from aircontrol.core.logger import get_logger
from aircontrol.core.queue import DropOldestQueue
from aircontrol.core.types import (
    ControlState,
    FramePacket,
    LandmarkPacket,
    LatencyMetrics,
)
from aircontrol.evaluation.tasks import InteractionTaskRunner
from aircontrol.gestures.dwell import DwellDetector
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.intent.classifier import RuleBasedIntentClassifier
from aircontrol.recording.session import SessionRecorder
from aircontrol.ui.dashboard import MetricsDashboard
from aircontrol.ui.viewport import TaskTargetOverlayLayer, VideoViewport
from aircontrol.vision.camera import VideoCaptureThread, list_available_cameras
from aircontrol.vision.detector import HandLandmarkDetector
from aircontrol.vision.overlay import draw_landmarks_on_image, draw_telemetry_hud

logger = get_logger("ui.main_window")


class PipelineWorker(QThread):
    """Background worker thread processing frames from queue and running landmark inference."""

    # Signal emitted when a new frame and landmark telemetry are ready for display
    frame_ready = Signal(object, object, object, object)  # (annotated_bgr_image, LandmarkPacket, LatencyMetrics, ActionEvent)
    error_occurred = Signal(str)
    target_reached = Signal(int)

    def __init__(
        self,
        frame_queue: DropOldestQueue[FramePacket],
        detector: HandLandmarkDetector,
        coordinator: ControlCoordinator,
        dispatcher: Optional[ActionDispatcher] = None,
        recorder: Optional[SessionRecorder] = None,
        preset_name: str = "m2_default",
        debug_mode: bool = False,
        task_runner: Optional[InteractionTaskRunner] = None,
        shadow_mode: bool = False,
        shadow_model_path: Optional[Path] = None,
        shadow_expected_sha256: Optional[str] = None,
        shadow_engine: Optional[Any] = None,
        target_frames: Optional[int] = None,
        auto_stop: bool = False,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.frame_queue = frame_queue
        self.detector = detector
        self.coordinator = coordinator
        self.dispatcher = dispatcher
        self.recorder = recorder or SessionRecorder()
        self.preset_name = preset_name
        self.debug_mode = debug_mode
        self.task_runner = task_runner
        self.shadow_mode = shadow_mode
        self.target_frames = target_frames
        self.auto_stop = auto_stop
        self._target_notified = False
        self._start_monotonic = time.monotonic()
        self._last_progress_log_time = time.monotonic()
        self._last_progress_log_frame = 0
        self.shadow_engine = None
        if shadow_engine is not None:
            self.shadow_engine = shadow_engine
        elif self.shadow_mode:
            from aircontrol.intent.shadow import (
                ACCEPTED_CANDIDATE3_SHA256,
                DEFAULT_SHADOW_MODEL_PATH,
                ShadowIntentEngine,
            )
            self.shadow_engine = ShadowIntentEngine(
                model_path=shadow_model_path or Path(DEFAULT_SHADOW_MODEL_PATH),
                expected_sha256=shadow_expected_sha256 or ACCEPTED_CANDIDATE3_SHA256,
            )
        self.latest_task_overlay: Optional[dict] = None
        self._running = True

        # Rolling window history for FPS and latency stats (60 frames)
        self._window_size = 60
        self._capture_latencies: Deque[float] = collections.deque(maxlen=self._window_size)
        self._queue_wait_latencies: Deque[float] = collections.deque(maxlen=self._window_size)
        self._infer_latencies: Deque[float] = collections.deque(maxlen=self._window_size)
        self._total_latencies: Deque[float] = collections.deque(maxlen=self._window_size)
        self._pipeline_latencies: Deque[float] = collections.deque(maxlen=self._window_size)
        self._loop_latencies: Deque[float] = collections.deque(maxlen=self._window_size)
        self._frame_times: Deque[float] = collections.deque(maxlen=self._window_size)
        self._processed_count = 0

    @property
    def frames_processed(self) -> int:
        """Total frames processed by this worker."""
        return self._processed_count

    def stop(self) -> None:
        """Signal worker thread to stop."""
        self._running = False

    def run(self) -> None:
        """Continuous pipeline loop consuming frames, extracting landmarks, and dispatching actions."""
        logger.info("PipelineWorker thread started")
        while self._running:
            try:
                # Wait for next frame (short timeout so stop event is responsive)
                frame_packet = self.frame_queue.get(timeout=0.2)
            except TimeoutError:
                continue
            except Exception as e:
                logger.error(f"Error fetching from frame queue: {e}")
                continue

            try:
                t_loop_start_ns = time.perf_counter_ns()
                now = t_loop_start_ns / 1e9
                self._frame_times.append(now)
                self._processed_count += 1

                # Progress reporting and target frame tracking
                now_mono = time.monotonic()
                if self.target_frames is not None and self.target_frames > 0:
                    if (self._processed_count - self._last_progress_log_frame >= 1000) or (now_mono - self._last_progress_log_time >= 5.0):
                        pct = (self._processed_count / self.target_frames) * 100.0
                        elapsed_s = max(0.001, now_mono - self._start_monotonic)
                        rolling_fps = self._processed_count / elapsed_s
                        rem_frames = max(0, self.target_frames - self._processed_count)
                        rem_min = (rem_frames / rolling_fps) / 60.0 if rolling_fps > 0 else 0.0
                        logger.info(
                            f"[RECORDING PROGRESS] Frame {self._processed_count:,} / {self.target_frames:,} ({pct:.1f}%) | "
                            f"Processed FPS: {rolling_fps:.1f} | Est. remaining: {rem_min:.1f} min"
                        )
                        self._last_progress_log_frame = self._processed_count
                        self._last_progress_log_time = now_mono

                    if self._processed_count >= self.target_frames and not self._target_notified:
                        self._target_notified = True
                        logger.info(
                            f"[TARGET REACHED] Processed {self._processed_count:,} / {self.target_frames:,} frames. Complete!"
                        )
                        self.target_reached.emit(self._processed_count)
                        if self.auto_stop:
                            logger.info("[AUTO-STOP] Auto-stop triggered upon reaching target frames.")
                            self._running = False
                else:
                    if (self._processed_count - self._last_progress_log_frame >= 1000) or (now_mono - self._last_progress_log_time >= 10.0):
                        elapsed_s = max(0.001, now_mono - self._start_monotonic)
                        rolling_fps = self._processed_count / elapsed_s
                        logger.info(
                            f"[RECORDING PROGRESS] Frame {self._processed_count:,} | Processed FPS: {rolling_fps:.1f}"
                        )
                        self._last_progress_log_frame = self._processed_count
                        self._last_progress_log_time = now_mono

                # 1. Run landmark detection
                landmark_packet = self.detector.detect(frame_packet)

                # 2. Process actions through dispatcher (which updates monotonic tracking state machine)
                action_event: Optional[ActionEvent] = None
                task_info = None
                task_overlay = None
                if self.dispatcher is not None:
                    action_event = self.dispatcher.process_frame(landmark_packet)
                    if self.task_runner is not None:
                        is_pinch_trans = action_event.pinch_event in (
                            PinchEvent.PINCH_DOWN,
                            PinchEvent.PINCH_HOLD,
                            PinchEvent.PINCH_UP,
                        )
                        if self.task_runner._started or (
                            self.coordinator.state == ControlState.ACTIVE_CONTROL
                            and landmark_packet.has_hand
                        ):
                            is_open_hand = not getattr(
                                self.dispatcher.pinch_detector, "in_rejected_3d_dip", False
                            )
                            task_info, task_overlay = self.task_runner.step(
                                timestamp_s=action_event.timestamp_ns / 1e9,
                                cursor_pos=action_event.cursor_pos,
                                has_hand=landmark_packet.has_hand,
                                gesture_name=action_event.gesture_name,
                                action_dispatched=action_event.action_dispatched,
                                is_pinch_transition=is_pinch_trans,
                                is_open_hand=is_open_hand,
                            )
                        elif self.task_runner.current_trial is not None:
                            tr0 = self.task_runner.current_trial
                            wait_hint = (
                                "PRESENT HAND TO START"
                                if self.coordinator.state == ControlState.ACTIVE_CONTROL
                                else "ARM CONTROL TO START"
                            )
                            task_overlay = {
                                "task_name": f"{tr0.task_name} ({wait_hint})",
                                "trial_id": tr0.trial_id,
                                "trial_progress": f"1/{len(self.task_runner.trials)}",
                                "target_pos": tr0.target_pos,
                                "target_width_px": tr0.target_width_px,
                                "screen_size": self.task_runner.screen_size,
                                "remaining_s": tr0.duration_limit_s,
                                "intended_action": tr0.intended_action,
                            }
                        if task_overlay is not None and self.dispatcher is not None and getattr(self.dispatcher, "mapper", None) is not None:
                            mapper = self.dispatcher.mapper
                            task_overlay["active_margin_x"] = mapper.active_margin_x
                            task_overlay["active_margin_y"] = mapper.active_margin_y
                            task_overlay["mirror_x"] = mapper.mirror_x
                            task_overlay["mirror_y"] = mapper.mirror_y
                            task_overlay["calibration_scale_x"] = mapper.calibration_scale_x
                            task_overlay["calibration_scale_y"] = mapper.calibration_scale_y
                            task_overlay["calibration_offset_x"] = mapper.calibration_offset_x
                            task_overlay["calibration_offset_y"] = mapper.calibration_offset_y
                            task_overlay["precision_gain_enabled"] = mapper.precision_gain_enabled
                            task_overlay["render_in_viewport"] = True
                            task_overlay["rendered_by_window_layer"] = True
                        self.latest_task_overlay = task_overlay

                    shadow_telemetry: Optional[Dict[str, Any]] = None
                    if self.shadow_engine is not None and action_event is not None:
                        cursor_pt = (
                            (float(action_event.cursor_pos[0]), float(action_event.cursor_pos[1]))
                            if landmark_packet.has_hand
                            else None
                        )
                        existing_feats = None
                        if self.dispatcher is not None and getattr(self.dispatcher, "intent_classifier", None) is not None:
                            existing_feats = getattr(self.dispatcher.intent_classifier.feature_extractor, "last_features", None)
                        shadow_res = self.shadow_engine.process_frame(
                            timestamp_s=action_event.timestamp_ns / 1e9,
                            cursor_pos=cursor_pt,
                            pinch_distance=action_event.pinch_distance,
                            has_hand=landmark_packet.has_hand,
                            existing_features=existing_feats,
                        )
                        shadow_telemetry = shadow_res.to_dict()

                    t_loop_end_ns = time.perf_counter_ns()
                    loop_ms = (t_loop_end_ns - t_loop_start_ns) / 1_000_000.0
                    if self.recorder is not None:
                        self.recorder.record_frame(
                            landmark_packet,
                            action_event,
                            loop_ms=loop_ms,
                            task_info=task_info,
                            shadow_intent=shadow_telemetry,
                        )
                else:
                    # If dispatcher is not attached, maintain coordinator tracking state directly
                    self.coordinator.update_tracking(has_hand=landmark_packet.has_hand)
                    t_loop_end_ns = time.perf_counter_ns()
                    loop_ms = (t_loop_end_ns - t_loop_start_ns) / 1_000_000.0

                # 3. Calculate latency metrics
                q_wait_ms = landmark_packet.queue_wait_ms
                pipeline_ms = (
                    (action_event.timestamp_ns - landmark_packet.t_capture_end_ns) / 1_000_000.0
                    if action_event is not None and action_event.timestamp_ns >= landmark_packet.t_capture_end_ns
                    else landmark_packet.total_latency_ms
                )
                self._capture_latencies.append(landmark_packet.capture_latency_ms)
                self._queue_wait_latencies.append(q_wait_ms)
                self._infer_latencies.append(landmark_packet.inference_latency_ms)
                self._total_latencies.append(landmark_packet.total_latency_ms)
                self._pipeline_latencies.append(pipeline_ms)
                self._loop_latencies.append(loop_ms)

                # Rolling FPS
                fps = 0.0
                if len(self._frame_times) >= 2:
                    time_span = self._frame_times[-1] - self._frame_times[0]
                    if time_span > 0:
                        fps = (len(self._frame_times) - 1) / time_span

                # Update rolling percentiles every 5 frames to avoid heavy NumPy allocations on every frame
                if self._processed_count % 5 == 0 or not hasattr(self, "_cached_metrics"):
                    self._cached_metrics = LatencyMetrics(
                        fps=fps,
                        capture_median_ms=float(np.median(self._capture_latencies)) if self._capture_latencies else 0.0,
                        capture_p95_ms=float(np.percentile(self._capture_latencies, 95)) if self._capture_latencies else 0.0,
                        queue_wait_median_ms=float(np.median(self._queue_wait_latencies)) if self._queue_wait_latencies else 0.0,
                        queue_wait_p95_ms=float(np.percentile(self._queue_wait_latencies, 95)) if self._queue_wait_latencies else 0.0,
                        inference_median_ms=float(np.median(self._infer_latencies)) if self._infer_latencies else 0.0,
                        inference_p95_ms=float(np.percentile(self._infer_latencies, 95)) if self._infer_latencies else 0.0,
                        total_median_ms=float(np.median(self._total_latencies)) if self._total_latencies else 0.0,
                        total_p95_ms=float(np.percentile(self._total_latencies, 95)) if self._total_latencies else 0.0,
                        pipeline_median_ms=float(np.median(self._pipeline_latencies)) if self._pipeline_latencies else 0.0,
                        pipeline_p95_ms=float(np.percentile(self._pipeline_latencies, 95)) if self._pipeline_latencies else 0.0,
                        loop_median_ms=float(np.median(self._loop_latencies)) if self._loop_latencies else 0.0,
                        loop_p95_ms=float(np.percentile(self._loop_latencies, 95)) if self._loop_latencies else 0.0,
                        frames_processed=self._processed_count,
                        frames_dropped=self.frame_queue.dropped_count,
                    )
                else:
                    self._cached_metrics.fps = fps
                    self._cached_metrics.frames_processed = self._processed_count
                    self._cached_metrics.frames_dropped = self.frame_queue.dropped_count

                metrics = self._cached_metrics

                # 5. Render visualization overlay with 21 landmarks, active region, and gesture HUD
                margin_x = self.dispatcher.mapper.active_margin_x if self.dispatcher else 0.15
                margin_y = self.dispatcher.mapper.active_margin_y if self.dispatcher else 0.15
                annotated_image = draw_landmarks_on_image(
                    landmark_packet.image,
                    landmark_packet.hands,
                    margin_x=margin_x,
                    margin_y=margin_y,
                )
                annotated_image = draw_telemetry_hud(
                    annotated_image,
                    metrics=metrics,
                    control_state=self.coordinator.state,
                    packet=landmark_packet,
                    action_event=action_event,
                    preset_name=self.preset_name,
                    debug_mode=self.debug_mode,
                    task_overlay=task_overlay,
                )

                # 6. Emit to UI thread
                self.frame_ready.emit(annotated_image, landmark_packet, metrics, action_event)
            except Exception as e:
                logger.exception(f"Unhandled error in pipeline frame processing: {e}")
                self.coordinator.handle_pipeline_exception(e)
                if self.recorder is not None:
                    self.recorder.record_error("pipeline_worker", str(e))
                self.error_occurred.emit(str(e))

        logger.info("PipelineWorker thread terminated")


class MainWindow(QMainWindow):
    """Main application window for AirControl AI."""

    estop_signal = Signal()

    def __init__(
        self,
        config: Optional[AppConfig] = None,
        action_backend: Optional[ActionBackend] = None,
        task_mode: Optional[str] = None,
        task_seed: int = 42,
        session_tag: Optional[str] = None,
        output_path: Optional[Path] = None,
        multi_attempt: bool = False,
        calibration_file: Optional[Path] = None,
        validation_stage: Optional[str] = None,
        target_frames: Optional[int] = None,
        auto_stop: bool = False,
    ) -> None:
        super().__init__()
        self.config = config or AppConfig()
        self.task_mode = task_mode
        self.task_seed = task_seed
        self.session_tag = session_tag
        self.output_path = output_path
        self.multi_attempt = bool(multi_attempt)
        self.calibration_file = calibration_file
        self.validation_stage = validation_stage
        self.target_frames = target_frames
        self.auto_stop = bool(auto_stop)
        self.setWindowTitle(f"AirControl AI — Touchless Air-Mouse (Milestone 4: {self.config.preset})")
        self.resize(1100, 740)
        self.setMinimumSize(800, 560)
        self._apply_dark_theme()
        self._is_shut_down: bool = False
        self._camera_metadata_synced: bool = False

        # Core components
        self.frame_queue: DropOldestQueue[FramePacket] = DropOldestQueue(
            maxsize=getattr(self.config.camera, "queue_size", 2)
        )

        # Select backend: force MockActionBackend in tests or non-windows; WindowsActionBackend otherwise
        if action_backend is not None:
            self.action_backend: ActionBackend = action_backend
        elif os.environ.get("AIRCONTROL_MOCK_BACKEND") == "1" or os.environ.get("QT_QPA_PLATFORM") == "offscreen" or sys.platform != "win32":
            self.action_backend = MockActionBackend()
        else:
            self.action_backend = WindowsActionBackend()

        self.coordinator = ControlCoordinator(
            backend=self.action_backend,
            initial_state=ControlState.DISABLED,
            grace_period_s=self.config.safety.tracking_loss_grace_ms / 1000.0,
            reacquisition_hold_s=self.config.safety.reacquisition_open_ms / 1000.0,
        )
        self.detector = HandLandmarkDetector(self.config.tracking)

        # Milestone 2.1 components: Multi-monitor virtual coordinate mapping, gestures, dispatcher, recorder
        screen_bounds = self.action_backend.get_screen_bounds()
        self.mapper = CoordinateMapper(
            screen_size=(screen_bounds[2], screen_bounds[3]),
            screen_origin=(screen_bounds[0], screen_bounds[1]),
            anchor=self.config.mapping.anchor,
            active_margin_x=self.config.mapping.active_margin_x,
            active_margin_y=self.config.mapping.active_margin_y,
            mirror_x=self.config.mapping.mirror_x,
            mirror_y=self.config.mapping.mirror_y,
            precision_gain_enabled=self.config.mapping.precision_gain_enabled,
            fine_speed_threshold_px_s=self.config.mapping.fine_speed_threshold_px_s,
            fine_gain=self.config.mapping.fine_gain,
            ballistic_gain=self.config.mapping.ballistic_gain,
            calibration_offset_x=self.config.mapping.calibration_offset_x,
            calibration_offset_y=self.config.mapping.calibration_offset_y,
            calibration_scale_x=self.config.mapping.calibration_scale_x,
            calibration_scale_y=self.config.mapping.calibration_scale_y,
        )
        self.pinch_detector = PinchDetector(
            press_threshold=self.config.gesture.press_threshold,
            release_threshold=self.config.gesture.release_threshold,
            hysteresis_enabled=self.config.gesture.hysteresis_enabled,
            rearm_enabled=self.config.gesture.rearm_enabled,
        )
        self.scroll_detector = ScrollDetector(
            threshold=self.config.gesture.scroll_threshold,
        )
        # Milestone 3: Filter instantiation matching active preset
        self.filter: Optional[OneEuroFilter2D] = None
        if self.config.filters.filter_type == "one_euro":
            self.filter = OneEuroFilter2D(
                fc_min=self.config.filters.fc_min,
                beta=self.config.filters.beta,
                d_cutoff=self.config.filters.d_cutoff,
                max_gap_s=self.config.filters.max_gap_s,
                pinch_stabilization=self.config.filters.pinch_stabilization,
            )
        elif self.config.filters.filter_type == "fixed":
            self.filter = FixedLowPassFilter2D(
                cutoff_hz=self.config.filters.fc_min,
                max_gap_s=self.config.filters.max_gap_s,
            )

        self.intent_classifier: Optional[RuleBasedIntentClassifier] = (
            RuleBasedIntentClassifier(config=self.config.intent)
            if self.config.intent.enabled
            else None
        )
        self.dwell_detector: Optional[DwellDetector] = (
            DwellDetector(config=self.config.dwell)
            if self.config.dwell.enabled
            else None
        )

        is_frozen_m3 = self.config.preset in (
            "baseline_raw",
            "m2_default",
            "m3_fixed",
            "m3_one_euro",
            "m3_pinch_aware",
        )
        self.dispatcher = ActionDispatcher(
            backend=self.action_backend,
            coordinator=self.coordinator,
            mapper=self.mapper,
            pinch_detector=self.pinch_detector,
            scroll_detector=self.scroll_detector,
            filter=self.filter,
            latch_enabled=self.config.gesture.latch_enabled,
            latch_radius_px=self.config.gesture.latch_radius_px,
            latch_timeout_s=self.config.gesture.latch_timeout_s,
            intent_classifier=self.intent_classifier,
            dwell_detector=self.dwell_detector,
            pinch_lock_enabled=self.config.gesture.pinch_lock_enabled,
            pinch_lock_history_s=self.config.gesture.pinch_lock_history_s,
            pinch_lock_radius_px=self.config.gesture.pinch_lock_radius_px,
            pinch_lock_timeout_s=self.config.gesture.pinch_lock_timeout_s,
            pre_pinch_stabilization_max_speed_px_s=None if is_frozen_m3 else 700.0,
            pinch_precedence_over_scroll=not is_frozen_m3,
        )

        # Milestone 4.4.3 & 4.4.3.2: Apply optional reachability calibration file to mapper AND config before recorder starts
        if self.calibration_file and Path(self.calibration_file).is_file():
            import json
            from aircontrol.evaluation.calibration import apply_calibration_to_mapper
            try:
                calib_dict = json.loads(Path(self.calibration_file).read_text(encoding="utf-8"))
                allow_part = getattr(self.config.mapping, "allow_partial_calibration", False)
                applied = apply_calibration_to_mapper(self.mapper, calib_dict, app_config=self.config, allow_partial=allow_part)
                if applied:
                    self.config.mapping.calibration_file = str(self.calibration_file)
                    logger.info("Successfully applied reachability calibration from %s", self.calibration_file)
                else:
                    logger.warning("Failed to apply calibration from %s: %s", self.calibration_file, self.mapper.calibration_invalidation_reason)
            except Exception as e:
                logger.error("Error loading calibration file %s: %s", self.calibration_file, e)

        self.recorder = SessionRecorder(
            config=self.config,
            file_path=self.output_path,
            actual_fourcc=self.config.camera.fourcc,
            session_tag=self.session_tag,
            task_mode=self.task_mode,
            task_seed=self.task_seed if self.task_mode else None,
        )
        self.coordinator.register_state_callback(self.recorder.record_state_transition)

        self.task_runner: Optional[InteractionTaskRunner] = None
        if self.task_mode:
            self.task_runner = InteractionTaskRunner(
                task_mode=self.task_mode,
                screen_size=(screen_bounds[2], screen_bounds[3]),
                random_seed=self.task_seed,
                event_sink=self.recorder.record_task_event,
                multi_attempt_enabled=self.multi_attempt,
                validation_stage=self.validation_stage,
            )

        self.capture_thread = VideoCaptureThread(
            config=self.config.camera,
            output_queue=self.frame_queue,
            force_synthetic=(self.config.camera.device_index < 0),
        )

        # Build UI layout
        self._init_ui()
        self._init_shortcuts()

        # Connect thread-safe signal for emergency stop hotkey
        self.estop_signal.connect(self._update_ui_on_estop)

        # Initialize global Win32 hotkey listener (Ctrl+Alt+Shift+Q)
        if sys.platform == "win32" and not (os.environ.get("AIRCONTROL_MOCK_BACKEND") == "1" or os.environ.get("QT_QPA_PLATFORM") == "offscreen"):
            self.hotkey_listener: Optional[GlobalHotkeyListener] = GlobalHotkeyListener(
                on_emergency_stop=self._on_estop_from_hotkey
            )
            self.hotkey_listener.start()
        else:
            self.hotkey_listener = None

        # Start Pipeline Worker with active preset
        shadow_path = getattr(self.config.intent, "shadow_model_path", None)
        shadow_sha = getattr(self.config.intent, "shadow_expected_sha256", None)
        self.worker = PipelineWorker(
            frame_queue=self.frame_queue,
            detector=self.detector,
            coordinator=self.coordinator,
            dispatcher=self.dispatcher,
            recorder=self.recorder,
            preset_name=self.config.preset,
            debug_mode=getattr(self, "debug_mode", False),
            task_runner=self.task_runner,
            shadow_mode=getattr(self.config.intent, "shadow_mode", False),
            shadow_model_path=Path(shadow_path) if shadow_path else None,
            shadow_expected_sha256=shadow_sha,
            target_frames=self.target_frames,
            auto_stop=self.auto_stop,
        )
        self.worker.frame_ready.connect(self._on_frame_ready)
        self.worker.error_occurred.connect(self._on_pipeline_error)
        if self.auto_stop:
            self.worker.target_reached.connect(self._on_target_reached)

        # Start background threads
        self.capture_thread.start()
        self.worker.start()

    def _apply_dark_theme(self) -> None:
        """Apply modern dark CSS stylesheet."""
        self.setStyleSheet(
            """
            QMainWindow {
                background-color: #101012;
            }
            QWidget {
                color: #e0e0e0;
                font-family: 'Segoe UI', -apple-system, sans-serif;
            }
            QComboBox {
                background-color: #1e1e24;
                border: 1px solid #32323a;
                border-radius: 4px;
                padding: 4px 10px;
                color: #ffffff;
                min-width: 130px;
            }
            QComboBox::drop-down {
                border: none;
            }
            QPushButton {
                background-color: #24242c;
                border: 1px solid #3a3a44;
                border-radius: 4px;
                padding: 6px 14px;
                color: #ffffff;
                font-weight: 500;
            }
            QPushButton:hover {
                background-color: #32323e;
            }
            QPushButton:pressed {
                background-color: #1a1a20;
            }
            QStatusBar {
                background-color: #0d0d0f;
                color: #888899;
                border-top: 1px solid #202026;
            }
            """
        )

    def _init_shortcuts(self) -> None:
        """Register window-local keyboard shortcuts for emergency stop."""
        self.shortcut_estop_esc = QShortcut(QKeySequence("Escape"), self)
        self.shortcut_estop_esc.activated.connect(self._on_estop_clicked)

    def _init_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(10)

        # 1. Top Control Bar (Camera selection & actions)
        top_bar = QHBoxLayout()
        top_bar.setSpacing(10)

        cam_label = QLabel("Camera Device:")
        cam_label.setStyleSheet("font-weight: bold; color: #a0a0b0;")
        top_bar.addWidget(cam_label)

        self.cam_combo = QComboBox()
        self._populate_cameras()
        self.cam_combo.currentIndexChanged.connect(self._on_camera_changed)
        top_bar.addWidget(self.cam_combo)

        self.btn_refresh_cams = QPushButton("Refresh Devices")
        self.btn_refresh_cams.clicked.connect(self._populate_cameras)
        top_bar.addWidget(self.btn_refresh_cams)

        self.btn_reconnect_cam = QPushButton("Reconnect Camera")
        self.btn_reconnect_cam.setToolTip("Reconnect or restart the selected camera device")
        self.btn_reconnect_cam.clicked.connect(self._on_reconnect_camera_clicked)
        top_bar.addWidget(self.btn_reconnect_cam)

        top_bar.addSpacing(20)

        # Safe Startup / Arm Toggle
        self.btn_arm = QPushButton("ARM DESKTOP CONTROL")
        self.btn_arm.setStyleSheet(
            "background-color: #2b2b10; color: #ffd600; border: 1px solid #665500; font-weight: bold;"
        )
        self.btn_arm.setToolTip("Click to arm desktop mouse control (Index MCP anchor, pinch-to-click).")
        self.btn_arm.clicked.connect(self._on_arm_clicked)
        top_bar.addWidget(self.btn_arm)

        # Global Emergency Stop
        self.btn_estop = QPushButton("EMERGENCY STOP (Esc / Ctrl+Alt+Shift+Q)")
        self.btn_estop.setStyleSheet(
            "background-color: #4a0000; color: #ff5252; border: 1px solid #b71c1c; font-weight: bold;"
        )
        self.btn_estop.clicked.connect(self._on_estop_clicked)
        top_bar.addWidget(self.btn_estop)

        top_bar.addStretch()
        root_layout.addLayout(top_bar)

        # 2. Main Content Split (Viewport Left, Dashboard Right)
        content_layout = QHBoxLayout()
        content_layout.setSpacing(12)

        self.viewport = VideoViewport(self)
        content_layout.addWidget(self.viewport, stretch=3)

        self.dashboard = MetricsDashboard(self)
        self.dashboard.setFixedWidth(320)
        content_layout.addWidget(self.dashboard, stretch=1)

        root_layout.addLayout(content_layout, stretch=1)

        # Status Bar
        self.statusBar = QStatusBar()
        self.setStatusBar(self.statusBar)
        self.statusBar.showMessage("AirControl AI Initialized - Safe Mode (Control Disabled)")

        # Full-window mouse-transparent task target layer covering both viewport and dashboard panes
        self.task_overlay_layer = TaskTargetOverlayLayer(self)
        self.task_overlay_layer.setGeometry(self.rect())
        self.task_overlay_layer.raise_()

    def resizeEvent(self, event) -> None:
        """Keep full-window task target overlay aligned with MainWindow geometry."""
        super().resizeEvent(event)
        if hasattr(self, "task_overlay_layer") and self.task_overlay_layer is not None:
            self.task_overlay_layer.setGeometry(self.rect())
            self.task_overlay_layer.raise_()

    def _populate_cameras(self) -> None:
        """Scan system cameras and populate dropdown with explicit synthetic option."""
        self.cam_combo.blockSignals(True)
        self.cam_combo.clear()

        exclude = None
        if hasattr(self, "capture_thread") and self.capture_thread.is_connected:
            exclude = self.config.camera.device_index

        cams = list_available_cameras(max_test=4, exclude_index=exclude)
        for idx in cams:
            self.cam_combo.addItem(f"Camera Device {idx}", idx)

        # Always offer explicit synthetic stream for simulation and headless testing
        self.cam_combo.addItem("Simulated Stream (Testing)", -1)

        # Retain currently active device selection if present
        current_idx = self.cam_combo.findData(self.config.camera.device_index)
        if current_idx >= 0:
            self.cam_combo.setCurrentIndex(current_idx)

        self.cam_combo.blockSignals(False)

    def _on_camera_changed(self, index: int) -> None:
        data = self.cam_combo.currentData()
        if data is not None:
            val = int(data)
            self.dispatcher.reset_for_camera_reconnect()
            if val == -1:
                logger.info("User explicitly switched to Simulated Stream mode")
                self.capture_thread.change_camera(-1, force_synthetic=True)
            else:
                logger.info(f"User switched to physical camera device {val}")
                self.capture_thread.change_camera(val, force_synthetic=False)

    def _on_reconnect_camera_clicked(self) -> None:
        """Trigger an explicit camera reconnection / restart."""
        data = self.cam_combo.currentData()
        if data is not None:
            val = int(data)
            logger.info(f"User explicitly requested camera reconnection for device {val}")
            self.statusBar.showMessage(f"Reconnecting camera device {val}...")
            self.dispatcher.reset_for_camera_reconnect()
            if val == -1:
                self.capture_thread.change_camera(-1, force_synthetic=True)
            else:
                self.capture_thread.change_camera(val, force_synthetic=False)

    def _on_arm_clicked(self) -> None:
        """Handle arming desktop control."""
        if self.coordinator.state == ControlState.ACTIVE_CONTROL:
            self.coordinator.disarm_control()
            self.btn_arm.setText("ARM DESKTOP CONTROL")
            self.btn_arm.setStyleSheet(
                "background-color: #2b2b10; color: #ffd600; border: 1px solid #665500; font-weight: bold;"
            )
            self.statusBar.showMessage("Desktop Control DISARMED - Safe Mode Active")
        else:
            if self.coordinator.state == ControlState.EMERGENCY_STOP:
                self.coordinator.reset_emergency_stop()

            success = self.coordinator.arm_control()
            if success:
                self.btn_arm.setText("DISARM CONTROL")
                self.btn_arm.setStyleSheet(
                    "background-color: #0d3810; color: #4caf50; border: 1px solid #1b5e20; font-weight: bold;"
                )
                self.statusBar.showMessage("Desktop Control ARMED - Live Air-Mouse Active (Index MCP Anchor)")

    def _on_estop_from_hotkey(self) -> None:
        """Invoked from background Win32 hotkey thread."""
        logger.warning("Global emergency stop hotkey triggered!")
        # Instant release in background thread
        self.coordinator.emergency_stop(trigger="global_hotkey", reason="Ctrl+Alt+Shift+Q")
        # Notify UI thread
        self.estop_signal.emit()

    def _on_estop_clicked(self) -> None:
        """Handle emergency stop button click or local Escape shortcut."""
        self.coordinator.emergency_stop(trigger="ui_estop_button", reason="Emergency stop button or local Esc pressed")
        self._update_ui_on_estop()

    @Slot()
    def _update_ui_on_estop(self) -> None:
        """Update GUI widgets to reflect emergency stop state."""
        self.btn_arm.setText("ARM DESKTOP CONTROL")
        self.btn_arm.setStyleSheet(
            "background-color: #2b2b10; color: #ffd600; border: 1px solid #665500; font-weight: bold;"
        )
        self.statusBar.setStyleSheet("background-color: #4a0000; color: #ff8888; font-weight: bold;")
        self.statusBar.showMessage("EMERGENCY STOP ENGAGED - All actions halted and mouse buttons released")

    @Slot(int)
    def _on_target_reached(self, count: int) -> None:
        """Handle target frame count reached under auto-stop mode."""
        logger.info(f"Target frames reached ({count:,}) with auto-stop enabled. Gracefully closing application...")
        self.statusBar.showMessage(f"[TARGET REACHED] Processed {count:,} frames. Closing application...")
        self.close()

    @Slot(str)
    def _on_pipeline_error(self, err_text: str) -> None:
        """Slot receiving unhandled errors from background pipeline worker."""
        logger.error(f"Pipeline error reported: {err_text}")
        self.statusBar.setStyleSheet("background-color: #4a0000; color: #ff8888; font-weight: bold;")
        self.statusBar.showMessage(f"Pipeline Error: {err_text}")

    @Slot(object, object, object, object)
    def _on_frame_ready(
        self,
        annotated_image: np.ndarray,
        packet: LandmarkPacket,
        metrics: LatencyMetrics,
        action_event: Optional[ActionEvent],
    ) -> None:
        """Slot receiving processed frames and telemetry from background worker."""
        if not self._camera_metadata_synced:
            cam_settings = self.capture_thread.actual_settings
            if cam_settings:
                self._camera_metadata_synced = True
                self.recorder.update_camera_metadata(
                    actual_fps=cam_settings.get("fps"),
                    actual_fourcc=cam_settings.get("fourcc"),
                    camera_resolution=(
                        int(cam_settings.get("width", self.config.camera.width)),
                        int(cam_settings.get("height", self.config.camera.height)),
                    ),
                )

        # 1. Update video viewport and full-window task target overlay layer
        latest_overlay = getattr(self.worker, "latest_task_overlay", None)
        self.viewport.update_frame(
            annotated_image,
            task_overlay=latest_overlay,
        )
        if hasattr(self, "task_overlay_layer") and self.task_overlay_layer is not None:
            self.task_overlay_layer.setGeometry(self.rect())
            self.task_overlay_layer.raise_()
            self.task_overlay_layer.set_task_overlay(latest_overlay)

        # 2. Update dashboard cards
        self.dashboard.update_metrics(
            packet,
            metrics,
            self.coordinator.state,
            action_event,
            preset_name=self.config.preset,
        )

        # 3. Update status bar with accurate latency labeling and hardware warnings
        cam_err = self.capture_thread.last_error
        if cam_err:
            self.statusBar.setStyleSheet("background-color: #382400; color: #ffcc00;")
            self.statusBar.showMessage(f"Camera Warning: {cam_err} (Click 'Reconnect Camera' to retry)")
        elif self.coordinator.state == ControlState.EMERGENCY_STOP:
            self.statusBar.setStyleSheet("background-color: #4a0000; color: #ff8888; font-weight: bold;")
            gesture_info = f"Preview Gesture: {action_event.gesture_name}" if action_event else "Preview: --"
            self.statusBar.showMessage(f"EMERGENCY STOP ENGAGED (Actions Blocked) | {gesture_info} | Press ARM to Resume")
        else:
            self.statusBar.setStyleSheet("")
            mode_str = "Simulated" if self.capture_thread.is_synthetic else f"Camera #{self.config.camera.device_index}"
            gesture_info = f"Gesture: {action_event.gesture_name}" if action_event else "Gesture: --"
            cursor_info = f"Cursor: {action_event.cursor_pos}" if action_event else ""
            target_info = ""
            if self.target_frames is not None and self.target_frames > 0:
                pct = min(100.0, (metrics.frames_processed / self.target_frames) * 100.0)
                target_info = f" | [RECORDING: {metrics.frames_processed:,} / {self.target_frames:,} ({pct:.1f}%) @ {metrics.fps:.1f} FPS]"
            self.statusBar.showMessage(
                f"Mode: {mode_str} | {gesture_info} {cursor_info} | "
                f"Software Latency: {packet.software_pipeline_latency_ms:.1f}ms (Infer: {packet.inference_latency_ms:.1f}ms) | "
                f"Read Wait: {packet.capture_latency_ms:.1f}ms | Detector: {self.detector.backend_type.upper()}"
                f"{target_info}"
            )

    def update_filter_params(
        self,
        fc_min: Optional[float] = None,
        beta: Optional[float] = None,
        d_cutoff: Optional[float] = None,
    ) -> bool:
        """Safely update filter parameters while control is disarmed (DISABLED)."""
        if self.coordinator.state != ControlState.DISABLED:
            logger.warning("Rejecting filter parameter modification: control must be DISARMED first.")
            return False

        if fc_min is not None and fc_min > 0:
            self.config.filters.fc_min = fc_min
            if self.filter is not None:
                self.filter.fc_min = fc_min
        if beta is not None and beta >= 0:
            self.config.filters.beta = beta
            if self.filter is not None:
                self.filter.beta = beta
        if d_cutoff is not None and d_cutoff > 0:
            self.config.filters.d_cutoff = d_cutoff
            if self.filter is not None:
                self.filter.d_cutoff = d_cutoff

        logger.info(
            f"Filter parameters safely updated while disarmed: fc_min={self.config.filters.fc_min}, "
            f"beta={self.config.filters.beta}, d_cutoff={self.config.filters.d_cutoff}"
        )
        return True

    def shutdown(self) -> None:
        """Deterministic, idempotent shutdown ordering for all threads and resources."""
        if getattr(self, "_is_shut_down", False):
            return
        self._is_shut_down = True
        logger.info("Initiating deterministic shutdown...")

        # 1. Immediately disarm coordinator, reset pending gesture/dwell timers, and release all held mouse buttons
        try:
            if hasattr(self, "coordinator") and self.coordinator is not None:
                self.coordinator.disarm_control(trigger="shutdown", reason="application_shutdown")
            if hasattr(self, "dispatcher") and self.dispatcher is not None:
                self.dispatcher.reset_for_camera_reconnect()
            if hasattr(self, "action_backend") and self.action_backend is not None:
                self.action_backend.release_all()
        except Exception as e:
            logger.warning(f"Error during input disarm in shutdown: {e}")

        # 2. Stop new work submissions: signal capture thread and worker to stop
        try:
            if hasattr(self, "capture_thread") and self.capture_thread is not None:
                self.capture_thread.stop()
            if hasattr(self, "worker") and self.worker is not None:
                self.worker.stop()
        except Exception as e:
            logger.warning(f"Error signaling thread stop in shutdown: {e}")

        # 3. Wait for worker thread to finish processing current frame before touching detector
        try:
            if hasattr(self, "worker") and self.worker is not None:
                if self.worker.isRunning():
                    if not self.worker.wait(2000):
                        logger.warning("PipelineWorker did not finish within 2.0s; terminating...")
                        self.worker.terminate()
                        self.worker.wait(500)
        except Exception as e:
            logger.warning(f"Error stopping PipelineWorker in shutdown: {e}")

        # 4. Wait for capture thread to release camera and join
        try:
            if hasattr(self, "capture_thread") and self.capture_thread is not None:
                self.capture_thread.join(timeout=2.0)
        except Exception as e:
            logger.warning(f"Error waiting for capture thread in shutdown: {e}")

        # 5. Now that worker is fully stopped, safely close detector
        try:
            if hasattr(self, "detector") and self.detector is not None:
                self.detector.close()
        except Exception as e:
            logger.warning(f"Error closing detector in shutdown: {e}")

        # 6. Terminate global hotkey listener
        try:
            if hasattr(self, "hotkey_listener") and self.hotkey_listener is not None:
                self.hotkey_listener.stop()
                self.hotkey_listener.join(timeout=1.0)
                self.hotkey_listener = None
        except Exception as e:
            logger.warning(f"Error stopping hotkey listener in shutdown: {e}")

        # 7. Flush and close session recorder
        try:
            if hasattr(self, "recorder") and self.recorder is not None:
                self.recorder.close()
        except Exception as e:
            logger.warning(f"Error closing recorder in shutdown: {e}")

        # 8. Final safety release of all mouse buttons
        try:
            if hasattr(self, "action_backend") and self.action_backend is not None:
                self.action_backend.release_all()
        except Exception:
            pass

        logger.info("Deterministic shutdown completed successfully.")

    def closeEvent(self, event) -> None:
        """Handle window close event with deterministic cleanup."""
        self.shutdown()
        event.accept()
