"""Unit and integration tests for Milestone 4 Step 5: Strict Gate for Learned Intent Recognition."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Sequence
import numpy as np
import pytest

from aircontrol.evaluation.tasks import EXPECTED_ALL_TRIAL_IDS
from aircontrol.intent.classifier import IntentState
from aircontrol.intent.features import TemporalIntentFeatures
from aircontrol.intent.learned import (
    CANONICAL_INTENT_CLASSES,
    NumpyLogisticIntentClassifier,
    compute_macro_f1,
    verify_learned_intent_data_readiness,
)
from scripts.train_intent_model import run_gated_training_pipeline


def _write_mock_session_file(
    path: Path,
    session_id: str,
    source: str = "camera",
    label_source: str = "human_task_protocol",
    include_classes: Sequence[str] = CANONICAL_INTENT_CLASSES,
    samples_per_class: int = 15,
    session_tag: Optional[str] = None,
    holdout_role: Optional[str] = None,
    task_seed: Optional[int] = None,
    write_task_events: bool = False,
    trial_count: int = 39,
    selection_outcome: str = "SUCCESS",
    is_on_target: bool = True,
) -> None:
    lines: List[str] = []
    header: Dict[str, Any] = {
        "type": "session_header",
        "session_id": session_id,
        "source": source,
        "preset": "m4_full",
        "camera_resolution": [640, 480],
    }
    if session_tag is not None:
        header["session_tag"] = session_tag
    if holdout_role is not None:
        header["holdout_role"] = holdout_role
    if task_seed is not None:
        header["task_seed"] = task_seed
    lines.append(json.dumps(header))

    frame_id = 1
    ts_ns = 1_000_000_000
    for cls_name in include_classes:
        for i in range(samples_per_class):
            if cls_name == "STATIONARY":
                cx, cy = 500, 500
                p_dist = 0.50
            elif cls_name == "MOVING":
                cx, cy = 500 + i * 25, 500 + i * 10
                p_dist = 0.50
            else:
                cx, cy = 600, 500
                p_dist = max(0.18, 0.42 - (i % 5) * 0.06)

            rec = {
                "type": "frame",
                "frame_id": frame_id,
                "has_tracking": True,
                "cursor_screen": [cx, cy],
                "pinch_distance": p_dist,
                "timestamps": {
                    "capture_start_ns": ts_ns - 5_000_000,
                    "capture_end_ns": ts_ns - 2_000_000,
                    "infer_start_ns": ts_ns - 2_000_000,
                    "infer_end_ns": ts_ns,
                    "dispatch_end_ns": ts_ns,
                },
                "task_ground_truth": {
                    "label_source": label_source,
                    "task_name": "ALL",
                    "human_intent_label": cls_name,
                    "selection_outcome": selection_outcome,
                    "is_on_target": is_on_target,
                },
            }
            lines.append(json.dumps(rec))
            frame_id += 1
            ts_ns += 33_333_333

    if write_task_events:
        for idx, tid in enumerate(EXPECTED_ALL_TRIAL_IDS[:trial_count]):
            t_event = {
                "type": "task_event",
                "event_subtype": "trial_end",
                "trial_id": tid,
                "trial_index": idx + 1,
                "outcome": "SUCCESS",
                "acquisition_time_s": 2.5,
            }
            lines.append(json.dumps(t_event))

    lines.append(json.dumps({"type": "session_end", "total_frames": frame_id - 1}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_actual_repository_logs_blocked_by_data_readiness_gate(tmp_path: Path) -> None:
    """1. Auditing actual repository logs/ halts before training because prerequisites are unmet.

    When physical sessions are missing, Prerequisite 1 blocks (<5 sessions).
    When physical sessions are present but have insufficient GESTURE_TRANSITION samples
    (e.g., current repository state: 5 in train, 0 in test), Prerequisite 5 blocks.
    In either state, training halts immediately and no model is exported.
    """
    report_out = tmp_path / "gate_report.json"
    model_out = tmp_path / "model.json"
    report = run_gated_training_pipeline(
        logs_dir=Path("logs"),
        report_out=report_out,
        model_out=model_out,
    )
    assert report.gate_passed is False
    assert report.status == "BLOCKED_DATA_PREREQUISITES"
    assert report.model_exported is False
    assert not model_out.exists()
    assert report_out.is_file()
    assert len(report.unmet_requirements) > 0
    assert any(
        ("Prerequisite 1 unmet" in msg) or ("Prerequisite 5 unmet" in msg)
        for msg in report.unmet_requirements
    )


def test_isolated_empty_or_insufficient_sessions_blocked_by_prerequisite_1(tmp_path: Path) -> None:
    """Isolated regression test: when <5 sessions exist in logs_dir, Prerequisite 1 strictly blocks."""
    empty_logs = tmp_path / "empty_logs"
    empty_logs.mkdir()
    rep_empty = verify_learned_intent_data_readiness(empty_logs)
    assert rep_empty.gate_passed is False
    assert rep_empty.status == "BLOCKED_DATA_PREREQUISITES"
    assert any("Prerequisite 1 unmet" in msg for msg in rep_empty.unmet_requirements)

    # 3 qualifying sessions (<5) -> still Prerequisite 1
    for i in range(3):
        _write_mock_session_file(empty_logs / f"session_0{i}.jsonl", session_id=f"s_{i}")
    rep_3 = verify_learned_intent_data_readiness(empty_logs)
    assert rep_3.gate_passed is False
    assert rep_3.qualifying_physical_sessions_count == 3
    assert any("Prerequisite 1 unmet" in msg for msg in rep_3.unmet_requirements)


def test_gate_state_transition_prerequisite_1_to_prerequisite_5(tmp_path: Path) -> None:
    """Regression test for gate state transition:

    - 4 sessions: blocked by Prerequisite 1 (<5 sessions).
    - 5th and 6th sessions added without sufficient GESTURE_TRANSITION samples:
      Prerequisite 1 passes, but gate transitions to being blocked by Prerequisite 5.
    """
    st_logs = tmp_path / "transition_logs"
    st_logs.mkdir()

    # Step 1: 4 sessions with all 3 classes
    for i in range(4):
        _write_mock_session_file(
            st_logs / f"session_20261021_tr_{i}.jsonl",
            session_id=f"tr_{i}",
            source="camera",
            label_source="human_task_protocol",
            samples_per_class=15,
        )
    rep_step1 = verify_learned_intent_data_readiness(st_logs)
    assert rep_step1.gate_passed is False
    assert any("Prerequisite 1 unmet" in msg for msg in rep_step1.unmet_requirements)

    # Step 2: Add 5th and 6th sessions that only have STATIONARY and MOVING (0 GESTURE_TRANSITION)
    for i in range(4, 6):
        _write_mock_session_file(
            st_logs / f"session_20261021_tr_{i}.jsonl",
            session_id=f"tr_{i}",
            source="camera",
            label_source="human_task_protocol",
            include_classes=("STATIONARY", "MOVING"),
            samples_per_class=20,
        )
    rep_step2 = verify_learned_intent_data_readiness(st_logs)
    assert rep_step2.gate_passed is False
    assert rep_step2.prerequisites["1_min_5_physical_sessions"]["passed"] is True
    assert rep_step2.prerequisites["5_all_3_classes_in_train_and_test"]["passed"] is False
    assert any("Prerequisite 5 unmet" in msg for msg in rep_step2.unmet_requirements)


def test_gate_rejects_synthetic_or_rule_copied_labels(tmp_path: Path) -> None:
    """2. Gate rejects non-camera sessions and rejects labels not from human_task_protocol."""
    for i in range(5):
        _write_mock_session_file(
            tmp_path / f"session_20261021_00000{i}.jsonl",
            session_id=f"syn_{i}",
            source="synthetic",
            label_source="human_task_protocol",
        )
    rep_syn = verify_learned_intent_data_readiness(tmp_path)
    assert rep_syn.qualifying_physical_sessions_count == 0
    assert rep_syn.status == "BLOCKED_DATA_PREREQUISITES"

    # Now write 5 camera sessions but with rule-copied labels (forbidden)
    for i in range(5):
        _write_mock_session_file(
            tmp_path / f"session_20261021_00000{i}.jsonl",
            session_id=f"cam_{i}",
            source="camera",
            label_source="rule_based_classifier",
        )
    rep_rule = verify_learned_intent_data_readiness(tmp_path)
    assert rep_rule.qualifying_physical_sessions_count == 0
    assert rep_rule.status == "BLOCKED_DATA_PREREQUISITES"


def test_gate_blocks_missing_classes_or_insufficient_sessions(tmp_path: Path) -> None:
    """3. Gate blocks when <5 sessions exist or when held-out test set lacks all 3 intent states."""
    # Only 4 sessions with all 3 classes -> blocked (<5)
    for i in range(4):
        _write_mock_session_file(
            tmp_path / f"session_20261021_01000{i}.jsonl",
            session_id=f"s_{i}",
            source="camera",
            label_source="human_task_protocol",
        )
    rep_4 = verify_learned_intent_data_readiness(tmp_path)
    assert rep_4.qualifying_physical_sessions_count == 4
    assert rep_4.status == "BLOCKED_DATA_PREREQUISITES"

    # Add 5th session but without GESTURE_TRANSITION in held-out sessions
    _write_mock_session_file(
        tmp_path / "session_20261021_010003.jsonl",
        session_id="s_3",
        source="camera",
        include_classes=("STATIONARY", "MOVING"),
    )
    _write_mock_session_file(
        tmp_path / "session_20261021_010004.jsonl",
        session_id="s_4",
        source="camera",
        include_classes=("STATIONARY", "MOVING"),
    )
    rep_missing_cls = verify_learned_intent_data_readiness(tmp_path)
    assert rep_missing_cls.prerequisites["5_all_3_classes_in_train_and_test"]["passed"] is False
    assert rep_missing_cls.status == "BLOCKED_DATA_PREREQUISITES"


def test_numpy_logistic_classifier_latency_and_serialization(tmp_path: Path) -> None:
    """4. Pure NumPy logistic regression executes in <0.20 ms and round-trips via JSON."""
    rng = np.random.default_rng(42)
    X_stat = rng.normal([10.0, 20.0, 1.0, 0.0, 5.0, 250.0, 0.02], 1.0, size=(30, 7))
    X_move = rng.normal([350.0, 800.0, 1.05, 0.0, 400.0, 0.0, 0.05], 10.0, size=(30, 7))
    X_gest = rng.normal([25.0, 60.0, 1.2, 1.0, 15.0, 120.0, -1.5], 0.1, size=(30, 7))
    X = np.vstack([X_stat, X_move, X_gest])
    y = (["STATIONARY"] * 30) + (["MOVING"] * 30) + (["GESTURE_TRANSITION"] * 30)

    clf = NumpyLogisticIntentClassifier.fit_l2_logistic(X, y)
    lat_ms = clf.measure_inference_latency_ms(n_iters=500)
    assert lat_ms < 0.20

    model_file = tmp_path / "intent_model.json"
    clf.save_json(model_file)
    loaded = NumpyLogisticIntentClassifier.load_json(model_file)

    sample_feat = TemporalIntentFeatures(
        timestamp_s=1.0,
        cursor_velocity_px_s=350.0,
        cursor_acceleration_px_s2=800.0,
        path_length_over_displacement=1.05,
        direction_change_count=0,
        speed_variance=400.0,
        stationary_duration_ms=0.0,
        pinch_distance_rate_per_s=0.05,
        sample_count=10,
        window_span_ms=300.0,
        is_valid=True,
    )
    st, probs = loaded.predict(sample_feat)
    assert st == IntentState.MOVING
    assert sum(probs.values()) == pytest.approx(1.0, abs=1e-3)


def test_session_level_split_no_leakage_when_5_valid_sessions_present(tmp_path: Path) -> None:
    """5. When 5 valid sessions exist, train and held-out test splits are strictly disjoint by session."""
    for i in range(5):
        _write_mock_session_file(
            tmp_path / f"session_20261021_02000{i}.jsonl",
            session_id=f"valid_session_{i}",
            source="camera",
            label_source="human_task_protocol",
            samples_per_class=15,
        )
    rep = verify_learned_intent_data_readiness(tmp_path, min_samples_per_class=10)
    assert rep.status == "READY_FOR_TRAINING"
    assert len(rep.train_sessions) == 3
    assert len(rep.test_sessions) == 2
    assert (set(rep.train_sessions) & set(rep.test_sessions)) == set()


def test_gate_session_selection_by_role_and_tag(tmp_path: Path) -> None:
    """6. Verify that sessions are partitioned strictly by session_tag/role rather than alphabetical order."""
    # Write 3 Session A (dev) files and 2 Session B (held-out) files with names that would sort differently
    _write_mock_session_file(tmp_path / "session_z_dev1.jsonl", session_id="z_dev1", session_tag="session_A", holdout_role="tuning_development", task_seed=42)
    _write_mock_session_file(tmp_path / "session_y_dev2.jsonl", session_id="y_dev2", session_tag="session_A", holdout_role="tuning_development", task_seed=42)
    _write_mock_session_file(tmp_path / "session_x_dev3.jsonl", session_id="x_dev3", session_tag="session_A", holdout_role="tuning_development", task_seed=42)
    _write_mock_session_file(tmp_path / "session_a_test1.jsonl", session_id="a_test1", session_tag="session_B", holdout_role="held_out_evaluation", task_seed=43)
    _write_mock_session_file(tmp_path / "session_b_test2.jsonl", session_id="b_test2", session_tag="session_B", holdout_role="held_out_evaluation", task_seed=43)

    rep = verify_learned_intent_data_readiness(tmp_path, min_samples_per_class=10)
    assert rep.status == "READY_FOR_TRAINING"
    assert set(rep.train_sessions) == {"session_z_dev1.jsonl", "session_y_dev2.jsonl", "session_x_dev3.jsonl"}
    assert set(rep.test_sessions) == {"session_a_test1.jsonl", "session_b_test2.jsonl"}
    assert (set(rep.train_sessions) & set(rep.test_sessions)) == set()


def test_gate_excludes_incomplete_recordings(tmp_path: Path) -> None:
    """7. Verify that sessions with incomplete trial sequences are excluded from training."""
    # Write 3 valid dev and 2 valid test sessions with full 39 trials
    for i in range(3):
        _write_mock_session_file(tmp_path / f"session_dev_{i}.jsonl", session_id=f"dev_{i}", session_tag="session_A", holdout_role="tuning_development", write_task_events=True, trial_count=39)
    for i in range(2):
        _write_mock_session_file(tmp_path / f"session_test_{i}.jsonl", session_id=f"test_{i}", session_tag="session_B", holdout_role="held_out_evaluation", write_task_events=True, trial_count=39)

    # Write 1 incomplete session with only 10 trials
    _write_mock_session_file(tmp_path / "session_incomplete.jsonl", session_id="inc_0", session_tag="session_A", holdout_role="tuning_development", write_task_events=True, trial_count=10)

    rep = verify_learned_intent_data_readiness(tmp_path, min_samples_per_class=10)
    assert "session_incomplete.jsonl" not in rep.train_sessions
    assert "session_incomplete.jsonl" not in rep.test_sessions
    assert rep.qualifying_physical_sessions_count == 5


def test_gate_blocks_on_derived_heuristic_provenance(tmp_path: Path) -> None:
    """8. Verify that heuristic proxy transitions from missed trials are not counted as verified ground truth."""
    # 5 sessions where GESTURE_TRANSITION occurred during missed trials (selection_outcome == 'MISS')
    for i in range(3):
        _write_mock_session_file(
            tmp_path / f"session_dev_{i}.jsonl",
            session_id=f"dev_{i}",
            session_tag="session_A",
            holdout_role="tuning_development",
            selection_outcome="MISS",
            is_on_target=False,
            samples_per_class=20,
        )
    for i in range(2):
        _write_mock_session_file(
            tmp_path / f"session_test_{i}.jsonl",
            session_id=f"test_{i}",
            session_tag="session_B",
            holdout_role="held_out_evaluation",
            selection_outcome="MISS",
            is_on_target=False,
            samples_per_class=20,
        )
    rep = verify_learned_intent_data_readiness(tmp_path, min_samples_per_class=10)
    assert rep.status == "BLOCKED_DATA_PREREQUISITES"
    # GESTURE_TRANSITION counts are 0 because missed selections are heuristic proxy labels
    assert rep.train_class_counts["GESTURE_TRANSITION"] == 0
    assert rep.test_class_counts["GESTURE_TRANSITION"] == 0
    assert any("Prerequisite 5 unmet" in msg for msg in rep.unmet_requirements)


def test_gate_blocks_on_missing_classes_in_train_or_test(tmp_path: Path) -> None:
    """9. Verify gate blocks when either train or test split is missing any of the 3 intent states."""
    # 3 dev sessions have all 3 classes
    for i in range(3):
        _write_mock_session_file(
            tmp_path / f"session_dev_{i}.jsonl",
            session_id=f"dev_{i}",
            session_tag="session_A",
            holdout_role="tuning_development",
            include_classes=CANONICAL_INTENT_CLASSES,
            samples_per_class=15,
        )
    # 2 test sessions only have STATIONARY and MOVING (missing GESTURE_TRANSITION)
    for i in range(2):
        _write_mock_session_file(
            tmp_path / f"session_test_{i}.jsonl",
            session_id=f"test_{i}",
            session_tag="session_B",
            holdout_role="held_out_evaluation",
            include_classes=("STATIONARY", "MOVING"),
            samples_per_class=15,
        )
    rep = verify_learned_intent_data_readiness(tmp_path, min_samples_per_class=10)
    assert rep.status == "BLOCKED_DATA_PREREQUISITES"
    assert rep.test_class_counts["GESTURE_TRANSITION"] == 0
    assert any("Prerequisite 5 unmet" in msg for msg in rep.unmet_requirements)
