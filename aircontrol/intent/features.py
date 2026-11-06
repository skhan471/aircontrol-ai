"""Standalone timestamp-based temporal intent feature extraction (Milestone 4 Step 1).

Computes seven deterministic temporal interaction features over a rolling 300 ms
monotonic timestamp window without wall-clock access:
1. cursor_velocity_px_s: Cursor speed in pixels/second.
2. cursor_acceleration_px_s2: Cursor acceleration in pixels/second^2.
3. path_length_over_displacement: Path length divided by net displacement.
4. direction_change_count: Count of significant heading changes in window.
5. speed_variance: Time-weighted variance of step speeds in (pixels/second)^2.
6. stationary_duration_ms: Continuous stationary duration in milliseconds.
7. pinch_distance_rate_per_s: Pinch-distance rate of change per second.
"""

from __future__ import annotations

import collections
from dataclasses import dataclass
import math
from typing import Any, Deque, Dict, List, Optional, Tuple
import numpy as np

from aircontrol.core.config import IntentConfig

FEATURE_NAMES: Tuple[str, ...] = (
    "cursor_velocity_px_s",
    "cursor_acceleration_px_s2",
    "path_length_over_displacement",
    "direction_change_count",
    "speed_variance",
    "stationary_duration_ms",
    "pinch_distance_rate_per_s",
)


@dataclass(frozen=True)
class _WindowSample:
    """Single validated monotonic sample inside the rolling temporal window."""
    timestamp_s: float
    x: float
    y: float
    pinch_distance: float


@dataclass(frozen=True)
class TemporalIntentFeatures:
    """Immutable snapshot of the 7 temporal intent features at a monotonic timestamp."""
    cursor_velocity_px_s: float = 0.0
    cursor_acceleration_px_s2: float = 0.0
    path_length_over_displacement: float = 1.0
    direction_change_count: int = 0
    speed_variance: float = 0.0
    stationary_duration_ms: float = 0.0
    pinch_distance_rate_per_s: float = 0.0
    timestamp_s: float = 0.0
    window_span_ms: float = 0.0
    sample_count: int = 0
    is_valid: bool = False
    instantaneous_speed_px_s: float = 0.0
    pinch_distance: float = 0.50

    def to_vector(self) -> np.ndarray:
        """Return the 7-element canonical feature vector in FEATURE_NAMES order."""
        return np.array(
            [
                self.cursor_velocity_px_s,
                self.cursor_acceleration_px_s2,
                self.path_length_over_displacement,
                float(self.direction_change_count),
                self.speed_variance,
                self.stationary_duration_ms,
                self.pinch_distance_rate_per_s,
            ],
            dtype=np.float64,
        )

    def to_dict(self) -> Dict[str, Any]:
        """Serialize features to a JSON-compatible dictionary."""
        return {
            "cursor_velocity_px_s": round(self.cursor_velocity_px_s, 3),
            "cursor_acceleration_px_s2": round(self.cursor_acceleration_px_s2, 3),
            "path_length_over_displacement": round(self.path_length_over_displacement, 4),
            "direction_change_count": int(self.direction_change_count),
            "speed_variance": round(self.speed_variance, 3),
            "stationary_duration_ms": round(self.stationary_duration_ms, 2),
            "pinch_distance_rate_per_s": round(self.pinch_distance_rate_per_s, 4),
            "window_span_ms": round(self.window_span_ms, 2),
            "sample_count": int(self.sample_count),
            "is_valid": bool(self.is_valid),
            "pinch_distance": round(self.pinch_distance, 4),
        }


class TemporalIntentFeatureExtractor:
    """Rolling monotonic-window temporal feature extractor.

    Operates strictly on caller-supplied monotonic timestamps (`timestamp_s`) with zero
    wall-clock access. Safe against duplicate timestamps, irregular sampling intervals,
    missing landmarks, tracking interruptions, non-finite inputs, and near-zero displacement.
    """

    def __init__(
        self,
        config: Optional[IntentConfig] = None,
        window_ms: Optional[float] = None,
        max_gap_s: Optional[float] = None,
        stationary_speed_threshold_px_s: Optional[float] = None,
        direction_change_angle_deg: Optional[float] = None,
        min_displacement_floor_px: float = 1.0,
        max_path_ratio_cap: float = 100.0,
    ) -> None:
        cfg = config or IntentConfig()
        self.window_ms = float(window_ms if window_ms is not None else cfg.window_ms)
        self.max_gap_s = float(max_gap_s if max_gap_s is not None else cfg.max_gap_s)
        self.stationary_speed_threshold_px_s = float(
            stationary_speed_threshold_px_s
            if stationary_speed_threshold_px_s is not None
            else cfg.stationary_speed_threshold_px_s
        )
        self.direction_change_angle_deg = float(
            direction_change_angle_deg
            if direction_change_angle_deg is not None
            else cfg.direction_change_angle_deg
        )
        self.min_displacement_floor_px = float(min_displacement_floor_px)
        self.max_path_ratio_cap = float(max_path_ratio_cap)

        if self.window_ms <= 0.0:
            raise ValueError(f"window_ms must be > 0, got {self.window_ms}")
        if self.max_gap_s <= 0.0:
            raise ValueError(f"max_gap_s must be > 0, got {self.max_gap_s}")
        if self.stationary_speed_threshold_px_s <= 0.0:
            raise ValueError(
                f"stationary_speed_threshold_px_s must be > 0, got {self.stationary_speed_threshold_px_s}"
            )
        if not (0.0 < self.direction_change_angle_deg <= 180.0):
            raise ValueError(
                f"direction_change_angle_deg must be in (0, 180], got {self.direction_change_angle_deg}"
            )

        self._window_s: float = self.window_ms / 1000.0
        self._cos_turn_threshold: float = math.cos(math.radians(self.direction_change_angle_deg))
        self._samples: Deque[_WindowSample] = collections.deque()
        self._stationary_start_s: Optional[float] = None
        self._last_features: TemporalIntentFeatures = TemporalIntentFeatures()

    @property
    def is_initialized(self) -> bool:
        return len(self._samples) > 0

    @property
    def sample_count(self) -> int:
        return len(self._samples)

    @property
    def last_features(self) -> TemporalIntentFeatures:
        return self._last_features

    def reset(self) -> None:
        """Clear all rolling window history and stationary timers (e.g. on tracking loss or camera reconnect)."""
        self._samples.clear()
        self._stationary_start_s = None
        self._last_features = TemporalIntentFeatures()

    def update(
        self,
        timestamp_s: float,
        cursor_pos: Optional[Tuple[float, float]],
        pinch_distance: float = 0.50,
        has_hand: bool = True,
    ) -> TemporalIntentFeatures:
        """Ingest a frame sample and compute the 7 temporal features over the rolling 300 ms window.

        Args:
            timestamp_s: Monotonic timestamp in seconds.
            cursor_pos: 2D cursor position (x, y) in screen pixels, or None if missing.
            pinch_distance: Normalized thumb-index distance.
            has_hand: True if valid hand tracking is present on this frame.
        """
        # 1. Missing hand landmarks -> reset state and return invalid zeroed features
        if not has_hand or cursor_pos is None:
            self.reset()
            ts_clean = float(timestamp_s) if (timestamp_s is not None and math.isfinite(timestamp_s)) else 0.0
            self._last_features = TemporalIntentFeatures(timestamp_s=ts_clean, is_valid=False)
            return self._last_features

        # 2. Validate finite numerical values
        try:
            ts = float(timestamp_s)
            cx = float(cursor_pos[0])
            cy = float(cursor_pos[1])
            p_dist = float(pinch_distance)
        except (TypeError, ValueError, IndexError):
            return self._last_features

        if not (math.isfinite(ts) and math.isfinite(cx) and math.isfinite(cy) and math.isfinite(p_dist)):
            # Ignore non-finite values without corrupting existing buffer
            return self._last_features

        # 3. Handle duplicate, reverse, or interrupted timestamps
        if self._samples:
            last_s = self._samples[-1]
            dt_last = ts - last_s.timestamp_s
            if dt_last <= 1e-9:
                # Duplicate or out-of-order timestamp: preserve current state without division by zero
                return self._last_features
            if dt_last > self.max_gap_s:
                # Tracking interruption / gap > max_gap_s: clear stale window before re-initializing
                self._samples.clear()
                self._stationary_start_s = None

        # 4. Append validated sample and evict samples older than (ts - window_s)
        sample = _WindowSample(timestamp_s=ts, x=cx, y=cy, pinch_distance=p_dist)
        self._samples.append(sample)

        cutoff_s = ts - self._window_s - 1e-9
        while len(self._samples) > 1 and self._samples[0].timestamp_s < cutoff_s:
            self._samples.popleft()

        n = len(self._samples)
        if n == 1:
            self._stationary_start_s = ts
            self._last_features = TemporalIntentFeatures(
                cursor_velocity_px_s=0.0,
                cursor_acceleration_px_s2=0.0,
                path_length_over_displacement=1.0,
                direction_change_count=0,
                speed_variance=0.0,
                stationary_duration_ms=0.0,
                pinch_distance_rate_per_s=0.0,
                timestamp_s=ts,
                window_span_ms=0.0,
                sample_count=1,
                is_valid=True,
                instantaneous_speed_px_s=0.0,
            )
            return self._last_features

        # 5. Compute step intervals, step vectors, step distances, and step speeds
        samples_list: List[_WindowSample] = list(self._samples)
        t_first = samples_list[0].timestamp_s
        t_last = samples_list[-1].timestamp_s
        window_span_s = max(1e-9, t_last - t_first)
        window_span_ms = window_span_s * 1000.0

        step_dts: List[float] = []
        step_dists: List[float] = []
        step_speeds: List[float] = []
        step_mid_ts: List[float] = []
        non_trivial_vecs: List[Tuple[float, float, float]] = []  # (dx, dy, norm)

        for i in range(1, n):
            s0 = samples_list[i - 1]
            s1 = samples_list[i]
            dt_i = s1.timestamp_s - s0.timestamp_s
            if dt_i <= 1e-9:
                continue
            dx_i = s1.x - s0.x
            dy_i = s1.y - s0.y
            dist_i = math.hypot(dx_i, dy_i)
            speed_i = dist_i / dt_i
            mid_t = 0.5 * (s0.timestamp_s + s1.timestamp_s)

            step_dts.append(dt_i)
            step_dists.append(dist_i)
            step_speeds.append(speed_i)
            step_mid_ts.append(mid_t)

            if dist_i >= 0.5:
                non_trivial_vecs.append((dx_i, dy_i, dist_i))

        path_length = float(sum(step_dists))
        inst_speed = step_speeds[-1] if step_speeds else 0.0

        # Feature 1: Cursor velocity in pixels/second (time-weighted window speed = path_length / window_span_s)
        cursor_velocity = path_length / window_span_s

        # Feature 2: Cursor acceleration in pixels/second^2 using midpoint secant speeds (2nd-order accurate)
        cursor_accel = 0.0
        if len(step_speeds) >= 2:
            dt_mid = step_mid_ts[-1] - step_mid_ts[0]
            if dt_mid > 1e-6:
                cursor_accel = (step_speeds[-1] - step_speeds[0]) / dt_mid

        # Feature 3: Path length divided by net displacement (with safe floor for near-zero displacement)
        net_dx = samples_list[-1].x - samples_list[0].x
        net_dy = samples_list[-1].y - samples_list[0].y
        net_disp = math.hypot(net_dx, net_dy)
        if path_length < self.min_displacement_floor_px:
            path_ratio = 1.0
        else:
            denom = max(net_disp, self.min_displacement_floor_px)
            path_ratio = min(self.max_path_ratio_cap, max(1.0, path_length / denom))

        # Feature 4: Direction-change count across non-trivial consecutive steps
        dir_changes = 0
        for i in range(1, len(non_trivial_vecs)):
            ux0, uy0, n0 = non_trivial_vecs[i - 1]
            ux1, uy1, n1 = non_trivial_vecs[i]
            cos_theta = (ux0 * ux1 + uy0 * uy1) / (n0 * n1)
            cos_theta = max(-1.0, min(1.0, cos_theta))
            if cos_theta < self._cos_turn_threshold:
                dir_changes += 1

        # Feature 5: Time-weighted speed variance in (px/s)^2
        speed_var = 0.0
        if len(step_speeds) >= 2:
            total_dt = sum(step_dts)
            if total_dt > 1e-9:
                mean_spd = sum(dt_i * v_i for dt_i, v_i in zip(step_dts, step_speeds)) / total_dt
                speed_var = sum(dt_i * ((v_i - mean_spd) ** 2) for dt_i, v_i in zip(step_dts, step_speeds)) / total_dt

        # Feature 6: Continuous stationary duration in milliseconds (monotonic timestamp difference)
        if inst_speed <= self.stationary_speed_threshold_px_s and cursor_velocity <= (self.stationary_speed_threshold_px_s * 1.15):
            if self._stationary_start_s is None:
                self._stationary_start_s = samples_list[-2].timestamp_s
            stationary_ms = max(0.0, (ts - self._stationary_start_s) * 1000.0)
        else:
            self._stationary_start_s = ts
            stationary_ms = 0.0

        # Feature 7: Pinch-distance rate of change per second over rolling window
        pinch_rate = (samples_list[-1].pinch_distance - samples_list[0].pinch_distance) / window_span_s

        self._last_features = TemporalIntentFeatures(
            cursor_velocity_px_s=float(cursor_velocity),
            cursor_acceleration_px_s2=float(cursor_accel),
            path_length_over_displacement=float(path_ratio),
            direction_change_count=int(dir_changes),
            speed_variance=float(speed_var),
            stationary_duration_ms=float(stationary_ms),
            pinch_distance_rate_per_s=float(pinch_rate),
            timestamp_s=ts,
            window_span_ms=float(window_span_ms),
            sample_count=n,
            is_valid=True,
            instantaneous_speed_px_s=float(inst_speed),
            pinch_distance=float(pinch_distance),
        )
        return self._last_features
