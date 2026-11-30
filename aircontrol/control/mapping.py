"""Configurable camera-to-screen coordinate mapping with active region and anchor selection."""

from __future__ import annotations

import math
from typing import Any, Literal, Optional, Tuple
import numpy as np

from aircontrol.core.types import HandLandmarks, Point2D

AnchorType = Literal["INDEX_MCP", "INDEX_TIP", "MIDDLE_MCP", "WRIST", "PALM_CENTROID"]


class CoordinateMapper:
    """Maps normalized camera hand landmark coordinates to host screen pixels.

    Supports configurable active interaction margins, mirroring, stable anchor joints,
    screen-space calibration, fine-movement precision gain, and exact inverse mapping.
    """

    def __init__(
        self,
        screen_size: Tuple[int, int] = (1920, 1080),
        screen_origin: Tuple[int, int] = (0, 0),
        anchor: AnchorType = "INDEX_MCP",
        active_margin_x: float = 0.15,
        active_margin_y: float = 0.15,
        mirror_x: bool = True,
        mirror_y: bool = False,
        precision_gain_enabled: bool = False,
        fine_speed_threshold_px_s: float = 120.0,
        fine_gain: float = 0.45,
        ballistic_gain: float = 1.15,
        calibration_offset_x: float = 0.0,
        calibration_offset_y: float = 0.0,
        calibration_scale_x: float = 1.0,
        calibration_scale_y: float = 1.0,
    ) -> None:
        self.screen_origin = screen_origin
        self.screen_width = max(1, screen_size[0])
        self.screen_height = max(1, screen_size[1])
        self.anchor: AnchorType = anchor
        self.active_margin_x = float(np.clip(active_margin_x, 0.0, 0.45))
        self.active_margin_y = float(np.clip(active_margin_y, 0.0, 0.45))
        self.mirror_x = mirror_x
        self.mirror_y = mirror_y

        # Milestone 4.3: Configurable screen-space calibration and precision gain
        self.precision_gain_enabled = precision_gain_enabled
        self.fine_speed_threshold_px_s = max(10.0, float(fine_speed_threshold_px_s))
        self.fine_gain = float(np.clip(fine_gain, 0.1, 1.0))
        self.ballistic_gain = float(np.clip(ballistic_gain, 1.0, 3.0))
        self.calibration_offset_x = float(calibration_offset_x)
        self.calibration_offset_y = float(calibration_offset_y)
        self.calibration_scale_x = max(0.1, float(calibration_scale_x))
        self.calibration_scale_y = max(0.1, float(calibration_scale_y))

        # Milestone 4.4.3: Calibration provenance and invalidation
        self.calibration_valid: bool = False
        self.calibration_version: str = "1.0.0"
        self.calibration_screen_width: Optional[int] = None
        self.calibration_screen_height: Optional[int] = None
        self.calibration_camera_width: Optional[int] = None
        self.calibration_camera_height: Optional[int] = None
        self.calibration_invalidation_reason: Optional[str] = None

        # Precision gain velocity tracking state
        self._prev_raw_x: Optional[float] = None
        self._prev_raw_y: Optional[float] = None
        self._prev_out_x: Optional[float] = None
        self._prev_out_y: Optional[float] = None
        self._prev_timestamp_s: Optional[float] = None

    @classmethod
    def from_config(
        cls,
        config: Any,
        screen_size: Tuple[int, int] = (1920, 1080),
        screen_origin: Tuple[int, int] = (0, 0),
    ) -> CoordinateMapper:
        """Construct CoordinateMapper directly from MappingConfig."""
        return cls(
            screen_size=screen_size,
            screen_origin=screen_origin,
            anchor=getattr(config, "anchor", "INDEX_MCP"),
            active_margin_x=getattr(config, "active_margin_x", 0.15),
            active_margin_y=getattr(config, "active_margin_y", 0.15),
            mirror_x=getattr(config, "mirror_x", True),
            mirror_y=getattr(config, "mirror_y", False),
            precision_gain_enabled=getattr(config, "precision_gain_enabled", False),
            fine_speed_threshold_px_s=getattr(config, "fine_speed_threshold_px_s", 120.0),
            fine_gain=getattr(config, "fine_gain", 0.45),
            ballistic_gain=getattr(config, "ballistic_gain", 1.15),
            calibration_offset_x=getattr(config, "calibration_offset_x", 0.0),
            calibration_offset_y=getattr(config, "calibration_offset_y", 0.0),
            calibration_scale_x=getattr(config, "calibration_scale_x", 1.0),
            calibration_scale_y=getattr(config, "calibration_scale_y", 1.0),
        )

    def reset(self) -> None:
        """Reset precision gain tracking state on safety suspension, reconnection, or tracking loss."""
        self._prev_raw_x = None
        self._prev_raw_y = None
        self._prev_out_x = None
        self._prev_out_y = None
        self._prev_timestamp_s = None

    def update_screen_size(self, width: int, height: int) -> None:
        """Update target screen resolution and invalidate calibration if changed."""
        new_w = max(1, width)
        new_h = max(1, height)
        if self.calibration_valid and self.calibration_screen_width is not None and self.calibration_screen_height is not None:
            if new_w != self.calibration_screen_width or new_h != self.calibration_screen_height:
                self.invalidate_calibration(f"Screen resolution changed from {self.calibration_screen_width}x{self.calibration_screen_height} to {new_w}x{new_h}")
        self.screen_width = new_w
        self.screen_height = new_h

    def update_screen_bounds(self, origin_x: int, origin_y: int, width: int, height: int) -> None:
        """Update virtual desktop screen bounds and origin and invalidate calibration if changed."""
        new_w = max(1, width)
        new_h = max(1, height)
        if self.calibration_valid and self.calibration_screen_width is not None and self.calibration_screen_height is not None:
            if new_w != self.calibration_screen_width or new_h != self.calibration_screen_height:
                self.invalidate_calibration(f"Screen bounds changed from {self.calibration_screen_width}x{self.calibration_screen_height} to {new_w}x{new_h}")
        self.screen_origin = (origin_x, origin_y)
        self.screen_width = new_w
        self.screen_height = new_h

    def apply_calibration(
        self,
        offset_x: float,
        offset_y: float,
        scale_x: float,
        scale_y: float,
        screen_size: Tuple[int, int],
        camera_resolution: Optional[Tuple[int, int]] = None,
        version: str = "1.0.0",
    ) -> bool:
        """Apply validated calibration parameters preserving monotonic mapping and screen-edge accessibility."""
        if scale_x <= 0.0 or scale_y <= 0.0:
            raise ValueError(f"Calibration scales must be strictly positive (monotonic), got scale_x={scale_x}, scale_y={scale_y}")

        self.calibration_offset_x = float(np.clip(offset_x, 0.0, 0.8))
        self.calibration_offset_y = float(np.clip(offset_y, 0.0, 0.8))
        self.calibration_scale_x = float(np.clip(scale_x, 0.5, 3.0))
        self.calibration_scale_y = float(np.clip(scale_y, 0.5, 3.0))

        self.calibration_screen_width = screen_size[0]
        self.calibration_screen_height = screen_size[1]
        if camera_resolution is not None:
            self.calibration_camera_width = camera_resolution[0]
            self.calibration_camera_height = camera_resolution[1]

        self.calibration_version = version
        self.calibration_valid = True
        self.calibration_invalidation_reason = None
        self.precision_gain_enabled = True
        return True

    def invalidate_calibration(self, reason: str) -> None:
        """Invalidate active calibration when display geometry or hardware changes."""
        self.calibration_valid = False
        self.calibration_invalidation_reason = reason
        self.calibration_offset_x = 0.0
        self.calibration_offset_y = 0.0
        self.calibration_scale_x = 1.0
        self.calibration_scale_y = 1.0

    def get_anchor_point(self, hand: HandLandmarks) -> Point2D:
        """Extract the selected anatomical anchor coordinate from detected hand landmarks."""
        if self.anchor == "INDEX_MCP":
            return hand.index_mcp.point2d
        elif self.anchor == "INDEX_TIP":
            return hand.index_tip.point2d
        elif self.anchor == "MIDDLE_MCP":
            return hand.middle_mcp.point2d
        elif self.anchor == "WRIST":
            return hand.wrist.point2d
        elif self.anchor == "PALM_CENTROID":
            # Geometric centroid of wrist (0), index MCP (5), middle MCP (9), and pinky MCP (17)
            p0 = hand.landmarks[0]
            p5 = hand.landmarks[5]
            p9 = hand.landmarks[9]
            p17 = hand.landmarks[17]
            cx = (p0.x + p5.x + p9.x + p17.x) / 4.0
            cy = (p0.y + p5.y + p9.y + p17.y) / 4.0
            return Point2D(cx, cy)
        else:
            return hand.index_mcp.point2d

    def map_to_screen(self, hand: HandLandmarks, timestamp_s: Optional[float] = None) -> Tuple[int, int]:
        """Convert hand anchor landmark to clamped integer screen coordinates."""
        anchor_pt = self.get_anchor_point(hand)

        # 1. Apply Mirroring
        x_m = (1.0 - anchor_pt.x) if self.mirror_x else anchor_pt.x
        y_m = (1.0 - anchor_pt.y) if self.mirror_y else anchor_pt.y

        # 2. Scale through Active Interaction Region (combatting 'gorilla arm' fatigue)
        x_min = self.active_margin_x
        x_max = 1.0 - self.active_margin_x
        y_min = self.active_margin_y
        y_max = 1.0 - self.active_margin_y

        norm_x = (x_m - x_min) / max(0.01, (x_max - x_min))
        norm_y = (y_m - y_min) / max(0.01, (y_max - y_min))

        clamped_x = float(np.clip(norm_x, 0.0, 1.0))
        clamped_y = float(np.clip(norm_y, 0.0, 1.0))

        # 3. Apply configurable screen-space calibration offset and scale
        if self.precision_gain_enabled:
            clamped_x = float(np.clip((clamped_x - self.calibration_offset_x) * self.calibration_scale_x, 0.0, 1.0))
            clamped_y = float(np.clip((clamped_y - self.calibration_offset_y) * self.calibration_scale_y, 0.0, 1.0))

        # 4. Project to screen resolution with virtual desktop origin offset
        raw_screen_x = self.screen_origin[0] + int(round(clamped_x * (self.screen_width - 1)))
        raw_screen_y = self.screen_origin[1] + int(round(clamped_y * (self.screen_height - 1)))

        min_x = self.screen_origin[0]
        max_x = self.screen_origin[0] + self.screen_width - 1
        min_y = self.screen_origin[1]
        max_y = self.screen_origin[1] + self.screen_height - 1

        raw_screen_x = max(min_x, min(max_x, raw_screen_x))
        raw_screen_y = max(min_y, min(max_y, raw_screen_y))

        # 5. Apply controlled fine-movement velocity damping if precision gain is enabled
        if self.precision_gain_enabled and timestamp_s is not None and self._prev_timestamp_s is not None:
            dt = timestamp_s - self._prev_timestamp_s
            if 0.001 < dt < 0.25 and self._prev_out_x is not None and self._prev_out_y is not None:
                err_x = float(raw_screen_x - self._prev_out_x)
                err_y = float(raw_screen_y - self._prev_out_y)
                speed = math.hypot(err_x, err_y) / dt

                if speed < self.fine_speed_threshold_px_s:
                    # Smooth sub-pixel damping near targets to eliminate physiological hand tremor
                    speed_ratio = speed / self.fine_speed_threshold_px_s
                    gain = self.fine_gain + (1.0 - self.fine_gain) * speed_ratio
                else:
                    gain = 1.0

                out_x = self._prev_out_x + err_x * gain
                out_y = self._prev_out_y + err_y * gain
                final_x = int(round(np.clip(out_x, min_x, max_x)))
                final_y = int(round(np.clip(out_y, min_y, max_y)))
            else:
                final_x, final_y = raw_screen_x, raw_screen_y
        else:
            final_x, final_y = raw_screen_x, raw_screen_y

        self._prev_raw_x = float(raw_screen_x)
        self._prev_raw_y = float(raw_screen_y)
        self._prev_out_x = float(final_x)
        self._prev_out_y = float(final_y)
        if timestamp_s is not None:
            self._prev_timestamp_s = float(timestamp_s)

        return (final_x, final_y)

    def screen_to_anchor_norm(self, screen_x: float, screen_y: float) -> Tuple[float, float]:
        """Invert mapping from screen pixels to normalized camera frame coordinates [0.0, 1.0]."""
        norm_x = (float(screen_x) - self.screen_origin[0]) / max(1.0, float(self.screen_width - 1))
        norm_y = (float(screen_y) - self.screen_origin[1]) / max(1.0, float(self.screen_height - 1))
        clamped_x = float(np.clip(norm_x, 0.0, 1.0))
        clamped_y = float(np.clip(norm_y, 0.0, 1.0))

        if self.precision_gain_enabled and (self.calibration_scale_x > 0) and (self.calibration_scale_y > 0):
            clamped_x = (clamped_x / self.calibration_scale_x) + self.calibration_offset_x
            clamped_y = (clamped_y / self.calibration_scale_y) + self.calibration_offset_y
            clamped_x = float(np.clip(clamped_x, 0.0, 1.0))
            clamped_y = float(np.clip(clamped_y, 0.0, 1.0))

        x_min = self.active_margin_x
        x_max = 1.0 - self.active_margin_x
        y_min = self.active_margin_y
        y_max = 1.0 - self.active_margin_y

        x_m = x_min + clamped_x * (x_max - x_min)
        y_m = y_min + clamped_y * (y_max - y_min)

        anchor_x = (1.0 - x_m) if self.mirror_x else x_m
        anchor_y = (1.0 - y_m) if self.mirror_y else y_m

        return (float(np.clip(anchor_x, 0.0, 1.0)), float(np.clip(anchor_y, 0.0, 1.0)))

    def screen_to_preview_px(self, screen_x: float, screen_y: float, preview_w: int, preview_h: int) -> Tuple[int, int]:
        """Convert screen pixel coordinates to camera preview pixel coordinates."""
        ax, ay = self.screen_to_anchor_norm(screen_x, screen_y)
        px = int(round(ax * (preview_w - 1)))
        py = int(round(ay * (preview_h - 1)))
        return (max(0, min(preview_w - 1, px)), max(0, min(preview_h - 1, py)))
