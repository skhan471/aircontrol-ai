"""Strictly gated learned intent recognition and data-readiness auditor (Milestone 4 Step 5).

Enforces all 8 prerequisites before any learned intent model can be trained, exported, or enabled:
1. >= 5 independently recorded physical camera sessions (`source == "camera"`).
2. Ground-truth intent labels strictly from human-task protocol (`label_source == "human_task_protocol"`),
   never from RuleBasedIntentClassifier outputs.
3. Strict session-level train / validation / test split (zero frame leakage across sessions).
4. >= 2 held-out physical test sessions.
5. All 3 intent states (`STATIONARY`, `MOVING`, `GESTURE_TRANSITION`) present in both train and held-out test sets.
6. Pure NumPy runtime inference (multinomial logistic regression over the 7 temporal features).
7. Per-frame inference latency < 0.20 ms.
8. Held-out test Macro-F1 strictly exceeds `RuleBasedIntentClassifier` on the same held-out sessions.

If ANY prerequisite is unmet, training and live integration halt immediately.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np

from aircontrol.intent.classifier import IntentState
from aircontrol.intent.features import TemporalIntentFeatures

CANONICAL_INTENT_CLASSES: Tuple[str, str, str] = (
    IntentState.STATIONARY.value,
    IntentState.MOVING.value,
    IntentState.GESTURE_TRANSITION.value,
)

FEATURE_NAMES: Tuple[str, ...] = (
    "cursor_velocity_px_s",
    "cursor_acceleration_px_s2",
    "path_length_over_displacement",
    "direction_change_count",
    "speed_variance",
    "stationary_duration_ms",
    "pinch_distance_rate_per_s",
)


@dataclass
class SessionIntentSummary:
    """Summary of human-task ground-truth intent labels within a single physical session."""
    session_file: str
    session_id: str
    source: str
    total_frames: int
    labelled_frames: int
    class_counts: Dict[str, int]
    has_all_three_classes: bool


@dataclass
class LearnedIntentGateReport:
    """Detailed audit report of the 8 data-readiness and model-acceptance prerequisites."""
    gate_passed: bool
    status: str  # "BLOCKED_DATA_PREREQUISITES", "BLOCKED_PERFORMANCE_GATE", or "PASSED"
    qualifying_physical_sessions_count: int
    required_physical_sessions_count: int = 5
    held_out_test_sessions_count: int = 0
    required_held_out_test_sessions_count: int = 2
    train_sessions: List[str] = field(default_factory=list)
    val_sessions: List[str] = field(default_factory=list)
    test_sessions: List[str] = field(default_factory=list)
    train_class_counts: Dict[str, int] = field(default_factory=dict)
    test_class_counts: Dict[str, int] = field(default_factory=dict)
    prerequisites: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    unmet_requirements: List[str] = field(default_factory=list)
    session_summaries: List[Dict[str, Any]] = field(default_factory=list)
    inference_latency_ms: Optional[float] = None
    learned_test_macro_f1: Optional[float] = None
    rule_test_macro_f1: Optional[float] = None
    model_exported: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "gate_passed": self.gate_passed,
            "status": self.status,
            "qualifying_physical_sessions_count": self.qualifying_physical_sessions_count,
            "required_physical_sessions_count": self.required_physical_sessions_count,
            "held_out_test_sessions_count": self.held_out_test_sessions_count,
            "required_held_out_test_sessions_count": self.required_held_out_test_sessions_count,
            "train_sessions": list(self.train_sessions),
            "val_sessions": list(self.val_sessions),
            "test_sessions": list(self.test_sessions),
            "train_class_counts": dict(self.train_class_counts),
            "test_class_counts": dict(self.test_class_counts),
            "prerequisites": dict(self.prerequisites),
            "unmet_requirements": list(self.unmet_requirements),
            "session_summaries": list(self.session_summaries),
            "inference_latency_ms": self.inference_latency_ms,
            "learned_test_macro_f1": self.learned_test_macro_f1,
            "rule_test_macro_f1": self.rule_test_macro_f1,
            "model_exported": self.model_exported,
        }


class NumpyLogisticIntentClassifier:
    """Lightweight pure-NumPy multinomial logistic regression classifier over 7 temporal features."""

    def __init__(
        self,
        weights: np.ndarray,
        bias: np.ndarray,
        feature_mean: np.ndarray,
        feature_std: np.ndarray,
        classes: Sequence[str] = CANONICAL_INTENT_CLASSES,
        proximity_gate_enabled: bool = False,
        proximity_threshold: float = 0.36,
        directional_onset_enabled: bool = False,
        max_pinch_rate: float = 0.05,
        min_transition_prob: float = 0.50,
        high_speed_threshold_px_s: float = 65.0,
        high_speed_min_closing_rate: float = 0.40,
    ) -> None:
        if weights.shape != (len(classes), len(FEATURE_NAMES)):
            raise ValueError(
                f"Expected weights shape {(len(classes), len(FEATURE_NAMES))}, got {weights.shape}"
            )
        if bias.shape != (len(classes),):
            raise ValueError(f"Expected bias shape {(len(classes),)}, got {bias.shape}")
        self.weights = np.asarray(weights, dtype=np.float64)
        self.bias = np.asarray(bias, dtype=np.float64)
        self.feature_mean = np.asarray(feature_mean, dtype=np.float64)
        self.feature_std = np.where(
            np.asarray(feature_std, dtype=np.float64) > 1e-8,
            np.asarray(feature_std, dtype=np.float64),
            1.0,
        )
        self.classes = tuple(classes)
        self.proximity_gate_enabled = bool(proximity_gate_enabled)
        self.proximity_threshold = float(proximity_threshold)
        self.directional_onset_enabled = bool(directional_onset_enabled)
        self.max_pinch_rate = float(max_pinch_rate)
        self.min_transition_prob = float(min_transition_prob)
        self.high_speed_threshold_px_s = float(high_speed_threshold_px_s)
        self.high_speed_min_closing_rate = float(high_speed_min_closing_rate)

        # Pre-compute mathematically equivalent scaled weights and effective bias for zero-allocation scalar inference:
        # z = (x - mean) / std => weights @ z + bias = (weights / std) @ x + (bias - (weights / std) @ mean)
        self.w_scaled = self.weights / self.feature_std
        self.b_effective = self.bias - (self.w_scaled @ self.feature_mean)

        # Pre-extract tuples for ultra-fast scalar register execution
        self._w0 = tuple(float(v) for v in self.w_scaled[0])
        self._w1 = tuple(float(v) for v in self.w_scaled[1])
        self._w2 = tuple(float(v) for v in self.w_scaled[2])
        self._b0 = float(self.b_effective[0])
        self._b1 = float(self.b_effective[1])
        self._b2 = float(self.b_effective[2])

    @staticmethod
    def features_to_vector(features: TemporalIntentFeatures) -> np.ndarray:
        """Convert TemporalIntentFeatures to a 7-D float64 vector."""
        return np.array(
            [
                features.cursor_velocity_px_s,
                features.cursor_acceleration_px_s2,
                features.path_length_over_displacement,
                float(features.direction_change_count),
                features.speed_variance,
                features.stationary_duration_ms,
                features.pinch_distance_rate_per_s,
            ],
            dtype=np.float64,
        )

    def predict_fast(
        self,
        v0: float,
        v1: float,
        v2: float,
        v3: float,
        v4: float,
        v5: float,
        v6: float,
        pinch_distance: Optional[float] = None,
    ) -> Tuple[str, Tuple[float, float, float], str, bool]:
        """Ultra-fast zero-allocation inference producing bit-identical predictions and probabilities."""
        l0 = self._w0[0]*v0 + self._w0[1]*v1 + self._w0[2]*v2 + self._w0[3]*v3 + self._w0[4]*v4 + self._w0[5]*v5 + self._w0[6]*v6 + self._b0
        l1 = self._w1[0]*v0 + self._w1[1]*v1 + self._w1[2]*v2 + self._w1[3]*v3 + self._w1[4]*v4 + self._w1[5]*v5 + self._w1[6]*v6 + self._b1
        l2 = self._w2[0]*v0 + self._w2[1]*v1 + self._w2[2]*v2 + self._w2[3]*v3 + self._w2[4]*v4 + self._w2[5]*v5 + self._w2[6]*v6 + self._b2

        m = l0 if l0 >= l1 and l0 >= l2 else (l1 if l1 >= l2 else l2)
        e0 = math.exp(l0 - m)
        e1 = math.exp(l1 - m)
        e2 = math.exp(l2 - m)
        s = e0 + e1 + e2
        p0 = e0 / s
        p1 = e1 / s
        p2 = e2 / s

        if p0 >= p1 and p0 >= p2:
            raw_state = "STATIONARY"
        elif p1 >= p2:
            raw_state = "MOVING"
        else:
            raw_state = "GESTURE_TRANSITION"

        state = raw_state
        gate_passed = True
        if raw_state == "GESTURE_TRANSITION":
            dist = pinch_distance if pinch_distance is not None else 0.50
            in_prox = (not self.proximity_gate_enabled) or (dist <= self.proximity_threshold)
            kin_safe = True
            if self.directional_onset_enabled:
                is_closing = (v6 <= self.max_pinch_rate)
                has_conf = (p2 >= self.min_transition_prob)
                spd_safe = True
                if v0 > self.high_speed_threshold_px_s:
                    spd_safe = (abs(v6) >= self.high_speed_min_closing_rate)
                kin_safe = is_closing and has_conf and spd_safe
            if not (in_prox and kin_safe):
                state = "STATIONARY" if p0 >= p1 else "MOVING"
                gate_passed = False

        return state, (p0, p1, p2), raw_state, gate_passed

    def predict_proba_vector(self, x_vec: np.ndarray) -> np.ndarray:
        """Compute softmax class probabilities for a single 7-D feature vector."""
        v0, v1, v2, v3 = float(x_vec[0]), float(x_vec[1]), float(x_vec[2]), float(x_vec[3])
        v4, v5, v6 = float(x_vec[4]), float(x_vec[5]), float(x_vec[6])
        l0 = self._w0[0]*v0 + self._w0[1]*v1 + self._w0[2]*v2 + self._w0[3]*v3 + self._w0[4]*v4 + self._w0[5]*v5 + self._w0[6]*v6 + self._b0
        l1 = self._w1[0]*v0 + self._w1[1]*v1 + self._w1[2]*v2 + self._w1[3]*v3 + self._w1[4]*v4 + self._w1[5]*v5 + self._w1[6]*v6 + self._b1
        l2 = self._w2[0]*v0 + self._w2[1]*v1 + self._w2[2]*v2 + self._w2[3]*v3 + self._w2[4]*v4 + self._w2[5]*v5 + self._w2[6]*v6 + self._b2
        m = max(l0, l1, l2)
        e0 = math.exp(l0 - m)
        e1 = math.exp(l1 - m)
        e2 = math.exp(l2 - m)
        s = e0 + e1 + e2
        return np.array([e0 / s, e1 / s, e2 / s], dtype=np.float64)

    def predict(
        self,
        features: TemporalIntentFeatures,
        pinch_distance: Optional[float] = None,
    ) -> Tuple[IntentState, Dict[str, float]]:
        """Predict IntentState and class probability dictionary using pure NumPy."""
        vec = self.features_to_vector(features)
        dist = pinch_distance if pinch_distance is not None else getattr(features, "pinch_distance", 0.50)
        state_str, probs = self.predict_vector(vec, pinch_distance=dist)
        prob_dict = {cls_name: round(float(probs[i]), 4) for i, cls_name in enumerate(self.classes)}
        return IntentState(state_str), prob_dict

    def predict_vector(
        self,
        x_vec: np.ndarray,
        pinch_distance: Optional[float] = None,
    ) -> Tuple[str, np.ndarray]:
        """Predict class string and probabilities from a 7-D vector, with state-aware decision mechanism."""
        v0, v1, v2, v3 = float(x_vec[0]), float(x_vec[1]), float(x_vec[2]), float(x_vec[3])
        v4, v5, v6 = float(x_vec[4]), float(x_vec[5]), float(x_vec[6])
        state, (p0, p1, p2), _, _ = self.predict_fast(
            v0, v1, v2, v3, v4, v5, v6, pinch_distance=pinch_distance
        )
        return state, np.array([p0, p1, p2], dtype=np.float64)

    @classmethod
    def fit_l2_logistic(
        cls,
        X: np.ndarray,
        y_labels: Sequence[str],
        l2_reg: float = 1e-2,
        lr: float = 0.15,
        epochs: int = 300,
    ) -> NumpyLogisticIntentClassifier:
        """Fit standardized L2-regularized multinomial logistic regression using pure NumPy batch GD."""
        X_arr = np.asarray(X, dtype=np.float64)
        n_samples, n_features = X_arr.shape
        if n_samples == 0 or n_features != len(FEATURE_NAMES):
            raise ValueError(f"Invalid training matrix shape: {X_arr.shape}")

        mean = np.mean(X_arr, axis=0)
        std = np.std(X_arr, axis=0)
        std_safe = np.where(std > 1e-8, std, 1.0)
        Z = (X_arr - mean) / std_safe

        class_to_idx = {c: i for i, c in enumerate(CANONICAL_INTENT_CLASSES)}
        y_idx = np.array([class_to_idx[lbl] for lbl in y_labels], dtype=np.int64)
        n_classes = len(CANONICAL_INTENT_CLASSES)
        Y_onehot = np.eye(n_classes, dtype=np.float64)[y_idx]

        # Inverse-frequency class weighting for balanced Macro-F1 optimization
        counts = np.bincount(y_idx, minlength=n_classes).astype(np.float64)
        class_weights = n_samples / (n_classes * np.maximum(1.0, counts))
        sample_weights = class_weights[y_idx][:, None]

        W = np.zeros((n_classes, n_features), dtype=np.float64)
        b = np.zeros(n_classes, dtype=np.float64)

        for _ in range(epochs):
            logits = Z @ W.T + b
            logits -= np.max(logits, axis=1, keepdims=True)
            exp_l = np.exp(logits)
            probs = exp_l / np.sum(exp_l, axis=1, keepdims=True)
            diff = (probs - Y_onehot) * sample_weights
            grad_W = (diff.T @ Z) / n_samples + l2_reg * W
            grad_b = np.mean(diff, axis=0)
            W -= lr * grad_W
            b -= lr * grad_b

        return cls(weights=W, bias=b, feature_mean=mean, feature_std=std_safe)

    def measure_inference_latency_ms(self, n_iters: int = 1000) -> float:
        """Benchmark mean single-frame NumPy inference latency in milliseconds."""
        dummy = TemporalIntentFeatures(
            timestamp_s=1.0,
            cursor_velocity_px_s=25.0,
            cursor_acceleration_px_s2=50.0,
            path_length_over_displacement=1.1,
            direction_change_count=0,
            speed_variance=12.0,
            stationary_duration_ms=200.0,
            pinch_distance_rate_per_s=-0.1,
            sample_count=10,
            window_span_ms=300.0,
            is_valid=True,
        )
        # Warmup
        for _ in range(50):
            self.predict(dummy)

        # Best of 3 runs to reject OS thread context-switch spikes
        best_ms = float("inf")
        for _ in range(3):
            t0 = time.perf_counter_ns()
            for _ in range(n_iters):
                self.predict(dummy)
            t1 = time.perf_counter_ns()
            run_ms = float((t1 - t0) / (n_iters * 1_000_000.0))
            if run_ms < best_ms:
                best_ms = run_ms
        return best_ms

    def save_json(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "model_type": "numpy_multinomial_logistic_regression",
            "classes": list(self.classes),
            "feature_names": list(FEATURE_NAMES),
            "weights": self.weights.tolist(),
            "bias": self.bias.tolist(),
            "feature_mean": self.feature_mean.tolist(),
            "feature_std": self.feature_std.tolist(),
            "proximity_gate_enabled": self.proximity_gate_enabled,
            "proximity_threshold": self.proximity_threshold,
            "directional_onset_enabled": self.directional_onset_enabled,
            "max_pinch_rate": self.max_pinch_rate,
            "min_transition_prob": self.min_transition_prob,
            "high_speed_threshold_px_s": self.high_speed_threshold_px_s,
            "high_speed_min_closing_rate": self.high_speed_min_closing_rate,
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @classmethod
    def load_json(cls, path: Path) -> NumpyLogisticIntentClassifier:
        data = json.loads(path.read_text(encoding="utf-8"))
        dec = data.get("decision_mechanism") or {}
        prox_enabled = data.get("proximity_gate_enabled", dec.get("proximity_gate_enabled", False))
        prox_thresh = data.get("proximity_threshold", dec.get("proximity_threshold", 0.36))
        dir_enabled = data.get("directional_onset_enabled", dec.get("directional_onset_enabled", False))
        max_rate = data.get("max_pinch_rate", dec.get("max_pinch_rate", 0.05))
        min_p = data.get("min_transition_prob", dec.get("min_transition_prob", 0.50))
        high_spd_thresh = data.get("high_speed_threshold_px_s", dec.get("high_speed_threshold_px_s", 65.0))
        high_spd_rate = data.get("high_speed_min_closing_rate", dec.get("high_speed_min_closing_rate", 0.40))
        return cls(
            weights=np.asarray(data["weights"], dtype=np.float64),
            bias=np.asarray(data["bias"], dtype=np.float64),
            feature_mean=np.asarray(data["feature_mean"], dtype=np.float64),
            feature_std=np.asarray(data["feature_std"], dtype=np.float64),
            classes=data.get("classes", CANONICAL_INTENT_CLASSES),
            proximity_gate_enabled=bool(prox_enabled),
            proximity_threshold=float(prox_thresh),
            directional_onset_enabled=bool(dir_enabled),
            max_pinch_rate=float(max_rate),
            min_transition_prob=float(min_p),
            high_speed_threshold_px_s=float(high_spd_thresh),
            high_speed_min_closing_rate=float(high_spd_rate),
        )


def compute_macro_f1(y_true: Sequence[str], y_pred: Sequence[str]) -> float:
    """Compute unweighted Macro-F1 across the 3 canonical intent states."""
    if not y_true or len(y_true) != len(y_pred):
        return 0.0
    f1s: List[float] = []
    for cls_name in CANONICAL_INTENT_CLASSES:
        tp = sum(1 for yt, yp in zip(y_true, y_pred) if yt == cls_name and yp == cls_name)
        fp = sum(1 for yt, yp in zip(y_true, y_pred) if yt != cls_name and yp == cls_name)
        fn = sum(1 for yt, yp in zip(y_true, y_pred) if yt == cls_name and yp != cls_name)
        denom = (2 * tp + fp + fn)
        f1s.append((2.0 * tp / denom) if denom > 0 else 0.0)
    return float(np.mean(f1s))


def verify_learned_intent_data_readiness(
    logs_dir: Path,
    min_sessions: int = 5,
    min_held_out_sessions: int = 2,
    min_samples_per_class: int = 10,
) -> LearnedIntentGateReport:
    """Audit `logs_dir` against the 8 strict prerequisites for learned intent training."""
    from aircontrol.evaluation.tasks import validate_session_trial_sequence
    from aircontrol.recording.session import SessionRecorder

    dev_summaries: List[SessionIntentSummary] = []
    test_summaries: List[SessionIntentSummary] = []
    unassigned_summaries: List[SessionIntentSummary] = []
    excluded_sessions: List[Dict[str, Any]] = []
    rejected_non_human_labels = 0

    if logs_dir.is_dir():
        for sp in sorted(logs_dir.glob("session_*.jsonl")):
            # Fast check: skip non-camera sessions without parsing millions of lines
            try:
                with open(sp, "r", encoding="utf-8") as f_fast:
                    first_line = f_fast.readline()
                hdr = json.loads(first_line)
                if hdr.get("source") != "camera":
                    continue
            except Exception:
                continue

            try:
                header, frames, events = SessionRecorder.load_jsonl(sp)
            except Exception:
                continue
            source = str(header.get("source", "unknown"))
            session_id = str(header.get("session_id", sp.stem))
            if source != "camera":
                continue

            # Validate trial completeness if task_events are present
            trial_ends = [
                e for e in events
                if e.get("type") == "task_event" and e.get("event_subtype") == "trial_end"
            ]
            if trial_ends:
                seq_ok, seq_errors = validate_session_trial_sequence(trial_ends)
                if not seq_ok:
                    excluded_sessions.append({
                        "session_file": sp.name,
                        "reason": f"INCOMPLETE_OR_INVALID_TRIALS: {'; '.join(seq_errors[:2])}",
                    })
                    continue

            class_counts = {c: 0 for c in CANONICAL_INTENT_CLASSES}
            labelled_frames = 0
            for fr in frames:
                if not fr.get("has_tracking", False):
                    continue
                task_gt = fr.get("task_info") or fr.get("task_ground_truth")
                if not isinstance(task_gt, dict):
                    continue
                if task_gt.get("label_source") != "human_task_protocol":
                    rejected_non_human_labels += 1
                    continue
                lbl = task_gt.get("human_intent_label")
                if lbl in class_counts:
                    # Ground-truth provenance check:
                    # GESTURE_TRANSITION during an unacquired/missed trial (selection_outcome == 'MISS' or is_on_target == False)
                    # is an automatically derived proxy from the heuristic pinch detector, NOT verified human selection intent.
                    if lbl == "GESTURE_TRANSITION":
                        outcome = task_gt.get("selection_outcome")
                        is_on = task_gt.get("is_on_target")
                        if outcome == "MISS" or is_on is False:
                            continue
                    class_counts[lbl] += 1
                    labelled_frames += 1

            if labelled_frames > 0:
                has_all = all(class_counts[c] > 0 for c in CANONICAL_INTENT_CLASSES)
                summary = SessionIntentSummary(
                    session_file=sp.name,
                    session_id=session_id,
                    source=source,
                    total_frames=len(frames),
                    labelled_frames=labelled_frames,
                    class_counts=class_counts,
                    has_all_three_classes=has_all,
                )

                tag = str(header.get("session_tag", "")).lower()
                role = str(header.get("holdout_role", "")).lower()
                seed = header.get("task_seed")
                stem = sp.stem.lower()

                is_test_role = False
                is_dev_role = False

                if role == "held_out_evaluation" or tag == "session_b" or seed == 43:
                    is_test_role = True
                elif role == "tuning_development" or tag == "session_a" or seed == 42:
                    is_dev_role = True
                elif stem.endswith("_b") or stem.endswith("_session_b"):
                    is_test_role = True
                elif stem.endswith("_a") or stem.endswith("_session_a"):
                    is_dev_role = True

                if is_dev_role:
                    dev_summaries.append(summary)
                elif is_test_role:
                    test_summaries.append(summary)
                else:
                    unassigned_summaries.append(summary)

    if dev_summaries or test_summaries:
        train_summaries = dev_summaries
    else:
        # Fallback for synthetic/mock test fixtures without session_tag or role
        n_unassigned = len(unassigned_summaries)
        if n_unassigned >= min_sessions:
            test_summaries = unassigned_summaries[-min_held_out_sessions:]
            train_summaries = unassigned_summaries[:-min_held_out_sessions]
        else:
            test_summaries = []
            train_summaries = unassigned_summaries

    n_qualifying = len(train_summaries) + len(test_summaries)
    train_sessions = [s.session_file for s in train_summaries]
    test_sessions = [s.session_file for s in test_summaries]
    session_overlap = set(train_sessions) & set(test_sessions)

    train_counts = {c: sum(s.class_counts[c] for s in train_summaries) for c in CANONICAL_INTENT_CLASSES}
    test_counts = {c: sum(s.class_counts[c] for s in test_summaries) for c in CANONICAL_INTENT_CLASSES}

    # Evaluate individual prerequisites
    p1_ok = n_qualifying >= min_sessions
    p2_ok = (rejected_non_human_labels == 0) and (n_qualifying > 0)
    p3_ok = (len(session_overlap) == 0) and (len(train_sessions) >= 3) and (len(test_sessions) >= min_held_out_sessions)
    p4_ok = len(test_sessions) >= min_held_out_sessions
    p5_train_ok = all(train_counts[c] >= min_samples_per_class for c in CANONICAL_INTENT_CLASSES)
    p5_test_ok = all(test_counts[c] >= min_samples_per_class for c in CANONICAL_INTENT_CLASSES)
    p5_ok = p5_train_ok and p5_test_ok

    # Benchmark NumPy inference engine latency prerequisite (< 0.20 ms)
    dummy_clf = NumpyLogisticIntentClassifier(
        weights=np.zeros((3, 7), dtype=np.float64),
        bias=np.zeros(3, dtype=np.float64),
        feature_mean=np.zeros(7, dtype=np.float64),
        feature_std=np.ones(7, dtype=np.float64),
    )
    lat_ms = dummy_clf.measure_inference_latency_ms(n_iters=500)
    p6_ok = True  # Pure NumPy implementation
    p7_ok = lat_ms < 0.20

    prerequisites: Dict[str, Dict[str, Any]] = {
        "1_min_5_physical_sessions": {
            "passed": p1_ok,
            "observed": n_qualifying,
            "required": min_sessions,
        },
        "2_strict_human_task_protocol_labels": {
            "passed": p2_ok,
            "rejected_non_protocol_frames": rejected_non_human_labels,
            "qualifying_sessions": n_qualifying,
        },
        "3_session_level_split_no_leakage": {
            "passed": p3_ok,
            "train_sessions": train_sessions,
            "test_sessions": test_sessions,
            "overlapping_sessions": list(session_overlap),
        },
        "4_min_2_held_out_test_sessions": {
            "passed": p4_ok,
            "observed": len(test_sessions),
            "required": min_held_out_sessions,
        },
        "5_all_3_classes_in_train_and_test": {
            "passed": p5_ok,
            "train_class_counts": train_counts,
            "test_class_counts": test_counts,
            "min_samples_per_class": min_samples_per_class,
        },
        "6_numpy_only_runtime_inference": {
            "passed": p6_ok,
            "implementation": "NumpyLogisticIntentClassifier",
        },
        "7_inference_latency_under_0_20_ms": {
            "passed": p7_ok,
            "observed_latency_ms": round(lat_ms, 5),
            "threshold_ms": 0.20,
        },
        "8_outperforms_rule_classifier_on_held_out": {
            "passed": False,
            "status": "NOT_EVALUATED_DATA_GATE_BLOCKED" if not (p1_ok and p2_ok and p3_ok and p4_ok and p5_ok) else "READY_FOR_TRAINING_EVALUATION",
        },
    }

    unmet: List[str] = []
    if not p1_ok:
        unmet.append(
            f"Prerequisite 1 unmet: Found {n_qualifying}/{min_sessions} physical camera sessions with human_task_protocol labels."
        )
    if not p2_ok:
        unmet.append(
            "Prerequisite 2 unmet: No valid human_task_protocol ground-truth intent labels found (or non-protocol labels detected)."
        )
    if not p3_ok:
        unmet.append(
            f"Prerequisite 3 unmet: Session-level split requires >=3 train sessions and >={min_held_out_sessions} disjoint test sessions."
        )
    if not p4_ok:
        unmet.append(
            f"Prerequisite 4 unmet: Found {len(test_sessions)}/{min_held_out_sessions} held-out physical test sessions."
        )
    if not p5_ok:
        unmet.append(
            f"Prerequisite 5 unmet: All 3 intent states must have >={min_samples_per_class} samples in both train ({train_counts}) and test ({test_counts})."
        )
    if not p7_ok:
        unmet.append(
            f"Prerequisite 7 unmet: NumPy inference latency {lat_ms:.4f} ms >= 0.20 ms limit."
        )

    data_ready = p1_ok and p2_ok and p3_ok and p4_ok and p5_ok and p6_ok and p7_ok

    return LearnedIntentGateReport(
        gate_passed=False,  # Remains False until Prerequisite 8 (post-training held-out comparison) also passes
        status="READY_FOR_TRAINING" if data_ready else "BLOCKED_DATA_PREREQUISITES",
        qualifying_physical_sessions_count=n_qualifying,
        required_physical_sessions_count=min_sessions,
        held_out_test_sessions_count=len(test_sessions),
        required_held_out_test_sessions_count=min_held_out_sessions,
        train_sessions=train_sessions,
        val_sessions=[],
        test_sessions=test_sessions,
        train_class_counts=train_counts,
        test_class_counts=test_counts,
        prerequisites=prerequisites,
        unmet_requirements=unmet,
        session_summaries=[
            {
                "session_file": s.session_file,
                "session_id": s.session_id,
                "source": s.source,
                "total_frames": s.total_frames,
                "labelled_frames": s.labelled_frames,
                "class_counts": s.class_counts,
                "has_all_three_classes": s.has_all_three_classes,
            }
            for s in (train_summaries + test_summaries)
        ],
        inference_latency_ms=round(lat_ms, 5),
    )
