"""Timestamp-aware adaptive One Euro Filter and Low-Pass Filter for 2D cursor coordinates."""

from __future__ import annotations

import math
from typing import Optional, Tuple


def _compute_alpha(dt: float, cutoff_hz: float) -> float:
    """Compute exponential smoothing factor alpha = (2*pi*fc*dt) / (1 + 2*pi*fc*dt)."""
    if dt <= 0.0 or cutoff_hz <= 0.0:
        return 0.0
    tau = 1.0 / (2.0 * math.pi * cutoff_hz)
    return dt / (dt + tau)


class OneEuroFilter2D:
    """Timestamp-aware adaptive One Euro filter for 2D cursor stabilization.

    Implements the formulation by Casiez, Roussel, and Vogel (CHI 2012):
    "1 € Filter: A Simple Speed-based Low-pass Filter for Noisy and Lag-free Hand Tracking".

    Uses actual monotonic frame timestamps and variable sampling intervals (dt).
    Supports 2D isotropic speed-adaptive cutoff, stationary jitter suppression,
    large gap reset, duplicate timestamp rejection, and pinch-onset stabilization dampening.
    """

    def __init__(
        self,
        fc_min: float = 1.0,
        beta: float = 0.005,
        d_cutoff: float = 1.0,
        max_gap_s: float = 0.25,
        pinch_stabilization: bool = False,
    ) -> None:
        """Initialize OneEuroFilter2D with validated parameters.

        Args:
            fc_min: Minimum cutoff frequency at rest (Hz). Must be > 0.
            beta: Speed sensitivity coefficient. Must be >= 0. When 0.0, behaves as fixed low-pass.
            d_cutoff: Cutoff frequency for derivative calculation (Hz). Must be > 0.
            max_gap_s: Maximum timestamp gap before resetting filter state (seconds).
            pinch_stabilization: Whether to apply pinch-onset speed dampening.
        """
        if fc_min <= 0.0:
            raise ValueError(f"fc_min must be positive, got {fc_min}")
        if beta < 0.0:
            raise ValueError(f"beta must be non-negative, got {beta}")
        if d_cutoff <= 0.0:
            raise ValueError(f"d_cutoff must be positive, got {d_cutoff}")
        if max_gap_s <= 0.0:
            raise ValueError(f"max_gap_s must be positive, got {max_gap_s}")

        self.fc_min = float(fc_min)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self.max_gap_s = float(max_gap_s)
        self.pinch_stabilization = bool(pinch_stabilization)

        # Internal state
        self._x_prev: Optional[float] = None
        self._y_prev: Optional[float] = None
        self._dx_prev: float = 0.0
        self._dy_prev: float = 0.0
        self._t_prev: Optional[float] = None
        self._last_speed: float = 0.0
        self._last_fc: float = self.fc_min

    @property
    def is_initialized(self) -> bool:
        """True if the filter has processed at least one valid sample since last reset."""
        return self._t_prev is not None and self._x_prev is not None and self._y_prev is not None

    @property
    def last_speed(self) -> float:
        """Estimated 2D cursor velocity in pixels/second from the most recent filter update."""
        return self._last_speed

    @property
    def last_cutoff_hz(self) -> float:
        """Adaptive cutoff frequency in Hz computed during the most recent filter update."""
        return self._last_fc

    def reset(self) -> None:
        """Reset internal filter state. Prevents cursor jumps across tracking interruptions."""
        self._x_prev = None
        self._y_prev = None
        self._dx_prev = 0.0
        self._dy_prev = 0.0
        self._t_prev = None
        self._last_speed = 0.0
        self._last_fc = self.fc_min

    def filter(
        self,
        x: float,
        y: float,
        timestamp_s: float,
        is_pinching: bool = False,
    ) -> Tuple[float, float]:
        """Filter a 2D coordinate sample using the given monotonic timestamp.

        Args:
            x: Raw input x coordinate.
            y: Raw input y coordinate.
            timestamp_s: Monotonic frame timestamp in seconds.
            is_pinching: Optional flag indicating active or near pinch-contact state.

        Returns:
            Tuple of filtered (x, y) coordinates as floats.
        """
        # Validate coordinates
        if not (math.isfinite(x) and math.isfinite(y)):
            if self._x_prev is not None and self._y_prev is not None:
                return (self._x_prev, self._y_prev)
            return (0.0, 0.0)

        # First sample after initialization or reset
        if self._t_prev is None or self._x_prev is None or self._y_prev is None:
            self._x_prev = float(x)
            self._y_prev = float(y)
            self._dx_prev = 0.0
            self._dy_prev = 0.0
            self._t_prev = float(timestamp_s)
            self._last_speed = 0.0
            self._last_fc = self.fc_min
            return (self._x_prev, self._y_prev)

        dt = float(timestamp_s) - self._t_prev

        # Handle duplicate or non-monotonic timestamps (dt <= 0)
        if dt <= 1e-6:
            return (self._x_prev, self._y_prev)

        # Handle large timestamp gaps (tracking dropout or pause)
        if dt > self.max_gap_s:
            self.reset()
            self._x_prev = float(x)
            self._y_prev = float(y)
            self._t_prev = float(timestamp_s)
            return (self._x_prev, self._y_prev)

        # 1. Estimate raw derivatives
        raw_dx = (float(x) - self._x_prev) / dt
        raw_dy = (float(y) - self._y_prev) / dt

        # 2. Filter derivatives using derivative cutoff frequency (d_cutoff)
        alpha_d = _compute_alpha(dt, self.d_cutoff)
        filt_dx = alpha_d * raw_dx + (1.0 - alpha_d) * self._dx_prev
        filt_dy = alpha_d * raw_dy + (1.0 - alpha_d) * self._dy_prev

        # 3. Compute 2D isotropic speed magnitude
        speed = math.hypot(filt_dx, filt_dy)
        self._last_speed = speed

        # 4. Compute adaptive cutoff frequency
        fc = self.fc_min + self.beta * speed

        # Apply pinch-onset stabilization dampening if active
        if self.pinch_stabilization and is_pinching:
            # Dampen cutoff to minimum rest frequency, suppressing click-initiation tremor
            fc = min(fc, self.fc_min * 0.8)

        self._last_fc = fc

        # 5. Filter raw coordinates using the adaptive cutoff
        alpha = _compute_alpha(dt, fc)
        filt_x = alpha * float(x) + (1.0 - alpha) * self._x_prev
        filt_y = alpha * float(y) + (1.0 - alpha) * self._y_prev

        # Update persistent history
        self._x_prev = filt_x
        self._y_prev = filt_y
        self._dx_prev = filt_dx
        self._dy_prev = filt_dy
        self._t_prev = float(timestamp_s)

        return (filt_x, filt_y)


class FixedLowPassFilter2D(OneEuroFilter2D):
    """Fixed-cutoff exponential smoothing low-pass filter (beta = 0.0)."""

    def __init__(
        self,
        cutoff_hz: float = 1.5,
        max_gap_s: float = 0.25,
    ) -> None:
        super().__init__(
            fc_min=cutoff_hz,
            beta=0.0,
            d_cutoff=1.0,
            max_gap_s=max_gap_s,
            pinch_stabilization=False,
        )
