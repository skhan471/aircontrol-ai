"""Coordinates gesture recognition, coordinate mapping, safety gating, and OS action dispatching."""

from __future__ import annotations

from dataclasses import dataclass
import time
import math
from typing import Any, Dict, List, Optional, Tuple

from aircontrol.control.backend import ActionBackend, MouseButton
from aircontrol.control.coordinator import ControlCoordinator, StateTransitionEvent
from aircontrol.control.filter import OneEuroFilter2D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.core.logger import get_logger
from aircontrol.core.types import ControlState, LandmarkPacket
from aircontrol.gestures.dwell import DwellDetector, DwellEvent
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.intent.arbiter import LearnedIntentArbiter
from aircontrol.intent.classifier import RuleBasedIntentClassifier

logger = get_logger("control.dispatcher")


@dataclass
class ActionEvent:
    """Telemetry record of actions evaluated and dispatched for each frame."""
    frame_id: int
    timestamp_ns: int
    cursor_pos: Tuple[int, int]
    raw_screen_pos: Tuple[int, int]
    pinch_event: PinchEvent
    pinch_distance: float
    coordinate_representation: str
    scroll_dy: int
    control_state: ControlState
    action_dispatched: bool
    gesture_name: str
    filtered_screen_pos: Tuple[int, int] = (0, 0)
    filter_cutoff_hz: float = 0.0
    filter_speed: float = 0.0
    intent_state: Optional[str] = None
    intent_transition_reason: str = ""
    intent_decision_info: Optional[Dict[str, Any]] = None
    dwell_progress: float = 0.0
    intent_arbiter: Optional[Dict[str, Any]] = None


class ActionDispatcher:
    """Central action controller bridging vision landmark packets with OS input execution."""

    def __init__(
        self,
        backend: ActionBackend,
        coordinator: ControlCoordinator,
        mapper: Optional[CoordinateMapper] = None,
        pinch_detector: Optional[PinchDetector] = None,
        scroll_detector: Optional[ScrollDetector] = None,
        filter: Optional[OneEuroFilter2D] = None,
        latch_enabled: bool = True,
        latch_radius_px: int = 18,
        latch_timeout_s: float = 0.20,
        intent_classifier: Optional[RuleBasedIntentClassifier] = None,
        dwell_detector: Optional[DwellDetector] = None,
        pinch_lock_enabled: bool = False,
        pinch_lock_history_s: float = 0.15,
        pinch_lock_radius_px: int = 30,
        pinch_lock_timeout_s: float = 0.25,
        pre_pinch_stabilization_max_speed_px_s: Optional[float] = 700.0,
        pinch_precedence_over_scroll: bool = True,
        learned_arbiter: Optional[LearnedIntentArbiter] = None,
    ) -> None:
        self.backend = backend
        self.coordinator = coordinator
        self.mapper = mapper or CoordinateMapper(screen_size=backend.get_screen_size())
        self.pinch_detector = pinch_detector or PinchDetector()
        self.scroll_detector = scroll_detector or ScrollDetector()
        self.filter = filter
        self.latch_enabled = latch_enabled
        self.latch_radius_px = latch_radius_px
        self.latch_timeout_s = latch_timeout_s
        self.intent_classifier = intent_classifier
        self.dwell_detector = dwell_detector
        self.pinch_lock_enabled = pinch_lock_enabled
        self.pinch_lock_history_s = pinch_lock_history_s
        self.pinch_lock_radius_px = pinch_lock_radius_px
        self.pinch_lock_timeout_s = pinch_lock_timeout_s
        self.pre_pinch_stabilization_max_speed_px_s = pre_pinch_stabilization_max_speed_px_s
        self.pinch_precedence_over_scroll = pinch_precedence_over_scroll
        self.learned_arbiter = learned_arbiter

        self._latched_cursor_pos: Optional[Tuple[int, int]] = None
        self._latched_time_ns: int = 0
        self._pos_history: List[Tuple[float, int, int, float]] = []
        self._pinch_locked_pos: Optional[Tuple[int, int]] = None
        self._pinch_locked_time_ns: int = 0
        self._pinch_lock_active: bool = False
        self._pinch_down_active: bool = False

        # Subscribe to coordinator safety transitions to reset filter, intent, and dwell state on suspension or disarm
        self.coordinator.register_state_callback(self._on_safety_transition)

    def _on_safety_transition(self, event: StateTransitionEvent) -> None:
        """Reset latch, lock, filter, intent, and dwell state on suspension, disarm, or emergency stop."""
        if event.new_state != ControlState.ACTIVE_CONTROL:
            self._latched_cursor_pos = None
            self._pinch_locked_pos = None
            self._pinch_lock_active = False
            self._pinch_down_active = False
            self._pos_history.clear()
            self.mapper.reset()
            if self.filter is not None:
                self.filter.reset()
            if self.intent_classifier is not None:
                self.intent_classifier.reset(reason="safety_suspension_reset")
            if self.learned_arbiter is not None:
                self.learned_arbiter.reset(reason="safety_suspension_reset")
            if self.dwell_detector is not None:
                self.dwell_detector.reset(reason="safety_suspension_reset")

    def reset_for_camera_reconnect(self) -> None:
        """Reset all stateful detectors, filters, and timers when camera reconnects or shuts down."""
        self._latched_cursor_pos = None
        self._pinch_locked_pos = None
        self._pinch_lock_active = False
        self._pinch_down_active = False
        self._pos_history.clear()
        self.mapper.reset()
        self.pinch_detector.reset()
        self.scroll_detector.reset()
        if self.filter is not None:
            self.filter.reset()
        if self.intent_classifier is not None:
            self.intent_classifier.reset(reason="camera_reconnect_reset")
        if self.learned_arbiter is not None:
            self.learned_arbiter.reset(reason="camera_reconnect_reset")
        if self.dwell_detector is not None:
            self.dwell_detector.reset(reason="camera_reconnect_reset")

    def process_frame(
        self,
        packet: LandmarkPacket,
        timestamp_s: Optional[float] = None,
    ) -> ActionEvent:
        """Process a LandmarkPacket, update gestures, apply filtering, and dispatch OS actions."""
        t_now = int(timestamp_s * 1e9) if timestamp_s is not None else time.perf_counter_ns()
        t_sec = timestamp_s if timestamp_s is not None else (t_now / 1e9)
        hand = packet.primary_hand

        cursor_x, cursor_y = (0, 0)
        raw_screen_x, raw_screen_y = (0, 0)
        smooth_screen_x, smooth_screen_y = (0, 0)
        fc_val = 0.0
        speed_val = 0.0
        pinch_event = PinchEvent.NONE
        pinch_dist = 1.0
        coord_rep = "pixel_2d"
        scroll_dy = 0
        dispatched = False
        gesture_name = "NONE"
        intent_state_str: Optional[str] = None
        intent_reason_str: str = ""
        intent_info_dict: Optional[Dict[str, Any]] = None
        intent_arbiter_dict: Optional[Dict[str, Any]] = None
        dwell_progress_val: float = 0.0
        dwell_event = DwellEvent.NONE

        if hand is not None:
            # 1. Map raw coordinates to screen pixels (passing timestamp_s for precision gain)
            raw_screen_x, raw_screen_y = self.mapper.map_to_screen(hand, timestamp_s=t_sec)

            # 2. Update gestures (pass frame width & height for aspect-ratio invariant 2D fallback)
            pinch_event, pinch_dist = self.pinch_detector.update(
                hand,
                image_width=packet.width,
                image_height=packet.height,
            )
            coord_rep = self.pinch_detector.last_coordinate_representation
            scroll_event = self.scroll_detector.update(hand)
            scroll_dy = scroll_event.dy

            # Update tracking safety state machine (open hand guard)
            is_open = (pinch_dist > self.pinch_detector.press_threshold)
            self.coordinator.update_tracking(has_hand=True, is_pinch_open=is_open, timestamp_s=t_sec)
            current_state = self.coordinator.state

            # 3. Apply adaptive One Euro / Low-Pass filtering
            if self.filter is not None:
                if self.pre_pinch_stabilization_max_speed_px_s is not None:
                    speed_allows_clamp = (
                        self.filter.last_speed < self.pre_pinch_stabilization_max_speed_px_s
                    )
                    in_rejected_dip = getattr(self.pinch_detector, "in_rejected_3d_dip", False)
                    is_pinching = (
                        pinch_event == PinchEvent.PINCH_HOLD
                        or (
                            (
                                pinch_event == PinchEvent.PINCH_DOWN
                                or (
                                    pinch_dist < (self.pinch_detector.press_threshold * 1.25)
                                    and not in_rejected_dip
                                )
                            )
                            and speed_allows_clamp
                        )
                    )
                else:
                    is_pinching = (
                        pinch_event in (PinchEvent.PINCH_DOWN, PinchEvent.PINCH_HOLD)
                        or pinch_dist < (self.pinch_detector.press_threshold * 1.25)
                    )
                filt_x, filt_y = self.filter.filter(
                    raw_screen_x,
                    raw_screen_y,
                    timestamp_s=t_sec,
                    is_pinching=is_pinching,
                )
                smooth_screen_x = int(round(filt_x))
                smooth_screen_y = int(round(filt_y))
                fc_val = self.filter.last_cutoff_hz
                speed_val = self.filter.last_speed
            else:
                smooth_screen_x = raw_screen_x
                smooth_screen_y = raw_screen_y
                fc_val = 0.0
                speed_val = 0.0

            # 4. Coordinate latching / Pinch-onset coordinate locking
            if self.pinch_lock_enabled:
                # Record current frame in rolling history buffer
                self._pos_history.append((t_sec, smooth_screen_x, smooth_screen_y, pinch_dist))
                # Prune history older than lookback window
                cutoff_t = t_sec - max(0.5, self.pinch_lock_history_s * 3.0)
                while self._pos_history and self._pos_history[0][0] < cutoff_t:
                    self._pos_history.pop(0)

                if pinch_event == PinchEvent.PINCH_DOWN:
                    # Genuine pinch-onset transition: find last valid pre-pinch position
                    # Look backwards in history within pinch_lock_history_s for the most uncurled frame (maximum pinch_dist)
                    locked_x, locked_y = smooth_screen_x, smooth_screen_y
                    window_start = t_sec - self.pinch_lock_history_s
                    if (
                        self.pre_pinch_stabilization_max_speed_px_s is not None
                        and self.filter is not None
                        and self.filter.last_speed >= self.pre_pinch_stabilization_max_speed_px_s
                    ):
                        max_reach = float(self.pinch_lock_radius_px)
                    else:
                        max_reach = self.pinch_lock_radius_px * 2.0

                    candidates = [
                        h for h in self._pos_history[:-1]
                        if h[0] >= window_start and math.hypot(h[1] - smooth_screen_x, h[2] - smooth_screen_y) <= max_reach
                    ]
                    if candidates:
                        best_cand = max(candidates, key=lambda h: (h[3], h[0]))
                        locked_x, locked_y = best_cand[1], best_cand[2]
                    elif len(self._pos_history) >= 2:
                        prev_f = self._pos_history[-2]
                        if math.hypot(prev_f[1] - smooth_screen_x, prev_f[2] - smooth_screen_y) <= max_reach:
                            locked_x, locked_y = prev_f[1], prev_f[2]

                    self._pinch_locked_pos = (locked_x, locked_y)
                    self._pinch_locked_time_ns = t_now
                    self._pinch_lock_active = True
                    cursor_x, cursor_y = self._pinch_locked_pos
                elif pinch_event == PinchEvent.PINCH_HOLD and self._pinch_lock_active and self._pinch_locked_pos is not None:
                    lx, ly = self._pinch_locked_pos
                    dist = math.hypot(smooth_screen_x - lx, smooth_screen_y - ly)
                    dt = (t_now - self._pinch_locked_time_ns) / 1e9
                    if dist <= self.pinch_lock_radius_px and dt <= self.pinch_lock_timeout_s:
                        cursor_x, cursor_y = self._pinch_locked_pos
                    else:
                        # Deliberate drag motion or selection interval expired -> release lock
                        self._pinch_lock_active = False
                        self._pinch_locked_pos = None
                        cursor_x, cursor_y = smooth_screen_x, smooth_screen_y
                elif pinch_event == PinchEvent.PINCH_UP:
                    if self._pinch_locked_pos is not None:
                        cursor_x, cursor_y = self._pinch_locked_pos
                    else:
                        cursor_x, cursor_y = smooth_screen_x, smooth_screen_y
                    self._pinch_lock_active = False
                    self._pinch_locked_pos = None
                elif pinch_event == PinchEvent.NONE:
                    self._pinch_lock_active = False
                    self._pinch_locked_pos = None
                    cursor_x, cursor_y = smooth_screen_x, smooth_screen_y
                else:
                    cursor_x, cursor_y = smooth_screen_x, smooth_screen_y
            elif self.latch_enabled:
                if pinch_event == PinchEvent.PINCH_DOWN:
                    self._latched_cursor_pos = (smooth_screen_x, smooth_screen_y)
                    self._latched_time_ns = t_now
                    cursor_x, cursor_y = self._latched_cursor_pos
                elif pinch_event == PinchEvent.PINCH_HOLD and self._latched_cursor_pos is not None:
                    lx, ly = self._latched_cursor_pos
                    dist = math.hypot(smooth_screen_x - lx, smooth_screen_y - ly)
                    dt = (t_now - self._latched_time_ns) / 1e9
                    if dist <= self.latch_radius_px and dt <= self.latch_timeout_s:
                        cursor_x, cursor_y = self._latched_cursor_pos
                    else:
                        # User moved outside deadzone or timeout expired -> deliberate drag
                        self._latched_cursor_pos = None
                        cursor_x, cursor_y = smooth_screen_x, smooth_screen_y
                elif pinch_event == PinchEvent.PINCH_UP:
                    if self._latched_cursor_pos is not None:
                        cursor_x, cursor_y = self._latched_cursor_pos
                    else:
                        cursor_x, cursor_y = smooth_screen_x, smooth_screen_y
                    self._latched_cursor_pos = None
                elif pinch_event == PinchEvent.NONE:
                    self._latched_cursor_pos = None
                    cursor_x, cursor_y = smooth_screen_x, smooth_screen_y
                else:
                    cursor_x, cursor_y = smooth_screen_x, smooth_screen_y
            else:
                self._latched_cursor_pos = None
                cursor_x, cursor_y = smooth_screen_x, smooth_screen_y

            has_active_pinch = (
                pinch_event in (PinchEvent.PINCH_DOWN, PinchEvent.PINCH_HOLD, PinchEvent.PINCH_UP)
                or self._pinch_down_active
            )
            effective_has_scroll = (
                scroll_event.has_scroll and not has_active_pinch
                if self.pinch_precedence_over_scroll
                else scroll_event.has_scroll
            )
            if not effective_has_scroll:
                scroll_dy = 0

            # 4b. Evaluate rule-based temporal intent recognition (observational in m4_rule_intent)
            if self.intent_classifier is not None:
                intent_decision = self.intent_classifier.update(
                    timestamp_s=t_sec,
                    cursor_pos=(float(smooth_screen_x), float(smooth_screen_y)),
                    pinch_distance=pinch_dist,
                    pinch_event=pinch_event,
                    has_scroll=scroll_event.has_scroll,
                    has_hand=True,
                )
                intent_state_str = intent_decision.state.value
                intent_reason_str = intent_decision.transition_reason
                intent_info_dict = intent_decision.decision_info

            # 4b-canary. Evaluate Phase 2 Gated Canary Safety-Veto + Active-Closing Arbiter (opt-in only)
            is_intent_vetoed = False
            if self.learned_arbiter is not None:
                existing_feats = (
                    self.intent_classifier.feature_extractor.last_features
                    if self.intent_classifier is not None
                    else None
                )
                arbiter_res = self.learned_arbiter.arbitrate(
                    timestamp_s=t_sec,
                    cursor_pos=(float(smooth_screen_x), float(smooth_screen_y)),
                    pinch_distance=pinch_dist,
                    pinch_event=pinch_event,
                    pinch_down_active=self._pinch_down_active,
                    control_state=current_state,
                    has_hand=True,
                    has_scroll=effective_has_scroll,
                    existing_features=existing_feats,
                    rule_intent_state=intent_state_str,
                )
                intent_arbiter_dict = arbiter_res.to_dict()
                if not arbiter_res.is_fallback:
                    is_intent_vetoed = arbiter_res.veto_click
                    if arbiter_res.effective_intent_state is not None:
                        intent_state_str = arbiter_res.effective_intent_state
                        intent_reason_str = arbiter_res.arbitration_decision
                    if is_intent_vetoed:
                        # Release any premature onset latch/lock so transit cursor remains fluid
                        self._latched_cursor_pos = None
                        self._pinch_locked_pos = None
                        self._pinch_lock_active = False
                        cursor_x, cursor_y = smooth_screen_x, smooth_screen_y

            # 4c. Evaluate optional dwell selection with centralized pinch-priority arbitration
            if self.dwell_detector is not None:
                dwell_res = self.dwell_detector.update(
                    timestamp_s=t_sec,
                    cursor_pos=(cursor_x, cursor_y),
                    has_hand=True,
                    control_active=(
                        current_state == ControlState.ACTIVE_CONTROL
                        and not self.coordinator.is_in_grace_period
                    ),
                    pinch_event=pinch_event,
                    pinch_pressed=self.pinch_detector.is_pressed,
                    has_scroll=scroll_event.has_scroll,
                    intent_state=intent_state_str,
                )
                dwell_event = dwell_res.event
                dwell_progress_val = dwell_res.progress

            # Ballistic movement click suppression + Phase 2 canary transit veto:
            # If cursor speed exceeds pre_pinch_stabilization_max_speed_px_s during transit,
            # or Candidate 3 high-confidence MOVING transit veto fires, suppress discrete click onset (PINCH_DOWN).
            # Active selections/drags (where _pinch_down_active is True) are never interrupted.
            is_ballistic_down = (
                pinch_event == PinchEvent.PINCH_DOWN
                and self.pre_pinch_stabilization_max_speed_px_s is not None
                and self.filter is not None
                and self.filter.last_speed >= self.pre_pinch_stabilization_max_speed_px_s
            )
            is_click_suppressed = is_ballistic_down or is_intent_vetoed

            if effective_has_scroll:
                gesture_name = f"SCROLL_{'UP' if scroll_dy > 0 else 'DOWN'}"
            elif pinch_event == PinchEvent.PINCH_DOWN and not is_click_suppressed:
                gesture_name = "PINCH_CLICK"
            elif pinch_event == PinchEvent.PINCH_HOLD:
                is_held = (self._pinch_locked_pos is not None) if self.pinch_lock_enabled else (self._latched_cursor_pos is not None)
                gesture_name = "PINCH_LATCH" if is_held else "PINCH_DRAG"
            elif pinch_event == PinchEvent.PINCH_UP:
                gesture_name = "PINCH_RELEASE"
            elif dwell_event == DwellEvent.DWELL_CLICK:
                gesture_name = "DWELL_CLICK"
            else:
                gesture_name = "HOVER"

            # 5. Gated OS input dispatch (epoch-synchronized so slow OS calls never hold coordinator lock
            # and in-flight actions cannot inject delayed OS input after emergency-stop release)
            admitted, epoch, current_state = self.coordinator.try_admit_dispatch()
            if admitted:
                try:
                    if effective_has_scroll:
                        if self.coordinator.is_epoch_valid(epoch):
                            self.backend.scroll(dx=0, dy=scroll_dy)
                            dispatched = self.coordinator.is_epoch_valid(epoch)
                    else:
                        # Move cursor
                        if self.coordinator.is_epoch_valid(epoch):
                            self.backend.move_cursor(cursor_x, cursor_y)
                            dispatched = self.coordinator.is_epoch_valid(epoch)

                        # Handle discrete clicks and drags only if safety epoch remains valid
                        # Centralized click arbitration: pinch onset always preempts dwell click
                        # Explicit prevention of repeated click dispatch during a single continuous pinch
                        if self.coordinator.is_epoch_valid(epoch):
                            if pinch_event == PinchEvent.PINCH_DOWN and not is_click_suppressed:
                                if not self._pinch_down_active:
                                    self.backend.mouse_down(MouseButton.LEFT)
                                    self._pinch_down_active = True
                            elif pinch_event == PinchEvent.PINCH_UP:
                                if self._pinch_down_active:
                                    self.backend.mouse_up(MouseButton.LEFT)
                                    self._pinch_down_active = False
                            elif dwell_event == DwellEvent.DWELL_CLICK:
                                if not self._pinch_down_active and not self.pinch_detector.is_pressed:
                                    self.backend.click(MouseButton.LEFT)
                            dispatched = self.coordinator.is_epoch_valid(epoch)
                finally:
                    if not self.coordinator.finalize_dispatch(epoch):
                        dispatched = False
                        current_state = self.coordinator.state
        else:
            # Tracking lost
            self._pinch_down_active = False
            self.coordinator.update_tracking(has_hand=False, timestamp_s=t_sec)
            current_state = self.coordinator.state

            self.mapper.reset()
            if self.filter is not None:
                self.filter.reset()

            if self.intent_classifier is not None:
                intent_decision = self.intent_classifier.update(
                    timestamp_s=t_sec,
                    cursor_pos=None,
                    has_hand=False,
                )
                intent_state_str = intent_decision.state.value
                intent_reason_str = intent_decision.transition_reason
                intent_info_dict = intent_decision.decision_info

            if self.learned_arbiter is not None:
                arbiter_res = self.learned_arbiter.arbitrate(
                    timestamp_s=t_sec,
                    cursor_pos=None,
                    pinch_distance=1.0,
                    pinch_event=PinchEvent.NONE,
                    pinch_down_active=False,
                    control_state=current_state,
                    has_hand=False,
                    rule_intent_state=intent_state_str,
                )
                intent_arbiter_dict = arbiter_res.to_dict()

            if self.dwell_detector is not None:
                self.dwell_detector.reset(reason="tracking_loss_reset")
                dwell_progress_val = 0.0

            if self.coordinator.is_in_grace_period:
                # Brief tracking loss within 150ms: preserve held-pinch state, suppress new movement/clicks/scroll
                gesture_name = "TRACKING_GRACE"
                dispatched = False
            else:
                # Grace period expired or control suspended: clear latch, lock, and release held buttons
                self._latched_cursor_pos = None
                self._pinch_locked_pos = None
                self._pinch_lock_active = False
                self._pos_history.clear()
                pinch_evt, _ = self.pinch_detector.update(None)
                self.scroll_detector.reset()
                gesture_name = "NONE"
                admitted, epoch, current_state = self.coordinator.try_admit_dispatch(allow_grace_release=True)
                if pinch_evt == PinchEvent.PINCH_UP and admitted:
                    try:
                        if self.coordinator.is_epoch_valid(epoch):
                            self.backend.mouse_up(MouseButton.LEFT)
                            dispatched = self.coordinator.is_epoch_valid(epoch)
                    finally:
                        if not self.coordinator.finalize_dispatch(epoch):
                            dispatched = False
                            current_state = self.coordinator.state

        return ActionEvent(
            frame_id=packet.frame_id,
            timestamp_ns=t_now,
            cursor_pos=(cursor_x, cursor_y),
            raw_screen_pos=(raw_screen_x, raw_screen_y),
            pinch_event=pinch_event,
            pinch_distance=pinch_dist,
            coordinate_representation=coord_rep,
            scroll_dy=scroll_dy,
            control_state=current_state,
            action_dispatched=dispatched,
            gesture_name=gesture_name,
            filtered_screen_pos=(smooth_screen_x, smooth_screen_y),
            filter_cutoff_hz=fc_val,
            filter_speed=speed_val,
            intent_state=intent_state_str,
            intent_transition_reason=intent_reason_str,
            intent_decision_info=intent_info_dict,
            dwell_progress=dwell_progress_val,
            intent_arbiter=intent_arbiter_dict,
        )
