"""Strictly gated CLI tool for auditing data readiness and training the learned intent model (Milestone 4 Step 5).

Enforces all 8 prerequisites from `aircontrol.intent.learned`.
When prerequisites are unmet (such as < 5 physical camera sessions with human_task_protocol labels),
this script halts immediately before model training or export, writes `logs/learned_intent_gate_report.json`,
and prints the exact unmet prerequisites.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import List, Tuple
import numpy as np

from aircontrol.core.logger import configure_logging, get_logger
from aircontrol.intent.classifier import RuleBasedIntentClassifier
from aircontrol.intent.features import TemporalIntentFeatureExtractor
from aircontrol.intent.learned import (
    CANONICAL_INTENT_CLASSES,
    LearnedIntentGateReport,
    NumpyLogisticIntentClassifier,
    compute_macro_f1,
    verify_learned_intent_data_readiness,
)
from aircontrol.recording.session import SessionRecorder

logger = get_logger("train_intent_model")


def _extract_session_dataset(
    session_path: Path,
    return_pinch_distances: bool = False,
) -> Tuple[np.ndarray, List[str], List[str]] | Tuple[np.ndarray, List[str], List[str], np.ndarray]:
    """Extract 7-D temporal feature vectors, human_task_protocol labels, and rule-classifier predictions."""
    _, frames, _ = SessionRecorder.load_jsonl(session_path)
    extractor = TemporalIntentFeatureExtractor()
    rule_clf = RuleBasedIntentClassifier()

    X_rows: List[np.ndarray] = []
    y_true: List[str] = []
    y_rule: List[str] = []
    p_dists: List[float] = []

    for fr in frames:
        has_hand = bool(fr.get("has_tracking", False))
        ts_dict = fr.get("timestamps", {})
        ts_ns = ts_dict.get("dispatch_end_ns") or ts_dict.get("capture_end_ns") or 0
        ts_s = float(ts_ns) / 1e9 if ts_ns > 0 else 0.0
        cur = fr.get("cursor_screen") or [0, 0]
        pinch_dict = fr.get("pinch")
        if isinstance(pinch_dict, dict) and "distance" in pinch_dict:
            p_dist = float(pinch_dict["distance"])
        else:
            p_dist = float(fr.get("pinch_distance", 0.50))

        feats = extractor.update(
            timestamp_s=ts_s,
            cursor_pos=(float(cur[0]), float(cur[1])) if has_hand else None,
            pinch_distance=p_dist,
            has_hand=has_hand,
        )
        rule_dec = rule_clf.update(
            timestamp_s=ts_s,
            cursor_pos=(float(cur[0]), float(cur[1])) if has_hand else None,
            pinch_distance=p_dist,
            has_hand=has_hand,
        )

        task_gt = fr.get("task_info") or fr.get("task_ground_truth")
        if (
            has_hand
            and feats.is_valid
            and isinstance(task_gt, dict)
            and task_gt.get("label_source") == "human_task_protocol"
        ):
            lbl = task_gt.get("human_intent_label")
            # Ground-truth provenance check (aligned with verify_learned_intent_data_readiness):
            # GESTURE_TRANSITION during an unacquired/missed trial (selection_outcome == 'MISS' or is_on_target == False)
            # is an automatically derived proxy from the heuristic pinch detector, NOT verified human selection intent.
            if lbl == "GESTURE_TRANSITION":
                outcome = task_gt.get("selection_outcome")
                is_on = task_gt.get("is_on_target")
                if outcome == "MISS" or is_on is False:
                    continue

            if lbl in CANONICAL_INTENT_CLASSES:
                X_rows.append(NumpyLogisticIntentClassifier.features_to_vector(feats))
                y_true.append(str(lbl))
                y_rule.append(rule_dec.state.value)
                p_dists.append(p_dist)

    if not X_rows:
        empty_mat = np.zeros((0, 7), dtype=np.float64)
        if return_pinch_distances:
            return empty_mat, [], [], np.zeros((0,), dtype=np.float64)
        return empty_mat, [], []

    X_mat = np.vstack(X_rows)
    if return_pinch_distances:
        return X_mat, y_true, y_rule, np.asarray(p_dists, dtype=np.float64)
    return X_mat, y_true, y_rule


def run_gated_training_pipeline(
    logs_dir: Path = Path("logs"),
    report_out: Path = Path("logs/learned_intent_gate_report.json"),
    model_out: Path = Path("models/learned_intent_logistic.json"),
    min_sessions: int = 5,
    min_held_out_sessions: int = 2,
    min_samples_per_class: int = 10,
) -> LearnedIntentGateReport:
    """Audit data readiness and only train/export if all 8 prerequisites pass."""
    report = verify_learned_intent_data_readiness(
        logs_dir=logs_dir,
        min_sessions=min_sessions,
        min_held_out_sessions=min_held_out_sessions,
        min_samples_per_class=min_samples_per_class,
    )

    if report.status != "READY_FOR_TRAINING":
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
        return report

    # Prerequisites 1-7 passed: extract session-separated train and held-out test sets
    X_train_list: List[np.ndarray] = []
    y_train_list: List[str] = []
    for s_name in report.train_sessions:
        X_s, y_s, _ = _extract_session_dataset(logs_dir / s_name)
        if len(y_s) > 0:
            X_train_list.append(X_s)
            y_train_list.extend(y_s)

    X_test_list: List[np.ndarray] = []
    y_test_list: List[str] = []
    y_rule_test_list: List[str] = []
    for s_name in report.test_sessions:
        X_s, y_s, yr_s = _extract_session_dataset(logs_dir / s_name)
        if len(y_s) > 0:
            X_test_list.append(X_s)
            y_test_list.extend(y_s)
            y_rule_test_list.extend(yr_s)

    X_train = np.vstack(X_train_list)
    X_test = np.vstack(X_test_list)

    clf = NumpyLogisticIntentClassifier.fit_l2_logistic(X_train, y_train_list)
    y_learned_test: List[str] = []
    for i in range(X_test.shape[0]):
        probs = clf.predict_proba_vector(X_test[i])
        pred_cls = clf.classes[int(np.argmax(probs))]
        y_learned_test.append(pred_cls)

    learned_f1 = compute_macro_f1(y_test_list, y_learned_test)
    rule_f1 = compute_macro_f1(y_test_list, y_rule_test_list)
    report.learned_test_macro_f1 = round(learned_f1, 4)
    report.rule_test_macro_f1 = round(rule_f1, 4)

    p8_ok = learned_f1 > rule_f1
    report.prerequisites["8_outperforms_rule_classifier_on_held_out"] = {
        "passed": p8_ok,
        "learned_test_macro_f1": report.learned_test_macro_f1,
        "rule_test_macro_f1": report.rule_test_macro_f1,
    }

    if p8_ok:
        report.gate_passed = True
        report.status = "PASSED"
        report.model_exported = True
        clf.save_json(model_out)
    else:
        report.gate_passed = False
        report.status = "BLOCKED_PERFORMANCE_GATE"
        report.model_exported = False
        report.unmet_requirements.append(
            f"Prerequisite 8 unmet: Learned Macro-F1 ({learned_f1:.4f}) did not exceed "
            f"RuleBasedIntentClassifier Macro-F1 ({rule_f1:.4f}) on held-out physical test sessions."
        )

    report_out.parent.mkdir(parents=True, exist_ok=True)
    report_out.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="AirControl AI Gated Learned Intent Model Trainer")
    parser.add_argument("--logs-dir", type=Path, default=Path("logs"))
    parser.add_argument("--report-out", type=Path, default=Path("logs/learned_intent_gate_report.json"))
    parser.add_argument("--model-out", type=Path, default=Path("models/learned_intent_logistic.json"))
    args = parser.parse_args()

    configure_logging()
    report = run_gated_training_pipeline(
        logs_dir=args.logs_dir,
        report_out=args.report_out,
        model_out=args.model_out,
    )

    print("\n" + "=" * 72)
    print("       AIRCONTROL AI — LEARNED INTENT DATA-READINESS GATE AUDIT")
    print("=" * 72)
    print(f"Gate Status                : {report.status}")
    print(f"Gate Passed                : {report.gate_passed}")
    print(f"Qualifying Physical Logs   : {report.qualifying_physical_sessions_count}/{report.required_physical_sessions_count}")
    print(f"Held-Out Test Logs         : {report.held_out_test_sessions_count}/{report.required_held_out_test_sessions_count}")
    print(f"NumPy Inference Latency    : {report.inference_latency_ms} ms (< 0.20 ms limit)")
    print(f"Model Exported             : {report.model_exported}")
    if report.unmet_requirements:
        print("\nUnmet Prerequisites (Training & Live Integration Halted):")
        for req in report.unmet_requirements:
            print(f"  - {req}")
    print("=" * 72 + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
