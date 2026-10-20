"""PySide6 video preview viewport with hardware-accelerated aspect-ratio QPainter rendering."""

from __future__ import annotations

from typing import Optional
import cv2
import numpy as np
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QSizePolicy, QWidget


class VideoViewport(QWidget):
    """High-performance viewport widget displaying camera frames using direct paintEvent blitting."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320, 240)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

        self._current_image: Optional[QImage] = None
        self._placeholder_text: str = "Waiting for Camera Stream..."

    def set_placeholder_text(self, text: str) -> None:
        """Set message to show when no stream is available."""
        self._placeholder_text = text
        self.update()

    def update_frame(self, image_bgr: np.ndarray) -> None:
        """Update viewport with a new OpenCV BGR image frame without blocking event loop."""
        h, w, ch = image_bgr.shape
        bytes_per_line = ch * w
        # Convert BGR to RGB in memory
        image_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
        # Construct persistent QImage
        q_img = QImage(image_rgb.data, w, h, bytes_per_line, QImage.Format.Format_RGB888).copy()
        self._current_image = q_img
        # Non-blocking asynchronous repaint request
        self.update()

    def paintEvent(self, event) -> None:
        """Direct QPainter blitting preserving frame aspect ratio."""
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
        else:
            painter.setPen(QColor("#888899"))
            font = QFont("Segoe UI", 12)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._placeholder_text)

        painter.end()
