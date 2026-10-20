"""Step 1 unit and sampling-rate consistency tests for timestamp-based temporal intent features."""

from __future__ import annotations

import math
import numpy as np
import pytest

from aircontrol.core.config import IntentConfig
from aircontrol.intent.features import (
    FEATURE_NAMES,
    TemporalIntentFeatureExtractor,
    TemporalIntentFeatures,
)


class TestTemporalFeatureCalculations:
    """Verify exact mathematical formulas for all 7 temporal features."""

    def test_parameter_validation(self):
        with pytest.raises(ValueError):
            TemporalIntentFeatureExtractor(window_ms=0.0)
        with pytest.raises(ValueError):
            TemporalIntentFeatureExtractor(max_gap_s=-0.1)
        with pytest.raises(ValueError):
            TemporalIntentFeatureExtractor(stationary_speed_threshold_px_s=0.0)
        with pytest.raises(ValueError):
            TemporalIntentFeatureExtractor(direction_change_angle_deg=0.0)
        with pytest.raises(ValueError):
            TemporalIntentFeatureExtractor(direction_change_angle_deg=200.0)

    def test_constant_velocity_and_straight_path_features(self):
        """Constant velocity (400 px/s) along X axis should yield exact velocity=400, accel=0, path_ratio=1, speed_var=0."""
        ext = TemporalIntentFeatureExtractor(window_ms=300.0)
        dt = 0.050  # 20 Hz
        speed = 400.0
        feat = TemporalIntentFeatures()
        for i in range(10):
            t = 10.0 + i * dt
            x = 200.0 + speed * (i * dt)
            feat = ext.update(timestamp_s=t, cursor_pos=(x, 500.0), pinch_distance=0.45, has_hand=True)

        assert feat.is_valid is True
        assert feat.cursor_velocity_px_s == pytest.approx(400.0, rel=1e-6)
        assert feat.cursor_acceleration_px_s2 == pytest.approx(0.0, abs=1e-6)
        assert feat.path_length_over_displacement == pytest.approx(1.0, rel=1e-6)
        assert feat.direction_change_count == 0
        assert feat.speed_variance == pytest.approx(0.0, abs=1e-6)
        assert feat.stationary_duration_ms == 0.0
        assert feat.pinch_distance_rate_per_s == pytest.approx(0.0, abs=1e-6)
        assert len(feat.to_vector()) == len(FEATURE_NAMES) == 7

    def test_constant_acceleration_midpoint_accuracy(self):
        """Quadratic trajectory x(t) = 0.5 * a * t^2 must yield exact acceleration at arbitrary frame intervals."""
        ext = TemporalIntentFeatureExtractor(window_ms=300.0)
        accel_true = 600.0  # px/s^2
        # Irregular monotonic timestamps within 300ms window
        timestamps = [0.0, 0.04, 0.11, 0.19, 0.28]
        feat = TemporalIntentFeatures()
        for t in timestamps:
            x = 100.0 + 0.5 * accel_true * (t ** 2)
            feat = ext.update(timestamp_s=t, cursor_pos=(x, 300.0), pinch_distance=0.45, has_hand=True)

        assert feat.cursor_acceleration_px_s2 == pytest.approx(accel_true, rel=1e-6)
        assert feat.speed_variance > 0.0

    def test_tortuous_path_direction_changes_and_near_zero_displacement(self):
        """Back-and-forth oscillation produces high path_length_over_displacement and direction_change_count."""
        ext = TemporalIntentFeatureExtractor(window_ms=300.0)
        # Oscillate x between 500 and 520 every 50ms (returns to 500 at t=0.30s -> net displacement = 0)
        xs = [500.0, 520.0, 500.0, 520.0, 500.0, 520.0, 500.0]
        feat = TemporalIntentFeatures()
        for i, x in enumerate(xs):
            t = 1.0 + i * 0.050
            feat = ext.update(timestamp_s=t, cursor_pos=(x, 500.0), pinch_distance=0.45, has_hand=True)

        # Total path = 6 * 20 = 120 px, net displacement = 0 px (floored at 1.0 px, capped at 100.0)
        assert math.isfinite(feat.path_length_over_displacement)
        assert feat.path_length_over_displacement == pytest.approx(100.0)
        assert feat.direction_change_count == 5

        # Truly stationary (0 movement) should yield path_length_over_displacement == 1.0
        ext.reset()
        for i in range(5):
            feat = ext.update(timestamp_s=2.0 + i * 0.05, cursor_pos=(500.0, 500.0), pinch_distance=0.45)
        assert feat.path_length_over_displacement == pytest.approx(1.0)
        assert feat.direction_change_count == 0

    def test_continuous_stationary_duration_and_pinch_rate(self):
        """Stationary duration accumulates monotonically beyond 300ms window and resets on movement."""
        cfg = IntentConfig(window_ms=300.0, stationary_speed_threshold_px_s=45.0)
        ext = TemporalIntentFeatureExtractor(config=cfg)

        # Hold still for 600ms while closing pinch from 0.50 to 0.20 at -0.50 /s
        feat = TemporalIntentFeatures()
        for i in range(13):
            t = 5.0 + i * 0.050  # 0.0s to 0.60s
            p_dist = 0.50 - 0.50 * (i * 0.050)
            feat = ext.update(timestamp_s=t, cursor_pos=(600.0, 400.0), pinch_distance=p_dist, has_hand=True)

        assert feat.stationary_duration_ms == pytest.approx(600.0, abs=1e-3)
        assert feat.pinch_distance_rate_per_s == pytest.approx(-0.50, rel=1e-4)

        # Sudden fast movement at t=5.65s resets stationary_duration_ms to 0
        feat_move = ext.update(timestamp_s=5.650, cursor_pos=(650.0, 400.0), pinch_distance=0.20, has_hand=True)
        assert feat_move.stationary_duration_ms == 0.0


class TestTemporalFeatureEdgeCases:
    """Verify robustness to duplicate timestamps, missing hands, tracking gaps, non-finite inputs, and resets."""

    def test_duplicate_and_reverse_timestamps_handled_safely(self):
        ext = TemporalIntentFeatureExtractor(window_ms=300.0)
        f1 = ext.update(timestamp_s=1.00, cursor_pos=(100.0, 100.0), pinch_distance=0.40)
        f2 = ext.update(timestamp_s=1.05, cursor_pos=(120.0, 100.0), pinch_distance=0.40)
        assert f2.cursor_velocity_px_s == pytest.approx(400.0)

        # Duplicate timestamp (1.05) and reverse timestamp (1.03) must not divide by zero or corrupt state
        f_dup = ext.update(timestamp_s=1.05, cursor_pos=(999.0, 999.0), pinch_distance=0.10)
        assert f_dup == f2
        f_rev = ext.update(timestamp_s=1.03, cursor_pos=(999.0, 999.0), pinch_distance=0.10)
        assert f_rev == f2

    def test_missing_hand_and_tracking_interruption_resets(self):
        ext = TemporalIntentFeatureExtractor(window_ms=300.0, max_gap_s=0.25)
        ext.update(timestamp_s=1.00, cursor_pos=(100.0, 100.0))
        ext.update(timestamp_s=1.05, cursor_pos=(100.0, 100.0))
        assert ext.last_features.stationary_duration_ms == pytest.approx(50.0)

        # Missing hand clears buffer and returns is_valid=False
        f_missing = ext.update(timestamp_s=1.10, cursor_pos=None, has_hand=False)
        assert f_missing.is_valid is False
        assert ext.sample_count == 0

        # Re-entry starts fresh with sample_count=1
        f_reentry = ext.update(timestamp_s=1.15, cursor_pos=(400.0, 400.0), has_hand=True)
        assert f_reentry.is_valid is True
        assert f_reentry.sample_count == 1
        assert f_reentry.cursor_velocity_px_s == 0.0

        # Large timestamp gap (> 0.25s) automatically resets stale window
        ext.update(timestamp_s=1.20, cursor_pos=(400.0, 400.0), has_hand=True)
        assert ext.sample_count == 2
        f_after_gap = ext.update(timestamp_s=2.00, cursor_pos=(800.0, 800.0), has_hand=True)
        assert f_after_gap.sample_count == 1
        assert f_after_gap.cursor_velocity_px_s == 0.0

    def test_non_finite_values_rejected_without_corrupting_window(self):
        ext = TemporalIntentFeatureExtractor(window_ms=300.0)
        ext.update(timestamp_s=1.00, cursor_pos=(200.0, 200.0), pinch_distance=0.40)
        f_good = ext.update(timestamp_s=1.05, cursor_pos=(210.0, 200.0), pinch_distance=0.40)

        # Feed NaN and Inf
        f_nan = ext.update(timestamp_s=1.10, cursor_pos=(float("nan"), 200.0), pinch_distance=0.40)
        assert f_nan == f_good
        f_inf = ext.update(timestamp_s=1.10, cursor_pos=(220.0, 200.0), pinch_distance=float("inf"))
        assert f_inf == f_good
        assert ext.sample_count == 2


class TestSamplingRateConsistency14HzVs30Hz:
    """Validate that the same continuous trajectory sampled at 14 Hz and 30 Hz produces consistent time-aligned features."""

    @staticmethod
    def _continuous_trajectory(t: float) -> tuple[float, float, float]:
        """Piecewise smooth synthetic trajectory (x(t), y(t), pinch_dist(t)):
        - [0.0, 1.0]: Stationary at (500, 500), open hand d=0.45
        - [1.0, 2.0]: Constant velocity glide at vx=300 px/s, vy=400 px/s (speed = 500 px/s), d=0.45
        - [2.0, 3.0]: Constant acceleration along X (a = 200 px/s^2 from vx=300), vy=0, d=0.45
        - [3.0, 4.0]: Stationary at final position while closing pinch at -0.25 /s
        """
        if t <= 1.0:
            return 500.0, 500.0, 0.45
        elif t <= 2.0:
            tau = t - 1.0
            return 500.0 + 300.0 * tau, 500.0 + 400.0 * tau, 0.45
        elif t <= 3.0:
            tau = t - 2.0
            x_base = 800.0
            y_base = 900.0
            return x_base + 300.0 * tau + 0.5 * 200.0 * (tau ** 2), y_base, 0.45
        else:
            tau = t - 3.0
            return 1200.0, 900.0, max(0.15, 0.45 - 0.25 * tau)

    def test_14hz_vs_30hz_time_aligned_feature_consistency(self):
        ext_14 = TemporalIntentFeatureExtractor(window_ms=300.0)
        ext_30 = TemporalIntentFeatureExtractor(window_ms=300.0)

        dt_14 = 1.0 / 14.0
        dt_30 = 1.0 / 30.0

        traces_14 = {}
        t = 0.0
        while t <= 4.0001:
            x, y, d = self._continuous_trajectory(t)
            traces_14[round(t, 4)] = ext_14.update(timestamp_s=t, cursor_pos=(x, y), pinch_distance=d)
            t += dt_14

        traces_30 = {}
        t = 0.0
        while t <= 4.0001:
            x, y, d = self._continuous_trajectory(t)
            traces_30[round(t, 4)] = ext_30.update(timestamp_s=t, cursor_pos=(x, y), pinch_distance=d)
            t += dt_30

        def _nearest(traces: dict[float, TemporalIntentFeatures], target_t: float) -> TemporalIntentFeatures:
            best_t = min(traces.keys(), key=lambda k: abs(k - target_t))
            return traces[best_t]

        # 1. Stationary checkpoint at t = 0.70s (both 0.70s = 9.8/14 and 21/30)
        f14_stat = _nearest(traces_14, 0.7143)
        f30_stat = _nearest(traces_30, 0.7000)
        assert f14_stat.cursor_velocity_px_s == pytest.approx(0.0, abs=1e-5)
        assert f30_stat.cursor_velocity_px_s == pytest.approx(0.0, abs=1e-5)
        # Continuous stationary duration matches physical time (~700ms) within 1 frame interval (72ms)
        assert abs(f14_stat.stationary_duration_ms - f30_stat.stationary_duration_ms) <= 75.0

        # 2. Constant velocity glide checkpoint at t = 1.70s (well inside [1.0, 2.0], speed = 500 px/s)
        f14_vel = _nearest(traces_14, 1.7143)
        f30_vel = _nearest(traces_30, 1.7000)
        assert f14_vel.cursor_velocity_px_s == pytest.approx(500.0, rel=1e-4)
        assert f30_vel.cursor_velocity_px_s == pytest.approx(500.0, rel=1e-4)
        assert f14_vel.cursor_acceleration_px_s2 == pytest.approx(0.0, abs=1e-3)
        assert f30_vel.cursor_acceleration_px_s2 == pytest.approx(0.0, abs=1e-3)
        assert f14_vel.path_length_over_displacement == pytest.approx(1.0, rel=1e-4)
        assert f30_vel.path_length_over_displacement == pytest.approx(1.0, rel=1e-4)

        # 3. Constant acceleration checkpoint at t = 2.70s (inside [2.0, 3.0], accel = 200 px/s^2)
        f14_acc = _nearest(traces_14, 2.7143)
        f30_acc = _nearest(traces_30, 2.7000)
        assert f14_acc.cursor_acceleration_px_s2 == pytest.approx(200.0, rel=1e-4)
        assert f30_acc.cursor_acceleration_px_s2 == pytest.approx(200.0, rel=1e-4)
        # Velocity at t~2.7s over 300ms window is within 5% across 14Hz and 30Hz finite windows
        assert f14_acc.cursor_velocity_px_s == pytest.approx(f30_acc.cursor_velocity_px_s, rel=0.05)

        # 4. Pinch closure checkpoint at t = 3.70s (inside [3.0, 4.0], pinch rate = -0.25 /s)
        f14_pinch = _nearest(traces_14, 3.7143)
        f30_pinch = _nearest(traces_30, 3.7000)
        assert f14_pinch.pinch_distance_rate_per_s == pytest.approx(-0.25, rel=1e-4)
        assert f30_pinch.pinch_distance_rate_per_s == pytest.approx(-0.25, rel=1e-4)
