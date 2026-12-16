"""Real-time metrics, DirectShow exposure diagnostics, calibration, and Canary safety dashboard."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from aircontrol.core.types import ControlState, LandmarkPacket, LatencyMetrics


class MetricCard(QFrame):
    """Sub-widget card displaying a single performance metric."""

    def __init__(self, title: str, unit: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            """
            QFrame {
                background-color: #1a1a1e;
                border: 1px solid #2e2e36;
                border-radius: 6px;
                padding: 5px;
            }
            """
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 5, 6, 5)
        layout.setSpacing(2)

        self.title_label = QLabel(title.upper())
        self.title_label.setStyleSheet("color: #8e8e99; font-size: 10px; font-weight: bold;")
        layout.addWidget(self.title_label)

        val_layout = QHBoxLayout()
        self.value_label = QLabel("--")
        self.value_label.setStyleSheet("color: #ffffff; font-size: 18px; font-weight: bold;")
        val_layout.addWidget(self.value_label)

        if unit:
            self.unit_label = QLabel(unit)
            self.unit_label.setStyleSheet("color: #a0a0aa; font-size: 10px;")
            self.unit_label.setAlignment(Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft)
            val_layout.addWidget(self.unit_label)

        val_layout.addStretch()
        layout.addLayout(val_layout)

    def set_value(self, value_text: str, color: Optional[str] = None) -> None:
        self.value_label.setText(value_text)
        if color:
            self.value_label.setStyleSheet(f"color: {color}; font-size: 18px; font-weight: bold;")


class MetricsDashboard(QWidget):
    """Dashboard displaying Capture vs. Processed FPS, auto-exposure warning, Canary status, and safety telemetry."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background-color: #141416;")

        self._veto_click_count: int = 0
        self._static_hover_remapped_count: int = 0
        self._exposure_warning_active: bool = False
        self._detector_warning_active: bool = False
        self._input_warning_active: bool = False
        self._is_paused: bool = False

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background-color: #141416; border: none; }")
        outer_layout.addWidget(scroll)

        body = QWidget()
        body.setStyleSheet("background-color: #141416;")
        scroll.setWidget(body)

        layout = QVBoxLayout(body)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # 1. Safety State Banner
        self.state_banner = QLabel("SAFETY STATE: DISABLED (PREVIEW ONLY)")
        self.state_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state_banner.setWordWrap(True)
        self.state_banner.setStyleSheet(
            """
            background-color: #382400;
            color: #ffaa00;
            font-size: 12px;
            font-weight: bold;
            padding: 6px;
            border: 1px solid #774e00;
            border-radius: 4px;
            """
        )
        layout.addWidget(self.state_banner)

        # 2. DirectShow Auto-Exposure Warning Badge (shown when capture_fps < 25 while infer_ms < 25)
        self.exposure_warning_badge = QLabel("")
        self.exposure_warning_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.exposure_warning_badge.setWordWrap(True)
        self.exposure_warning_badge.setStyleSheet(
            """
            background-color: #4a2300;
            color: #ffca28;
            font-size: 11px;
            font-weight: bold;
            padding: 6px;
            border: 1px solid #ff8f00;
            border-radius: 4px;
            """
        )
        self.exposure_warning_badge.setVisible(False)
        layout.addWidget(self.exposure_warning_badge)

        # 2b. Detector Fail-Closed Warning Badge (shown when MediaPipe is unavailable on a real camera)
        self.detector_warning_badge = QLabel("")
        self.detector_warning_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detector_warning_badge.setWordWrap(True)
        self.detector_warning_badge.setStyleSheet(
            """
            background-color: #4a0d0d;
            color: #ff8a80;
            font-size: 11px;
            font-weight: bold;
            padding: 6px;
            border: 1px solid #d32f2f;
            border-radius: 4px;
            """
        )
        self.detector_warning_badge.setVisible(False)
        layout.addWidget(self.detector_warning_badge)

        # 2c. OS Input Injection Warning Badge (shown when Win32 SendInput / SetCursorPos fails)
        self.input_warning_badge = QLabel("")
        self.input_warning_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.input_warning_badge.setWordWrap(True)
        self.input_warning_badge.setStyleSheet(
            """
            background-color: #4a0d0d;
            color: #ffab91;
            font-size: 11px;
            font-weight: bold;
            padding: 6px;
            border: 1px solid #e64a19;
            border-radius: 4px;
            """
        )
        self.input_warning_badge.setVisible(False)
        layout.addWidget(self.input_warning_badge)

        # 3. Calibration Health Badge
        self.calibration_badge = QLabel("Calibration: DEFAULT (Uncalibrated)")
        self.calibration_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.calibration_badge.setWordWrap(True)
        self.calibration_badge.setStyleSheet(
            """
            background-color: #1c1c22;
            color: #9e9eb0;
            font-size: 11px;
            font-weight: bold;
            padding: 5px;
            border: 1px solid #2e2e36;
            border-radius: 4px;
            """
        )
        layout.addWidget(self.calibration_badge)

        # 4. Performance Grid: Separate Capture FPS vs. Processed FPS + Latency Breakdown
        grid = QGridLayout()
        grid.setSpacing(6)

        self.card_capture_fps = MetricCard("Capture FPS", "fps")
        self.card_fps = MetricCard("Processed FPS", "fps")
        self.card_infer_lat = MetricCard("Inference Latency", "ms")
        self.card_total_lat = MetricCard("Software Latency", "ms")
        self.card_cap_lat = MetricCard("Frame Read Wait", "ms")
        self.card_infer_fps = MetricCard("Infer Capacity", "fps")

        grid.addWidget(self.card_capture_fps, 0, 0)
        grid.addWidget(self.card_fps, 0, 1)
        grid.addWidget(self.card_infer_lat, 1, 0)
        grid.addWidget(self.card_infer_fps, 1, 1)
        grid.addWidget(self.card_total_lat, 2, 0)
        grid.addWidget(self.card_cap_lat, 2, 1)

        layout.addLayout(grid)

        # 5. Canary Arbiter Status Panel
        self.canary_frame = QFrame()
        self.canary_frame.setStyleSheet(
            "background-color: #1a1a1e; border: 1px solid #2e2e36; border-radius: 6px; padding: 6px;"
        )
        c_layout = QVBoxLayout(self.canary_frame)
        c_layout.setContentsMargins(6, 6, 6, 6)
        c_layout.setSpacing(4)

        c_title = QLabel("CANARY ARBITER STATUS")
        c_title.setStyleSheet("color: #8e8e99; font-size: 10px; font-weight: bold;")
        c_layout.addWidget(c_title)

        self.intent_mode_badge = QLabel("MODE: RULE")
        self.intent_mode_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.intent_mode_badge.setStyleSheet(
            "background-color: #1c2430; color: #90caf9; font-size: 11px; font-weight: bold; "
            "padding: 4px; border: 1px solid #30475e; border-radius: 4px;"
        )
        c_layout.addWidget(self.intent_mode_badge)

        self.veto_count_label = QLabel("VETO_CLICK Count: 0")
        self.veto_count_label.setStyleSheet("color: #e0e0e0; font-size: 12px;")
        c_layout.addWidget(self.veto_count_label)

        self.remap_count_label = QLabel("Static Hover Remapped: 0")
        self.remap_count_label.setStyleSheet("color: #b0bec5; font-size: 12px;")
        c_layout.addWidget(self.remap_count_label)

        self.fallback_status_label = QLabel("Arbiter: INACTIVE (Rule Baseline)")
        self.fallback_status_label.setWordWrap(True)
        self.fallback_status_label.setStyleSheet("color: #9e9eb0; font-size: 11px; font-weight: bold;")
        c_layout.addWidget(self.fallback_status_label)

        layout.addWidget(self.canary_frame)

        # 6. Hand Tracking Details Card
        self.hand_info_frame = QFrame()
        self.hand_info_frame.setStyleSheet(
            "background-color: #1a1a1e; border: 1px solid #2e2e36; border-radius: 6px; padding: 6px;"
        )
        h_layout = QVBoxLayout(self.hand_info_frame)
        h_layout.setContentsMargins(6, 6, 6, 6)
        h_layout.setSpacing(3)

        h_title = QLabel("HAND TRACKING STATUS")
        h_title.setStyleSheet("color: #8e8e99; font-size: 10px; font-weight: bold;")
        h_layout.addWidget(h_title)

        self.hand_status_label = QLabel("No hand detected")
        self.hand_status_label.setStyleSheet("color: #e0e0e0; font-size: 12px;")
        h_layout.addWidget(self.hand_status_label)

        self.palm_scale_label = QLabel("Palm Scale: --")
        self.palm_scale_label.setStyleSheet("color: #a0a0aa; font-size: 11px;")
        h_layout.addWidget(self.palm_scale_label)

        layout.addWidget(self.hand_info_frame)

        # 7. Gesture & Control Details Card
        self.gesture_frame = QFrame()
        self.gesture_frame.setStyleSheet(
            "background-color: #1a1a1e; border: 1px solid #2e2e36; border-radius: 6px; padding: 6px;"
        )
        g_layout = QVBoxLayout(self.gesture_frame)
        g_layout.setContentsMargins(6, 6, 6, 6)
        g_layout.setSpacing(3)

        g_title = QLabel("GESTURE & DESKTOP ACTION")
        g_title.setStyleSheet("color: #8e8e99; font-size: 10px; font-weight: bold;")
        g_layout.addWidget(g_title)

        self.gesture_label = QLabel("Gesture: NONE")
        self.gesture_label.setStyleSheet("color: #4fc3f7; font-size: 12px; font-weight: bold;")
        g_layout.addWidget(self.gesture_label)

        self.cursor_label = QLabel("Cursor: (0, 0)")
        self.cursor_label.setStyleSheet("color: #a0a0aa; font-size: 11px;")
        g_layout.addWidget(self.cursor_label)

        self.pinch_label = QLabel("Pinch Distance: --")
        self.pinch_label.setStyleSheet("color: #a0a0aa; font-size: 11px;")
        g_layout.addWidget(self.pinch_label)

        self.filter_status_label = QLabel("Filter: NONE (Raw)")
        self.filter_status_label.setStyleSheet("color: #b0bec5; font-size: 11px;")
        g_layout.addWidget(self.filter_status_label)

        self.intent_status_label = QLabel("Intent: --")
        self.intent_status_label.setStyleSheet("color: #ce93d8; font-size: 11px; font-weight: bold;")
        g_layout.addWidget(self.intent_status_label)

        self.dispatch_status_label = QLabel("Dispatch: DISABLED (Preview Only)")
        self.dispatch_status_label.setStyleSheet("color: #888899; font-size: 11px; font-weight: bold;")
        g_layout.addWidget(self.dispatch_status_label)

        layout.addWidget(self.gesture_frame)
        layout.addStretch()

    @property
    def exposure_warning_active(self) -> bool:
        """True when DirectShow auto-exposure slowdown warning badge is active."""
        return self._exposure_warning_active

    @property
    def detector_warning_active(self) -> bool:
        """True when real-camera fail-closed detector error banner is active."""
        return self._detector_warning_active

    @property
    def input_warning_active(self) -> bool:
        """True when Win32 OS input injection failure warning badge is active."""
        return self._input_warning_active

    def set_detector_status(
        self,
        backend_type: str,
        init_error: Optional[str] = None,
        is_synthetic_camera: bool = False,
    ) -> None:
        """Surface fail-closed warning if real-hand MediaPipe detector fell back to mock on a physical camera."""
        if backend_type == "mock" and not is_synthetic_camera:
            detail = init_error or "models/hand_landmarker.task missing or MediaPipe unavailable"
            self._detector_warning_active = True
            self.detector_warning_badge.setText(
                f"HAND TRACKER UNAVAILABLE (FAIL-CLOSED): {detail} — Live OS control blocked."
            )
            self.detector_warning_badge.setVisible(True)
        else:
            self._detector_warning_active = False
            self.detector_warning_badge.setText("")
            self.detector_warning_badge.setVisible(False)

    def set_input_error(self, error_message: Optional[str]) -> None:
        """Surface or clear Win32 SendInput / SetCursorPos error warnings in the HUD."""
        cleaned = (error_message or "").strip()
        if cleaned:
            self._input_warning_active = True
            self.input_warning_badge.setText(f"OS INPUT ERROR: {cleaned}")
            self.input_warning_badge.setVisible(True)
        else:
            self._input_warning_active = False
            self.input_warning_badge.setText("")
            self.input_warning_badge.setVisible(False)

    @property
    def veto_click_count(self) -> int:
        return self._veto_click_count

    @property
    def static_hover_remapped_count(self) -> int:
        return self._static_hover_remapped_count

    def reset_canary_counters(self) -> None:
        """Reset live cumulative VETO_CLICK and static_hover_remapped counters."""
        self._veto_click_count = 0
        self._static_hover_remapped_count = 0
        self.veto_count_label.setText("VETO_CLICK Count: 0")
        self.remap_count_label.setText("Static Hover Remapped: 0")

    def set_calibration_status(
        self,
        calibration_valid: bool,
        calibration_file: Optional[str] = None,
        invalidation_reason: Optional[str] = None,
    ) -> None:
        """Update the Calibration Health badge."""
        if calibration_valid:
            name = Path(calibration_file).name if calibration_file else "Active Profile"
            self.calibration_badge.setText(f"Calibration: LOADED ({name})")
            self.calibration_badge.setStyleSheet(
                "background-color: #103316; color: #66bb6a; font-size: 11px; font-weight: bold; "
                "padding: 5px; border: 1px solid #2e7d32; border-radius: 4px;"
            )
        elif calibration_file:
            reason_suffix = f" — {invalidation_reason}" if invalidation_reason else ""
            self.calibration_badge.setText(f"Calibration: INVALID ({Path(calibration_file).name}{reason_suffix})")
            self.calibration_badge.setStyleSheet(
                "background-color: #3d2400; color: #ffb74d; font-size: 11px; font-weight: bold; "
                "padding: 5px; border: 1px solid #ef6c00; border-radius: 4px;"
            )
        else:
            self.calibration_badge.setText("Calibration: DEFAULT (Uncalibrated)")
            self.calibration_badge.setStyleSheet(
                "background-color: #1c1c22; color: #9e9eb0; font-size: 11px; font-weight: bold; "
                "padding: 5px; border: 1px solid #2e2e36; border-radius: 4px;"
            )

    def set_intent_mode_display(self, intent_mode: str) -> None:
        """Update the Canary Arbiter mode badge immediately (e.g. after applying settings)."""
        mode = (intent_mode or "rule").strip().lower()
        if mode == "learned_canary":
            self.intent_mode_badge.setText("MODE: LEARNED CANARY")
            self.intent_mode_badge.setStyleSheet(
                "background-color: #3b2200; color: #ffb74d; font-size: 11px; font-weight: bold; "
                "padding: 4px; border: 1px solid #f57c00; border-radius: 4px;"
            )
        elif mode == "shadow":
            self.intent_mode_badge.setText("MODE: SHADOW (0% AUTH)")
            self.intent_mode_badge.setStyleSheet(
                "background-color: #221638; color: #ce93d8; font-size: 11px; font-weight: bold; "
                "padding: 4px; border: 1px solid #7e57c2; border-radius: 4px;"
            )
        else:
            self.intent_mode_badge.setText("MODE: RULE")
            self.intent_mode_badge.setStyleSheet(
                "background-color: #1c2430; color: #90caf9; font-size: 11px; font-weight: bold; "
                "padding: 4px; border: 1px solid #30475e; border-radius: 4px;"
            )

    def set_paused(self, paused: bool) -> None:
        """Reflect paused pipeline state clearly in the safety banner."""
        self._is_paused = bool(paused)
        if self._is_paused:
            self.state_banner.setText("SAFETY STATE: PAUSED (PREVIEW FROZEN — DISARMED)")
            self.state_banner.setStyleSheet(
                "background-color: #1a2942; color: #64b5f6; font-size: 12px; font-weight: bold; "
                "padding: 6px; border: 1px solid #1e88e5; border-radius: 4px;"
            )
            self.dispatch_status_label.setText("Desktop Dispatch: PAUSED (Control Disarmed)")
            self.dispatch_status_label.setStyleSheet("color: #64b5f6; font-size: 11px; font-weight: bold;")
        else:
            self.state_banner.setText("SAFETY STATE: DISABLED (PREVIEW ONLY)")
            self.state_banner.setStyleSheet(
                "background-color: #382400; color: #ffaa00; font-size: 12px; font-weight: bold; "
                "padding: 6px; border: 1px solid #774e00; border-radius: 4px;"
            )
            self.dispatch_status_label.setText("Desktop Dispatch: DISABLED (Preview Only)")
            self.dispatch_status_label.setStyleSheet("color: #888899; font-size: 11px; font-weight: bold;")

    def update_metrics(
        self,
        packet: LandmarkPacket,
        metrics: Optional[LatencyMetrics] = None,
        control_state: ControlState = ControlState.DISABLED,
        action_event: Optional[Any] = None,
        preset_name: Optional[str] = None,
        intent_mode: str = "rule",
        veto_click_count: Optional[int] = None,
        static_hover_remapped_count: Optional[int] = None,
        paused: bool = False,
    ) -> None:
        """Update metric cards, auto-exposure warning, Canary status, and safety banners."""
        # 1. Separate Capture FPS vs. Processed FPS & Inference Capacity
        processed_fps = float(metrics.fps) if metrics else 0.0
        capture_fps = float(getattr(metrics, "capture_fps", 0.0)) if metrics else 0.0
        if capture_fps <= 0.0:
            cap_ms_ref = (
                float(metrics.capture_median_ms)
                if (metrics and metrics.capture_median_ms > 0.0)
                else float(packet.capture_latency_ms)
            )
            if cap_ms_ref > 0.0:
                capture_fps = 1000.0 / cap_ms_ref
            else:
                capture_fps = processed_fps

        cap_fps_color = "#00e676" if capture_fps >= 25.0 else ("#ffeb3b" if capture_fps >= 18.0 else "#ff5252")
        self.card_capture_fps.set_value(f"{capture_fps:4.1f}", cap_fps_color)

        fps_color = "#00e676" if processed_fps >= 25.0 else ("#ffeb3b" if processed_fps >= 18.0 else "#ff5252")
        self.card_fps.set_value(f"{processed_fps:4.1f}", fps_color)

        # Inference latency & capacity
        inf_ms = float(packet.inference_latency_ms)
        inf_med_ms = (
            float(metrics.inference_median_ms)
            if (metrics and metrics.inference_median_ms > 0.0)
            else inf_ms
        )
        inf_color = "#00e676" if inf_ms < 25.0 else ("#ffeb3b" if inf_ms < 40.0 else "#ff5252")
        self.card_infer_lat.set_value(f"{inf_ms:4.1f}", inf_color)

        infer_cap_fps = (1000.0 / inf_med_ms) if inf_med_ms > 0.1 else 0.0
        self.card_infer_fps.set_value(f"{infer_cap_fps:4.0f}" if infer_cap_fps > 0.0 else "--", "#4fc3f7")

        # Software total latency & capture read wait
        tot_ms = float(packet.total_latency_ms)
        tot_color = "#00e676" if tot_ms < 50.0 else ("#ffeb3b" if tot_ms < 80.0 else "#ff5252")
        self.card_total_lat.set_value(f"{tot_ms:4.1f}", tot_color)

        cap_ms = float(packet.capture_latency_ms)
        self.card_cap_lat.set_value(f"{cap_ms:4.1f}")

        # 2. DirectShow Auto-Exposure Warning Badge:
        #    Trigger whenever Capture FPS < 25.0 while inference latency < 25.0 ms
        is_exposure_slowdown = (0.0 < capture_fps < 25.0) and (0.0 <= inf_med_ms < 25.0)
        self._exposure_warning_active = is_exposure_slowdown
        if is_exposure_slowdown:
            self.exposure_warning_badge.setText(
                f"AUTO-EXPOSURE SLOWDOWN: Capture {capture_fps:.1f} FPS (<25) while Infer {inf_med_ms:.1f} ms — "
                "Lock Manual Exposure in Settings"
            )
            self.exposure_warning_badge.setVisible(True)
        else:
            self.exposure_warning_badge.setVisible(False)

        # 3. State Banner & Dispatch Status
        if paused:
            self.set_paused(True)
        elif control_state == ControlState.ACTIVE_CONTROL:
            self._is_paused = False
            self.state_banner.setText("SAFETY STATE: ACTIVE CONTROL (DESKTOP LIVE)")
            self.state_banner.setStyleSheet(
                "background-color: #0d3810; color: #4caf50; font-size: 12px; font-weight: bold; "
                "padding: 6px; border: 1px solid #1b5e20; border-radius: 4px;"
            )
            self.dispatch_status_label.setText("Desktop Dispatch: ACTIVE (Live Mouse Injection)")
            self.dispatch_status_label.setStyleSheet("color: #4caf50; font-size: 11px; font-weight: bold;")
        elif control_state == ControlState.EMERGENCY_STOP:
            self._is_paused = False
            self.state_banner.setText("SAFETY STATE: EMERGENCY STOP (ACTIONS BLOCKED)")
            self.state_banner.setStyleSheet(
                "background-color: #4a0000; color: #ff5252; font-size: 12px; font-weight: bold; "
                "padding: 6px; border: 1px solid #b71c1c; border-radius: 4px;"
            )
            self.dispatch_status_label.setText("Desktop Dispatch: BLOCKED (E-Stop Engaged)")
            self.dispatch_status_label.setStyleSheet("color: #ff5252; font-size: 11px; font-weight: bold;")
        elif control_state == ControlState.SUSPENDED:
            self._is_paused = False
            self.state_banner.setText("SAFETY STATE: SUSPENDED (TRACKING LOST)")
            self.state_banner.setStyleSheet(
                "background-color: #423000; color: #ffb300; font-size: 12px; font-weight: bold; "
                "padding: 6px; border: 1px solid #ff8f00; border-radius: 4px;"
            )
            self.dispatch_status_label.setText("Desktop Dispatch: SUSPENDED (Buttons Released)")
            self.dispatch_status_label.setStyleSheet("color: #ffb300; font-size: 11px; font-weight: bold;")
        else:
            self._is_paused = False
            self.state_banner.setText("SAFETY STATE: DISABLED (PREVIEW ONLY)")
            self.state_banner.setStyleSheet(
                "background-color: #382400; color: #ffaa00; font-size: 12px; font-weight: bold; "
                "padding: 6px; border: 1px solid #774e00; border-radius: 4px;"
            )
            self.dispatch_status_label.setText("Desktop Dispatch: DISABLED (Preview Only)")
            self.dispatch_status_label.setStyleSheet("color: #888899; font-size: 11px; font-weight: bold;")

        # 4. Canary Arbiter Status Panel
        self.set_intent_mode_display(intent_mode)
        arbiter_dict = getattr(action_event, "intent_arbiter", None) if action_event is not None else None

        if veto_click_count is not None:
            self._veto_click_count = int(veto_click_count)
        elif isinstance(arbiter_dict, dict) and arbiter_dict.get("arbitration_decision") == "VETO_CLICK":
            self._veto_click_count += 1

        if static_hover_remapped_count is not None:
            self._static_hover_remapped_count = int(static_hover_remapped_count)
        elif isinstance(arbiter_dict, dict) and bool((arbiter_dict.get("active_closing") or {}).get("static_hover_remapped")):
            self._static_hover_remapped_count += 1

        self.veto_count_label.setText(f"VETO_CLICK Count: {self._veto_click_count}")
        self.remap_count_label.setText(f"Static Hover Remapped: {self._static_hover_remapped_count}")

        if intent_mode == "learned_canary":
            if isinstance(arbiter_dict, dict):
                decision = str(arbiter_dict.get("arbitration_decision") or "")
                is_fb = bool(arbiter_dict.get("is_fallback"))
                fb_reason = arbiter_dict.get("fallback_reason") or ""
                if decision == "SAFETY_LOCKOUT":
                    self.fallback_status_label.setText(
                        f"Arbiter: LOCKOUT ({fb_reason or control_state.value})"
                    )
                    self.fallback_status_label.setStyleSheet("color: #ffca28; font-size: 11px; font-weight: bold;")
                elif is_fb or decision == "FALLBACK_ZERO_AUTHORITY":
                    self.fallback_status_label.setText(
                        f"Arbiter: FALLBACK ({fb_reason or 'zero_authority'})"
                    )
                    self.fallback_status_label.setStyleSheet("color: #ff7043; font-size: 11px; font-weight: bold;")
                else:
                    self.fallback_status_label.setText(f"Arbiter: ACTIVE ({decision or 'OK'})")
                    self.fallback_status_label.setStyleSheet("color: #4caf50; font-size: 11px; font-weight: bold;")
            else:
                self.fallback_status_label.setText("Arbiter: STANDBY (Awaiting Frame)")
                self.fallback_status_label.setStyleSheet("color: #ffb74d; font-size: 11px; font-weight: bold;")
        elif intent_mode == "shadow":
            self.fallback_status_label.setText("Arbiter: SHADOW LOGGING (0% Authority)")
            self.fallback_status_label.setStyleSheet("color: #ce93d8; font-size: 11px; font-weight: bold;")
        else:
            self.fallback_status_label.setText("Arbiter: INACTIVE (Rule Baseline)")
            self.fallback_status_label.setStyleSheet("color: #9e9eb0; font-size: 11px; font-weight: bold;")

        # 5. Hand Tracking Status
        if packet.has_hand and packet.primary_hand:
            h = packet.primary_hand
            self.hand_status_label.setText(f"{h.handedness} Hand (Confidence: {h.score:.1%})")
            self.palm_scale_label.setText(f"Palm Scale: {h.palm_scale:.3f} norm-units")
        else:
            self.hand_status_label.setText("No hand detected")
            self.palm_scale_label.setText("Palm Scale: --")

        # 6. Gesture & Desktop Action
        if action_event is not None:
            g_name = action_event.gesture_name
            g_col = "#00e676" if "CLICK" in g_name or "DRAG" in g_name or "SCROLL" in g_name else "#4fc3f7"
            self.gesture_label.setText(f"Gesture: {g_name}")
            self.gesture_label.setStyleSheet(f"color: {g_col}; font-size: 12px; font-weight: bold;")
            self.cursor_label.setText(f"Cursor: ({action_event.cursor_pos[0]}, {action_event.cursor_pos[1]})")
            self.pinch_label.setText(f"Pinch Dist: {action_event.pinch_distance:.3f} (Evt: {action_event.pinch_event.value})")
            fc = getattr(action_event, "filter_cutoff_hz", 0.0)
            spd = getattr(action_event, "filter_speed", 0.0)
            if fc > 0.0:
                self.filter_status_label.setText(f"Filter: fc={fc:.2f} Hz | Speed: {spd:.0f} px/s")
            else:
                self.filter_status_label.setText(f"Filter: {preset_name or 'Raw (Unfiltered)'}")
            intent_st = getattr(action_event, "intent_state", None)
            dwell_prog = float(getattr(action_event, "dwell_progress", 0.0) or 0.0)
            if intent_st and dwell_prog > 0.0:
                self.intent_status_label.setText(f"Intent: {intent_st} | Dwell: {dwell_prog*100:.0f}%")
            elif intent_st:
                self.intent_status_label.setText(f"Intent: {intent_st}")
            elif dwell_prog > 0.0:
                self.intent_status_label.setText(f"Dwell Progress: {dwell_prog*100:.0f}%")
            else:
                self.intent_status_label.setText("Intent: --")
        else:
            self.gesture_label.setText("Gesture: NONE")
            self.cursor_label.setText("Cursor: (0, 0)")
            self.pinch_label.setText("Pinch Distance: --")
            self.filter_status_label.setText(f"Filter: {preset_name or 'Inactive'}")
            self.intent_status_label.setText("Intent: --")
