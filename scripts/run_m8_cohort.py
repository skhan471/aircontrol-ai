"""CLI runner for Milestone 8 Multi-Participant Study Manifest & Cohort Aggregation.

Two modes:
1. Initialize a counterbalanced, zero-PII study manifest:
   .venv\\Scripts\\python.exe scripts/run_m8_cohort.py \\
       --init-manifest reports/m8_study/study_manifest_6p.json \\
       --participants 6 --seed 42

2. Aggregate a completed (or partial) manifest across C1-C6, Lighting, and Speed:
   .venv\\Scripts\\python.exe scripts/run_m8_cohort.py \\
       --manifest reports/m8_study/study_manifest_6p.json \\
       --calibration-file configs/reachability_calibration_run3.json \\
       --seed 42 --resamples 10000 --tag study_6p \\
       --output-dir reports/m8_cohort_study
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from aircontrol.evaluation.cohort_m8 import run_and_export_m8_cohort
from aircontrol.evaluation.study_protocol_m8 import (
    generate_study_manifest,
    save_study_manifest,
)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AirControl AI — Milestone 8 Study Manifest Generator & Cohort Aggregator"
    )
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument(
        "--init-manifest",
        type=Path,
        default=None,
        help="Generate and save a fresh counterbalanced zero-PII study manifest JSON at this path",
    )
    mode_group.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Aggregate an existing study manifest JSON and export JSON/CSV/MD/LaTeX/HTML cohort reports",
    )

    # Manifest initialization options
    parser.add_argument(
        "--participants",
        type=int,
        default=6,
        help="Number of anonymized participants P01..P0N (5-8, default: 6)",
    )
    parser.add_argument(
        "--study-id",
        type=str,
        default="aircontrol_m8_multi_participant",
        help="Study identifier stored in manifest metadata",
    )
    parser.add_argument(
        "--logs-dir",
        type=str,
        default="logs/m8_study",
        help="Directory prefix used in generated cell CLI output paths",
    )
    parser.add_argument(
        "--calibration-dir",
        type=str,
        default="configs",
        help="Directory prefix for per-participant calibration profile JSONs",
    )

    # Cohort aggregation options
    parser.add_argument(
        "--calibration-file",
        type=Path,
        default=None,
        help="Optional fallback 9-point reachability calibration JSON when a participant profile is absent",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic RNG seed for counterbalancing and bootstrap 95%% CIs (default: 42)",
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
        default=Path("reports/m8_cohort_study"),
        help="Output directory for cohort aggregation exports",
    )
    parser.add_argument(
        "--tag",
        type=str,
        default="cohort",
        help="Output filename tag (produces m8_cohort_<tag>.*)",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)

    if args.init_manifest is not None:
        try:
            manifest = generate_study_manifest(
                n_participants=args.participants,
                seed=args.seed,
                study_id=args.study_id,
                output_logs_dir=args.logs_dir,
                calibration_dir=args.calibration_dir,
            )
            saved = save_study_manifest(manifest, args.init_manifest)
        except Exception as exc:
            print(f"[ERROR] Failed to generate study manifest: {exc}", file=sys.stderr)
            return 1

        bs = manifest.balance_summary
        print("=" * 80)
        print("  AIRCONTROL AI — MILESTONE 8 COUNTERBALANCED STUDY MANIFEST GENERATED")
        print("=" * 80)
        print(f"Manifest Path   : {saved} ({saved.stat().st_size:,} B)")
        print(f"Participants    : {manifest.n_participants} (P01..P{manifest.n_participants:02d}, zero_pii={manifest.zero_pii_certified})")
        print(f"Scheduled Cells : {bs['total_cells']} | Seed: {manifest.rng_seed}")
        print(f"Lighting Balance: {bs['by_lighting']}")
        print(f"Speed Balance   : {bs['by_speed']}")
        print(f"Arm Order Split : {bs['by_first_arm']}")
        print("=" * 80)
        return 0

    try:
        res = run_and_export_m8_cohort(
            manifest_path=args.manifest,
            output_dir=args.output_dir,
            tag=args.tag,
            default_calibration_file=args.calibration_file,
            seed=args.seed,
            n_resamples=args.resamples,
        )
    except Exception as exc:
        print(f"[ERROR] Milestone 8 cohort aggregation failed: {exc}", file=sys.stderr)
        return 1

    rep = res.report_data
    pc = rep["protocol_compliance"]
    print("=" * 80)
    print(f"  AIRCONTROL AI — MILESTONE 8 COHORT AGGREGATION ({rep['manifest_meta']['study_id']})")
    print("=" * 80)
    print(
        f"Cells Ingested  : {pc['valid_ingested_cells']}/{pc['scheduled_cells']} "
        f"({pc['completion_rate_pct']:.1f}%) | Participants: {pc['valid_participants_count']} | "
        f"OS Safety: {'PASS' if pc['os_safety_invariant_pass'] else 'FAIL'}"
    )
    print("-" * 80)
    for cid in rep["config_order"]:
        cs = rep["config_summaries"][cid]
        osb = cs["os_button_balance"]
        print(
            f"  {cid} ({cs['short_name']:20s}): "
            f"JitterRMS={cs['participant_jitter_rms_px_mean']} px | "
            f"Energy={cs['participant_jitter_energy_px_mean']} | "
            f"ClickOff={cs['participant_click_offset_px_mean']} px | "
            f"Clicks={cs['dispatched_clicks']} | False={cs['non_click_or_transit_false_clicks']} | "
            f"VETO={cs['veto_click_count']} | Stuck={osb['held_buttons_total']}"
        )
    print("-" * 80)
    for p in (
        res.json_path,
        res.ablation_summary_csv_path,
        res.participants_csv_path,
        res.stratified_csv_path,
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
