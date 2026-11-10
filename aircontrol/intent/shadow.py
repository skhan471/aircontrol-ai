"""Observation-only shadow-mode intent recognition engine (Milestone 6 Phase 1).

Enforces strict architectural boundaries:
- 0.0% dispatch authority (cannot invoke ActionBackend or OS mouse events).
- Decoupled from ActionDispatcher state machines and coordinate mappers.
- Fails open: on missing model, hash mismatch, or runtime exceptions, safely degrades
  without disrupting rule-based mouse control.
"""

from __future__ import annotations

import collections
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple
import time

import numpy as np

from aircontrol.intent.classifier import IntentState
from aircontrol.intent.features import (
    FEATURE_NAMES,
    TemporalIntentFeatureExtractor,
    TemporalIntentFeatures,
)
from aircontrol.intent.learned import (
    CANONICAL_INTENT_CLASSES,
    NumpyLogisticIntentClassifier,
)

logger = logging.getLogger("aircontrol.intent.shadow")

ACCEPTED_CANDIDATE3_SHA256 = (
    "90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60"
)
DEFAULT_SHADOW_MODEL_PATH = "models/learned_intent_candidate3.json"
SHADOW_TELEMETRY_SCHEMA_VERSION = "1.0"


def compute_file_sha256(path: Path) -> str:
    """Compute lowercase SHA-256 digest of a file."""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


@dataclass(frozen=True)
class ShadowIntentResult:
    """Observation-only result produced by the shadow intent inference engine."""

    schema_version: str
    model_version: str
    model_sha256: str
    predicted_state: Optional[str]
    probabilities: Dict[str, float]
    raw_state: Optional[str]
    kinematic_gate_passed: bool
    feature_latency_ms: float
    classifier_latency_ms: float
    total_overhead_ms: float
    features: Dict[str, float]
    dispatch_authority: float = 0.0
    is_fallback: bool = False
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a versioned telemetry dictionary conforming to schema v1.0."""
        return {
            "schema_version": self.schema_version,
            "model_version": self.model_version,
            "model_sha256": self.model_sha256,
            "state": self.predicted_state,
            "probabilities": self.probabilities,
            "raw_state": self.raw_state,
            "kinematic_gate_passed": self.kinematic_gate_passed,
            "timing_ms": {
                "feature_ms": round(self.feature_latency_ms, 4),
                "classifier_ms": round(self.classifier_latency_ms, 4),
                "total_overhead_ms": round(self.total_overhead_ms, 4),
            },
            "features": self.features,
            "dispatch_authority": self.dispatch_authority,
            "is_fallback": self.is_fallback,
            "error": self.error,
        }


class ShadowIntentEngine:
    """Observation-only learned intent classifier running concurrently in the pipeline.

    Architectural guarantees:
    - Never triggers OS click dispatches or Win32 mouse calls.
    - Never influences ActionDispatcher, coordinate mapping, latching, or coordinator.
    - Verified SHA-256 model loading with automatic fail-open degradation on error.
    - Separate measurement of feature extraction latency vs pure classifier latency.
    """

    def __init__(
        self,
        model_path: Path = Path(DEFAULT_SHADOW_MODEL_PATH),
        expected_sha256: str = ACCEPTED_CANDIDATE3_SHA256,
        feature_extractor: Optional[TemporalIntentFeatureExtractor] = None,
        model_version: str = "Candidate3-KinematicGated",
    ) -> None:
        self.model_path = Path(model_path)
        self.expected_sha256 = expected_sha256.strip().lower()
        self.model_version = model_version
        self.is_active = False
        self.observed_sha256 = ""
        self.init_error: Optional[str] = None

        self.classifier: Optional[NumpyLogisticIntentClassifier] = None
        self.feature_extractor = (
            feature_extractor if feature_extractor is not None else TemporalIntentFeatureExtractor()
        )
        self._x_vec_buf = np.empty((7,), dtype=np.float64)

        # Rolling latency statistics (up to 10,000 frames)
        self._window_size = 10000
        self._classifier_latencies: Deque[float] = collections.deque(maxlen=self._window_size)
        self._classifier_latencies_all: Deque[float] = collections.deque(maxlen=self._window_size)
        self._feature_latencies: Deque[float] = collections.deque(maxlen=self._window_size)
        self._overhead_latencies: Deque[float] = collections.deque(maxlen=self._window_size)
        self._overhead_latencies_active: Deque[float] = collections.deque(maxlen=self._window_size)
        self._overhead_latencies_fallback: Deque[float] = collections.deque(maxlen=self._window_size)
        self._processed_frames = 0
        self._fallback_count = 0

        self._load_and_validate_model()

    def _load_and_validate_model(self) -> None:
        """Validate frozen SHA-256 digest and load pure-NumPy classifier."""
        if not self.model_path.is_file():
            self.init_error = f"Model file not found: {self.model_path}"
            logger.warning("ShadowIntentEngine: %s. Disabling shadow mode.", self.init_error)
            return

        try:
            self.observed_sha256 = compute_file_sha256(self.model_path)
        except Exception as e:
            self.init_error = f"Failed to compute model SHA-256: {e}"
            logger.warning("ShadowIntentEngine: %s. Disabling shadow mode.", self.init_error)
            return

        if self.observed_sha256 != self.expected_sha256:
            self.init_error = (
                f"FROZEN MODEL SHA256 INTEGRITY MISMATCH! "
                f"Expected: {self.expected_sha256}, Observed: {self.observed_sha256}"
            )
            logger.warning("ShadowIntentEngine: %s. Disabling shadow mode.", self.init_error)
            return

        try:
            self.classifier = NumpyLogisticIntentClassifier.load_json(self.model_path)
            self.is_active = True
            self.init_error = None
            logger.info(
                "ShadowIntentEngine: Successfully loaded model %s (SHA256: %s)",
                self.model_path,
                self.observed_sha256,
            )
        except Exception as e:
            self.init_error = f"Failed to deserialize model JSON: {e}"
            logger.warning("ShadowIntentEngine: %s. Disabling shadow mode.", self.init_error)
            self.is_active = False

    def reset(self) -> None:
        """Reset internal feature extractor window (e.g. on tracking loss or camera reconnect)."""
        self.feature_extractor.reset()

    def process_frame(
        self,
        timestamp_s: float,
        cursor_pos: Optional[Tuple[float, float]],
        pinch_distance: float = 0.50,
        has_hand: bool = True,
        existing_features: Optional[TemporalIntentFeatures] = None,
    ) -> ShadowIntentResult:
        """Evaluate observation-only shadow intent for a single camera frame.

        Args:
            timestamp_s: Monotonic frame timestamp in seconds.
            cursor_pos: Screen coordinates (x, y) or None if tracking lost.
            pinch_distance: Normalized thumb-index distance.
            has_hand: Tracking presence flag.
            existing_features: Optional pre-computed features from rule classifier.

        Returns:
            ShadowIntentResult containing prediction, probabilities, timing, and metadata.
        """
        t_overhead_start_ns = time.perf_counter_ns()
        self._processed_frames += 1

        # 1. Check if model is initialized and active
        if not self.is_active or self.classifier is None:
            self._fallback_count += 1
            overhead_ms = (time.perf_counter_ns() - t_overhead_start_ns) / 1e6
            self._overhead_latencies.append(overhead_ms)
            self._overhead_latencies_fallback.append(overhead_ms)
            self._classifier_latencies_all.append(0.0)
            self._overhead_latencies_fallback.append(overhead_ms)
            self._classifier_latencies_all.append(0.0)
            self._feature_latencies.append(0.0)
            return ShadowIntentResult(
                schema_version=SHADOW_TELEMETRY_SCHEMA_VERSION,
                model_version=self.model_version,
                model_sha256=self.observed_sha256,
                predicted_state=None,
                probabilities={},
                raw_state=None,
                kinematic_gate_passed=False,
                feature_latency_ms=0.0,
                classifier_latency_ms=0.0,
                total_overhead_ms=overhead_ms,
                features={},
                dispatch_authority=0.0,
                is_fallback=True,
                error=self.init_error or "shadow_engine_inactive",
            )

        # 2. Extract or reuse temporal interaction features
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
                    has_hand=has_hand,
                )
            except Exception as e:
                logger.debug("Feature extraction error in shadow engine: %s", e)
                features = None

        t_feat_end_ns = time.perf_counter_ns()
        feature_ms = (t_feat_end_ns - t_feat_start_ns) / 1e6
        self._feature_latencies.append(feature_ms)

        # 3. Handle tracking dropout or invalid features safely
        if not has_hand or features is None or not features.is_valid:
            if not has_hand:
                self.feature_extractor.reset()
            self._fallback_count += 1
            overhead_ms = (time.perf_counter_ns() - t_overhead_start_ns) / 1e6
            self._overhead_latencies.append(overhead_ms)
            self._overhead_latencies_fallback.append(overhead_ms)
            self._classifier_latencies_all.append(0.0)
            return ShadowIntentResult(
                schema_version=SHADOW_TELEMETRY_SCHEMA_VERSION,
                model_version=self.model_version,
                model_sha256=self.observed_sha256,
                predicted_state=None,
                probabilities={},
                raw_state=None,
                kinematic_gate_passed=False,
                feature_latency_ms=feature_ms,
                classifier_latency_ms=0.0,
                total_overhead_ms=overhead_ms,
                features={},
                dispatch_authority=0.0,
                is_fallback=True,
                error=None if not has_hand else "invalid_features",
            )

        # 4. Run ultra-fast zero-allocation classifier evaluation
        t_clf_start_ns = time.perf_counter_ns()
        try:
            if hasattr(self.classifier, "predict_fast"):
                state_str, probs_tup, raw_state_str, kinematic_gate_passed = self.classifier.predict_fast(
                    features.cursor_velocity_px_s,
                    features.cursor_acceleration_px_s2,
                    features.path_length_over_displacement,
                    float(features.direction_change_count),
                    features.speed_variance,
                    features.stationary_duration_ms,
                    features.pinch_distance_rate_per_s,
                    pinch_distance=pinch_distance,
                )
            else:
                self._x_vec_buf[0] = features.cursor_velocity_px_s
                self._x_vec_buf[1] = features.cursor_acceleration_px_s2
                self._x_vec_buf[2] = features.path_length_over_displacement
                self._x_vec_buf[3] = float(features.direction_change_count)
                self._x_vec_buf[4] = features.speed_variance
                self._x_vec_buf[5] = features.stationary_duration_ms
                self._x_vec_buf[6] = features.pinch_distance_rate_per_s

                state_str, probs = self.classifier.predict_vector(
                    self._x_vec_buf, pinch_distance=pinch_distance
                )
                raw_idx = int(np.argmax(probs))
                raw_state_str = self.classifier.classes[raw_idx]
                kinematic_gate_passed = bool(
                    state_str == raw_state_str
                    or (raw_state_str != "GESTURE_TRANSITION")
                )
                probs_tup = (float(probs[0]), float(probs[1]), float(probs[2]))
            error_msg = None
        except Exception as exc:
            logger.warning("Classifier inference exception in shadow engine: %s", exc)
            state_str = "STATIONARY"
            probs_tup = (1.0, 0.0, 0.0)
            raw_state_str = "STATIONARY"
            kinematic_gate_passed = False
            error_msg = str(exc)
            self._fallback_count += 1

        t_clf_end_ns = time.perf_counter_ns()
        classifier_ms = (t_clf_end_ns - t_clf_start_ns) / 1e6
        self._classifier_latencies.append(classifier_ms)
        self._classifier_latencies_all.append(classifier_ms)

        total_overhead_ms = (time.perf_counter_ns() - t_overhead_start_ns) / 1e6
        self._overhead_latencies.append(total_overhead_ms)
        self._overhead_latencies_active.append(total_overhead_ms)

        prob_dict = {
            "STATIONARY": round(probs_tup[0], 4),
            "MOVING": round(probs_tup[1], 4),
            "GESTURE_TRANSITION": round(probs_tup[2], 4),
        }

        feat_dict = {
            "cursor_velocity_px_s": round(features.cursor_velocity_px_s, 2),
            "cursor_acceleration_px_s2": round(features.cursor_acceleration_px_s2, 2),
            "path_length_over_displacement": round(features.path_length_over_displacement, 4),
            "direction_change_count": features.direction_change_count,
            "speed_variance": round(features.speed_variance, 2),
            "stationary_duration_ms": round(features.stationary_duration_ms, 2),
            "pinch_distance_rate_per_s": round(features.pinch_distance_rate_per_s, 4),
        }

        return ShadowIntentResult(
            schema_version=SHADOW_TELEMETRY_SCHEMA_VERSION,
            model_version=self.model_version,
            model_sha256=self.observed_sha256,
            predicted_state=state_str,
            probabilities=prob_dict,
            raw_state=raw_state_str,
            kinematic_gate_passed=kinematic_gate_passed,
            feature_latency_ms=feature_ms,
            classifier_latency_ms=classifier_ms,
            total_overhead_ms=total_overhead_ms,
            features=feat_dict,
            dispatch_authority=0.0,
            is_fallback=bool(error_msg is not None),
            error=error_msg,
        )

    def get_latency_summary(self) -> Dict[str, Any]:
        """Compute aggregate latency statistics over the rolling history window."""
        def calc_stats(latencies: Deque[float]) -> Dict[str, float]:
            if not latencies:
                return {
                    "count": 0,
                    "mean_ms": 0.0,
                    "p50_ms": 0.0,
                    "p95_ms": 0.0,
                    "p99_ms": 0.0,
                    "max_ms": 0.0,
                }
            arr = np.array(latencies, dtype=np.float64)
            return {
                "count": len(arr),
                "mean_ms": round(float(np.mean(arr)), 4),
                "p50_ms": round(float(np.median(arr)), 4),
                "p95_ms": round(float(np.percentile(arr, 95)), 4),
                "p99_ms": round(float(np.percentile(arr, 99)), 4),
                "max_ms": round(float(np.max(arr)), 4),
            }

        clf_active = calc_stats(self._classifier_latencies)
        clf_all = calc_stats(self._classifier_latencies_all)
        ovh_active = calc_stats(self._overhead_latencies_active)
        ovh_fallback = calc_stats(self._overhead_latencies_fallback)
        ovh_all = calc_stats(self._overhead_latencies)
        feat_all = calc_stats(self._feature_latencies)

        return {
            "processed_frames": self._processed_frames,
            "fallback_frames": self._fallback_count,
            "classifier_latency": clf_active,
            "feature_latency": feat_all,
            "total_overhead": ovh_all,
            "classifier_latency_all_frames": clf_all,
            "total_overhead_active_frames": ovh_active,
            "total_overhead_fallback_frames": ovh_fallback,
            "reconciliation": {
                "active_frame_count": clf_active["count"],
                "fallback_frame_count": ovh_fallback["count"],
                "total_frame_count": ovh_all["count"],
                "mean_classifier_active_ms": clf_active["mean_ms"],
                "mean_overhead_active_ms": ovh_active["mean_ms"],
                "mean_overhead_all_ms": ovh_all["mean_ms"],
                "mean_classifier_all_ms": clf_all["mean_ms"],
                "explanation": (
                    "Classifier latency is measured only during active frames (when hand is tracked and features are valid). "
                    "Total overhead across all frames includes fallback frames where classifier does not run (early exit ~0.015 ms), "
                    "which lowers the all-frame mean below the active-frame classifier mean."
                ),
            },
        }
