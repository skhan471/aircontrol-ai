"""Deterministic unit and mathematical tests for OneEuroFilter2D and FixedLowPassFilter2D."""

from __future__ import annotations

import math
import numpy as np
import pytest

from aircontrol.control.filter import FixedLowPassFilter2D, OneEuroFilter2D, _compute_alpha


class TestOneEuroFilterMathematics:
    """Analytical verification of the One Euro filter smoothing equations."""

    def test_alpha_computation_exact(self):
        """Verify smoothing factor formula: alpha = (2*pi*fc*dt) / (1 + 2*pi*fc*dt)."""
        dt = 1.0 / 30.0  # 30 FPS
        fc = 1.0  # 1 Hz
        tau = 1.0 / (2.0 * math.pi * fc)
        expected_alpha = dt / (dt + tau)

        computed_alpha = _compute_alpha(dt, fc)
        assert math.isclose(computed_alpha, expected_alpha, rel_tol=1e-9)

        # Zero or negative inputs must yield alpha = 0.0
        assert _compute_alpha(0.0, 1.0) == 0.0
        assert _compute_alpha(-0.01, 1.0) == 0.0
        assert _compute_alpha(0.033, 0.0) == 0.0

    def test_first_sample_initialization(self):
        """First sample must be returned unfiltered with zero speed."""
        f = OneEuroFilter2D(fc_min=1.0, beta=0.005)
        assert not f.is_initialized

        x, y = f.filter(100.0, 200.0, timestamp_s=1.0)
        assert x == 100.0
        assert y == 200.0
        assert f.is_initialized
        assert f.last_speed == 0.0
        assert f.last_cutoff_hz == 1.0

    def test_single_step_analytical_response(self):
        """Verify exact two-step output against hand-calculated analytical recurrence."""
        dt = 0.1  # 10 Hz
        fc_min = 1.0
        d_cutoff = 1.0
        beta = 0.0  # Fixed filter for pure analytical check

        f = OneEuroFilter2D(fc_min=fc_min, beta=beta, d_cutoff=d_cutoff)
        f.filter(0.0, 0.0, timestamp_s=0.0)

        # Step to (10.0, 0.0)
        alpha = _compute_alpha(dt, fc_min)
        expected_x = alpha * 10.0 + (1.0 - alpha) * 0.0

        x_out, y_out = f.filter(10.0, 0.0, timestamp_s=dt)
        assert math.isclose(x_out, expected_x, rel_tol=1e-7)
        assert y_out == 0.0


class TestFilterRobustnessAndEdgeCases:
    """Verification of edge cases: duplicate timestamps, gaps, NaNs, and parameter bounds."""

    def test_parameter_validation(self):
        with pytest.raises(ValueError, match="fc_min must be positive"):
            OneEuroFilter2D(fc_min=0.0)
        with pytest.raises(ValueError, match="fc_min must be positive"):
            OneEuroFilter2D(fc_min=-1.0)
        with pytest.raises(ValueError, match="beta must be non-negative"):
            OneEuroFilter2D(beta=-0.01)
        with pytest.raises(ValueError, match="d_cutoff must be positive"):
            OneEuroFilter2D(d_cutoff=0.0)
        with pytest.raises(ValueError, match="max_gap_s must be positive"):
            OneEuroFilter2D(max_gap_s=-0.1)

    def test_duplicate_and_reverse_timestamps(self):
        """Duplicate (dt == 0) or non-monotonic (dt < 0) timestamps return previous position."""
        f = OneEuroFilter2D(fc_min=1.0)
        f.filter(100.0, 100.0, timestamp_s=1.0)
        f.filter(200.0, 200.0, timestamp_s=1.05)

        # Duplicate timestamp
        res1 = f.filter(300.0, 300.0, timestamp_s=1.05)
        assert res1 == (f._x_prev, f._y_prev)

        # Non-monotonic (backward) timestamp
        res2 = f.filter(400.0, 400.0, timestamp_s=1.02)
        assert res2 == (f._x_prev, f._y_prev)

    def test_non_finite_coordinate_rejection(self):
        """NaN or Inf coordinates do not corrupt internal state."""
        f = OneEuroFilter2D(fc_min=1.0)
        f.filter(50.0, 50.0, timestamp_s=1.0)
        last_valid = (f._x_prev, f._y_prev)

        out_nan = f.filter(float("nan"), 50.0, timestamp_s=1.05)
        assert out_nan == last_valid

        out_inf = f.filter(50.0, float("inf"), timestamp_s=1.10)
        assert out_inf == last_valid

    def test_large_timestamp_gap_triggers_state_reset(self):
        """A tracking gap > max_gap_s resets filter to prevent pulling cursor across the gap."""
        f = OneEuroFilter2D(fc_min=1.0, max_gap_s=0.25)
        f.filter(100.0, 100.0, timestamp_s=1.0)
        f.filter(110.0, 110.0, timestamp_s=1.05)

        # Gap of 1.0 second (> 0.25s) with hand at distant point
        x, y = f.filter(800.0, 800.0, timestamp_s=2.05)
        # Because gap exceeded max_gap_s, filter resets and immediately assumes 800.0
        assert x == 800.0
        assert y == 800.0
        assert f.last_speed == 0.0

    def test_explicit_reset_clears_history(self):
        f = OneEuroFilter2D(fc_min=1.0)
        f.filter(100.0, 100.0, timestamp_s=1.0)
        assert f.is_initialized

        f.reset()
        assert not f.is_initialized
        assert f.last_speed == 0.0

        x, y = f.filter(500.0, 500.0, timestamp_s=10.0)
        assert (x, y) == (500.0, 500.0)


class TestJitterReductionAndVelocityAdaptation:
    """Empirical verification of jitter attenuation at rest and low lag during fast motion."""

    def test_stationary_jitter_reduction_rms_and_p95(self):
        """Verify that stationary jitter is reduced by >60% (RMS and P95) at 30 FPS."""
        np.random.seed(42)
        n_samples = 300
        dt = 1.0 / 30.0
        t_base = 0.0

        true_pos = np.array([500.0, 500.0])
        noise = np.random.normal(loc=0.0, scale=8.0, size=(n_samples, 2))
        raw_samples = true_pos + noise

        f = OneEuroFilter2D(fc_min=1.0, beta=0.005, d_cutoff=1.0)
        filtered_samples = []

        for i in range(n_samples):
            t = t_base + i * dt
            fx, fy = f.filter(raw_samples[i, 0], raw_samples[i, 1], timestamp_s=t)
            filtered_samples.append([fx, fy])

        filt_arr = np.array(filtered_samples[30:])  # Exclude warm-up
        raw_arr = raw_samples[30:]

        raw_rms = float(np.sqrt(np.mean(np.sum((raw_arr - true_pos) ** 2, axis=1))))
        filt_rms = float(np.sqrt(np.mean(np.sum((filt_arr - true_pos) ** 2, axis=1))))

        raw_p95 = float(np.percentile(np.linalg.norm(raw_arr - true_pos, axis=1), 95))
        filt_p95 = float(np.percentile(np.linalg.norm(filt_arr - true_pos, axis=1), 95))

        # Attenuation must be at least 60%
        rms_reduction = (raw_rms - filt_rms) / raw_rms
        p95_reduction = (raw_p95 - filt_p95) / raw_p95

        assert rms_reduction > 0.60, f"RMS reduction only {rms_reduction:.1%}"
        assert p95_reduction > 0.60, f"P95 reduction only {p95_reduction:.1%} (raw={raw_p95:.1f}, filt={filt_p95:.1f})"

    def test_variable_framerate_invariance(self):
        """Filter equations remain stable across 10 FPS, 15 FPS, and 30 FPS."""
        f10 = OneEuroFilter2D(fc_min=1.0, beta=0.005)
        f30 = OneEuroFilter2D(fc_min=1.0, beta=0.005)

        # Stationary input over 1.0 second
        for i in range(10):
            f10.filter(100.0, 100.0, timestamp_s=i * 0.10)

        for i in range(30):
            f30.filter(100.0, 100.0, timestamp_s=i * (1.0 / 30.0))

        assert math.isclose(f10._x_prev, 100.0, rel_tol=1e-3)
        assert math.isclose(f30._x_prev, 100.0, rel_tol=1e-3)

    def test_fast_movement_adapts_cutoff_and_reduces_lag(self):
        """High velocity movement increases cutoff frequency and reduces lag compared to fixed filter."""
        dt = 1.0 / 30.0
        n_samples = 40

        # Rapid movement from x=100 to x=1000 at 900 px/s
        raw_x = [100.0 + (i * 30.0) for i in range(n_samples)]

        one_euro = OneEuroFilter2D(fc_min=1.0, beta=0.005)
        fixed_lowpass = FixedLowPassFilter2D(cutoff_hz=1.0)

        oe_outs = [one_euro.filter(x, 100.0, timestamp_s=i * dt)[0] for i, x in enumerate(raw_x)]
        fixed_outs = [fixed_lowpass.filter(x, 100.0, timestamp_s=i * dt)[0] for i, x in enumerate(raw_x)]

        # Cutoff frequency must have scaled with speed
        assert one_euro.last_cutoff_hz > 3.0, f"Adaptive cutoff only {one_euro.last_cutoff_hz:.2f} Hz"

        # Adaptive filter must follow fast motion closer to raw input than fixed filter (lower lag)
        oe_lag = abs(raw_x[-1] - oe_outs[-1])
        fixed_lag = abs(raw_x[-1] - fixed_outs[-1])
        assert oe_lag < fixed_lag, f"Adaptive lag ({oe_lag:.1f}) not less than fixed lag ({fixed_lag:.1f})"

    def test_pinch_onset_stabilization_dampening(self):
        """When is_pinching=True, pinch_stabilization dampens cutoff frequency to suppress click jitter."""
        f_normal = OneEuroFilter2D(fc_min=1.0, beta=0.01, pinch_stabilization=True)
        f_pinching = OneEuroFilter2D(fc_min=1.0, beta=0.01, pinch_stabilization=True)

        dt = 1.0 / 30.0
        # Fast tremor motion
        for i in range(10):
            x = 200.0 + (10.0 if i % 2 == 0 else -10.0)
            t = i * dt
            f_normal.filter(x, 200.0, timestamp_s=t, is_pinching=False)
            f_pinching.filter(x, 200.0, timestamp_s=t, is_pinching=True)

        # Pinching condition must produce a lower effective cutoff frequency
        assert f_pinching.last_cutoff_hz < f_normal.last_cutoff_hz
