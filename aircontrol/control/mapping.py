"""Configurable camera-to-screen coordinate mapping with active region and anchor selection."""

from __future__ import annotations

from typing import Literal, Optional, Tuple
import numpy as np

from aircontrol.core.types import HandLandmarks, Point2D

AnchorType = Literal["INDEX_MCP", "INDEX_TIP", "MIDDLE_MCP", "WRIST", "PALM_CENTROID"]


class CoordinateMapper:
    """Maps normalized camera hand landmark coordinates to host screen pixels.

    Supports configurable active interaction margins, mirroring, and stable anchor joints.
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
    ) -> None:
        self.screen_origin = screen_origin
        self.screen_width = max(1, screen_size[0])
        self.screen_height = max(1, screen_size[1])
        self.anchor: AnchorType = anchor
        self.active_margin_x = float(np.clip(active_margin_x, 0.0, 0.45))
        self.active_margin_y = float(np.clip(active_margin_y, 0.0, 0.45))
        self.mirror_x = mirror_x
        self.mirror_y = mirror_y

    def update_screen_size(self, width: int, height: int) -> None:
        """Update target screen resolution."""
        self.screen_width = max(1, width)
        self.screen_height = max(1, height)

    def update_screen_bounds(self, origin_x: int, origin_y: int, width: int, height: int) -> None:
        """Update virtual desktop screen bounds and origin."""
        self.screen_origin = (origin_x, origin_y)
        self.screen_width = max(1, width)
        self.screen_height = max(1, height)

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

    def map_to_screen(self, hand: HandLandmarks) -> Tuple[int, int]:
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

        # 3. Project to screen resolution with virtual desktop origin offset
        screen_x = self.screen_origin[0] + int(round(clamped_x * (self.screen_width - 1)))
        screen_y = self.screen_origin[1] + int(round(clamped_y * (self.screen_height - 1)))

        min_x = self.screen_origin[0]
        max_x = self.screen_origin[0] + self.screen_width - 1
        min_y = self.screen_origin[1]
        max_y = self.screen_origin[1] + self.screen_height - 1

        screen_x = max(min_x, min(max_x, screen_x))
        screen_y = max(min_y, min(max_y, screen_y))

        return (screen_x, screen_y)
