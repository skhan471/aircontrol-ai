"""Optional dwell-based target selection and click arbitration (Milestone 4 Step 3).

Provides monotonic timestamp-based dwell detection with:
- Configurable dwell duration (default 800 ms)
- Normalized HUD progress output in [0.0, 1.0]
- Movement excursion cancellation (move_cancel_radius_px)
- Repeat-click prevention requiring spatial re-arming beyond rearm_distance_px
  (cooldown expiry alone never triggers repeated clicks while stationary)
- Strict pinch-priority arbitration (pinch onset preempts and cancels pending dwell;
  simultaneous activation dispatches at most one click)
- Immediate cancellation on tracking loss, suspension, disarm, emergency stop,
  camera reconnection, and application shutdown.
"""

from __future__ import annotations

from dataclasses import dataclass
import enum
import math
from typing import Optional, Tuple

from aircontrol.core.config import DwellConfig
from aircontrol.gestures.pinch import PinchEvent


class DwellEvent(str, enum.Enum):
    """Discrete state/action events emitted by DwellDetector."""
    NONE = "NONE"
    ACCUMULATING = "ACCUMULATING"
    DWELL_CLICK = "DWELL_CLICK"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class DwellResult:
    """Per-frame evaluation result from DwellDetector."""
    event: DwellEvent
    progress: float
    is_rearmed: bool
    anchor_pos: Optional[Tuple[int, int]] = None
    elapsed_ms: float = 0.0
    cancel_reason: str = ""


class DwellDetector:
    """Monotonic timestamp-driven dwell selection state machine."""

    def __init__(self, config: Optional[DwellConfig] = None) -> None:
        self.config = config or DwellConfig(enabled=True)
        self._anchor_pos: Optional[Tuple[int, int]] = None
        self._start_time_s: Optional[float] = None
        self._last_timestamp_s: Optional[float] = None
        self._last_pos: Optional[Tuple[int, int]] = None
        self._progress: float = 0.0
        self._is_rearmed: bool = True
        self._disarm_pos: Optional[Tuple[int, int]] = None
        self._last_click_time_s: Optional[float] = None
        self._total_dwell_clicks: int = 0

    @property
    def progress(self) -> float:
        """Current dwell progress in [0.0, 1.0]."""
        return self._progress

    @property
    def is_rearmed(self) -> bool:
        """True if detector is rearmed and eligible to start a new dwell timer."""
        return self._is_rearmed

    @property
    def anchor_pos(self) -> Optional[Tuple[int, int]]:
        """Current dwell anchor screen coordinates, if active."""
        return self._anchor_pos

    @property
    def total_dwell_clicks(self) -> int:
        """Total completed dwell clicks since initialization."""
        return self._total_dwell_clicks

    def cancel_pending(self, reason: str = "explicit_cancel") -> DwellResult:
        """Cancel any active dwell timer without clearing spatial re-arming lockout."""
        was_active = self._anchor_pos is not None and self._progress > 0.0
        self._anchor_pos = None
        self._start_time_s = None
        self._progress = 0.0
        return DwellResult(
            event=DwellEvent.CANCELLED if was_active else DwellEvent.NONE,
            progress=0.0,
            is_rearmed=self._is_rearmed,
            anchor_pos=None,
            elapsed_ms=0.0,
            cancel_reason=reason,
        )

    def reset(self, reason: str = "explicit_reset") -> DwellResult:
        """Full state reset on suspension, disarm, emergency stop, tracking loss, or camera reconnect."""
        was_active = self._anchor_pos is not None and self._progress > 0.0
        self._anchor_pos = None
        self._start_time_s = None
        self._last_timestamp_s = None
        self._last_pos = None
        self._progress = 0.0
        self._is_rearmed = True
        self._disarm_pos = None
        self._last_click_time_s = None
        return DwellResult(
            event=DwellEvent.CANCELLED if was_active else DwellEvent.NONE,
            progress=0.0,
            is_rearmed=True,
            anchor_pos=None,
            elapsed_ms=0.0,
            cancel_reason=reason,
        )

    def update(
        self,
        timestamp_s: float,
        cursor_pos: Optional[Tuple[int, int]],
        has_hand: bool = True,
        control_active: bool = True,
        pinch_event: PinchEvent = PinchEvent.NONE,
        pinch_pressed: bool = False,
        has_scroll: bool = False,
        intent_state: Optional[str] = None,
    ) -> DwellResult:
        """Evaluate dwell progress and click completion for the current frame."""
        if not self.config.enabled:
            return DwellResult(
                event=DwellEvent.NONE,
                progress=0.0,
                is_rearmed=self._is_rearmed,
                anchor_pos=None,
                elapsed_ms=0.0,
                cancel_reason="disabled",
            )

        # 1. Safety & tracking-loss cancellation
        if (
            not has_hand
            or not control_active
            or cursor_pos is None
            or not math.isfinite(timestamp_s)
            or not (math.isfinite(cursor_pos[0]) and math.isfinite(cursor_pos[1]))
        ):
            return self.cancel_pending(reason="tracking_loss_or_inactive")

        cx, cy = int(cursor_pos[0]), int(cursor_pos[1])

        # 2. Timestamp gap / reversal check and instantaneous speed computation
        inst_speed_px_s = 0.0
        if self._last_timestamp_s is not None:
            dt = timestamp_s - self._last_timestamp_s
            if dt < -1e-9 or dt > self.config.max_gap_s:
                self.cancel_pending(reason="timestamp_gap_or_reverse")
                self._last_timestamp_s = timestamp_s
                self._last_pos = (cx, cy)
            elif dt > 1e-6 and self._last_pos is not None:
                step_dist = math.hypot(cx - self._last_pos[0], cy - self._last_pos[1])
                inst_speed_px_s = step_dist / dt
                self._last_timestamp_s = timestamp_s
                self._last_pos = (cx, cy)
            else:
                self._last_pos = (cx, cy)
        else:
            self._last_timestamp_s = timestamp_s
            self._last_pos = (cx, cy)

        # 3. Pinch & Scroll priority arbitration:
        # Pinch onset/hold/release or scroll preempts and cancels any pending dwell.
        if pinch_event != PinchEvent.NONE or pinch_pressed or has_scroll:
            was_accumulating = self._anchor_pos is not None and self._progress > 0.0
            self._anchor_pos = None
            self._start_time_s = None
            self._progress = 0.0
            if pinch_event in (PinchEvent.PINCH_DOWN, PinchEvent.PINCH_HOLD, PinchEvent.PINCH_UP) or pinch_pressed:
                # Disarm dwell at pinch location so stationary post-pinch hand does not double-click
                self._is_rearmed = False
                self._disarm_pos = (cx, cy)
                self._last_click_time_s = timestamp_s
            return DwellResult(
                event=DwellEvent.CANCELLED if was_accumulating else DwellEvent.NONE,
                progress=0.0,
                is_rearmed=self._is_rearmed,
                anchor_pos=None,
                elapsed_ms=0.0,
                cancel_reason="pinch_or_scroll_priority",
            )

        # 4. Spatial re-arming requirement:
        # Cooldown expiry alone NEVER rearms dwell while the hand remains stationary.
        if not self._is_rearmed:
            if self._disarm_pos is not None:
                dist_from_click = math.hypot(cx - self._disarm_pos[0], cy - self._disarm_pos[1])
                if dist_from_click >= self.config.rearm_distance_px:
                    self._is_rearmed = True
                    self._disarm_pos = None
                else:
                    return DwellResult(
                        event=DwellEvent.NONE,
                        progress=0.0,
                        is_rearmed=False,
                        anchor_pos=None,
                        elapsed_ms=0.0,
                        cancel_reason="awaiting_rearm_movement",
                    )
            else:
                self._is_rearmed = True

        # 5. Post-click cooldown guard (even if user moved > rearm_distance_px very rapidly)
        if self._last_click_time_s is not None:
            since_click_ms = (timestamp_s - self._last_click_time_s) * 1000.0
            if since_click_ms < self.config.cooldown_ms:
                self._anchor_pos = None
                self._start_time_s = None
                self._progress = 0.0
                return DwellResult(
                    event=DwellEvent.NONE,
                    progress=0.0,
                    is_rearmed=True,
                    anchor_pos=None,
                    elapsed_ms=0.0,
                    cancel_reason="cooldown_active",
                )

        # 6. Rule-based intent gating when require_stationary_intent is True (m4_full)
        if self.config.require_stationary_intent and intent_state is not None:
            if intent_state == "GESTURE_TRANSITION":
                return self.cancel_pending(reason="intent_gesture_transition")
            if intent_state == "MOVING" and inst_speed_px_s > self.config.max_stationary_speed_px_s:
                return self.cancel_pending(reason="intent_moving")

        # 7. Evaluate existing dwell anchor or establish a new anchor
        if self._anchor_pos is not None and self._start_time_s is not None:
            excursion_px = math.hypot(cx - self._anchor_pos[0], cy - self._anchor_pos[1])
            if excursion_px > self.config.move_cancel_radius_px:
                if self._progress > 0.0:
                    # Cancel active dwell due to movement exceeding move_cancel_radius_px
                    self._anchor_pos = None
                    self._start_time_s = None
                    self._progress = 0.0
                    return DwellResult(
                        event=DwellEvent.CANCELLED,
                        progress=0.0,
                        is_rearmed=True,
                        anchor_pos=None,
                        elapsed_ms=0.0,
                        cancel_reason="movement_exceeded_radius",
                    )
                else:
                    # Transit before accumulation started: slide anchor to current position
                    self._anchor_pos = (cx, cy)
                    self._start_time_s = timestamp_s
                    self._progress = 0.0
                    return DwellResult(
                        event=DwellEvent.NONE,
                        progress=0.0,
                        is_rearmed=True,
                        anchor_pos=self._anchor_pos,
                        elapsed_ms=0.0,
                        cancel_reason="transit_slide",
                    )

            # Within move_cancel_radius_px: if still in fast transit on first step, slide start time
            if self._progress == 0.0 and inst_speed_px_s > self.config.max_stationary_speed_px_s:
                self._anchor_pos = (cx, cy)
                self._start_time_s = timestamp_s
                return DwellResult(
                    event=DwellEvent.NONE,
                    progress=0.0,
                    is_rearmed=True,
                    anchor_pos=self._anchor_pos,
                    elapsed_ms=0.0,
                    cancel_reason="awaiting_stationary_speed",
                )

            elapsed_ms = max(0.0, (timestamp_s - self._start_time_s) * 1000.0)
            if self.config.require_stationary_intent and intent_state is not None and intent_state != "STATIONARY":
                # Allow initial settling while RuleBasedIntentClassifier verifies stationary_min_duration_ms
                if elapsed_ms > 150.0:
                    return self.cancel_pending(reason="intent_not_stationary")

            raw_progress = min(1.0, elapsed_ms / self.config.dwell_duration_ms)

            if elapsed_ms >= (self.config.dwell_duration_ms - 1e-6):
                if self.config.require_stationary_intent and intent_state is not None and intent_state != "STATIONARY":
                    return self.cancel_pending(reason="intent_not_stationary_at_completion")

                click_anchor = self._anchor_pos
                self._anchor_pos = None
                self._start_time_s = None
                self._progress = 0.0
                self._is_rearmed = False
                self._disarm_pos = (cx, cy)
                self._last_click_time_s = timestamp_s
                self._total_dwell_clicks += 1
                return DwellResult(
                    event=DwellEvent.DWELL_CLICK,
                    progress=1.0,
                    is_rearmed=False,
                    anchor_pos=click_anchor,
                    elapsed_ms=elapsed_ms,
                )

            self._progress = raw_progress
            return DwellResult(
                event=DwellEvent.ACCUMULATING,
                progress=self._progress,
                is_rearmed=True,
                anchor_pos=self._anchor_pos,
                elapsed_ms=elapsed_ms,
            )

        # Establish initial candidate anchor
        self._anchor_pos = (cx, cy)
        self._start_time_s = timestamp_s
        self._progress = 0.0
        return DwellResult(
            event=DwellEvent.ACCUMULATING,
            progress=0.0,
            is_rearmed=True,
            anchor_pos=self._anchor_pos,
            elapsed_ms=0.0,
        )
