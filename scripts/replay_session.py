"""CLI tool for replaying recorded AirControl AI sessions and validating determinism."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from aircontrol.core.logger import configure_logging, get_logger
from aircontrol.recording.replay import DeterministicReplayer

logger = get_logger("replay_session")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AirControl AI Deterministic Session Replay & Ablation Harness"
    )
    parser.add_argument(
        "session_path",
        type=Path,
        help="Path to the recorded session JSONL file (e.g. logs/session_20261017_120000.jsonl)",
    )
    parser.add_argument(
        "--preset",
        choices=[
            "m2_default",
            "baseline_raw",
            "m3_fixed",
            "m3_one_euro",
            "m3_pinch_aware",
            "m4_rule_intent",
            "m4_dwell",
            "m4_full",
            "m4_precision",
            "m4_pinch_lock",
            "m4_calibrated",
        ],
        default=None,
        help="Optional ablation preset override for replay",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail with exit code 1 if replayed stream does not achieve 100%% deterministic match",
    )
    parser.add_argument(
        "--output",
        "--summary-out",
        dest="output",
        type=Path,
        default=None,
        help="Optional path to export replay summary JSON",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    configure_logging()

    if not args.session_path.is_file():
        logger.error(f"Specified session file does not exist: {args.session_path}")
        return 1

    logger.info(f"Initiating deterministic replay for session: {args.session_path}")
    replayer = DeterministicReplayer(preset=args.preset)

    summary = replayer.replay_session(args.session_path)

    mode_label = (
        "CROSS-PRESET ABLATION"
        if summary.is_cross_preset_ablation
        else "SAME-PRESET DETERMINISM CHECK"
    )
    verdict_label = (
        "PASS (100% IDENTICAL)"
        if summary.is_deterministic
        else ("EXPECTED CROSS-PRESET ABLATION DIVERGENCE" if summary.is_cross_preset_ablation else "DIVERGED")
    )

    print("\n" + "=" * 60)
    print("       AIRCONTROL AI — DETERMINISTIC REPLAY SUMMARY")
    print("=" * 60)
    print(f"Session Identifier  : {summary.session_id}")
    print(f"Recorded Preset     : {summary.recorded_preset}")
    print(f"Preset Applied      : {summary.preset_used} ({mode_label})")
    print(f"Total Frames        : {summary.total_frames}")
    print(f"Tracking Frames     : {summary.frames_with_tracking}")
    print(f"Gesture Match Rate  : {summary.gesture_match_count}/{summary.total_frames} ({summary.gesture_match_rate:.1%})")
    print(f"Cursor Match Rate   : {summary.cursor_match_count}/{summary.total_frames} ({summary.cursor_match_rate:.1%})")
    print(f"Determinism Verdict : {verdict_label}")
    print("=" * 60)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        report = {
            "session_id": summary.session_id,
            "session_file": str(args.session_path),
            "recorded_preset": summary.recorded_preset,
            "preset": summary.preset_used,
            "is_cross_preset_ablation": summary.is_cross_preset_ablation,
            "total_frames": summary.total_frames,
            "tracking_frames": summary.frames_with_tracking,
            "gesture_match_count": summary.gesture_match_count,
            "gesture_match_rate": summary.gesture_match_rate,
            "cursor_match_count": summary.cursor_match_count,
            "cursor_match_rate": summary.cursor_match_rate,
            "is_deterministic": summary.is_deterministic,
        }
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        logger.info(f"Replay report written to {args.output}")

    if args.strict and not summary.is_deterministic:
        logger.error("Strict determinism check failed: replayed decisions diverged from recorded baseline.")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
