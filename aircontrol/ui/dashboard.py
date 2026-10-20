"""Real-time metrics and safety status dashboard widget."""

from __future__ import annotations

from typing import Optional
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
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
                padding: 6px;
            }
            """
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(2)

        self.title_label = QLabel(title.upper())
        self.title_label.setStyleSheet("color: #8e8e99; font-size: 11px; font-weight: bold;")
        layout.addWidget(self.title_label)

        val_layout = QHBoxLayout()
        self.value_label = QLabel("--")
        self.value_label.setStyleSheet("color: #ffffff; font-size: 20px; font-weight: bold;")
        val_layout.addWidget(self.value_label)

        if unit:
            self.unit_label = QLabel(unit)
            self.unit_label.setStyleSheet("color: #a0a0aa; font-size: 11px;")
            self.unit_label.setAlignment(Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft)
            val_layout.addWidget(self.unit_label)

        val_layout.addStretch()
        layout.addLayout(val_layout)

    def set_value(self, value_text: str, color: Optional[str] = None) -> None:
        self.value_label.setText(value_text)
        if color:
            self.value_label.setStyleSheet(f"color: {color}; font-size: 20px; font-weight: bold;")


class MetricsDashboard(QWidget):
    """Dashboard displaying live FPS, latency breakdown, and hand presence."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background-color: #141416;")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # Safety Banner
        self.state_banner = QLabel("SAFETY STATE: DISABLED (PREVIEW ONLY)")
        self.state_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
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

        # Grid of metric cards
        grid = QGridLayout()
        grid.setSpacing(8)

        self.card_fps = MetricCard("Pipeline FPS", "fps")
        self.card_total_lat = MetricCard("Software Latency", "ms")
        self.card_infer_lat = MetricCard("Inference Latency", "ms")
        self.card_cap_lat = MetricCard("Frame Read Wait", "ms")

        grid.addWidget(self.card_fps, 0, 0)
        grid.addWidget(self.card_total_lat, 0, 1)
        grid.addWidget(self.card_infer_lat, 1, 0)
        grid.addWidget(self.card_cap_lat, 1, 1)

        layout.addLayout(grid)

        # Hand Tracking Details Card
        self.hand_info_frame = QFrame()
        self.hand_info_frame.setStyleSheet(
            "background-color: #1a1a1e; border: 1px solid #2e2e36; border-radius: 6px; padding: 6px;"
        )
        h_layout = QVBoxLayout(self.hand_info_frame)
        h_layout.setContentsMargins(6, 6, 6, 6)

        h_title = QLabel("HAND TRACKING STATUS")
        h_title.setStyleSheet("color: #8e8e99; font-size: 11px; font-weight: bold;")
        h_layout.addWidget(h_title)

        self.hand_status_label = QLabel("No hand detected")
        self.hand_status_label.setStyleSheet("color: #e0e0e0; font-size: 13px;")
        h_layout.addWidget(self.hand_status_label)

        self.palm_scale_label = QLabel("Palm Scale: --")
        self.palm_scale_label.setStyleSheet("color: #a0a0aa; font-size: 12px;")
        h_layout.addWidget(self.palm_scale_label)

        layout.addWidget(self.hand_info_frame)

        # Gesture & Control Details Card (Milestone 2)
        self.gesture_frame = QFrame()
        self.gesture_frame.setStyleSheet(
            "background-color: #1a1a1e; border: 1px solid #2e2e36; border-radius: 6px; padding: 6px;"
        )
        g_layout = QVBoxLayout(self.gesture_frame)
        g_layout.setContentsMargins(6, 6, 6, 6)

        g_title = QLabel("GESTURE & DESKTOP ACTION")
        g_title.setStyleSheet("color: #8e8e99; font-size: 11px; font-weight: bold;")
        g_layout.addWidget(g_title)

        self.gesture_label = QLabel("Gesture: NONE")
        self.gesture_label.setStyleSheet("color: #4fc3f7; font-size: 13px; font-weight: bold;")
        g_layout.addWidget(self.gesture_label)

        self.cursor_label = QLabel("Cursor: (0, 0)")
        self.cursor_label.setStyleSheet("color: #a0a0aa; font-size: 12px;")
        g_layout.addWidget(self.cursor_label)

        self.pinch_label = QLabel("Pinch Distance: --")
        self.pinch_label.setStyleSheet("color: #a0a0aa; font-size: 12px;")
        g_layout.addWidget(self.pinch_label)

        self.filter_status_label = QLabel("Filter: NONE (Raw)")
        self.filter_status_label.setStyleSheet("color: #b0bec5; font-size: 12px;")
        g_layout.addWidget(self.filter_status_label)

        self.intent_status_label = QLabel("Intent: --")
        self.intent_status_label.setStyleSheet("color: #ce93d8; font-size: 12px; font-weight: bold;")
        g_layout.addWidget(self.intent_status_label)

        self.dispatch_status_label = QLabel("Dispatch: DISABLED (Preview Only)")
        self.dispatch_status_label.setStyleSheet("color: #888899; font-size: 12px; font-weight: bold;")
        g_layout.addWidget(self.dispatch_status_label)

        layout.addWidget(self.gesture_frame)
        layout.addStretch()

    def update_metrics(
        self,
        packet: LandmarkPacket,
        metrics: Optional[LatencyMetrics] = None,
        control_state: ControlState = ControlState.DISABLED,
        action_event: Optional[Any] = None,
        preset_name: Optional[str] = None,
    ) -> None:
        """Update metric cards with fresh packet telemetry."""
        # FPS
        fps = metrics.fps if metrics else 0.0
        fps_color = "#00e676" if fps >= 28.0 else ("#ffeb3b" if fps >= 18.0 else "#ff5252")
        self.card_fps.set_value(f"{fps:4.1f}", fps_color)

        # Total latency
        tot_ms = packet.total_latency_ms
        tot_color = "#00e676" if tot_ms < 50.0 else ("#ffeb3b" if tot_ms < 80.0 else "#ff5252")
        self.card_total_lat.set_value(f"{tot_ms:4.1f}", tot_color)

        # Inference latency
        inf_ms = packet.inference_latency_ms
        self.card_infer_lat.set_value(f"{inf_ms:4.1f}")

        # Capture latency
        cap_ms = packet.capture_latency_ms
        self.card_cap_lat.set_value(f"{cap_ms:4.1f}")

        # State banner & Dispatch status
        if control_state == ControlState.ACTIVE_CONTROL:
            self.state_banner.setText("SAFETY STATE: ACTIVE CONTROL (DESKTOP LIVE)")
            self.state_banner.setStyleSheet(
                "background-color: #0d3810; color: #4caf50; font-weight: bold; padding: 6px; border: 1px solid #1b5e20; border-radius: 4px;"
            )
            self.dispatch_status_label.setText("Desktop Dispatch: ACTIVE (Live Mouse Injection)")
            self.dispatch_status_label.setStyleSheet("color: #4caf50; font-size: 12px; font-weight: bold;")
        elif control_state == ControlState.EMERGENCY_STOP:
            self.state_banner.setText("SAFETY STATE: EMERGENCY STOP (ACTIONS BLOCKED)")
            self.state_banner.setStyleSheet(
                "background-color: #4a0000; color: #ff5252; font-weight: bold; padding: 6px; border: 1px solid #b71c1c; border-radius: 4px;"
            )
            self.dispatch_status_label.setText("Desktop Dispatch: BLOCKED (E-Stop Engaged)")
            self.dispatch_status_label.setStyleSheet("color: #ff5252; font-size: 12px; font-weight: bold;")
        elif control_state == ControlState.SUSPENDED:
            self.state_banner.setText("SAFETY STATE: SUSPENDED (TRACKING LOST)")
            self.state_banner.setStyleSheet(
                "background-color: #423000; color: #ffb300; font-weight: bold; padding: 6px; border: 1px solid #ff8f00; border-radius: 4px;"
            )
            self.dispatch_status_label.setText("Desktop Dispatch: SUSPENDED (Buttons Held/Released)")
            self.dispatch_status_label.setStyleSheet("color: #ffb300; font-size: 12px; font-weight: bold;")
        else:
            self.state_banner.setText("SAFETY STATE: DISABLED (PREVIEW ONLY)")
            self.state_banner.setStyleSheet(
                "background-color: #382400; color: #ffaa00; font-weight: bold; padding: 6px; border: 1px solid #774e00; border-radius: 4px;"
            )
            self.dispatch_status_label.setText("Desktop Dispatch: DISABLED (Preview Only)")
            self.dispatch_status_label.setStyleSheet("color: #888899; font-size: 12px; font-weight: bold;")

        # Hand status
        if packet.has_hand and packet.primary_hand:
            h = packet.primary_hand
            self.hand_status_label.setText(f"{h.handedness} Hand (Confidence: {h.score:.1%})")
            self.palm_scale_label.setText(f"Palm Scale: {h.palm_scale:.3f} norm-units")
        else:
            self.hand_status_label.setText("No hand detected")
            self.palm_scale_label.setText("Palm Scale: --")

        # Gesture & Desktop action
        if action_event is not None:
            g_name = action_event.gesture_name
            g_col = "#00e676" if "CLICK" in g_name or "DRAG" in g_name or "SCROLL" in g_name else "#4fc3f7"
            self.gesture_label.setText(f"Gesture: {g_name}")
            self.gesture_label.setStyleSheet(f"color: {g_col}; font-size: 13px; font-weight: bold;")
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
