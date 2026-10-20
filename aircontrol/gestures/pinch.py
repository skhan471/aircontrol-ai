"""Normalized pinch detection with world-3d/pixel-2d geometry and ablation presets."""

from __future__ import annotations

import enum
from typing import Optional, Tuple
import numpy as np

from aircontrol.core.types import HandLandmarks


class PinchEvent(enum.Enum):
    """Discrete pinch action events."""
    NONE = "NONE"
    PINCH_DOWN = "PINCH_DOWN"    # First frame of pinch closure (press)
    PINCH_HOLD = "PINCH_HOLD"    # Continued pinch contact (drag/hold)
    PINCH_UP = "PINCH_UP"        # First frame of pinch separation (release)


class PinchDetector:
    """Detects thumb-to-index pinch gestures normalized by palm scale.

    Calculates normalized distance using metric MediaPipe World Landmarks when available,
    falling back to pixel-space image landmarks. Rejects degenerate geometry and supports
    configurable hysteresis, rearming, and single-threshold raw baseline modes.
    """

    def __init__(
        self,
        press_threshold: float = 0.28,
        release_threshold: float = 0.38,
        hysteresis_enabled: bool = True,
        rearm_enabled: bool = True,
    ) -> None:
        self.press_threshold = float(press_threshold)
        self.hysteresis_enabled = hysteresis_enabled
        self.rearm_enabled = rearm_enabled

        if self.hysteresis_enabled:
            if release_threshold < press_threshold:
                raise ValueError(
                    f"release_threshold ({release_threshold}) must be >= press_threshold ({press_threshold})"
                )
            self.release_threshold = float(release_threshold)
        else:
            # Single-threshold raw baseline mode
            self.release_threshold = float(press_threshold)

        self._is_pressed: bool = False
        self._is_rearmed: bool = True
        self._last_normalized_distance: float = 1.0
        self._last_coordinate_representation: str = "pixel_2d"

    @property
    def is_pressed(self) -> bool:
        """True if pinch is currently engaged."""
        return self._is_pressed

    @property
    def is_rearmed(self) -> bool:
        """True if detector is rearmed and ready for a new pinch onset."""
        return self._is_rearmed

    @property
    def last_distance(self) -> float:
        """Last computed normalized pinch distance."""
        return self._last_normalized_distance

    @property
    def last_coordinate_representation(self) -> str:
        """Coordinate representation used in last calculation ('world_3d', 'pixel_2d', 'degenerate_fallback')."""
        return self._last_coordinate_representation

    def calculate_normalized_distance(
        self,
        hand: HandLandmarks,
        image_width: int = 640,
        image_height: int = 480,
    ) -> Tuple[float, str]:
        """Compute palm-scale normalized distance between thumb tip and index tip.

        Prioritizes MediaPipe metric 3D World Landmarks (rotation invariant).
        Falls back to pixel-space 2D image coordinates if world landmarks are absent.
        """
        # 1. Primary: MediaPipe World Landmarks (Metric 3D coordinates in meters)
        if hand.world_landmarks is not None and len(hand.world_landmarks) == 21:
            w0 = hand.world_landmarks[0]  # Wrist
            w9 = hand.world_landmarks[9]  # Middle MCP
            palm_scale_world = float(
                np.sqrt((w0.x - w9.x) ** 2 + (w0.y - w9.y) ** 2 + (w0.z - w9.z) ** 2)
            )

            if np.isfinite(palm_scale_world) and palm_scale_world > 1e-4:
                w4 = hand.world_landmarks[4]  # Thumb Tip
                w8 = hand.world_landmarks[8]  # Index Tip
                dist_world = float(
                    np.sqrt((w4.x - w8.x) ** 2 + (w4.y - w8.y) ** 2 + (w4.z - w8.z) ** 2)
                )
                if np.isfinite(dist_world):
                    norm_dist = dist_world / palm_scale_world
                    self._last_normalized_distance = norm_dist
                    self._last_coordinate_representation = "world_3d"
                    return (norm_dist, "world_3d")

        # 2. Fallback: Pixel-space Image Landmarks (accounting for frame aspect ratio)
        w = float(max(1, image_width))
        h = float(max(1, image_height))

        lm0 = hand.landmarks[0]
        lm9 = hand.landmarks[9]
        p0_x, p0_y = lm0.x * w, lm0.y * h
        p9_x, p9_y = lm9.x * w, lm9.y * h
        palm_scale_px = float(np.sqrt((p0_x - p9_x) ** 2 + (p0_y - p9_y) ** 2))

        # Reject degenerate / near-zero palm scales
        if not np.isfinite(palm_scale_px) or palm_scale_px < 1.0:
            self._last_normalized_distance = 1.0
            self._last_coordinate_representation = "degenerate_fallback"
            return (1.0, "degenerate_fallback")

        lm4 = hand.landmarks[4]
        lm8 = hand.landmarks[8]
        p4_x, p4_y = lm4.x * w, lm4.y * h
        p8_x, p8_y = lm8.x * w, lm8.y * h
        dist_px = float(np.sqrt((p4_x - p8_x) ** 2 + (p4_y - p8_y) ** 2))

        if not np.isfinite(dist_px):
            self._last_normalized_distance = 1.0
            self._last_coordinate_representation = "degenerate_fallback"
            return (1.0, "degenerate_fallback")

        norm_dist = dist_px / palm_scale_px
        self._last_normalized_distance = norm_dist
        self._last_coordinate_representation = "pixel_2d"
        return (norm_dist, "pixel_2d")

    def update(
        self,
        hand: Optional[HandLandmarks],
        image_width: int = 640,
        image_height: int = 480,
    ) -> Tuple[PinchEvent, float]:
        """Update pinch state machine and return discrete event and normalized distance."""
        if hand is None:
            # If tracking was lost while pressed, issue PINCH_UP to prevent stuck buttons
            if self._is_pressed:
                self._is_pressed = False
                self._is_rearmed = True
                return (PinchEvent.PINCH_UP, self._last_normalized_distance)
            return (PinchEvent.NONE, self._last_normalized_distance)

        norm_dist, _ = self.calculate_normalized_distance(hand, image_width, image_height)

        if not self._is_pressed:
            can_press = self._is_rearmed if self.rearm_enabled else True
            if can_press and norm_dist <= self.press_threshold:
                self._is_pressed = True
                self._is_rearmed = False
                return (PinchEvent.PINCH_DOWN, norm_dist)
            elif self.rearm_enabled and not self._is_rearmed and norm_dist >= self.release_threshold:
                self._is_rearmed = True
            return (PinchEvent.NONE, norm_dist)
        else:
            if norm_dist > self.release_threshold:
                self._is_pressed = False
                self._is_rearmed = (
                    (norm_dist >= self.release_threshold) if self.rearm_enabled else True
                )
                return (PinchEvent.PINCH_UP, norm_dist)
            else:
                return (PinchEvent.PINCH_HOLD, norm_dist)

    def reset(self) -> None:
        """Reset state machine to neutral open-hand state."""
        self._is_pressed = False
        self._is_rearmed = True
        self._last_normalized_distance = 1.0
        self._last_coordinate_representation = "pixel_2d"
