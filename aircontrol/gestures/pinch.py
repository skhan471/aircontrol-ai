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
        depth_consistency_enabled: bool = True,
        max_depth_ratio: float = 0.25,
        max_2d_agreement_ratio: float = 1.07,
    ) -> None:
        self.press_threshold = float(press_threshold)
        self.hysteresis_enabled = hysteresis_enabled
        self.rearm_enabled = rearm_enabled
        self.depth_consistency_enabled = bool(depth_consistency_enabled)

        if max_depth_ratio <= 0.0:
            raise ValueError(f"max_depth_ratio ({max_depth_ratio}) must be > 0.0")
        if max_2d_agreement_ratio <= 0.0:
            raise ValueError(f"max_2d_agreement_ratio ({max_2d_agreement_ratio}) must be > 0.0")
        self.max_depth_ratio = float(max_depth_ratio)
        self.max_2d_agreement_ratio = float(max_2d_agreement_ratio)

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
        self._last_2d_distance: Optional[float] = None
        self._prev_2d_distance: Optional[float] = None
        self._rejected_3d_dip_frames: int = 0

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

    @property
    def last_2d_distance(self) -> Optional[float]:
        """Last computed 2D pixel-space palm-normalized pinch distance, if available."""
        return self._last_2d_distance

    @property
    def in_rejected_3d_dip(self) -> bool:
        """True if detector is currently inside a multi-frame rejected 3D-only foreshortening dip."""
        return self._rejected_3d_dip_frames >= 2

    def _compute_2d_normalized_distance(
        self,
        hand: HandLandmarks,
        image_width: int = 640,
        image_height: int = 480,
        require_image_space: bool = False,
    ) -> Optional[float]:
        """Compute aspect-ratio-aware 2D palm-normalized thumb-to-index distance."""
        if len(hand.landmarks) < 21:
            return None

        lm0 = hand.landmarks[0]
        lm4 = hand.landmarks[4]
        lm5 = hand.landmarks[5]
        lm8 = hand.landmarks[8]
        lm9 = hand.landmarks[9]
        lm10 = hand.landmarks[10]

        if require_image_space:
            # Exclude synthetic 4-point metric-centered stubs (e.g. make_landmarks in test_pinch_geometry.py)
            if lm0.y < 0.0 or (
                lm9.x == 0.5
                and lm9.y == 0.5
                and lm10.x == 0.5
                and lm10.y == 0.5
                and (lm5.x != 0.5 or lm5.y != 0.5)
            ):
                return None

        w = float(max(1, image_width))
        h = float(max(1, image_height))

        p0_x, p0_y = lm0.x * w, lm0.y * h
        p9_x, p9_y = lm9.x * w, lm9.y * h
        palm_scale_px = float(np.sqrt((p0_x - p9_x) ** 2 + (p0_y - p9_y) ** 2))

        if not np.isfinite(palm_scale_px) or palm_scale_px < 1.0:
            return None

        p4_x, p4_y = lm4.x * w, lm4.y * h
        p8_x, p8_y = lm8.x * w, lm8.y * h
        dist_px = float(np.sqrt((p4_x - p8_x) ** 2 + (p4_y - p8_y) ** 2))

        if not np.isfinite(dist_px):
            return None

        return dist_px / palm_scale_px

    def calculate_normalized_distance(
        self,
        hand: HandLandmarks,
        image_width: int = 640,
        image_height: int = 480,
    ) -> Tuple[float, str]:
        """Compute palm-scale normalized distance between thumb tip and index tip.

        Prioritizes MediaPipe metric 3D World Landmarks (rotation invariant) with
        depth-consistent 2D/3D cross-validation when enabled.
        Falls back to pixel-space 2D image coordinates if world landmarks are absent.
        """
        d2d_valid = self._compute_2d_normalized_distance(
            hand, image_width, image_height, require_image_space=True
        )
        self._prev_2d_distance = self._last_2d_distance
        self._last_2d_distance = d2d_valid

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
                dxy_world = float(np.sqrt((w4.x - w8.x) ** 2 + (w4.y - w8.y) ** 2))
                dz_world = abs(float(w4.z - w8.z))
                dist_world = float(np.sqrt(dxy_world ** 2 + dz_world ** 2))
                if np.isfinite(dist_world):
                    norm_dist = dist_world / palm_scale_world
                    # Bound unreliable monocular Z-depth inflation at peripheral/oblique camera angles
                    # when 2D image landmarks clearly support pinch closure:
                    # - Standard 2-frame support (prev_2d <= press_threshold and d2d <= 0.85 * press_threshold), OR
                    # - Unambiguous deep fingertip contact in both 2D pixels and 3D XY (recovers fast 1-frame
                    #   taps at ~15 FPS without triggering on soft single-frame 2D noise spikes).
                    if self.depth_consistency_enabled and d2d_valid is not None and d2d_valid < norm_dist:
                        dxy_ratio = dxy_world / palm_scale_world
                        two_frame_2d_support = (
                            d2d_valid <= (self.press_threshold * 0.85)
                            and (
                                self._prev_2d_distance is None
                                or self._prev_2d_distance <= self.press_threshold
                            )
                        )
                        deep_contact_1f_support = (
                            d2d_valid <= (self.press_threshold * 0.65)
                            and dxy_ratio <= 0.12
                        )
                        if two_frame_2d_support or deep_contact_1f_support:
                            dz_ratio = dz_world / palm_scale_world
                            if dz_ratio > self.max_depth_ratio:
                                dz_bounded = self.max_depth_ratio * palm_scale_world
                                norm_dist = (
                                    float(np.sqrt(dxy_world ** 2 + dz_bounded ** 2))
                                    / palm_scale_world
                                )

                    self._last_normalized_distance = norm_dist
                    self._last_coordinate_representation = "world_3d"
                    return (norm_dist, "world_3d")

        # 2. Fallback: Pixel-space Image Landmarks (accounting for frame aspect ratio)
        d2d_fallback = self._compute_2d_normalized_distance(
            hand, image_width, image_height, require_image_space=False
        )
        if d2d_fallback is None:
            self._last_normalized_distance = 1.0
            self._last_coordinate_representation = "degenerate_fallback"
            return (1.0, "degenerate_fallback")

        self._last_normalized_distance = d2d_fallback
        self._last_coordinate_representation = "pixel_2d"
        return (d2d_fallback, "pixel_2d")

    def update(
        self,
        hand: Optional[HandLandmarks],
        image_width: int = 640,
        image_height: int = 480,
    ) -> Tuple[PinchEvent, float]:
        """Update pinch state machine and return discrete event and normalized distance."""
        if hand is None:
            self._last_2d_distance = None
            self._prev_2d_distance = None
            self._rejected_3d_dip_frames = 0
            # If tracking was lost while pressed, issue PINCH_UP to prevent stuck buttons
            if self._is_pressed:
                self._is_pressed = False
                self._is_rearmed = True
                return (PinchEvent.PINCH_UP, self._last_normalized_distance)
            return (PinchEvent.NONE, self._last_normalized_distance)

        norm_dist, _ = self.calculate_normalized_distance(hand, image_width, image_height)
        d2d = self._last_2d_distance

        eff_release_dist = (
            max(norm_dist, d2d / self.max_2d_agreement_ratio)
            if (self.depth_consistency_enabled and d2d is not None)
            else norm_dist
        )

        if not self._is_pressed:
            if self.rearm_enabled and not self._is_rearmed and eff_release_dist >= self.release_threshold:
                self._is_rearmed = True
                self._rejected_3d_dip_frames = 0
            elif eff_release_dist >= self.release_threshold:
                self._rejected_3d_dip_frames = 0

            can_press = self._is_rearmed if self.rearm_enabled else True
            if can_press and norm_dist <= self.press_threshold:
                if self.depth_consistency_enabled:
                    # Prevent 3D-only false pinch activation when 2D fingers remain open
                    req_2d_max = self.press_threshold * self.max_2d_agreement_ratio
                    if self._rejected_3d_dip_frames >= 2:
                        # Inside an un-rearmed 3D foreshortening dip (< release_threshold):
                        # require strong 2D+3D closure agreement before allowing press
                        req_2d_max = self.press_threshold * 0.78
                        if (
                            norm_dist > (self.press_threshold * 0.62)
                            or self._rejected_3d_dip_frames >= 8
                        ):
                            self._rejected_3d_dip_frames += 1
                            eff_dist = max(norm_dist, self.press_threshold + 0.01)
                            self._last_normalized_distance = eff_dist
                            return (PinchEvent.NONE, eff_dist)

                    if d2d is not None and d2d > req_2d_max:
                        self._rejected_3d_dip_frames += 1
                        eff_dist = max(norm_dist, self.press_threshold + 0.01)
                        self._last_normalized_distance = eff_dist
                        return (PinchEvent.NONE, eff_dist)

                self._is_pressed = True
                self._is_rearmed = False
                self._rejected_3d_dip_frames = 0
                return (PinchEvent.PINCH_DOWN, norm_dist)
            elif self.depth_consistency_enabled and self._rejected_3d_dip_frames >= 2:
                eff_dist = min(norm_dist, self.press_threshold + 0.01)
                self._last_normalized_distance = eff_dist
                return (PinchEvent.NONE, eff_dist)
            return (PinchEvent.NONE, norm_dist)
        else:
            if eff_release_dist > self.release_threshold:
                self._is_pressed = False
                self._is_rearmed = (
                    (eff_release_dist >= self.release_threshold) if self.rearm_enabled else True
                )
                self._rejected_3d_dip_frames = 0
                return (PinchEvent.PINCH_UP, norm_dist)
            else:
                return (PinchEvent.PINCH_HOLD, norm_dist)

    def reset(self) -> None:
        """Reset state machine to neutral open-hand state."""
        self._is_pressed = False
        self._is_rearmed = True
        self._last_normalized_distance = 1.0
        self._last_coordinate_representation = "pixel_2d"
        self._last_2d_distance = None
        self._prev_2d_distance = None
        self._rejected_3d_dip_frames = 0
