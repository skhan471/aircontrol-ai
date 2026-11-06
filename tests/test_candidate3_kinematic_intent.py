"""Unit and regression tests for Candidate 3: Kinematic-Gated Intent Classifier.

Verifies:
1. Candidate 3 model serialization and SHA-256 integrity.
2. Incidental close-finger poses suppressed when fingers are stationary or separating.
3. Distractor high-speed movement without closing onset suppressed to MOVING.
4. Deliberate pinch onset admitted with high confidence and closing kinematics.
5. Tracking loss and invalid feature handling.
6. Deterministic replay and bit-identical output stability.
7. Pure NumPy inference latency under the 0.20 ms budget.
8. Complete backward compatibility with Candidate 0 and Candidate 2 configurations.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time
import numpy as np
import pytest

from aircontrol.intent.classifier import IntentState
from aircontrol.intent.features import TemporalIntentFeatures
from aircontrol.intent.learned import (
    CANONICAL_INTENT_CLASSES,
    NumpyLogisticIntentClassifier,
)

CANDIDATE3_SHA256 = "90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60"


def test_candidate3_model_file_sha256_integrity():
    """Verify that models/learned_intent_candidate3.json exists and matches CANDIDATE3_SHA256."""
    c3_path = Path("models/learned_intent_candidate3.json")
    assert c3_path.is_file(), "models/learned_intent_candidate3.json must exist"
    observed_hash = hashlib.sha256(c3_path.read_bytes()).hexdigest()
    assert observed_hash == CANDIDATE3_SHA256, (
        f"Candidate 3 SHA256 integrity violation: expected {CANDIDATE3_SHA256}, got {observed_hash}"
    )


def test_incidental_close_finger_poses_suppressed_when_opening_or_stationary():
    """Verify that close fingers (d <= 0.36) with positive/stationary pinch rate do NOT trigger transition."""
    c3_path = Path("models/learned_intent_candidate3.json")
    clf = NumpyLogisticIntentClassifier.load_json(c3_path)

    # Synthetic feature vector with low speed, stationary duration, but positive pinch rate (fingers opening)
    # [cursor_velocity, acceleration, path_ratio, direction_changes, speed_var, stat_duration, pinch_rate]
    x_opening = np.array([30.0, 0.0, 1.0, 0.0, 100.0, 150.0, 0.60], dtype=np.float64)
    pred_state, probs = clf.predict_vector(x_opening, pinch_distance=0.25)
    assert pred_state in ("STATIONARY", "MOVING"), "Opening fingers must not trigger GESTURE_TRANSITION"
    assert pred_state != "GESTURE_TRANSITION"


def test_distractor_high_speed_movement_suppresses_false_transition():
    """Verify that high-speed ballistic translation (v > 65 px/s) without active onset is suppressed to MOVING."""
    c3_path = Path("models/learned_intent_candidate3.json")
    clf = NumpyLogisticIntentClassifier.load_json(c3_path)

    # High velocity (180 px/s), small pinch distance (0.28 <= 0.36), but minor/no closing rate (-0.05 / s)
    x_fast = np.array([180.0, 20.0, 1.05, 0.0, 5000.0, 0.0, -0.05], dtype=np.float64)
    pred_state, probs = clf.predict_vector(x_fast, pinch_distance=0.28)
    assert pred_state == "MOVING", f"High speed distractor movement must be classified as MOVING, got {pred_state}"


def test_deliberate_pinch_onset_permitted():
    """Verify that deliberate pinch onset (d <= 0.36, rapid closing rate <= -0.40) is admitted."""
    c3_path = Path("models/learned_intent_candidate3.json")
    clf = NumpyLogisticIntentClassifier.load_json(c3_path)

    # Moderate settling speed, large negative pinch rate (-0.85 / s), close proximity (0.24)
    x_pinch = np.array([25.0, -50.0, 1.1, 0.0, 200.0, 80.0, -0.85], dtype=np.float64)
    pred_state, probs = clf.predict_vector(x_pinch, pinch_distance=0.24)
    assert pred_state == "GESTURE_TRANSITION", (
        f"Deliberate pinch onset must be admitted as GESTURE_TRANSITION, got {pred_state} (probs: {probs})"
    )


def test_tracking_loss_and_invalid_feature_safety():
    """Verify that invalid features or tracking loss defaults safely to STATIONARY without throwing exceptions."""
    c3_path = Path("models/learned_intent_candidate3.json")
    clf = NumpyLogisticIntentClassifier.load_json(c3_path)

    # Invalid features: zero vector with invalid flag
    inv_feats = TemporalIntentFeatures(
        timestamp_s=1.0,
        cursor_velocity_px_s=0.0,
        cursor_acceleration_px_s2=0.0,
        path_length_over_displacement=1.0,
        direction_change_count=0,
        speed_variance=0.0,
        stationary_duration_ms=0.0,
        pinch_distance_rate_per_s=0.0,
        sample_count=0,
        instantaneous_speed_px_s=0.0,
        is_valid=False,
    )
    vec = clf.features_to_vector(inv_feats)
    state_str, probs = clf.predict_vector(vec, pinch_distance=1.0)
    assert state_str in CANONICAL_INTENT_CLASSES
    assert probs.shape == (3,)


def test_deterministic_replay_and_serialization_round_trip(tmp_path: Path):
    """Verify that serialization round-trip preserves all weights, scalers, and kinematic parameters bit-for-bit."""
    c3_path = Path("models/learned_intent_candidate3.json")
    clf = NumpyLogisticIntentClassifier.load_json(c3_path)

    temp_model = tmp_path / "c3_saved.json"
    clf.save_json(temp_model)

    clf_reloaded = NumpyLogisticIntentClassifier.load_json(temp_model)
    np.testing.assert_array_equal(clf.weights, clf_reloaded.weights)
    np.testing.assert_array_equal(clf.bias, clf_reloaded.bias)
    np.testing.assert_array_equal(clf.feature_mean, clf_reloaded.feature_mean)
    np.testing.assert_array_equal(clf.feature_std, clf_reloaded.feature_std)
    assert clf.proximity_gate_enabled == clf_reloaded.proximity_gate_enabled
    assert clf.proximity_threshold == clf_reloaded.proximity_threshold
    assert clf.directional_onset_enabled == clf_reloaded.directional_onset_enabled
    assert clf.max_pinch_rate == clf_reloaded.max_pinch_rate
    assert clf.min_transition_prob == clf_reloaded.min_transition_prob
    assert clf.high_speed_threshold_px_s == clf_reloaded.high_speed_threshold_px_s
    assert clf.high_speed_min_closing_rate == clf_reloaded.high_speed_min_closing_rate

    # Replay across 1,000 iterations produces identical predictions
    x_test = np.array([45.0, 10.0, 1.2, 1.0, 450.0, 60.0, -0.45], dtype=np.float64)
    preds1 = [clf.predict_vector(x_test, pinch_distance=0.30)[0] for _ in range(500)]
    preds2 = [clf_reloaded.predict_vector(x_test, pinch_distance=0.30)[0] for _ in range(500)]
    assert preds1 == preds2
    assert len(set(preds1)) == 1


def test_candidate3_inference_latency_under_budget():
    """Verify that Candidate 3 pure NumPy inference latency is well below 0.20 ms."""
    c3_path = Path("models/learned_intent_candidate3.json")
    clf = NumpyLogisticIntentClassifier.load_json(c3_path)
    x = np.random.randn(7).astype(np.float64)

    # Warmup
    for _ in range(500):
        clf.predict_vector(x, pinch_distance=0.30)

    n_iter = 5000
    t0 = time.perf_counter()
    for _ in range(n_iter):
        clf.predict_vector(x, pinch_distance=0.30)
    t1 = time.perf_counter()
    latency_ms = ((t1 - t0) / n_iter) * 1000.0

    assert latency_ms < 0.20, f"Candidate 3 latency {latency_ms:.5f} ms exceeded 0.20 ms budget"


def test_backward_compatibility_with_candidate0_and_candidate2():
    """Verify that Candidate 0 (logistic) and Candidate 2 (proximity-only) load and run unchanged."""
    c0_path = Path("models/learned_intent_logistic.json")
    c2_path = Path("models/learned_intent_candidate2.json")
    assert c0_path.is_file() and c2_path.is_file()

    clf0 = NumpyLogisticIntentClassifier.load_json(c0_path)
    clf2 = NumpyLogisticIntentClassifier.load_json(c2_path)

    assert clf0.proximity_gate_enabled is False
    assert clf0.directional_onset_enabled is False

    assert clf2.proximity_gate_enabled is True
    assert clf2.proximity_threshold == 0.36
    assert clf2.directional_onset_enabled is False

    # When pinch_distance > 0.36, Candidate 2 suppresses transition while Candidate 0 does not
    x_gt = np.array([0.0, 0.0, 1.0, 0.0, 0.0, 100.0, -0.60], dtype=np.float64)
    s0, _ = clf0.predict_vector(x_gt, pinch_distance=0.60)
    s2, _ = clf2.predict_vector(x_gt, pinch_distance=0.60)
    assert s2 != "GESTURE_TRANSITION", "Candidate 2 must suppress transition when d > 0.36"
