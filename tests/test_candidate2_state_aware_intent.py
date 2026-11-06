"""Regression suite for Candidate 2 State-Aware Proximity Gate Intent Classifier."""

import time
from pathlib import Path
import numpy as np
import pytest

from aircontrol.intent.classifier import IntentState
from aircontrol.intent.features import TemporalIntentFeatures
from aircontrol.intent.learned import (
    CANONICAL_INTENT_CLASSES,
    FEATURE_NAMES,
    NumpyLogisticIntentClassifier,
)


def _make_dummy_classifier(proximity_gate_enabled: bool = True, proximity_threshold: float = 0.36):
    """Construct a mock classifier where GESTURE_TRANSITION has high logit when velocity is low."""
    # 3 classes x 7 features
    W = np.zeros((3, 7), dtype=np.float64)
    # Class 0: STATIONARY
    # Class 1: MOVING
    # Class 2: GESTURE_TRANSITION
    # Give GESTURE_TRANSITION a high bias so it wins argmax by default
    bias = np.array([1.0, 0.5, 3.0], dtype=np.float64)
    mean = np.zeros(7, dtype=np.float64)
    std = np.ones(7, dtype=np.float64)
    return NumpyLogisticIntentClassifier(
        weights=W,
        bias=bias,
        feature_mean=mean,
        feature_std=std,
        proximity_gate_enabled=proximity_gate_enabled,
        proximity_threshold=proximity_threshold,
    )


def test_proximity_gate_suppresses_transition_when_fingers_open():
    clf = _make_dummy_classifier(proximity_gate_enabled=True, proximity_threshold=0.36)
    
    # Open fingers: pinch_distance = 0.55 > 0.36
    feats_open = TemporalIntentFeatures(
        timestamp_s=1.0,
        is_valid=True,
        pinch_distance=0.55,
    )
    state, probs = clf.predict(feats_open)
    
    # Logistic model naturally predicts GESTURE_TRANSITION (probs[2] is highest),
    # but proximity gate must suppress it because fingers are open (d > 0.36).
    # Fallback chooses between STAT (probs[0]) and MOV (probs[1]). Since bias[0] > bias[1], STAT wins.
    assert state == IntentState.STATIONARY
    assert probs["GESTURE_TRANSITION"] > probs["STATIONARY"]  # Raw model probability still reported accurately


def test_proximity_gate_permits_transition_when_fingers_pinched():
    clf = _make_dummy_classifier(proximity_gate_enabled=True, proximity_threshold=0.36)
    
    # Pinched fingers: pinch_distance = 0.25 <= 0.36
    feats_closed = TemporalIntentFeatures(
        timestamp_s=1.0,
        is_valid=True,
        pinch_distance=0.25,
    )
    state, probs = clf.predict(feats_closed)
    assert state == IntentState.GESTURE_TRANSITION


def test_disabled_proximity_gate_preserves_candidate0_argmax():
    clf = _make_dummy_classifier(proximity_gate_enabled=False)
    
    # Open fingers: pinch_distance = 0.65
    feats_open = TemporalIntentFeatures(
        timestamp_s=1.0,
        is_valid=True,
        pinch_distance=0.65,
    )
    state, probs = clf.predict(feats_open)
    # When disabled, pure argmax is preserved, so GESTURE_TRANSITION is returned
    assert state == IntentState.GESTURE_TRANSITION


def test_predict_vector_with_proximity_gate():
    clf = _make_dummy_classifier(proximity_gate_enabled=True, proximity_threshold=0.36)
    dummy_x = np.zeros(7, dtype=np.float64)
    
    # Case 1: Open fingers
    pred_state_open, probs_open = clf.predict_vector(dummy_x, pinch_distance=0.60)
    assert pred_state_open == "STATIONARY"
    
    # Case 2: Closed fingers
    pred_state_closed, probs_closed = clf.predict_vector(dummy_x, pinch_distance=0.20)
    assert pred_state_closed == "GESTURE_TRANSITION"


def test_candidate2_serialization_round_trip(tmp_path: Path):
    model_file = tmp_path / "cand2_test.json"
    clf = _make_dummy_classifier(proximity_gate_enabled=True, proximity_threshold=0.36)
    clf.save_json(model_file)
    
    loaded = NumpyLogisticIntentClassifier.load_json(model_file)
    assert loaded.proximity_gate_enabled is True
    assert loaded.proximity_threshold == 0.36
    assert np.allclose(loaded.weights, clf.weights)
    assert np.allclose(loaded.bias, clf.bias)


def test_inference_latency_under_budget():
    clf = _make_dummy_classifier(proximity_gate_enabled=True, proximity_threshold=0.36)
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
        pinch_distance=0.25,
    )
    # Warmup
    for _ in range(50):
        clf.predict(dummy)
        
    n_iters = 1000
    t0 = time.perf_counter_ns()
    for _ in range(n_iters):
        clf.predict(dummy)
    t1 = time.perf_counter_ns()
    
    mean_lat_ms = (t1 - t0) / (n_iters * 1e6)
    assert mean_lat_ms < 0.20, f"Latency {mean_lat_ms:.4f} ms exceeded 0.20 ms budget"
