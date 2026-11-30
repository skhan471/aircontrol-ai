"""Thread-safe control state coordinator managing safe startup, emergency stop, tracking grace, and auto-suspension."""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Any, Callable, List, Optional

from aircontrol.control.backend import ActionBackend
from aircontrol.core.logger import get_logger
from aircontrol.core.types import ControlState

logger = get_logger("control.coordinator")


@dataclass(frozen=True)
class StateTransitionEvent:
    """Structured record of a safety state machine transition."""
    timestamp_ns: int
    old_state: ControlState
    new_state: ControlState
    trigger: str
    reason: str

    def __eq__(self, other: object) -> bool:
        if isinstance(other, ControlState):
            return self.new_state == other
        if isinstance(other, StateTransitionEvent):
            return (
                self.timestamp_ns == other.timestamp_ns
                and self.old_state == other.old_state
                and self.new_state == other.new_state
                and self.trigger == other.trigger
                and self.reason == other.reason
            )
        return False


class ControlCoordinator:
    """Thread-safe coordinator for the global AirControl safety state machine.

    Enforces safe startup, emergency stop latching, monotonic tracking-loss grace periods,
    and continuous open-hand reacquisition verification before resuming control.
    """

    def __init__(
        self,
        backend: ActionBackend,
        initial_state: ControlState = ControlState.DISABLED,
        grace_period_s: float = 0.150,
        reacquisition_hold_s: float = 0.300,
        safety_config: Optional[Any] = None,
    ) -> None:
        self.backend = backend
        self._state: ControlState = initial_state
        self.grace_period_s = grace_period_s
        self.reacquisition_hold_s = reacquisition_hold_s

        if safety_config is not None:
            if hasattr(safety_config, "tracking_loss_grace_ms"):
                self.grace_period_s = safety_config.tracking_loss_grace_ms / 1000.0
            if hasattr(safety_config, "reacquisition_open_ms"):
                self.reacquisition_hold_s = safety_config.reacquisition_open_ms / 1000.0

        self._lock = threading.RLock()
        self._tls = threading.local()
        self._state_callbacks: List[Callable[[StateTransitionEvent], None]] = []

        # Tracking loss and reacquisition monotonic timestamp trackers
        self._loss_start_time: Optional[float] = None
        self._reacquisition_start_time: Optional[float] = None
        self._in_grace_period: bool = False
        self._missing_frame_count: int = 0
        self._last_tracking_timestamp_s: Optional[float] = None
        self._safety_epoch: int = 0
        self.last_state_transition_latency_ms: float = 0.0
        self.last_button_release_latency_ms: float = 0.0

        if hasattr(self.backend, "set_safety_gate"):
            self.backend.set_safety_gate(self.is_backend_call_permitted)

        logger.info(
            f"ControlCoordinator initialized with safe state: {self._state.value} "
            f"(grace={self.grace_period_s*1000:.0f}ms, reacquisition={self.reacquisition_hold_s*1000:.0f}ms)"
        )

    @property
    def state(self) -> ControlState:
        with self._lock:
            return self._state

    @property
    def safety_epoch(self) -> int:
        """Monotonic counter incremented whenever active control is revoked."""
        with self._lock:
            return self._safety_epoch

    @property
    def missing_frame_count(self) -> int:
        """Consecutive frames without a valid hand detected during active control."""
        with self._lock:
            return self._missing_frame_count

    @property
    def is_in_grace_period(self) -> bool:
        """True if tracking is currently missing but within the 150ms grace threshold."""
        with self._lock:
            return self._in_grace_period and self._state == ControlState.ACTIVE_CONTROL

    def try_admit_dispatch(self, allow_grace_release: bool = False) -> tuple[bool, int, ControlState]:
        """Atomically check whether OS action dispatch is admitted without holding lock during OS I/O."""
        with self._lock:
            if allow_grace_release:
                admitted = self._state in (ControlState.ACTIVE_CONTROL, ControlState.SUSPENDED)
            else:
                admitted = (
                    self._state == ControlState.ACTIVE_CONTROL
                    and not self._in_grace_period
                )
            epoch = self._safety_epoch
            state = self._state
        self._tls.admitted_epoch = epoch if admitted else -1
        self._tls.allow_grace_release = allow_grace_release
        return admitted, epoch, state

    def is_backend_call_permitted(self) -> bool:
        """Atomic safety-epoch check invoked inside ActionBackend commit lock immediately before OS injection."""
        with self._lock:
            admitted_epoch = getattr(self._tls, "admitted_epoch", None)
            allow_grace = getattr(self._tls, "allow_grace_release", False)
            if admitted_epoch is not None and admitted_epoch != self._safety_epoch:
                return False
            if allow_grace:
                return self._state in (ControlState.ACTIVE_CONTROL, ControlState.SUSPENDED)
            return self._state == ControlState.ACTIVE_CONTROL and not self._in_grace_period

    def is_epoch_valid(self, admitted_epoch: int) -> bool:
        """Check whether the given dispatch epoch is still valid and in ACTIVE_CONTROL."""
        with self._lock:
            return (
                self._state == ControlState.ACTIVE_CONTROL
                and not self._in_grace_period
                and self._safety_epoch == admitted_epoch
            )

    def finalize_dispatch(self, admitted_epoch: int) -> bool:
        """Verify safety epoch after an in-flight backend call; if revoked during flight, force release_all()."""
        self._tls.admitted_epoch = None
        self._tls.allow_grace_release = False
        with self._lock:
            valid = (self._state == ControlState.ACTIVE_CONTROL and self._safety_epoch == admitted_epoch)
        if not valid:
            held = getattr(self.backend, "held_buttons", None)
            if held is None or len(held) > 0:
                self.backend.release_all()
        return valid

    def register_state_callback(self, callback: Callable[[StateTransitionEvent], None]) -> None:
        """Register a callback invoked whenever a safety state transition occurs."""
        with self._lock:
            self._state_callbacks.append(callback)

    def unregister_state_callback(self, callback: Callable[[StateTransitionEvent], None]) -> None:
        """Unregister a previously registered state transition callback (idempotent)."""
        with self._lock:
            try:
                self._state_callbacks.remove(callback)
            except ValueError:
                pass

    def _set_state(self, new_state: ControlState, trigger: str, reason: str = "") -> Optional[StateTransitionEvent]:
        with self._lock:
            if new_state != ControlState.ACTIVE_CONTROL:
                self._safety_epoch += 1
            if self._state == new_state:
                return None
            old_state = self._state
            self._state = new_state
            self._in_grace_period = False
            callbacks = list(self._state_callbacks)

        t_now_ns = time.perf_counter_ns()
        event = StateTransitionEvent(
            timestamp_ns=t_now_ns,
            old_state=old_state,
            new_state=new_state,
            trigger=trigger,
            reason=reason,
        )

        logger.info(f"State transition: {old_state.value} -> {new_state.value} (trigger={trigger}, reason={reason})")

        for cb in callbacks:
            try:
                cb(event)
            except Exception as e:
                logger.error(f"Error in state transition callback: {e}")

        return event

    def arm_control(self, trigger: str = "ui_arm_button", reason: str = "explicit_user_arm") -> bool:
        """Transition from DISABLED/SUSPENDED to ACTIVE_CONTROL. Rejects if in EMERGENCY_STOP."""
        with self._lock:
            if self._state == ControlState.EMERGENCY_STOP:
                logger.warning("Cannot arm control while in EMERGENCY_STOP state. Reset required first.")
                return False
            self._loss_start_time = None
            self._reacquisition_start_time = None
            self._missing_frame_count = 0

        self._set_state(ControlState.ACTIVE_CONTROL, trigger=trigger, reason=reason)
        return True

    def disarm_control(self, trigger: str = "ui_disarm_button", reason: str = "explicit_user_disarm") -> None:
        """Transition to safe DISABLED state, immediately releasing all buttons."""
        t0_ns = time.perf_counter_ns()
        commit_lock = getattr(self.backend, "_commit_lock", self._lock)
        with commit_lock:
            with self._lock:
                self._loss_start_time = None
                self._reacquisition_start_time = None
                self._missing_frame_count = 0
                self._set_state(ControlState.DISABLED, trigger=trigger, reason=reason)
                self.last_state_transition_latency_ms = (time.perf_counter_ns() - t0_ns) / 1_000_000.0
            self.backend.release_all()
            with self._lock:
                self.last_button_release_latency_ms = (time.perf_counter_ns() - t0_ns) / 1_000_000.0

    def emergency_stop(self, trigger: str = "user_initiated", reason: str = "emergency_stop") -> None:
        """Trigger global emergency stop: latches state immediately, then releases all buttons."""
        t0_ns = time.perf_counter_ns()
        logger.warning(f"EMERGENCY STOP TRIGGERED (trigger={trigger}, reason={reason})")
        commit_lock = getattr(self.backend, "_commit_lock", self._lock)
        with commit_lock:
            with self._lock:
                self._loss_start_time = None
                self._reacquisition_start_time = None
                self._missing_frame_count = 0
                self._set_state(ControlState.EMERGENCY_STOP, trigger=trigger, reason=reason)
                self.last_state_transition_latency_ms = (time.perf_counter_ns() - t0_ns) / 1_000_000.0
            self.backend.release_all()
            with self._lock:
                self.last_button_release_latency_ms = (time.perf_counter_ns() - t0_ns) / 1_000_000.0

    def reset_emergency_stop(self, trigger: str = "user_reset", reason: str = "reset_requested") -> bool:
        """Reset emergency stop back to safe DISABLED state."""
        with self._lock:
            if self._state != ControlState.EMERGENCY_STOP:
                return False

        logger.info(f"Emergency stop reset (trigger={trigger}, reason={reason})")
        self._set_state(ControlState.DISABLED, trigger=trigger, reason=reason)
        return True

    def handle_pipeline_exception(self, exc: Exception, trigger: str = "pipeline_exception") -> None:
        """Handle unhandled inference/capture exception by releasing buttons and suspending control."""
        t0_ns = time.perf_counter_ns()
        logger.error(f"Pipeline exception encountered: {exc}. Immediately suspending control.")
        commit_lock = getattr(self.backend, "_commit_lock", self._lock)
        with commit_lock:
            with self._lock:
                self._loss_start_time = None
                self._reacquisition_start_time = None
                self._missing_frame_count = 0
                self._set_state(ControlState.SUSPENDED, trigger=trigger, reason=str(exc))
                self.last_state_transition_latency_ms = (time.perf_counter_ns() - t0_ns) / 1_000_000.0
            self.backend.release_all()
            with self._lock:
                self.last_button_release_latency_ms = (time.perf_counter_ns() - t0_ns) / 1_000_000.0

    def handle_tracking_loss(self, trigger: str = "tracking_loss", reason: str = "tracking_lost") -> None:
        """Immediately suspend control and release buttons on tracking loss."""
        t0_ns = time.perf_counter_ns()
        commit_lock = getattr(self.backend, "_commit_lock", self._lock)
        with commit_lock:
            with self._lock:
                self._loss_start_time = None
                self._reacquisition_start_time = None
                self._missing_frame_count = 0
                self._set_state(ControlState.SUSPENDED, trigger=trigger, reason=reason)
                self.last_state_transition_latency_ms = (time.perf_counter_ns() - t0_ns) / 1_000_000.0
            self.backend.release_all()
            with self._lock:
                self.last_button_release_latency_ms = (time.perf_counter_ns() - t0_ns) / 1_000_000.0

    def handle_tracking_restored(self, trigger: str = "tracking_restored", reason: str = "tracking_recovered") -> None:
        """Immediately restore active control from suspension."""
        with self._lock:
            if self._state != ControlState.SUSPENDED:
                return
            self._loss_start_time = None
            self._reacquisition_start_time = None
            self._missing_frame_count = 0

        self._set_state(ControlState.ACTIVE_CONTROL, trigger=trigger, reason=reason)

    def update_tracking(
        self,
        has_hand: bool,
        is_pinch_open: bool = True,
        timestamp_s: Optional[float] = None,
    ) -> Optional[StateTransitionEvent]:
        """Update monotonic tracking status, evaluating grace periods and reacquisition guard.

        Args:
            has_hand: True if a valid hand was detected in the current frame.
            is_pinch_open: True if the detected hand is open (not in closed pinch).
            timestamp_s: Monotonic timestamp (defaults to time.perf_counter()).
        """
        now = timestamp_s if timestamp_s is not None else time.perf_counter()

        with self._lock:
            if (
                timestamp_s is not None
                and self._loss_start_time is not None
                and timestamp_s <= self._loss_start_time
            ):
                # Stale/out-of-order frame from at or before tracking-loss onset must not reset grace timer
                return None
            if timestamp_s is not None:
                self._last_tracking_timestamp_s = now
            current_state = self._state

        if current_state == ControlState.EMERGENCY_STOP or current_state == ControlState.DISABLED:
            # Latched or disabled states ignore tracking fluctuations
            with self._lock:
                self._loss_start_time = None
                self._reacquisition_start_time = None
                self._missing_frame_count = 0
            return None

        if has_hand:
            # Tracking is present
            with self._lock:
                self._missing_frame_count = 0
                if self._loss_start_time is not None:
                    # Recovered from brief dropout
                    loss_duration_ms = (now - self._loss_start_time) * 1000.0
                    self._loss_start_time = None
                    self._in_grace_period = False
                    logger.debug(f"Tracking restored within grace period ({loss_duration_ms:.1f}ms < 150ms)")

            if current_state == ControlState.SUSPENDED:
                # Reacquisition guard: require continuous open-hand for 300ms before restoring control
                if is_pinch_open:
                    if self._reacquisition_start_time is None:
                        self._reacquisition_start_time = now
                    elif (now - self._reacquisition_start_time) >= (self.reacquisition_hold_s - 1e-4):
                        # Reacquisition condition satisfied
                        self._reacquisition_start_time = None
                        return self._set_state(
                            ControlState.ACTIVE_CONTROL,
                            trigger="tracking_restored",
                            reason=f"hand open for {self.reacquisition_hold_s*1000:.0f}ms continuously",
                        )
                else:
                    # User re-entered frame with closed pinch; reset timer and block clicks
                    self._reacquisition_start_time = None
            return None
        else:
            # Tracking is absent
            with self._lock:
                self._reacquisition_start_time = None

            if current_state == ControlState.ACTIVE_CONTROL:
                with self._lock:
                    self._missing_frame_count += 1
                    if self._loss_start_time is None:
                        # Onset of tracking loss
                        self._loss_start_time = now
                        if self.grace_period_s > 0:
                            self._in_grace_period = True
                            return None

                    elapsed = now - self._loss_start_time
                    if elapsed >= self.grace_period_s:
                        # Authoritative 150ms monotonic safety deadline exceeded (frame count never extends deadline)
                        self._loss_start_time = None
                        self._in_grace_period = False
                        ev = self._set_state(
                            ControlState.SUSPENDED,
                            trigger="tracking_loss",
                            reason=f"tracking lost for {elapsed*1000:.1f}ms >= {self.grace_period_s*1000:.0f}ms",
                        )
                    else:
                        self._in_grace_period = True
                        ev = None
                if ev is not None:
                    self.backend.release_all()
                return ev
            return None
