"""Nine-point physical reachability calibration test and envelope analysis.

Milestone 4.4.2: Evaluates whether the operator can comfortably reach all four
corners, edges, and center of the active screen space without strain or tracking loss.
Decoupled from scored Fitts' Law benchmarks; requires explicit human confirmation.
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np


CALIBRATION_SCHEMA_VERSION = "1.0.0"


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
    calibration_version: str = CALIBRATION_SCHEMA_VERSION
    camera_resolution: Optional[Tuple[int, int]] = None
    active_margin_x: float = 0.15
    active_margin_y: float = 0.15
    mirror_x: bool = True
    mirror_y: bool = False
    operator_id: Optional[str] = None
    is_valid: bool = True
    invalidation_reason: Optional[str] = None
    calibration_completed: bool = True
    fully_reachable: bool = False
    production_accepted: bool = False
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
        camera_resolution: Optional[Tuple[int, int]] = None,
        active_margin_x: float = 0.15,
        active_margin_y: float = 0.15,
        mirror_x: bool = True,
        mirror_y: bool = False,
    ) -> None:
        self.screen_size = screen_size
        self.preset_name = preset_name
        self.target_width_px = float(target_width_px)
        self.dwell_confirm_s = float(dwell_confirm_s)
        self.timeout_per_point_s = float(timeout_per_point_s)
        self.camera_resolution = camera_resolution
        self.active_margin_x = float(active_margin_x)
        self.active_margin_y = float(active_margin_y)
        self.mirror_x = bool(mirror_x)
        self.mirror_y = bool(mirror_y)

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

        all_completed = all(p.status in ("REACHABLE", "MARGINAL", "UNREACHABLE", "SKIPPED") for p in self.points)
        is_fully_reachable = (reachable == len(self.points))
        is_valid = all_completed and (reachable > 0)
        inval_reason = None
        if not all_completed:
            is_valid = False
            inval_reason = f"Calibration incomplete: {len(self.points) - sum(1 for p in self.points if p.status in ('REACHABLE', 'MARGINAL', 'UNREACHABLE', 'SKIPPED'))} points remaining"
        elif reachable == 0:
            is_valid = False
            inval_reason = "Zero reachable points (0/9)"
        elif self.camera_resolution is not None and (self.camera_resolution[0] <= 0 or self.camera_resolution[1] <= 0):
            is_valid = False
            inval_reason = f"Invalid camera resolution: {self.camera_resolution}"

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
            camera_resolution=self.camera_resolution,
            active_margin_x=self.active_margin_x,
            active_margin_y=self.active_margin_y,
            mirror_x=self.mirror_x,
            mirror_y=self.mirror_y,
            is_valid=is_valid,
            invalidation_reason=inval_reason,
            calibration_completed=all_completed,
            fully_reachable=is_fully_reachable,
            production_accepted=bool(is_valid and all_completed and is_fully_reachable),
            point_results=point_dicts,
        )

    def save_json(self, output_path: Path, result: Optional[CalibrationResult] = None) -> Path:
        """Serialize calibration results to JSON using atomic write."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        res = result if result is not None else self.compute_results()
        tmp_path = output_path.with_suffix(f".tmp_{int(time.time()*1e6)}")
        content = json.dumps(res.to_dict(), indent=2)
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, output_path)
        return output_path


def validate_calibration_transforms(
    offset_x: float,
    offset_y: float,
    scale_x: float,
    scale_y: float,
) -> Tuple[bool, List[str]]:
    """Validate that calibration transforms preserve monotonic mapping and screen-edge accessibility."""
    errors = []
    if scale_x <= 0.0:
        errors.append(f"scale_x must be strictly positive (monotonic), got {scale_x}")
    if scale_y <= 0.0:
        errors.append(f"scale_y must be strictly positive (monotonic), got {scale_y}")
    if offset_x < 0.0 or offset_x > 0.8:
        errors.append(f"offset_x must be in [0.0, 0.8], got {offset_x}")
    if offset_y < 0.0 or offset_y > 0.8:
        errors.append(f"offset_y must be in [0.0, 0.8], got {offset_y}")
    if scale_x > 0 and (offset_x + 1.0 / scale_x > 1.25):
        errors.append(f"Right edge not accessible within camera envelope: offset_x + 1/scale_x = {offset_x + 1.0/scale_x:.2f} > 1.25")
    return (len(errors) == 0, errors)


def validate_calibration_provenance(
    calib_data: Dict[str, Any],
    current_screen_size: Tuple[int, int],
    current_camera_res: Optional[Tuple[int, int]] = None,
    allow_partial: bool = False,
) -> Tuple[bool, Optional[str]]:
    """Verify that calibration provenance matches current runtime screen resolution and camera geometry."""
    version = calib_data.get("calibration_version", "1.0.0")
    if version != CALIBRATION_SCHEMA_VERSION:
        return (False, f"Incompatible calibration schema version: {version} (expected {CALIBRATION_SCHEMA_VERSION})")

    scr = calib_data.get("screen_size")
    if scr is not None:
        if tuple(scr) != tuple(current_screen_size):
            return (
                False,
                f"Screen geometry mismatch: calibrated for {scr[0]}x{scr[1]}, currently running on {current_screen_size[0]}x{current_screen_size[1]}",
            )

    cam = calib_data.get("camera_resolution")
    if cam is not None:
        if not (isinstance(cam, (list, tuple)) and len(cam) == 2 and cam[0] > 0 and cam[1] > 0):
            return (False, f"Invalid camera resolution geometry in calibration: {cam} (must be positive width x height)")
        if current_camera_res is not None:
            if tuple(cam) != tuple(current_camera_res):
                return (
                    False,
                    f"Camera geometry mismatch: calibrated on {cam[0]}x{cam[1]}, current camera is {current_camera_res[0]}x{current_camera_res[1]}",
                )

    if not calib_data.get("is_valid", True):
        return (False, f"Calibration explicitly invalidated: {calib_data.get('invalidation_reason', 'unknown_reason')}")

    if not calib_data.get("calibration_completed", True):
        return (False, f"Calibration procedure was incomplete: {calib_data.get('invalidation_reason', 'procedure_incomplete')}")

    points_reachable = calib_data.get("points_reachable")
    points_total = calib_data.get("points_total", len(NINE_POINT_GRID))
    if points_reachable is not None:
        if points_reachable == 0:
            return (False, "Calibration has zero reachable points (0/9): fail-closed rejection")
        if not allow_partial and points_reachable < points_total:
            return (
                False,
                f"Partial reachability envelope ({points_reachable}/{points_total} points): strict production acceptance requires 9/9 full reachability",
            )

    # Check transform parameters
    valid_tf, tf_errs = validate_calibration_transforms(
        float(calib_data.get("recommended_offset_x", 0.0)),
        float(calib_data.get("recommended_offset_y", 0.0)),
        float(calib_data.get("recommended_scale_x", 1.0)),
        float(calib_data.get("recommended_scale_y", 1.0)),
    )
    if not valid_tf:
        return (False, f"Invalid calibration transforms: {'; '.join(tf_errs)}")

    return (True, None)


def apply_calibration_to_mapper(
    mapper: Any,
    calib_dict: Dict[str, Any],
    app_config: Optional[Any] = None,
    allow_partial: bool = False,
) -> bool:
    """Apply validated calibration data dictionary to a CoordinateMapper instance and optional AppConfig."""
    ok, err = validate_calibration_provenance(
        calib_dict,
        current_screen_size=(mapper.screen_width, mapper.screen_height),
        allow_partial=allow_partial,
    )
    if not ok:
        mapper.invalidate_calibration(err or "provenance_validation_failed")
        if app_config is not None:
            app_config.mapping.calibration_valid = False
            app_config.mapping.calibration_invalidation_reason = err or "provenance_validation_failed"
        return False

    # Apply recommended active interaction margins if available
    if "recommended_active_margin_x" in calib_dict:
        mapper.active_margin_x = float(calib_dict["recommended_active_margin_x"])
    if "recommended_active_margin_y" in calib_dict:
        mapper.active_margin_y = float(calib_dict["recommended_active_margin_y"])

    res = mapper.apply_calibration(
        offset_x=float(calib_dict.get("recommended_offset_x", 0.0)),
        offset_y=float(calib_dict.get("recommended_offset_y", 0.0)),
        scale_x=float(calib_dict.get("recommended_scale_x", 1.0)),
        scale_y=float(calib_dict.get("recommended_scale_y", 1.0)),
        screen_size=(mapper.screen_width, mapper.screen_height),
        camera_resolution=calib_dict.get("camera_resolution"),
        version=calib_dict.get("calibration_version", "1.0.0"),
    )

    if res and app_config is not None:
        app_config.mapping.calibration_offset_x = mapper.calibration_offset_x
        app_config.mapping.calibration_offset_y = mapper.calibration_offset_y
        app_config.mapping.calibration_scale_x = mapper.calibration_scale_x
        app_config.mapping.calibration_scale_y = mapper.calibration_scale_y
        app_config.mapping.active_margin_x = mapper.active_margin_x
        app_config.mapping.active_margin_y = mapper.active_margin_y
        app_config.mapping.calibration_valid = mapper.calibration_valid
        app_config.mapping.calibration_version = mapper.calibration_version
        app_config.mapping.calibration_screen_width = mapper.calibration_screen_width
        app_config.mapping.calibration_screen_height = mapper.calibration_screen_height
        app_config.mapping.calibration_camera_width = mapper.calibration_camera_width
        app_config.mapping.calibration_camera_height = mapper.calibration_camera_height

    return res

