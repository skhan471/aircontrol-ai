"""PySide6 video preview viewport with hardware-accelerated aspect-ratio QPainter rendering."""

from __future__ import annotations

from typing import Any, Dict, Optional
import cv2
import numpy as np
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget


class VideoViewport(QWidget):
    """High-performance viewport widget displaying camera frames using direct paintEvent blitting."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320, 240)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

        self._current_image: Optional[QImage] = None
        self._task_overlay: Optional[Dict[str, Any]] = None
        self._placeholder_text: str = "Waiting for Camera Stream..."

    def set_placeholder_text(self, text: str) -> None:
        """Set message to show when no stream is available."""
        self._placeholder_text = text
        self.update()

    def update_frame(
        self,
        image_bgr: np.ndarray,
        task_overlay: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Update viewport with a new OpenCV BGR image frame without blocking event loop."""
        h, w, ch = image_bgr.shape
        bytes_per_line = ch * w
        # Convert BGR to RGB in memory
        image_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
        # Construct persistent QImage
        q_img = QImage(image_rgb.data, w, h, bytes_per_line, QImage.Format.Format_RGB888).copy()
        self._current_image = q_img
        self._task_overlay = task_overlay
        # Non-blocking asynchronous repaint request
        self.update()

    def paintEvent(self, event) -> None:
        """Direct QPainter blitting preserving frame aspect ratio and screen-aligned task targets."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#121214"))

        if self._current_image is not None and not self._current_image.isNull():
            img_w = self._current_image.width()
            img_h = self._current_image.height()
            widget_w = self.width()
            widget_h = self.height()

            # Calculate largest rectangle preserving aspect ratio
            scale = min(widget_w / img_w, widget_h / img_h)
            target_w = int(img_w * scale)
            target_h = int(img_h * scale)
            target_x = (widget_w - target_w) // 2
            target_y = (widget_h - target_h) // 2

            target_rect = QRect(target_x, target_y, target_w, target_h)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawImage(target_rect, self._current_image)

            if self._task_overlay is not None:
                self._draw_screen_aligned_task_target(painter)
        else:
            painter.setPen(QColor("#888899"))
            font = QFont("Segoe UI", 12)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._placeholder_text)

        painter.end()

    def _draw_screen_aligned_task_target(self, painter: QPainter) -> None:
        """Render task target in physical desktop screen coordinates mapped into this widget."""
        if self._task_overlay is None:
            return
        t_pos = self._task_overlay.get("target_pos", (960, 540))
        t_width_phys = float(self._task_overlay.get("target_width_px", 160.0))
        is_on_tgt = bool(self._task_overlay.get("is_on_target", False))
        dwell_prog = float(self._task_overlay.get("dwell_progress", 0.0))
        hover_accum_s = float(self._task_overlay.get("hover_accum_s", 0.0))
        tname = str(self._task_overlay.get("task_name", ""))

        dpr = max(1.0, float(self.devicePixelRatioF()))
        global_logical = QPoint(
            int(round(float(t_pos[0]) / dpr)),
            int(round(float(t_pos[1]) / dpr)),
        )
        local_pt = self.mapFromGlobal(global_logical)
        r_logical = max(8, int(round((t_width_phys * 0.5) / dpr)))

        if self.isVisible() and self.rect().contains(local_pt):
            cx, cy = local_pt.x(), local_pt.y()
        else:
            cx = int(np.clip(local_pt.x(), r_logical + 8, max(r_logical + 8, self.width() - r_logical - 8)))
            cy = int(np.clip(local_pt.y(), r_logical + 8, max(r_logical + 8, self.height() - r_logical - 8)))

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        target_col = QColor(0, 255, 0) if is_on_tgt else QColor(255, 215, 0)
        pen_width = 3 if is_on_tgt else 2
        painter.setPen(QPen(target_col, pen_width))
        painter.setBrush(QColor(0, 255, 0, 45) if is_on_tgt else QColor(255, 215, 0, 25))
        painter.drawEllipse(QPoint(cx, cy), r_logical, r_logical)

        # Center bullseye & crosshair
        painter.setBrush(target_col)
        painter.drawEllipse(QPoint(cx, cy), 3, 3)
        painter.drawLine(cx - 10, cy, cx + 10, cy)
        painter.drawLine(cx, cy - 10, cx, cy + 10)

        # Progress arc for hover (3.0s) or dwell (1.0s)
        prog_ratio = dwell_prog
        if "HOVER" in tname and hover_accum_s > 0.0:
            prog_ratio = min(1.0, max(0.0, hover_accum_s / 3.0))
        if prog_ratio > 0.0:
            arc_pen = QPen(QColor(0, 255, 100), 4)
            painter.setPen(arc_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            arc_rect = QRect(cx - r_logical - 5, cy - r_logical - 5, (r_logical + 5) * 2, (r_logical + 5) * 2)
            # Qt drawArc uses 1/16th of a degree; 90*16 is 12 o'clock, negative is clockwise
            painter.drawArc(arc_rect, 90 * 16, -int(round(prog_ratio * 360.0 * 16.0)))

