"""Phase 2 Gated Canary Safety-Veto + Active-Closing Intent Arbiter (Milestone 6 Phase 2).

Wraps the frozen Candidate 3 pure-NumPy model (`models/learned_intent_candidate3.json`,
SHA-256 verified) without modifying model weights or frozen M3/M4 baselines.

Core Safety & Arbitration Invariants:
1. Decoupled OS Boundary: Never invokes ActionBackend directly; returns structured
   arbitration decisions and dwell-safe intent states to ActionDispatcher.
2. Rising-Edge Safety-Veto Click Policy (resolves 62.28% FNR of naive positive gating):
   - Preserves PinchDetector's physical PINCH_DOWN rising edge as primary click trigger.
   - Vetoes spurious in-flight clicks ONLY when Candidate 3 predicts high-confidence
     MOVING (P(MOVING) >= transit_veto_min_prob) during rapid motion
     (cursor_velocity_px_s >= transit_veto_min_velocity_px_s).
   - Never synthesizes clicks on HOVER (0.0000% hover false-click guarantee).
3. Drag Immunity: Active drags (pinch_down_active / PINCH_HOLD / PINCH_UP) can never be
   interrupted or re-triggered by learned intent outputs.
4. Active-Closing Guard (resolves unbounded stationary_duration_ms hover saturation):
   - Requires active finger closure (pinch_distance_rate_per_s <= active_closing_rate_max,
     default -0.10 1/s) to expose GESTURE_TRANSITION; static-rate saturation frames are
     remapped cleanly to STATIONARY (protecting DwellDetector stability).
5. Fail-Closed Degradation: Any missing/corrupted model, SHA-256 mismatch, tracking loss,
   non-ACTIVE_CONTROL state (DISABLED / SUSPENDED / EMERGENCY_STOP), non-finite feature,
   runtime exception, or latency anomaly immediately falls back to zero-authority safe
   handling (veto_click=False, dispatch_authority=0.0).
"""

from __future__ import annotations

import collections
from dataclasses import dataclass
import logging
import math
from pathlib import Path
import time
from typing import Any, Deque, Dict, Optional, Tuple

import numpy as np

from aircontrol.core.config import IntentConfig
from aircontrol.core.resources import resolve_resource_path
from aircontrol.core.types import ControlState
from aircontrol.gestures.pinch import PinchEvent
from aircontrol.intent.features import (
    TemporalIntentFeatureExtractor,
    TemporalIntentFeatures,
)
from aircontrol.intent.learned import NumpyLogisticIntentClassifier
from aircontrol.intent.shadow import (
    ACCEPTED_CANDIDATE3_SHA256,
    DEFAULT_SHADOW_MODEL_PATH,
    compute_file_sha256,
)

logger = logging.getLogger("aircontrol.intent.arbiter")

ARBITER_TELEMETRY_SCHEMA_VERSION = "1.0"
ARBITER_MODEL_VERSION = "Candidate3-Phase2Canary"


@dataclass(frozen=True)
class IntentArbitrationResult:
    """Structured per-frame arbitration telemetry produced by LearnedIntentArbiter."""

    schema_version: str
    mode: str
    model_version: str
    model_sha256: str
    arbitration_decision: str
    veto_click: bool
    veto_reason: str
    effective_intent_state: Optional[str]
    model_gated_state: Optional[str]
    model_raw_state: Optional[str]
    rule_fallback_state: Optional[str]
    active_closing_passed: bool
    static_hover_remapped: bool
    pinch_distance: float
    pinch_distance_rate_per_s: float
    cursor_velocity_px_s: float
    stationary_duration_ms: float
    probabilities: Dict[str, float]
    confidence: float
    moving_probability: float
    transition_probability: float
    feature_latency_ms: float
    classifier_latency_ms: float
    arbiter_overhead_ms: float
    dispatch_authority: float
    is_fallback: bool
    fallback_reason: Optional[str] = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to versioned JSON-compatible telemetry dictionary."""
        return {
            "schema_version": self.schema_version,
            "mode": self.mode,
            "model_version": self.model_version,
            "model_sha256": self.model_sha256,
            "arbitration_decision": self.arbitration_decision,
            "veto_click": self.veto_click,
            "veto_reason": self.veto_reason,
            "effective_intent_state": self.effective_intent_state,
            "model_gated_state": self.model_gated_state,
            "model_raw_state": self.model_raw_state,
            "rule_fallback_state": self.rule_fallback_state,
            "active_closing": {
                "passed": self.active_closing_passed,
                "static_hover_remapped": self.static_hover_remapped,
                "pinch_distance": round(self.pinch_distance, 4),
                "pinch_distance_rate_per_s": round(self.pinch_distance_rate_per_s, 4),
                "cursor_velocity_px_s": round(self.cursor_velocity_px_s, 2),
                "stationary_duration_ms": round(self.stationary_duration_ms, 2),
            },
            "probabilities": self.probabilities,
            "confidence": round(self.confidence, 4),
            "moving_probability": round(self.moving_probability, 4),
            "transition_probability": round(self.transition_probability, 4),
            "timing_ms": {
                "feature_ms": round(self.feature_latency_ms, 4),
                "classifier_ms": round(self.classifier_latency_ms, 4),
                "arbiter_overhead_ms": round(self.arbiter_overhead_ms, 4),
            },
            "dispatch_authority": self.dispatch_authority,
            "is_fallback": self.is_fallback,
            "fallback_reason": self.fallback_reason,
            "error": self.error,
        }


class LearnedIntentArbiter:
    """Milestone 6 Phase 2 Gated Canary Safety-Veto + Active-Closing Arbiter.

    Opt-in only (`config.intent.mode == "learned_canary"`). Never modifies the frozen
    Candidate 3 model artifact and immediately falls back to zero-authority safe
    handling on any integrity, tracking, safety-state, numeric, or latency anomaly.
    """

    def __init__(
        self,
        config: Optional[IntentConfig] = None,
        model_path: Optional[Path] = None,
        expected_sha256: Optional[str] = None,
        feature_extractor: Optional[TemporalIntentFeatureExtractor] = None,
        enforce_latency_guard: bool = True,
    ) -> None:
        self.config = config or IntentConfig()
        self.model_path = resolve_resource_path(
            model_path
            if model_path is not None
            else (self.config.shadow_model_path or DEFAULT_SHADOW_MODEL_PATH)
        )
        self.expected_sha256 = (
            expected_sha256
            if expected_sha256 is not None
            else (self.config.shadow_expected_sha256 or ACCEPTED_CANDIDATE3_SHA256)
        ).strip().lower()

        self.active_closing_rate_max = float(self.config.canary_active_closing_rate_max)
        self.transit_veto_enabled = bool(self.config.canary_transit_veto_enabled)
        self.transit_veto_min_prob = float(self.config.canary_transit_veto_min_prob)
        self.transit_veto_min_velocity_px_s = float(self.config.canary_transit_veto_min_velocity_px_s)
        self.max_latency_ms = float(self.config.canary_max_latency_ms)
        self.max_rolling_mean_latency_ms = float(self.config.canary_max_rolling_mean_latency_ms)
        self.enforce_latency_guard = bool(enforce_latency_guard)

        self.is_active: bool = False
        self.observed_sha256: str = ""
        self.init_error: Optional[str] = None
        self.classifier: Optional[NumpyLogisticIntentClassifier] = None
        self.feature_extractor = (
            feature_extractor
            if feature_extractor is not None
            else TemporalIntentFeatureExtractor(config=self.config)
        )

        # Rolling 100-frame O(1) latency anomaly tracker
        self._rolling_window_len = 100
        self._recent_clf_ms: Deque[float] = collections.deque(maxlen=self._rolling_window_len)
        self._recent_clf_sum: float = 0.0

        # Telemetry counters & history (capped at 10,000 samples)
        self._stats_maxlen = 10000
        self._clf_latencies_active: Deque[float] = collections.deque(maxlen=self._stats_maxlen)
        self._overhead_latencies_all: Deque[float] = collections.deque(maxlen=self._stats_maxlen)
        self._processed_frames: int = 0
        self._active_frames: int = 0
        self._fallback_frames: int = 0
        self._vetoed_clicks: int = 0
        self._allowed_clicks: int = 0
        self._static_hover_remaps: int = 0
        self._last_reset_reason: str = ""

        self._load_and_validate_model()

    def _load_and_validate_model(self) -> None:
        """Verify frozen Candidate 3 SHA-256 integrity and deserialize pure-NumPy model."""
        if not self.model_path.is_file():
            self.init_error = f"Model file not found: {self.model_path}"
            logger.warning("LearnedIntentArbiter: %s. Falling back to zero-authority rule baseline.", self.init_error)
            self.is_active = False
            return

        try:
            self.observed_sha256 = compute_file_sha256(self.model_path)
        except Exception as exc:
            self.init_error = f"Failed to hash model file: {exc}"
            logger.warning("LearnedIntentArbiter: %s. Falling back to zero-authority rule baseline.", self.init_error)
            self.is_active = False
            return

        if self.observed_sha256 != self.expected_sha256:
            self.init_error = (
                f"FROZEN MODEL SHA256 INTEGRITY MISMATCH! "
                f"Expected: {self.expected_sha256}, Observed: {self.observed_sha256}"
            )
            logger.warning("LearnedIntentArbiter: %s. Falling back to zero-authority rule baseline.", self.init_error)
            self.is_active = False
            return

        try:
            self.classifier = NumpyLogisticIntentClassifier.load_json(self.model_path)
            self.is_active = True
            self.init_error = None
            logger.info(
                "LearnedIntentArbiter: Loaded verified Candidate 3 model %s (SHA256: %s)",
                self.model_path,
                self.observed_sha256,
            )
        except Exception as exc:
            self.init_error = f"Failed to deserialize Candidate 3 JSON: {exc}"
            logger.warning("LearnedIntentArbiter: %s. Falling back to zero-authority rule baseline.", self.init_error)
            self.is_active = False

    def reset(self, reason: str = "explicit_reset") -> None:
        """Reset rolling temporal feature window and latency guard state."""
        self.feature_extractor.reset()
        self._recent_clf_ms.clear()
        self._recent_clf_sum = 0.0
        self._last_reset_reason = reason

    def _record_recent_latency(self, clf_ms: float) -> float:
        """Update O(1) 100-frame rolling mean classifier latency and return current mean."""
        if len(self._recent_clf_ms) == self._rolling_window_len:
            self._recent_clf_sum -= self._recent_clf_ms[0]
        self._recent_clf_ms.append(clf_ms)
        self._recent_clf_sum += clf_ms
        return self._recent_clf_sum / len(self._recent_clf_ms)

    def _build_fallback(
        self,
        t_start_ns: int,
        decision: str,
        fallback_reason: str,
        rule_fallback_state: Optional[str],
        pinch_distance: float,
        feature_ms: float = 0.0,
        classifier_ms: float = 0.0,
        error: Optional[str] = None,
    ) -> IntentArbitrationResult:
        """Construct a guaranteed zero-authority fail-closed fallback telemetry record."""
        self._fallback_frames += 1
        overhead_ms = (time.perf_counter_ns() - t_start_ns) / 1e6
        self._overhead_latencies_all.append(overhead_ms)
        safe_dist = float(pinch_distance) if math.isfinite(pinch_distance) else 1.0
        return IntentArbitrationResult(
            schema_version=ARBITER_TELEMETRY_SCHEMA_VERSION,
            mode="fallback_rule",
            model_version=ARBITER_MODEL_VERSION,
            model_sha256=self.observed_sha256,
            arbitration_decision=decision,
            veto_click=False,
            veto_reason="",
            effective_intent_state=None,
            model_gated_state=None,
            model_raw_state=None,
            rule_fallback_state=rule_fallback_state,
            active_closing_passed=False,
            static_hover_remapped=False,
            pinch_distance=safe_dist,
            pinch_distance_rate_per_s=0.0,
            cursor_velocity_px_s=0.0,
            stationary_duration_ms=0.0,
            probabilities={},
            confidence=0.0,
            moving_probability=0.0,
            transition_probability=0.0,
            feature_latency_ms=feature_ms,
            classifier_latency_ms=classifier_ms,
            arbiter_overhead_ms=overhead_ms,
            dispatch_authority=0.0,
            is_fallback=True,
            fallback_reason=fallback_reason,
            error=error,
        )

    def arbitrate(
        self,
        timestamp_s: float,
        cursor_pos: Optional[Tuple[float, float]],
        pinch_distance: float = 1.0,
        pinch_event: PinchEvent = PinchEvent.NONE,
        pinch_down_active: bool = False,
        control_state: ControlState = ControlState.DISABLED,
        has_hand: bool = True,
        has_scroll: bool = False,
        existing_features: Optional[TemporalIntentFeatures] = None,
        rule_intent_state: Optional[str] = None,
    ) -> IntentArbitrationResult:
        """Execute fail-closed Phase 2 Safety-Veto + Active-Closing arbitration for one frame."""
        t_start_ns = time.perf_counter_ns()
        self._processed_frames += 1

        # Priority 0: Model integrity & initialization check
        if not self.is_active or self.classifier is None:
            return self._build_fallback(
                t_start_ns=t_start_ns,
                decision="FALLBACK_ZERO_AUTHORITY",
                fallback_reason="model_inactive_or_integrity_mismatch",
                rule_fallback_state=rule_intent_state,
                pinch_distance=pinch_distance,
                error=self.init_error or "arbiter_inactive",
            )

        # Priority 1a: Tracking loss fail-closed reset
        if not has_hand or cursor_pos is None:
            self.feature_extractor.reset()
            return self._build_fallback(
                t_start_ns=t_start_ns,
                decision="FALLBACK_ZERO_AUTHORITY",
                fallback_reason="tracking_lost",
                rule_fallback_state=rule_intent_state,
                pinch_distance=pinch_distance,
            )

        # Priority 1b: Safety lockout outside ACTIVE_CONTROL (DISABLED / SUSPENDED / EMERGENCY_STOP)
        if control_state != ControlState.ACTIVE_CONTROL:
            self.feature_extractor.reset()
            return self._build_fallback(
                t_start_ns=t_start_ns,
                decision="SAFETY_LOCKOUT",
                fallback_reason=f"control_state_{control_state.value.lower()}",
                rule_fallback_state=rule_intent_state,
                pinch_distance=pinch_distance,
            )

        # Priority 2: Extract or reuse temporal interaction features and validate finiteness
        t_feat_start_ns = time.perf_counter_ns()
        features: Optional[TemporalIntentFeatures] = None
        if existing_features is not None and getattr(existing_features, "is_valid", False):
            features = existing_features
        else:
            try:
                features = self.feature_extractor.update(
                    timestamp_s=timestamp_s,
                    cursor_pos=cursor_pos,
                    pinch_distance=pinch_distance,
                    has_hand=True,
                )
            except Exception as exc:
                logger.warning("LearnedIntentArbiter feature extraction error: %s", exc)
                return self._build_fallback(
                    t_start_ns=t_start_ns,
                    decision="FALLBACK_ZERO_AUTHORITY",
                    fallback_reason="feature_extraction_exception",
                    rule_fallback_state=rule_intent_state,
                    pinch_distance=pinch_distance,
                    feature_ms=(time.perf_counter_ns() - t_feat_start_ns) / 1e6,
                    error=str(exc),
                )
        feature_ms = (time.perf_counter_ns() - t_feat_start_ns) / 1e6

        if features is None or not features.is_valid:
            return self._build_fallback(
                t_start_ns=t_start_ns,
                decision="FALLBACK_ZERO_AUTHORITY",
                fallback_reason="invalid_features",
                rule_fallback_state=rule_intent_state,
                pinch_distance=pinch_distance,
                feature_ms=feature_ms,
            )

        v0 = float(features.cursor_velocity_px_s)
        v1 = float(features.cursor_acceleration_px_s2)
        v2 = float(features.path_length_over_displacement)
        v3 = float(features.direction_change_count)
        v4 = float(features.speed_variance)
        v5 = float(features.stationary_duration_ms)
        v6 = float(features.pinch_distance_rate_per_s)
        p_dist = float(pinch_distance)

        if not (
            math.isfinite(v0)
            and math.isfinite(v1)
            and math.isfinite(v2)
            and math.isfinite(v3)
            and math.isfinite(v4)
            and math.isfinite(v5)
            and math.isfinite(v6)
            and math.isfinite(p_dist)
        ):
            return self._build_fallback(
                t_start_ns=t_start_ns,
                decision="FALLBACK_ZERO_AUTHORITY",
                fallback_reason="non_finite_features",
                rule_fallback_state=rule_intent_state,
                pinch_distance=1.0,
                feature_ms=feature_ms,
                error="non_finite_input",
            )

        # Priority 3: Zero-allocation frozen Candidate 3 inference + latency anomaly guard
        t_clf_start_ns = time.perf_counter_ns()
        try:
            model_gated_state, probs_tup, model_raw_state, _ = self.classifier.predict_fast(
                v0, v1, v2, v3, v4, v5, v6, pinch_distance=p_dist
            )
        except Exception as exc:
            clf_ms = (time.perf_counter_ns() - t_clf_start_ns) / 1e6
            logger.warning("LearnedIntentArbiter classifier exception: %s", exc)
            return self._build_fallback(
                t_start_ns=t_start_ns,
                decision="FALLBACK_ZERO_AUTHORITY",
                fallback_reason="classifier_exception",
                rule_fallback_state=rule_intent_state,
                pinch_distance=p_dist,
                feature_ms=feature_ms,
                classifier_ms=clf_ms,
                error=str(exc),
            )
        classifier_ms = (time.perf_counter_ns() - t_clf_start_ns) / 1e6

        p0, p1, p2 = float(probs_tup[0]), float(probs_tup[1]), float(probs_tup[2])
        if not (math.isfinite(p0) and math.isfinite(p1) and math.isfinite(p2)):
            return self._build_fallback(
                t_start_ns=t_start_ns,
                decision="FALLBACK_ZERO_AUTHORITY",
                fallback_reason="non_finite_probabilities",
                rule_fallback_state=rule_intent_state,
                pinch_distance=p_dist,
                feature_ms=feature_ms,
                classifier_ms=classifier_ms,
                error="non_finite_probabilities",
            )

        rolling_mean_ms = self._record_recent_latency(classifier_ms)
        if self.enforce_latency_guard:
            if classifier_ms > self.max_latency_ms:
                return self._build_fallback(
                    t_start_ns=t_start_ns,
                    decision="FALLBACK_ZERO_AUTHORITY",
                    fallback_reason="latency_anomaly_single_frame",
                    rule_fallback_state=rule_intent_state,
                    pinch_distance=p_dist,
                    feature_ms=feature_ms,
                    classifier_ms=classifier_ms,
                    error=f"classifier_ms={classifier_ms:.4f} > {self.max_latency_ms:.4f}",
                )
            if (
                len(self._recent_clf_ms) >= self._rolling_window_len
                and rolling_mean_ms > self.max_rolling_mean_latency_ms
            ):
                return self._build_fallback(
                    t_start_ns=t_start_ns,
                    decision="FALLBACK_ZERO_AUTHORITY",
                    fallback_reason="latency_anomaly_rolling_mean",
                    rule_fallback_state=rule_intent_state,
                    pinch_distance=p_dist,
                    feature_ms=feature_ms,
                    classifier_ms=classifier_ms,
                    error=f"rolling_mean_ms={rolling_mean_ms:.4f} > {self.max_rolling_mean_latency_ms:.4f}",
                )

        self._active_frames += 1
        self._clf_latencies_active.append(classifier_ms)

        # Priority 4: Active-Closing & Open-Hand Saturation Guard
        # (blocks unbounded stationary_duration_ms hover saturation in both closed and open-hand postures)
        active_closing_passed = bool(v6 <= self.active_closing_rate_max)
        static_hover_remapped = False
        effective_state = model_gated_state
        if model_gated_state == "GESTURE_TRANSITION" and not active_closing_passed:
            # Static or opening finger posture during sustained stationary hold -> remap cleanly
            effective_state = "STATIONARY" if v0 <= 65.0 else "MOVING"
            static_hover_remapped = True
            self._static_hover_remaps += 1
        elif model_raw_state == "GESTURE_TRANSITION" and model_gated_state == "MOVING" and v0 <= 65.0:
            # Open-hand proximity-gate saturation flip: predict_fast blocked raw GESTURE_TRANSITION
            # (pinch_distance > 0.36) and broke a near-tied suppressed tail toward MOVING while
            # cursor velocity is stationary -> restore STATIONARY so DwellDetector is not aborted.
            effective_state = "STATIONARY"
            static_hover_remapped = True
            self._static_hover_remaps += 1

        # Priority 5: Drag Immunity & Rising-Edge Safety-Veto Click Arbitration
        veto_click = False
        veto_reason = ""
        dispatch_authority = 0.0

        if pinch_down_active or pinch_event in (PinchEvent.PINCH_HOLD, PinchEvent.PINCH_UP):
            # Active selection/drag or release is strictly immune to learned intent veto
            arbitration_decision = "PRESERVE_DRAG"
        elif pinch_event == PinchEvent.PINCH_DOWN and not has_scroll:
            # Rising-edge physical pinch onset: allow unless high-confidence MOVING transit veto fires
            is_transit_veto = (
                self.transit_veto_enabled
                and effective_state == "MOVING"
                and p1 >= self.transit_veto_min_prob
                and v0 >= self.transit_veto_min_velocity_px_s
            )
            if is_transit_veto:
                veto_click = True
                veto_reason = "moving_transit_veto"
                arbitration_decision = "VETO_CLICK"
                dispatch_authority = 1.0
                self._vetoed_clicks += 1
            else:
                arbitration_decision = "ALLOW_CLICK"
                self._allowed_clicks += 1
        else:
            # HOVER or SCROLL: learned intent never synthesizes clicks
            arbitration_decision = "OBSERVE_HOVER"

        prob_dict = {
            "STATIONARY": round(p0, 4),
            "MOVING": round(p1, 4),
            "GESTURE_TRANSITION": round(p2, 4),
        }
        if effective_state == "STATIONARY":
            conf = p0
        elif effective_state == "MOVING":
            conf = p1
        else:
            conf = p2

        overhead_ms = (time.perf_counter_ns() - t_start_ns) / 1e6
        self._overhead_latencies_all.append(overhead_ms)

        return IntentArbitrationResult(
            schema_version=ARBITER_TELEMETRY_SCHEMA_VERSION,
            mode="learned_canary",
            model_version=ARBITER_MODEL_VERSION,
            model_sha256=self.observed_sha256,
            arbitration_decision=arbitration_decision,
            veto_click=veto_click,
            veto_reason=veto_reason,
            effective_intent_state=effective_state,
            model_gated_state=model_gated_state,
            model_raw_state=model_raw_state,
            rule_fallback_state=rule_intent_state,
            active_closing_passed=active_closing_passed,
            static_hover_remapped=static_hover_remapped,
            pinch_distance=p_dist,
            pinch_distance_rate_per_s=v6,
            cursor_velocity_px_s=v0,
            stationary_duration_ms=v5,
            probabilities=prob_dict,
            confidence=conf,
            moving_probability=p1,
            transition_probability=p2,
            feature_latency_ms=feature_ms,
            classifier_latency_ms=classifier_ms,
            arbiter_overhead_ms=overhead_ms,
            dispatch_authority=dispatch_authority,
            is_fallback=False,
            fallback_reason=None,
            error=None,
        )

    def get_summary(self) -> Dict[str, Any]:
        """Return aggregate latency and decision summary counters."""
        def _stats(vals: Deque[float]) -> Dict[str, float]:
            if not vals:
                return {"count": 0, "mean_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0}
            arr = np.asarray(vals, dtype=np.float64)
            return {
                "count": int(len(arr)),
                "mean_ms": round(float(np.mean(arr)), 4),
                "p50_ms": round(float(np.median(arr)), 4),
                "p95_ms": round(float(np.percentile(arr, 95)), 4),
                "p99_ms": round(float(np.percentile(arr, 99)), 4),
                "max_ms": round(float(np.max(arr)), 4),
            }

        return {
            "is_active": self.is_active,
            "model_sha256": self.observed_sha256,
            "processed_frames": self._processed_frames,
            "active_frames": self._active_frames,
            "fallback_frames": self._fallback_frames,
            "allowed_clicks": self._allowed_clicks,
            "vetoed_clicks": self._vetoed_clicks,
            "static_hover_remaps": self._static_hover_remaps,
            "classifier_latency_active": _stats(self._clf_latencies_active),
            "arbiter_overhead_all": _stats(self._overhead_latencies_all),
        }
