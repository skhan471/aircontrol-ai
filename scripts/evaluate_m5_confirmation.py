"""Milestone 5 Prospective Physical Confirmation Evaluator.

Evaluates an independent held-out physical confirmation session against the frozen
learned intent classifier (models/learned_intent_logistic.json) and rule baseline.

Strict Fail-Closed Invariants:
1. Frozen Model SHA256 must match exactly 041a7eb96754ebe063e0c877ed07a17f08f80d96a162f4fc5fc1a3d860518db9.
2. Exactly 39 completed trials in expected sequence (EXPECTED_ALL_TRIAL_IDS).
3. Header must confirm session_tag='session_B', holdout_role='held_out_evaluation',
   task_seed=44, task_mode='ALL', preset='m4_calibrated', source='camera'.
4. Session must have zero contamination with training partitions.
5. Ground-truth labels must strictly originate from human_task_protocol with provenance checks.
6. Evaluation of learned and rule-based classifiers must occur on identical qualifying frames.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np

# Ensure project root is in sys.path when executed directly as a script
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aircontrol.evaluation.tasks import EXPECTED_ALL_TRIAL_IDS, validate_session_trial_sequence
from aircontrol.intent.learned import (
    CANONICAL_INTENT_CLASSES,
    NumpyLogisticIntentClassifier,
    compute_macro_f1,
)
from aircontrol.recording.session import SessionRecorder
from scripts.train_intent_model import _extract_session_dataset

logger = logging.getLogger("evaluate_m5_confirmation")

FROZEN_MODEL_SHA256 = "041a7eb96754ebe063e0c877ed07a17f08f80d96a162f4fc5fc1a3d860518db9"


def compute_file_sha256(path: Path) -> str:
    """Compute hex-encoded SHA-256 digest of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def compute_metrics_and_cm(
    y_true: Sequence[str],
    y_pred: Sequence[str],
) -> Dict[str, Any]:
    """Compute confusion matrix, per-class precision/recall/F1, and unweighted Macro-F1."""
    cm: Dict[str, Dict[str, int]] = {r: {c: 0 for c in CANONICAL_INTENT_CLASSES} for r in CANONICAL_INTENT_CLASSES}
    for yt, yp in zip(y_true, y_pred):
        if yt in cm and yp in cm[yt]:
            cm[yt][yp] += 1

    per_class: Dict[str, Dict[str, float]] = {}
    f1_list: List[float] = []
    for cls in CANONICAL_INTENT_CLASSES:
        tp = cm[cls][cls]
        fp = sum(cm[other][cls] for other in CANONICAL_INTENT_CLASSES if other != cls)
        fn = sum(cm[cls][other] for other in CANONICAL_INTENT_CLASSES if other != cls)
        prec = float(tp / (tp + fp)) if (tp + fp) > 0 else 0.0
        rec = float(tp / (tp + fn)) if (tp + fn) > 0 else 0.0
        f1 = float(2.0 * tp / (2 * tp + fp + fn)) if (2 * tp + fp + fn) > 0 else 0.0
        f1_list.append(f1)
        per_class[cls] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "support": tp + fn,
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
        }

    macro_f1 = float(np.mean(f1_list))
    return {
        "confusion_matrix": cm,
        "per_class": per_class,
        "macro_f1": round(macro_f1, 4),
    }


def evaluate_confirmation_session(
    session_path: Path,
    model_path: Path = Path("models/learned_intent_logistic.json"),
    expected_sha256: str = FROZEN_MODEL_SHA256,
    expected_seed: int = 44,
) -> Dict[str, Any]:
    """Audit and evaluate a prospective confirmation session against the frozen model.

    Raises:
        FileNotFoundError: If session_path or model_path does not exist.
        ValueError: If any integrity, sequence, provenance, or role check fails (fail-closed).
    """
    if not model_path.is_file():
        raise FileNotFoundError(f"Frozen model file not found: {model_path}")
    if not session_path.is_file():
        raise FileNotFoundError(f"Confirmation session file not found: {session_path}")

    # 1. Verify frozen model SHA-256 digest
    observed_sha256 = compute_file_sha256(model_path)
    if observed_sha256.lower() != expected_sha256.lower():
        raise ValueError(
            f"FROZEN MODEL INTEGRITY VIOLATION: SHA256 mismatch!\n"
            f"Expected: {expected_sha256}\n"
            f"Observed: {observed_sha256}"
        )

    # 2. Load session and validate header metadata
    header, frames, events = SessionRecorder.load_jsonl(session_path)
    if not isinstance(header, dict) or header.get("type") != "session_header":
        raise ValueError(f"Malformed session header in {session_path}")

    source = str(header.get("source", ""))
    session_tag = str(header.get("session_tag", ""))
    holdout_role = str(header.get("holdout_role", ""))
    task_seed = header.get("task_seed")
    task_mode = str(header.get("task_mode", ""))
    preset = str(header.get("preset", ""))

    header_errors: List[str] = []
    if source != "camera":
        header_errors.append(f"Expected source='camera', got '{source}'")
    if session_tag != "session_B":
        header_errors.append(f"Expected session_tag='session_B', got '{session_tag}'")
    if holdout_role != "held_out_evaluation":
        header_errors.append(f"Expected holdout_role='held_out_evaluation', got '{holdout_role}'")
    if task_seed != expected_seed:
        header_errors.append(f"Expected task_seed={expected_seed}, got '{task_seed}'")
    if task_mode != "ALL":
        header_errors.append(f"Expected task_mode='ALL', got '{task_mode}'")
    if preset != "m4_calibrated":
        header_errors.append(f"Expected preset='m4_calibrated', got '{preset}'")

    if header_errors:
        raise ValueError(f"HEADER METADATA VALIDATION FAILED:\n" + "\n".join(f"- {e}" for e in header_errors))

    # 3. Validate complete 39-trial sequence
    trial_ends = [
        e for e in events
        if e.get("type") == "task_event" and e.get("event_subtype") == "trial_end"
    ]
    if len(trial_ends) != len(EXPECTED_ALL_TRIAL_IDS):
        raise ValueError(
            f"TRIAL COUNT MISMATCH: Expected {len(EXPECTED_ALL_TRIAL_IDS)} trials, got {len(trial_ends)}"
        )

    valid_seq, seq_errors = validate_session_trial_sequence(trial_ends, expected_ids=EXPECTED_ALL_TRIAL_IDS)
    if not valid_seq:
        raise ValueError(f"TRIAL SEQUENCE VALIDATION FAILED:\n" + "\n".join(f"- {e}" for e in seq_errors))

    # 4. Extract qualifying frames using verified ground-truth provenance policy
    X, y_true, y_rule, p_dists = _extract_session_dataset(session_path, return_pinch_distances=True)
    if len(y_true) == 0:
        raise ValueError(f"No qualifying frames found in session {session_path}")

    class_counts = {c: y_true.count(c) for c in CANONICAL_INTENT_CLASSES}
    missing_classes = [c for c, cnt in class_counts.items() if cnt == 0]
    if missing_classes:
        raise ValueError(f"Session missing samples for canonical classes: {missing_classes}")

    # 5. Invariant: Learned model prediction on identical qualifying frames
    clf = NumpyLogisticIntentClassifier.load_json(model_path)
    y_learned = [clf.predict_vector(x, pinch_distance=float(pd))[0] for x, pd in zip(X, p_dists)]

    learned_results = compute_metrics_and_cm(y_true, y_learned)
    rule_results = compute_metrics_and_cm(y_true, y_rule)

    # 6. Safety check: False GESTURE_TRANSITION during MOVING
    total_moving = class_counts.get("MOVING", 0)
    learned_false_gt_moving = sum(1 for yt, yp in zip(y_true, y_learned) if yt == "MOVING" and yp == "GESTURE_TRANSITION")
    rule_false_gt_moving = sum(1 for yt, yp in zip(y_true, y_rule) if yt == "MOVING" and yp == "GESTURE_TRANSITION")

    learned_false_gt_rate = (learned_false_gt_moving / total_moving) if total_moving > 0 else 0.0
    rule_false_gt_rate = (rule_false_gt_moving / total_moving) if total_moving > 0 else 0.0

    learned_macro = learned_results["macro_f1"]
    rule_macro = rule_results["macro_f1"]
    outperforms = bool(learned_macro > rule_macro)
    safety_pass = bool(learned_false_gt_rate <= 0.10)
    verdict_pass = outperforms and safety_pass

    verdict_reasons: List[str] = []
    if outperforms:
        verdict_reasons.append(
            f"Learned Macro-F1 ({learned_macro:.4f}) strictly exceeded Rule-Based Macro-F1 ({rule_macro:.4f})."
        )
    else:
        verdict_reasons.append(
            f"Learned Macro-F1 ({learned_macro:.4f}) did not exceed Rule-Based Macro-F1 ({rule_macro:.4f})."
        )

    if safety_pass:
        verdict_reasons.append(
            f"Learned false transition rate on MOVING ({learned_false_gt_rate:.2%}) satisfies <= 10.0% ceiling."
        )
    else:
        verdict_reasons.append(
            f"Learned false transition rate on MOVING ({learned_false_gt_rate:.2%}) exceeds 10.0% ceiling."
        )

    return {
        "status": "PASS" if verdict_pass else "BLOCKED",
        "verdict_reason": " ".join(verdict_reasons),
        "session_path": str(session_path),
        "model_path": str(model_path),
        "model_sha256": observed_sha256,
        "total_trials": len(trial_ends),
        "qualifying_frames": len(y_true),
        "class_counts": class_counts,
        "learned": learned_results,
        "rule_based": rule_results,
        "macro_f1_delta": round(learned_macro - rule_macro, 4),
        "outperforms_rule": outperforms,
        "safety_audit": {
            "total_moving_frames": total_moving,
            "learned_false_transition_count": learned_false_gt_moving,
            "learned_false_transition_rate": round(learned_false_gt_rate, 4),
            "rule_false_transition_count": rule_false_gt_moving,
            "rule_false_transition_rate": round(rule_false_gt_rate, 4),
        },
    }


def format_report(result: Dict[str, Any]) -> str:
    """Format evaluation results into human-readable report."""
    lines: List[str] = []
    lines.append("================================================================================")
    lines.append("          AIRCONTROL AI — MILESTONE 5 PROSPECTIVE CONFIRMATION REPORT          ")
    lines.append("================================================================================")
    lines.append(f"Confirmation Verdict:   {result['status']}")
    lines.append(f"Verdict Justification:  {result['verdict_reason']}")
    lines.append(f"Confirmation Session:   {result['session_path']}")
    lines.append(f"Frozen Model Path:      {result['model_path']}")
    lines.append(f"Model SHA-256 Digest:   {result['model_sha256']}")
    lines.append(f"Total Completed Trials: {result['total_trials']} / 39 (EXPECTED_ALL_TRIAL_IDS)")
    lines.append(f"Total Qualifying Frames: {result['qualifying_frames']}")
    lines.append("")
    lines.append("--- GROUND-TRUTH CLASS COUNTS ---")
    for cls, cnt in result["class_counts"].items():
        pct = (cnt / result["qualifying_frames"]) * 100
        lines.append(f"  {cls:<20}: {cnt:>5} ({pct:>5.1f}%)")
    lines.append("")

    lines.append("--- CONFUSION MATRIX: LEARNED MODEL ---")
    lines.append("  " + " " * 20 + "  ".join(f"{c:>18}" for c in CANONICAL_INTENT_CLASSES))
    cm_l = result["learned"]["confusion_matrix"]
    for r in CANONICAL_INTENT_CLASSES:
        row_str = "  ".join(f"{cm_l[r][c]:>18}" for c in CANONICAL_INTENT_CLASSES)
        tot = sum(cm_l[r][c] for c in CANONICAL_INTENT_CLASSES)
        lines.append(f"  {r:<20}: {row_str}  (Total: {tot})")
    lines.append("")

    lines.append("--- CONFUSION MATRIX: RULE-BASED BASELINE ---")
    lines.append("  " + " " * 20 + "  ".join(f"{c:>18}" for c in CANONICAL_INTENT_CLASSES))
    cm_r = result["rule_based"]["confusion_matrix"]
    for r in CANONICAL_INTENT_CLASSES:
        row_str = "  ".join(f"{cm_r[r][c]:>18}" for c in CANONICAL_INTENT_CLASSES)
        tot = sum(cm_r[r][c] for c in CANONICAL_INTENT_CLASSES)
        lines.append(f"  {r:<20}: {row_str}  (Total: {tot})")
    lines.append("")

    lines.append("--- PER-CLASS PERFORMANCE COMPARISON ---")
    lines.append(f"  {'Class':<20} {'Rule Prec':<10} {'Learned Prec':<12} {'Rule Rec':<10} {'Learned Rec':<12} {'Rule F1':<10} {'Learned F1':<10}")
    lines.append("  " + "-" * 88)
    for cls in CANONICAL_INTENT_CLASSES:
        p_l = result["learned"]["per_class"][cls]
        p_r = result["rule_based"]["per_class"][cls]
        lines.append(
            f"  {cls:<20} {p_r['precision']:<10.4f} {p_l['precision']:<12.4f} "
            f"{p_r['recall']:<10.4f} {p_l['recall']:<12.4f} {p_r['f1']:<10.4f} {p_l['f1']:<10.4f}"
        )
    lines.append("  " + "-" * 88)
    lines.append(
        f"  {'Macro-F1':<20} {'':<10} {'':<12} {'':<10} {'':<12} "
        f"{result['rule_based']['macro_f1']:<10.4f} {result['learned']['macro_f1']:<10.4f} (Delta: {result['macro_f1_delta']:+.4f})"
    )
    lines.append("")

    sa = result["safety_audit"]
    lines.append("--- TRANSIT SAFETY AUDIT (MOVING Frames) ---")
    lines.append(f"  Total Moving Ground-Truth Frames: {sa['total_moving_frames']}")
    lines.append(f"  Learned False Transitions:       {sa['learned_false_transition_count']} ({sa['learned_false_transition_rate']:.2%})")
    lines.append(f"  Rule-Based False Transitions:     {sa['rule_false_transition_count']} ({sa['rule_false_transition_rate']:.2%})")
    lines.append("================================================================================")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Milestone 5 Prospective Confirmation Session")
    parser.add_argument(
        "--session",
        type=Path,
        default=Path("logs/session_physical_m5_confirmation_B.jsonl"),
        help="Path to prospective confirmation session JSONL file",
    )
    parser.add_argument(
        "--model",
        type=Path,
        default=Path("models/learned_intent_logistic.json"),
        help="Path to frozen learned model JSON",
    )
    parser.add_argument(
        "--expected-sha256",
        type=str,
        default=FROZEN_MODEL_SHA256,
        help="Expected SHA256 digest of frozen model file",
    )
    parser.add_argument(
        "--expected-seed",
        type=int,
        default=44,
        help="Expected task seed in session header (e.g. 44 or 45)",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to output JSON evaluation summary",
    )
    args = parser.parse_args()

    try:
        res = evaluate_confirmation_session(
            session_path=args.session,
            model_path=args.model,
            expected_sha256=args.expected_sha256,
            expected_seed=args.expected_seed,
        )
    except Exception as exc:
        print(f"\n[FAIL-CLOSED AUDIT ERROR]: {exc}\n", file=sys.stderr)
        return 1

    report_text = format_report(res)
    print(report_text)

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(res, indent=2), encoding="utf-8")

    return 0 if res["status"] == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
