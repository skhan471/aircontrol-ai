"""CLI runner for Milestone 8 Deterministic 6-Configuration Ablation Ladder & Statistical Evaluation.

Example:
    .venv\\Scripts\\python.exe scripts/run_m8_ablation.py \\
        --sessions logs/session_physical_m3_pinch_aware_A.jsonl logs/session_physical_m3_pinch_aware_B.jsonl \\
        --calibration-file configs/reachability_calibration_run3.json \\
        --seed 42 --tag baseline --output-dir reports/m8_ablation_baseline
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from aircontrol.evaluation.ablation_m8 import run_and_export_m8_ablation


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AirControl AI — Milestone 8 6-Configuration Ablation Ladder & Statistical Runner"
    )
    parser.add_argument(
        "--sessions",
        type=Path,
        nargs="+",
        required=True,
        help="One or more recorded .jsonl session paths to replay across C1-C6",
    )
    parser.add_argument(
        "--calibration-file",
        type=Path,
        default=None,
        help="Optional 9-point reachability calibration JSON applied to C5 and C6",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic RNG seed for bootstrap 95%% CIs (default: 42)",
    )
    parser.add_argument(
        "--resamples",
        type=int,
        default=10000,
        help="Number of paired bootstrap resamples (default: 10000)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("reports/m8_ablation_baseline"),
        help="Directory where JSON, CSV, Markdown, LaTeX, and HTML artifacts are written",
    )
    parser.add_argument(
        "--tag",
        type=str,
        default="baseline",
        help="Output filename tag (produces m8_ablation_<tag>.*)",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    try:
        res = run_and_export_m8_ablation(
            session_paths=args.sessions,
            output_dir=args.output_dir,
            tag=args.tag,
            calibration_file=args.calibration_file,
            seed=args.seed,
            n_resamples=args.resamples,
        )
    except Exception as exc:
        print(f"[ERROR] Milestone 8 ablation failed: {exc}", file=sys.stderr)
        return 1

    rep = res.report_data
    print("=" * 80)
    print(f"  AIRCONTROL AI — MILESTONE 8 6-CONFIG ABLATION ({rep['evidence_type']})")
    print("=" * 80)
    print(f"Sessions Replayed : {len(rep['provenance']['sessions'])} | Duration: {rep['duration_s']:.2f}s | Seed: {rep['rng_seed']}")
    print("-" * 80)
    for cid in rep["config_order"]:
        cs = rep["config_summaries"][cid]
        osb = cs["os_button_balance"]
        print(
            f"  {cid} ({cs['short_name']:20s}): "
            f"JitterRMS={cs['stationary_jitter_rms_px_mean']} px | "
            f"Energy={cs['jitter_energy_px_mean']} | "
            f"ClickOff={cs['pinch_onset_displacement_px_mean']} px | "
            f"Clicks={cs['dispatched_clicks']} | False={cs['non_click_or_transit_false_clicks']} | "
            f"VETO={cs['veto_click_count']} | Stuck={osb['held_buttons_total']}"
        )
    print("-" * 80)
    for p in (
        res.json_path,
        res.summary_csv_path,
        res.units_csv_path,
        res.stats_csv_path,
        res.markdown_path,
        res.latex_path,
        res.html_path,
    ):
        print(f"  Exported: {p} ({p.stat().st_size:,} B)")
    print("=" * 80)
    return 0


if __name__ == "__main__":
    sys.exit(main())
