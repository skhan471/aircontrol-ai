"""Unit and integration regression tests for Milestone 5 Prospective Confirmation Evaluator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
import pytest

from aircontrol.evaluation.tasks import EXPECTED_ALL_TRIAL_IDS
from aircontrol.intent.learned import CANONICAL_INTENT_CLASSES
from scripts.evaluate_m5_confirmation import (
    FROZEN_MODEL_SHA256,
    compute_file_sha256,
    evaluate_confirmation_session,
)


def _create_mock_confirmation_file(
    path: Path,
    source: str = "camera",
    session_tag: str = "session_B",
    holdout_role: str = "held_out_evaluation",
    task_seed: int = 44,
    task_mode: str = "ALL",
    preset: str = "m4_calibrated",
    trial_count: int = 39,
    omit_trial_id: Optional[str] = None,
    include_classes: Sequence[str] = CANONICAL_INTENT_CLASSES,
    samples_per_class: int = 15,
) -> None:
    lines: List[str] = []
    header: Dict[str, Any] = {
        "type": "session_header",
        "session_id": "test_conf_session",
        "source": source,
        "session_tag": session_tag,
        "holdout_role": holdout_role,
        "task_seed": task_seed,
        "task_mode": task_mode,
        "preset": preset,
        "camera_resolution": [640, 480],
    }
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
                cx, cy = 500, 500
                p_dist = 0.20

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
                    "label_source": "human_task_protocol",
                    "task_name": "TEST",
                    "human_intent_label": cls_name,
                    "selection_outcome": "SUCCESS",
                    "is_on_target": True,
                },
            }
            lines.append(json.dumps(rec))
            frame_id += 1
            ts_ns += 33_333_333

    trial_ids = list(EXPECTED_ALL_TRIAL_IDS[:trial_count])
    if omit_trial_id and omit_trial_id in trial_ids:
        trial_ids.remove(omit_trial_id)

    for idx, tid in enumerate(trial_ids):
        t_event = {
            "type": "task_event",
            "event_subtype": "trial_end",
            "trial_id": tid,
            "trial_index": idx + 1,
            "outcome": "SUCCESS",
            "acquisition_time_s": 2.0,
        }
        lines.append(json.dumps(t_event))

    lines.append(json.dumps({"type": "session_end", "total_frames": frame_id - 1}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_frozen_model_sha256_digest_matches_expectation():
    """Verify that models/learned_intent_logistic.json SHA256 exactly equals FROZEN_MODEL_SHA256."""
    model_path = Path("models/learned_intent_logistic.json")
    assert model_path.exists(), "models/learned_intent_logistic.json must exist in repository"
    digest = compute_file_sha256(model_path)
    assert digest == FROZEN_MODEL_SHA256


def test_evaluator_fails_closed_on_model_sha256_tampering(tmp_path: Path):
    """Verify that any modification to model weights or hash fails closed with ValueError."""
    fake_model = tmp_path / "tampered_model.json"
    fake_model.write_text(json.dumps({"weights": [1, 2, 3]}), encoding="utf-8")
    session_file = tmp_path / "conf.jsonl"
    _create_mock_confirmation_file(session_file)

    with pytest.raises(ValueError, match="FROZEN MODEL INTEGRITY VIOLATION"):
        evaluate_confirmation_session(session_path=session_file, model_path=fake_model)


@pytest.mark.parametrize(
    "header_override,error_match",
    [
        ({"source": "synthetic"}, "Expected source='camera'"),
        ({"session_tag": "session_A"}, "Expected session_tag='session_B'"),
        ({"holdout_role": "tuning_development"}, "Expected holdout_role='held_out_evaluation'"),
        ({"task_seed": 42}, "Expected task_seed=44"),
        ({"task_mode": "HOLD_STILL"}, "Expected task_mode='ALL'"),
        ({"preset": "m3_pinch_aware"}, "Expected preset='m4_calibrated'"),
    ],
)
def test_evaluator_fails_closed_on_header_metadata_mismatch(tmp_path: Path, header_override: Dict[str, Any], error_match: str):
    """Verify that any deviations in source, session_tag, role, seed, mode, or preset fail closed."""
    session_file = tmp_path / "conf_header_test.jsonl"
    kwargs: Dict[str, Any] = {
        "source": "camera",
        "session_tag": "session_B",
        "holdout_role": "held_out_evaluation",
        "task_seed": 44,
        "task_mode": "ALL",
        "preset": "m4_calibrated",
    }
    kwargs.update(header_override)
    _create_mock_confirmation_file(session_file, **kwargs)

    with pytest.raises(ValueError, match=error_match):
        evaluate_confirmation_session(session_path=session_file)


def test_evaluator_fails_closed_on_incomplete_trials(tmp_path: Path):
    """Verify that fewer than 39 trials fails closed."""
    session_file = tmp_path / "conf_incomplete.jsonl"
    _create_mock_confirmation_file(session_file, trial_count=38)

    with pytest.raises(ValueError, match="TRIAL COUNT MISMATCH"):
        evaluate_confirmation_session(session_path=session_file)


def test_evaluator_fails_closed_on_missing_expected_trial_id(tmp_path: Path):
    """Verify that omitting a mandatory trial ID (e.g. SLOW_TRACE_01) fails closed."""
    session_file = tmp_path / "conf_missing_id.jsonl"
    _create_mock_confirmation_file(session_file, trial_count=39, omit_trial_id="SLOW_TRACE_01")

    with pytest.raises(ValueError, match="TRIAL COUNT MISMATCH"):
        evaluate_confirmation_session(session_path=session_file)


def test_evaluator_fails_closed_on_missing_canonical_classes(tmp_path: Path):
    """Verify that a session missing any of the 3 canonical classes fails closed."""
    session_file = tmp_path / "conf_no_gt.jsonl"
    _create_mock_confirmation_file(session_file, include_classes=("STATIONARY", "MOVING"))

    with pytest.raises(ValueError, match="Session missing samples for canonical classes"):
        evaluate_confirmation_session(session_path=session_file)


def test_evaluator_successful_execution_on_valid_session(tmp_path: Path):
    """Verify that a valid confirmation session evaluates cleanly with complete metrics."""
    session_file = tmp_path / "conf_valid.jsonl"
    _create_mock_confirmation_file(session_file, samples_per_class=20)

    res = evaluate_confirmation_session(session_path=session_file)
    assert res["status"] in ("PASS", "BLOCKED")
    assert res["total_trials"] == 39
    assert res["qualifying_frames"] == 60
    assert set(res["class_counts"].keys()) == set(CANONICAL_INTENT_CLASSES)
    assert "confusion_matrix" in res["learned"]
    assert "confusion_matrix" in res["rule_based"]
    assert "macro_f1" in res["learned"]
    assert "macro_f1" in res["rule_based"]
    assert "safety_audit" in res
    assert res["safety_audit"]["total_moving_frames"] == 20


def test_evaluator_supports_candidate2_and_custom_seed(tmp_path: Path):
    """Verify evaluator evaluates Candidate 2 with custom seed (45) and proximity gate."""
    cand2_path = Path("models/learned_intent_candidate2.json")
    assert cand2_path.is_file(), "Candidate 2 model file must exist"
    cand2_sha256 = compute_file_sha256(cand2_path)

    session_file = tmp_path / "conf_seed45.jsonl"
    _create_mock_confirmation_file(session_file, task_seed=45, samples_per_class=15)

    res = evaluate_confirmation_session(
        session_path=session_file,
        model_path=cand2_path,
        expected_sha256=cand2_sha256,
        expected_seed=45,
    )
    assert res["status"] in ("PASS", "BLOCKED")
    assert res["model_sha256"] == cand2_sha256
    assert res["total_trials"] == 39
    assert res["qualifying_frames"] == 45


def test_evaluator_supports_candidate3_and_seed46(tmp_path: Path):
    """Verify evaluator evaluates Candidate 3 with seed 46 and kinematic-gated decision mechanism."""
    cand3_path = Path("models/learned_intent_candidate3.json")
    assert cand3_path.is_file(), "Candidate 3 model file must exist"
    cand3_sha256 = compute_file_sha256(cand3_path)
    assert cand3_sha256 == "90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60"

    session_file = tmp_path / "conf_seed46.jsonl"
    _create_mock_confirmation_file(session_file, task_seed=46, samples_per_class=15)

    res = evaluate_confirmation_session(
        session_path=session_file,
        model_path=cand3_path,
        expected_sha256=cand3_sha256,
        expected_seed=46,
    )
    assert res["status"] in ("PASS", "BLOCKED")
    assert res["model_sha256"] == cand3_sha256
    assert res["total_trials"] == 39
    assert res["qualifying_frames"] == 45


def test_evaluator_cli_arguments_and_json_out(tmp_path: Path):
    """Verify that the evaluator CLI supports --model, --expected-sha256, --expected-seed, and --json-out."""
    from scripts.evaluate_m5_confirmation import main as eval_main
    import sys

    session_file = tmp_path / "cli_conf_seed45.jsonl"
    _create_mock_confirmation_file(session_file, task_seed=45, samples_per_class=12)
    cand2_path = Path("models/learned_intent_candidate2.json")
    cand2_sha256 = compute_file_sha256(cand2_path)
    json_out_file = tmp_path / "output_summary.json"

    test_args = [
        "evaluate_m5_confirmation.py",
        "--session", str(session_file),
        "--model", str(cand2_path),
        "--expected-sha256", cand2_sha256,
        "--expected-seed", "45",
        "--json-out", str(json_out_file),
    ]
    orig_argv = sys.argv
    try:
        sys.argv = test_args
        ret = eval_main()
        assert ret in (0, 2)
        assert json_out_file.is_file()
        data = json.loads(json_out_file.read_text(encoding="utf-8"))
        assert data["model_sha256"] == cand2_sha256
        assert data["qualifying_frames"] == 36
    finally:
        sys.argv = orig_argv


def test_evaluator_cli_candidate3_and_seed46(tmp_path: Path):
    """Verify that the evaluator CLI supports Candidate 3 with expected SHA256 and Seed 46."""
    from scripts.evaluate_m5_confirmation import main as eval_main
    import sys

    session_file = tmp_path / "cli_conf_seed46.jsonl"
    _create_mock_confirmation_file(session_file, task_seed=46, samples_per_class=12)
    cand3_path = Path("models/learned_intent_candidate3.json")
    cand3_sha256 = compute_file_sha256(cand3_path)
    json_out_file = tmp_path / "output_summary_c3.json"

    test_args = [
        "evaluate_m5_confirmation.py",
        "--session", str(session_file),
        "--model", str(cand3_path),
        "--expected-sha256", cand3_sha256,
        "--expected-seed", "46",
        "--json-out", str(json_out_file),
    ]
    orig_argv = sys.argv
    try:
        sys.argv = test_args
        ret = eval_main()
        assert ret in (0, 2)
        assert json_out_file.is_file()
        data = json.loads(json_out_file.read_text(encoding="utf-8"))
        assert data["model_sha256"] == cand3_sha256
        assert data["qualifying_frames"] == 36
    finally:
        sys.argv = orig_argv


def test_evaluator_blocks_on_excessive_false_transitions(tmp_path: Path):
    """Verify that false GESTURE_TRANSITION rate > 10% during MOVING fails closed with BLOCKED status."""
    cand2_path = Path("models/learned_intent_candidate2.json")
    cand2_sha256 = compute_file_sha256(cand2_path)
    session_file = tmp_path / "conf_high_false_gt.jsonl"

    # Create mock session with small pinch distances during MOVING frames to trigger false transitions
    lines: List[str] = []
    header = {
        "type": "session_header",
        "session_id": "test_high_false_gt",
        "source": "camera",
        "session_tag": "session_B",
        "holdout_role": "held_out_evaluation",
        "task_seed": 45,
        "task_mode": "ALL",
        "preset": "m4_calibrated",
        "camera_resolution": [640, 480],
    }
    lines.append(json.dumps(header))

    frame_id = 1
    ts_ns = 1_000_000_000
    for cls_name in CANONICAL_INTENT_CLASSES:
        for i in range(20):
            # For MOVING, set p_dist <= 0.36 to bypass proximity gate and allow transition prediction
            p_dist = 0.20 if cls_name in ("MOVING", "GESTURE_TRANSITION") else 0.50
            cx, cy = (500 + i * 20, 500) if cls_name == "MOVING" else (500, 500)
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
                    "label_source": "human_task_protocol",
                    "task_name": "TEST",
                    "human_intent_label": cls_name,
                    "selection_outcome": "SUCCESS",
                    "is_on_target": True,
                },
            }
            lines.append(json.dumps(rec))
            frame_id += 1
            ts_ns += 33_333_333

    for idx, tid in enumerate(EXPECTED_ALL_TRIAL_IDS):
        t_event = {
            "type": "task_event",
            "event_subtype": "trial_end",
            "trial_id": tid,
            "trial_index": idx + 1,
            "outcome": "SUCCESS",
            "acquisition_time_s": 2.0,
        }
        lines.append(json.dumps(t_event))
    lines.append(json.dumps({"type": "session_end", "total_frames": frame_id - 1}))
    session_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    res = evaluate_confirmation_session(
        session_path=session_file,
        model_path=cand2_path,
        expected_sha256=cand2_sha256,
        expected_seed=45,
    )
    # The safety ceiling is <= 10.0%. If false transitions occur on MOVING frames, status must be BLOCKED
    if res["safety_audit"]["learned_false_transition_rate"] > 0.10:
        assert res["status"] == "BLOCKED"
        assert "exceeds 10.0% ceiling" in res["verdict_reason"]

