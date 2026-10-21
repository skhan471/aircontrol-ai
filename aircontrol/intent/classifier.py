"""Deterministic rule-based temporal intent classifier (Milestone 4 Step 2).

Classifies user interaction intent into three discrete states:
- STATIONARY
- MOVING
- GESTURE_TRANSITION

Operates on monotonic timestamps using the 7 temporal features from Step 1,
with dual-threshold hysteresis, minimum state durations in milliseconds,
explicit transition priorities, and safe resets on tracking loss or suspension.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import enum
from typing import Any, Dict, Optional, Tuple

from aircontrol.core.config import IntentConfig
from aircontrol.gestures.pinch import PinchEvent
from aircontrol.intent.features import TemporalIntentFeatureExtractor, TemporalIntentFeatures


class IntentState(str, enum.Enum):
    """Canonical interaction intent states for Milestone 4."""
    STATIONARY = "STATIONARY"
    MOVING = "MOVING"
    GESTURE_TRANSITION = "GESTURE_TRANSITION"


@dataclass(frozen=True)
class IntentDecision:
    """Structured output of the deterministic rule-based intent classifier."""
    state: IntentState
    previous_state: IntentState
    transitioned: bool
    transition_reason: str
    state_duration_ms: float
    features: TemporalIntentFeatures
    decision_info: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state.value,
            "previous_state": self.previous_state.value,
            "transitioned": self.transitioned,
            "transition_reason": self.transition_reason,
            "state_duration_ms": round(self.state_duration_ms, 2),
            "decision_info": dict(self.decision_info),
            "features": self.features.to_dict(),
        }


class RuleBasedIntentClassifier:
    """Deterministic finite-state intent recognizer with hysteresis and minimum state duration.

    Transition Priority Hierarchy:
    1. Tracking Loss / Invalid Features -> Immediate reset to STATIONARY (reason='tracking_loss_reset').
    2. Priority 1: GESTURE_TRANSITION onset (preempts minimum state duration so gesture onset is never delayed).
       Triggered when discrete gesture event (PINCH_DOWN, PINCH_UP, scroll) occurs OR when
       |pinch_distance_rate_per_s| >= gesture_pinch_rate_threshold_per_s while
       pinch_distance <= gesture_pinch_proximity_threshold.
    3. Priority 2: MOVING vs STATIONARY with dual-threshold speed hysteresis
       (stationary_enter_speed_px_s < moving_enter_speed_px_s) and minimum state duration
       (min_state_duration_ms) + continuous stationary duration requirement (stationary_min_duration_ms).
    """

    def __init__(
        self,
        config: Optional[IntentConfig] = None,
        feature_extractor: Optional[TemporalIntentFeatureExtractor] = None,
    ) -> None:
        self.config = config or IntentConfig()
        if self.config.stationary_enter_speed_px_s >= self.config.moving_enter_speed_px_s:
            raise ValueError(
                f"Hysteresis requires stationary_enter_speed_px_s ({self.config.stationary_enter_speed_px_s}) "
                f"< moving_enter_speed_px_s ({self.config.moving_enter_speed_px_s})"
            )

        self.feature_extractor = feature_extractor or TemporalIntentFeatureExtractor(config=self.config)
        self._state: IntentState = IntentState.STATIONARY
        self._state_enter_timestamp_s: Optional[float] = None
        self._last_decision: Optional[IntentDecision] = None

    @property
    def state(self) -> IntentState:
        return self._state

    @property
    def last_decision(self) -> Optional[IntentDecision]:
        return self._last_decision

    def reset(self, reason: str = "explicit_reset") -> IntentDecision:
        """Reset classifier and underlying feature window (e.g. on tracking loss or safety suspension)."""
        prev = self._state
        self.feature_extractor.reset()
        self._state = IntentState.STATIONARY
        self._state_enter_timestamp_s = None
        feats = self.feature_extractor.last_features
        self._last_decision = IntentDecision(
            state=IntentState.STATIONARY,
            previous_state=prev,
            transitioned=(prev != IntentState.STATIONARY),
            transition_reason=reason,
            state_duration_ms=0.0,
            features=feats,
            decision_info={
                "rule_priority": 0,
                "reset": True,
                "hysteresis_band_active": False,
                "min_duration_blocked": False,
            },
        )
        return self._last_decision

    def update(
        self,
        timestamp_s: float,
        cursor_pos: Optional[Tuple[float, float]],
        pinch_distance: float = 0.50,
        pinch_event: PinchEvent = PinchEvent.NONE,
        has_scroll: bool = False,
        has_hand: bool = True,
    ) -> IntentDecision:
        """Update temporal features and evaluate deterministic rule-based intent state."""
        if not has_hand or cursor_pos is None:
            return self.reset(reason="tracking_loss_reset")

        features = self.feature_extractor.update(
            timestamp_s=timestamp_s,
            cursor_pos=cursor_pos,
            pinch_distance=pinch_distance,
            has_hand=True,
        )
        if not features.is_valid:
            return self.reset(reason="invalid_features_reset")

        ts = features.timestamp_s
        prev_state = self._state

        # If large gap reset the feature window to sample_count == 1, reset state timer
        if features.sample_count <= 1 or self._state_enter_timestamp_s is None:
            self._state = IntentState.STATIONARY
            self._state_enter_timestamp_s = ts
            self._last_decision = IntentDecision(
                state=IntentState.STATIONARY,
                previous_state=prev_state,
                transitioned=(prev_state != IntentState.STATIONARY),
                transition_reason="initial_state",
                state_duration_ms=0.0,
                features=features,
                decision_info={
                    "rule_priority": 0,
                    "velocity_px_s": round(features.cursor_velocity_px_s, 2),
                    "stationary_duration_ms": round(features.stationary_duration_ms, 2),
                    "pinch_rate_per_s": round(features.pinch_distance_rate_per_s, 4),
                    "pinch_distance": round(pinch_distance, 4),
                    "hysteresis_band_active": False,
                    "min_duration_blocked": False,
                },
            )
            return self._last_decision

        elapsed_in_state_ms = max(0.0, (ts - self._state_enter_timestamp_s) * 1000.0)
        min_dur_satisfied = elapsed_in_state_ms >= (self.config.min_state_duration_ms - 1e-6)

        # Effective speed combines rolling window speed with instantaneous step speed;
        # once continuous stationary duration exceeds stationary_min_duration_ms, use instantaneous speed
        # so prior fast movement in the tail of the 300ms window does not delay STATIONARY entry.
        if features.stationary_duration_ms >= self.config.stationary_min_duration_ms:
            eff_speed = features.instantaneous_speed_px_s
        else:
            eff_speed = max(features.cursor_velocity_px_s, features.instantaneous_speed_px_s * 0.85)
        abs_pinch_rate = abs(features.pinch_distance_rate_per_s)

        # Priority 1: GESTURE_TRANSITION check
        discrete_gesture_active = (
            pinch_event in (PinchEvent.PINCH_DOWN, PinchEvent.PINCH_UP)
            or has_scroll
        )
        kinematic_gesture_onset = (
            abs_pinch_rate >= self.config.gesture_pinch_rate_threshold_per_s
            and pinch_distance <= self.config.gesture_pinch_proximity_threshold
        )
        # Exit hysteresis for GESTURE_TRANSITION (65% of entry rate threshold)
        gesture_release_rate_thresh = self.config.gesture_pinch_rate_threshold_per_s * 0.65
        kinematic_gesture_holding = (
            prev_state == IntentState.GESTURE_TRANSITION
            and abs_pinch_rate >= gesture_release_rate_thresh
            and pinch_distance <= (self.config.gesture_pinch_proximity_threshold * 1.10)
        )

        new_state = prev_state
        reason = "steady_state"
        rule_priority = 2
        hysteresis_active = False
        min_dur_blocked = False

        if discrete_gesture_active or kinematic_gesture_onset:
            # Priority 1 preempts min_state_duration_ms on onset
            rule_priority = 1
            new_state = IntentState.GESTURE_TRANSITION
            if discrete_gesture_active:
                reason = "gesture_discrete_event_active"
            else:
                reason = "gesture_pinch_rate_exceeded"
        elif kinematic_gesture_holding:
            rule_priority = 1
            new_state = IntentState.GESTURE_TRANSITION
            hysteresis_active = True
            reason = "gesture_hysteresis_hold"
        else:
            # Priority 2: Stationary vs Moving with dual-threshold hysteresis and min state duration
            if prev_state == IntentState.GESTURE_TRANSITION:
                if not min_dur_satisfied:
                    new_state = IntentState.GESTURE_TRANSITION
                    min_dur_blocked = True
                    reason = "min_state_duration_hold"
                elif (
                    eff_speed <= self.config.stationary_enter_speed_px_s
                    and features.stationary_duration_ms >= self.config.stationary_min_duration_ms
                ):
                    new_state = IntentState.STATIONARY
                    reason = "gesture_complete_to_stationary"
                else:
                    new_state = IntentState.MOVING
                    reason = "gesture_complete_to_moving"
            elif prev_state == IntentState.STATIONARY:
                if eff_speed >= self.config.moving_enter_speed_px_s:
                    if min_dur_satisfied:
                        new_state = IntentState.MOVING
                        reason = "speed_above_moving_enter_threshold"
                    else:
                        new_state = IntentState.STATIONARY
                        min_dur_blocked = True
                        reason = "min_state_duration_hold"
                elif eff_speed > self.config.stationary_enter_speed_px_s:
                    # Inside hysteresis deadband [stationary_enter, moving_enter)
                    new_state = IntentState.STATIONARY
                    hysteresis_active = True
                    reason = "hysteresis_hold_stationary"
                else:
                    new_state = IntentState.STATIONARY
                    reason = "stationary_speed_maintained"
            elif prev_state == IntentState.MOVING:
                if eff_speed <= self.config.stationary_enter_speed_px_s:
                    if features.stationary_duration_ms >= self.config.stationary_min_duration_ms:
                        if min_dur_satisfied:
                            new_state = IntentState.STATIONARY
                            reason = "stationary_duration_and_low_speed_met"
                        else:
                            new_state = IntentState.MOVING
                            min_dur_blocked = True
                            reason = "min_state_duration_hold"
                    else:
                        new_state = IntentState.MOVING
                        reason = "awaiting_stationary_min_duration"
                elif eff_speed < self.config.moving_enter_speed_px_s:
                    # Inside hysteresis deadband (stationary_enter, moving_enter)
                    new_state = IntentState.MOVING
                    hysteresis_active = True
                    reason = "hysteresis_hold_moving"
                else:
                    new_state = IntentState.MOVING
                    reason = "moving_speed_maintained"

        transitioned = (new_state != prev_state)
        if transitioned:
            self._state = new_state
            self._state_enter_timestamp_s = ts
            state_dur_ms = 0.0
        else:
            state_dur_ms = elapsed_in_state_ms

        decision_info = {
            "rule_priority": rule_priority,
            "effective_speed_px_s": round(eff_speed, 2),
            "velocity_px_s": round(features.cursor_velocity_px_s, 2),
            "stationary_duration_ms": round(features.stationary_duration_ms, 2),
            "pinch_rate_per_s": round(features.pinch_distance_rate_per_s, 4),
            "pinch_distance": round(pinch_distance, 4),
            "moving_enter_threshold_px_s": self.config.moving_enter_speed_px_s,
            "stationary_enter_threshold_px_s": self.config.stationary_enter_speed_px_s,
            "gesture_rate_threshold_per_s": self.config.gesture_pinch_rate_threshold_per_s,
            "hysteresis_band_active": hysteresis_active,
            "min_duration_blocked": min_dur_blocked,
        }

        self._last_decision = IntentDecision(
            state=self._state,
            previous_state=prev_state,
            transitioned=transitioned,
            transition_reason=reason,
            state_duration_ms=state_dur_ms,
            features=features,
            decision_info=decision_info,
        )
        return self._last_decision
