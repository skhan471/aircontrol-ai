"""Scroll gesture detection based on vertical hand translation and two-finger pose."""

from __future__ import annotations

import enum
from typing import Optional, Tuple
import numpy as np

from aircontrol.core.types import HandLandmarks


class ScrollDirection(enum.Enum):
    NONE = "NONE"
    UP = "UP"
    DOWN = "DOWN"


class ScrollEvent:
    """Discrete scroll event with direction and step delta."""

    def __init__(self, direction: ScrollDirection = ScrollDirection.NONE, dy: int = 0) -> None:
        self.direction = direction
        self.dy = dy

    @property
    def has_scroll(self) -> bool:
        return self.dy != 0


class ScrollDetector:
    """Detects vertical scrolling gestures from two-finger vertical displacement."""

    def __init__(
        self,
        scroll_threshold: float = 0.02,
        max_finger_spread: float = 0.35,
        threshold: Optional[float] = None,
    ) -> None:
        self.scroll_threshold = threshold if threshold is not None else scroll_threshold
        self.max_finger_spread = max_finger_spread
        self._last_y: Optional[float] = None
        self._is_scrolling: bool = False

    def is_scroll_pose(self, hand: HandLandmarks) -> bool:
        """Check if hand is in two-finger extended scroll posture (index and middle extended)."""
        palm_scale = max(0.01, hand.palm_scale)

        # Index tip (8) and Middle tip (12)
        idx_tip = hand.index_tip
        mid_tip = hand.landmarks[12]

        # Check fingers are extended (tips are above PIP joints in normalized Y coordinates)
        idx_pip = hand.landmarks[6]
        mid_pip = hand.landmarks[10]
        if idx_tip.y >= idx_pip.y or mid_tip.y >= mid_pip.y:
            return False

        # Distance between index and middle tips should be close together
        dist_between = float(np.sqrt((idx_tip.x - mid_tip.x) ** 2 + (idx_tip.y - mid_tip.y) ** 2))
        return (dist_between / palm_scale) <= self.max_finger_spread

    def update(self, hand: Optional[HandLandmarks]) -> ScrollEvent:
        """Evaluate scroll gesture on hand landmarks and return displacement delta."""
        if hand is None or not self.is_scroll_pose(hand):
            self._last_y = None
            self._is_scrolling = False
            return ScrollEvent()

        # Track middle MCP or midpoint of index & middle tips
        current_y = (hand.index_tip.y + hand.landmarks[12].y) / 2.0

        if self._last_y is None:
            self._last_y = current_y
            return ScrollEvent()

        delta_y = current_y - self._last_y
        self._last_y = current_y

        # MediaPipe Y coordinate increases downwards (0 at top, 1 at bottom)
        # Moving hand UP: delta_y < 0 -> Scroll UP (positive dy)
        # Moving hand DOWN: delta_y > 0 -> Scroll DOWN (negative dy)
        if delta_y < -self.scroll_threshold:
            self._is_scrolling = True
            steps = int(np.ceil(abs(delta_y) / self.scroll_threshold))
            return ScrollEvent(ScrollDirection.UP, dy=steps)
        elif delta_y > self.scroll_threshold:
            self._is_scrolling = True
            steps = int(np.ceil(abs(delta_y) / self.scroll_threshold))
            return ScrollEvent(ScrollDirection.DOWN, dy=-steps)

        return ScrollEvent()

    def reset(self) -> None:
        """Reset state tracking."""
        self._last_y = None
        self._is_scrolling = False
