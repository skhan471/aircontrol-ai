"""Nine-point physical reachability calibration test and envelope analysis.

Milestone 4.4.2: Evaluates whether the operator can comfortably reach all four
corners, edges, and center of the active screen space without strain or tracking loss.
Decoupled from scored Fitts' Law benchmarks; requires explicit human confirmation.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np


@dataclass
class CalibrationPointSpec:
    """Specification and result for a single calibration target point."""
    name: str
    norm_pos: Tuple[float, float]
    screen_pos: Tuple[int, int]
    target_width_px: float = 64.0
    status: str = "PENDING"  # PENDING, REACHABLE, MARGINAL, UNREACHABLE, SKIPPED
    min_dist_px: float = float("inf")
    dwell_accum_s: float = 0.0
    confirmed_timestamp_s: Optional[float] = None
    confirmed_screen_pos: Optional[Tuple[int, int]] = None
    confirmed_camera_anchor: Optional[Tuple[float, float]] = None
    confirmation_method: Optional[str] = None  # "DWELL", "PINCH", "MANUAL", "NONE"
    time_to_confirm_s: Optional[float] = None


@dataclass
class CalibrationResult:
    """Comprehensive summary of 9-point reachability calibration."""
    screen_size: Tuple[int, int]
    preset: str
    points_total: int
    points_reachable: int
    points_unreachable: int
    reachability_ratio: float
    cursor_envelope_x: Tuple[int, int]
    cursor_envelope_y: Tuple[int, int]
    camera_envelope_x: Tuple[float, float]
    camera_envelope_y: Tuple[float, float]
    recommended_active_margin_x: float
    recommended_active_margin_y: float
    recommended_scale_x: float
    recommended_scale_y: float
    recommended_offset_x: float
    recommended_offset_y: float
    point_results: List[Dict[str, Any]] = field(default_factory=list)
    timestamp: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# Canonical 9-point grid normalized coordinates: (X_norm, Y_norm)
NINE_POINT_GRID: Sequence[Tuple[str, Tuple[float, float]]] = (
    ("CENTER", (0.50, 0.50)),
    ("TOP_CENTER", (0.50, 0.06)),
    ("BOTTOM_CENTER", (0.50, 0.94)),
    ("MID_LEFT", (0.06, 0.50)),
    ("MID_RIGHT", (0.94, 0.50)),
    ("TOP_LEFT", (0.06, 0.06)),
    ("TOP_RIGHT", (0.94, 0.06)),
    ("BOTTOM_LEFT", (0.06, 0.94)),
    ("BOTTOM_RIGHT", (0.94, 0.94)),
)


class ReachabilityCalibrator:
    """Interactive nine-point reachability calibration engine.

    Sequentially guides the user across screen corners, edges, and center,
    validating physical reachability via either continuous dwell or pinch selection.
    Tracks anatomical camera landmark extent to compute optimal mapping margins.
    """

    def __init__(
        self,
        screen_size: Tuple[int, int] = (1920, 1080),
        preset_name: str = "m4_pinch_lock",
        target_width_px: float = 64.0,
        dwell_confirm_s: float = 1.0,
        timeout_per_point_s: float = 12.0,
    ) -> None:
        self.screen_size = screen_size
        self.preset_name = preset_name
        self.target_width_px = float(target_width_px)
        self.dwell_confirm_s = float(dwell_confirm_s)
        self.timeout_per_point_s = float(timeout_per_point_s)

        scr_w, scr_h = self.screen_size
        self.points: List[CalibrationPointSpec] = []
        for name, (nx, ny) in NINE_POINT_GRID:
            sx = int(round(nx * (scr_w - 1)))
            sy = int(round(ny * (scr_h - 1)))
            self.points.append(
                CalibrationPointSpec(
                    name=name,
                    norm_pos=(nx, ny),
                    screen_pos=(sx, sy),
                    target_width_px=self.target_width_px,
                )
            )

        self.current_idx: int = 0
        self.is_finished: bool = False
        self._point_start_time_s: Optional[float] = None
        self._prev_step_time_s: Optional[float] = None

        # Envelope tracking
        self.all_cursor_x: List[int] = []
        self.all_cursor_y: List[int] = []
        self.all_camera_x: List[float] = []
        self.all_camera_y: List[float] = []

    @property
    def current_point(self) -> Optional[CalibrationPointSpec]:
        if self.is_finished or self.current_idx >= len(self.points):
            return None
        return self.points[self.current_idx]

    def step(
        self,
        timestamp_s: float,
        cursor_pos: Tuple[int, int],
        has_hand: bool,
        camera_anchor_norm: Optional[Tuple[float, float]] = None,
        is_pinch_confirmed: bool = False,
        manual_confirm: bool = False,
    ) -> Dict[str, Any]:
        """Process a frame and update the active calibration target state.

        Returns:
            Dictionary containing UI overlay and feedback data.
        """
        if self.is_finished:
            return self._build_overlay_info(is_finished=True)

        pt = self.current_point
        if pt is None:
            self.is_finished = True
            return self._build_overlay_info(is_finished=True)

        if self._point_start_time_s is None:
            self._point_start_time_s = timestamp_s
            self._prev_step_time_s = timestamp_s

        dt = max(0.0, timestamp_s - (self._prev_step_time_s or timestamp_s))
        self._prev_step_time_s = timestamp_s
        elapsed_s = max(0.0, timestamp_s - self._point_start_time_s)

        # Track bounding envelope
        if has_hand:
            self.all_cursor_x.append(cursor_pos[0])
            self.all_cursor_y.append(cursor_pos[1])
            if camera_anchor_norm is not None:
                self.all_camera_x.append(camera_anchor_norm[0])
                self.all_camera_y.append(camera_anchor_norm[1])

        # Distance to active target
        tx, ty = pt.screen_pos
        dist_px = math.hypot(cursor_pos[0] - tx, cursor_pos[1] - ty)
        if dist_px < pt.min_dist_px:
            pt.min_dist_px = dist_px

        radius = pt.target_width_px / 2.0
        is_inside = (dist_px <= radius) and has_hand

        # Dwell accumulation
        if is_inside:
            pt.dwell_accum_s += dt
        else:
            pt.dwell_accum_s = max(0.0, pt.dwell_accum_s - dt * 1.5)

        # Confirmation checks
        confirmed = False
        method = None

        if manual_confirm and is_inside:
            confirmed = True
            method = "MANUAL"
        elif is_pinch_confirmed and is_inside:
            confirmed = True
            method = "PINCH"
        elif pt.dwell_accum_s >= self.dwell_confirm_s:
            confirmed = True
            method = "DWELL"

        if confirmed:
            pt.status = "REACHABLE"
            pt.confirmed_timestamp_s = timestamp_s
            pt.confirmed_screen_pos = cursor_pos
            pt.confirmed_camera_anchor = camera_anchor_norm
            pt.confirmation_method = method
            pt.time_to_confirm_s = elapsed_s
            self._advance_point(timestamp_s)
        elif elapsed_s >= self.timeout_per_point_s:
            # Timeout reached without confirmation
            pt.status = "MARGINAL" if pt.min_dist_px <= radius * 1.5 else "UNREACHABLE"
            pt.time_to_confirm_s = elapsed_s
            self._advance_point(timestamp_s)

        return self._build_overlay_info(
            is_finished=self.is_finished,
            active_point=pt,
            dist_px=dist_px,
            is_inside=is_inside,
            dwell_progress=min(1.0, pt.dwell_accum_s / max(0.01, self.dwell_confirm_s)),
            remaining_s=max(0.0, self.timeout_per_point_s - elapsed_s),
        )

    def skip_current_point(self, reason: str = "MANUAL_SKIP") -> None:
        """Manually skip the current calibration point (e.g. operator unable to reach)."""
        pt = self.current_point
        if pt is not None:
            pt.status = "SKIPPED"
            pt.confirmation_method = reason
            now_s = self._prev_step_time_s or time.time()
            pt.time_to_confirm_s = max(0.0, now_s - (self._point_start_time_s or now_s))
            self._advance_point(now_s)

    def _advance_point(self, timestamp_s: float) -> None:
        self.current_idx += 1
        self._point_start_time_s = None
        if self.current_idx >= len(self.points):
            self.is_finished = True

    def _build_overlay_info(
        self,
        is_finished: bool,
        active_point: Optional[CalibrationPointSpec] = None,
        dist_px: float = 0.0,
        is_inside: bool = False,
        dwell_progress: float = 0.0,
        remaining_s: float = 0.0,
    ) -> Dict[str, Any]:
        if is_finished or active_point is None:
            return {
                "calibration_active": False,
                "is_finished": True,
                "points_completed": len(self.points),
                "points_total": len(self.points),
            }

        return {
            "calibration_active": True,
            "is_finished": False,
            "point_name": active_point.name,
            "point_progress": f"{self.current_idx + 1}/{len(self.points)}",
            "target_pos": active_point.screen_pos,
            "target_width_px": active_point.target_width_px,
            "dist_px": round(dist_px, 1),
            "is_inside": is_inside,
            "dwell_progress": round(dwell_progress, 3),
            "remaining_s": round(remaining_s, 1),
            "screen_size": self.screen_size,
        }

    def compute_results(self) -> CalibrationResult:
        """Analyze calibration trials and compute optimal coordinate mapping parameters."""
        reachable = sum(1 for p in self.points if p.status == "REACHABLE")
        unreachable = len(self.points) - reachable
        ratio = reachable / max(1, len(self.points))

        scr_w, scr_h = self.screen_size
        c_x_min = min(self.all_cursor_x) if self.all_cursor_x else 0
        c_x_max = max(self.all_cursor_x) if self.all_cursor_x else scr_w - 1
        c_y_min = min(self.all_cursor_y) if self.all_cursor_y else 0
        c_y_max = max(self.all_cursor_y) if self.all_cursor_y else scr_h - 1

        cam_x_min = float(min(self.all_camera_x)) if self.all_camera_x else 0.15
        cam_x_max = float(max(self.all_camera_x)) if self.all_camera_x else 0.85
        cam_y_min = float(min(self.all_camera_y)) if self.all_camera_y else 0.15
        cam_y_max = float(max(self.all_camera_y)) if self.all_camera_y else 0.85

        # Compute recommended mapping parameters
        # Natural hand span in normalized camera space
        cam_span_x = max(0.10, cam_x_max - cam_x_min)
        cam_span_y = max(0.10, cam_y_max - cam_y_min)

        # Symmetric margin recommended to cover full span
        # active_margin = (1.0 - cam_span) / 2
        rec_margin_x = float(np.clip((1.0 - cam_span_x) / 2.0, 0.05, 0.40))
        rec_margin_y = float(np.clip((1.0 - cam_span_y) / 2.0, 0.05, 0.40))

        # Precision calibration scale and offset to normalize asymmetric reaches
        # When mirrored: screen X corresponds to (1 - cam_x)
        # If camera X span is [cam_x_min, cam_x_max], effective norm span is:
        # scale = 1.0 / (span_norm)
        # offset = min_val
        rec_scale_x = float(np.clip((scr_w - 1) / max(100.0, float(c_x_max - c_x_min)), 1.0, 3.0))
        rec_scale_y = float(np.clip((scr_h - 1) / max(100.0, float(c_y_max - c_y_min)), 1.0, 3.0))
        rec_offset_x = float(np.clip(c_x_min / max(1.0, float(scr_w - 1)), 0.0, 0.5))
        rec_offset_y = float(np.clip(c_y_min / max(1.0, float(scr_h - 1)), 0.0, 0.5))

        point_dicts = []
        for p in self.points:
            point_dicts.append({
                "name": p.name,
                "norm_pos": list(p.norm_pos),
                "screen_pos": list(p.screen_pos),
                "target_width_px": p.target_width_px,
                "status": p.status,
                "min_dist_px": round(p.min_dist_px, 1) if not math.isinf(p.min_dist_px) else None,
                "confirmation_method": p.confirmation_method,
                "time_to_confirm_s": round(p.time_to_confirm_s, 2) if p.time_to_confirm_s is not None else None,
                "confirmed_screen_pos": list(p.confirmed_screen_pos) if p.confirmed_screen_pos else None,
                "confirmed_camera_anchor": list(p.confirmed_camera_anchor) if p.confirmed_camera_anchor else None,
            })

        return CalibrationResult(
            screen_size=self.screen_size,
            preset=self.preset_name,
            points_total=len(self.points),
            points_reachable=reachable,
            points_unreachable=unreachable,
            reachability_ratio=round(ratio, 4),
            cursor_envelope_x=(c_x_min, c_x_max),
            cursor_envelope_y=(c_y_min, c_y_max),
            camera_envelope_x=(round(cam_x_min, 4), round(cam_x_max, 4)),
            camera_envelope_y=(round(cam_y_min, 4), round(cam_y_max, 4)),
            recommended_active_margin_x=round(rec_margin_x, 4),
            recommended_active_margin_y=round(rec_margin_y, 4),
            recommended_scale_x=round(rec_scale_x, 4),
            recommended_scale_y=round(rec_scale_y, 4),
            recommended_offset_x=round(rec_offset_x, 4),
            recommended_offset_y=round(rec_offset_y, 4),
            point_results=point_dicts,
        )

    def save_json(self, output_path: Path) -> Path:
        """Serialize calibration results to JSON."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        res = self.compute_results()
        output_path.write_text(json.dumps(res.to_dict(), indent=2), encoding="utf-8")
        return output_path
