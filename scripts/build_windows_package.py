"""Reproducible Windows PyInstaller build & automated headless .exe smoke verifier (Milestone 7 Step 7.3).

Steps performed:
1. Builds `dist/AirControlAI/AirControlAI.exe` using `packaging/aircontrol.spec` (unless `--verify-only`).
2. Audits bundled read-only model assets (`models/hand_landmarker.task` exists;
   `models/learned_intent_candidate3.json` matches exact frozen SHA-256).
3. Executes three automated headless (`QT_QPA_PLATFORM=offscreen`, `AIRCONTROL_MOCK_BACKEND=1`)
   smoke tests directly against `dist/AirControlAI/AirControlAI.exe` from an isolated temporary
   working directory outside the repository root:
     a) `--help` exits 0,
     b) Default safe startup (`--synthetic --mock-backend --ignore-user-settings --target-frames 8 --auto-stop`)
        exits 0 with `control_state == DISABLED` and `intent.mode == "rule"`,
     c) Opt-in `--intent-mode learned_canary` resolves and verifies bundled Candidate 3 from `_MEIPASS`,
        logs verified SHA-256 telemetry with `control_state == DISABLED`, and exits 0.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from aircontrol.intent.arbiter import ARBITER_TELEMETRY_SCHEMA_VERSION
from aircontrol.intent.shadow import ACCEPTED_CANDIDATE3_SHA256

SPEC_PATH = REPO_ROOT / "packaging" / "aircontrol.spec"
DIST_DIR = REPO_ROOT / "dist" / "AirControlAI"
EXE_PATH = DIST_DIR / "AirControlAI.exe"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest().lower()


def _dir_size_bytes(directory: Path) -> Tuple[int, int]:
    total_bytes = 0
    file_count = 0
    for item in directory.rglob("*"):
        if item.is_file():
            total_bytes += item.stat().st_size
            file_count += 1
    return total_bytes, file_count


def _find_bundled_asset(dist_dir: Path, relative_path: str) -> Optional[Path]:
    for cand in (dist_dir / "_internal" / relative_path, dist_dir / relative_path):
        if cand.is_file():
            return cand
    return None


def _load_jsonl_records(path: Path) -> Tuple[Dict[str, Any], list[Dict[str, Any]]]:
    header: Dict[str, Any] = {}
    frames: list[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if rec.get("type") == "session_header":
            header = rec
        elif rec.get("type") == "frame":
            frames.append(rec)
    return header, frames


def run_build(spec_path: Path = SPEC_PATH) -> Dict[str, Any]:
    """Run PyInstaller cleanly against packaging/aircontrol.spec."""
    if not spec_path.is_file():
        raise FileNotFoundError(f"PyInstaller spec not found: {spec_path}")

    t0 = time.perf_counter()
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        "--distpath",
        str(REPO_ROOT / "dist"),
        "--workpath",
        str(REPO_ROOT / "build" / "pyinstaller"),
        str(spec_path),
    ]
    print(f"[BUILD] Running: {' '.join(cmd)}")
    proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True)
    dur_s = round(time.perf_counter() - t0, 2)
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr, file=sys.stderr)
        raise RuntimeError(f"PyInstaller build failed with exit code {proc.returncode}")

    ver_proc = subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--version"],
        capture_output=True,
        text=True,
    )
    pyinstaller_version = ver_proc.stdout.strip() or "unknown"
    print(f"[BUILD] PyInstaller {pyinstaller_version} completed in {dur_s:.2f}s")
    return {
        "pyinstaller_version": pyinstaller_version,
        "build_duration_s": dur_s,
        "exit_code": proc.returncode,
    }


def verify_bundled_assets(dist_dir: Path = DIST_DIR) -> Dict[str, Any]:
    """Verify executable, total bundle size, hand_landmarker.task, and Candidate 3 SHA-256."""
    exe = dist_dir / "AirControlAI.exe"
    if not exe.is_file():
        raise FileNotFoundError(f"Packaged executable missing: {exe}")

    hand_model = _find_bundled_asset(dist_dir, "models/hand_landmarker.task")
    if hand_model is None:
        raise FileNotFoundError(f"Bundled models/hand_landmarker.task missing inside {dist_dir}")

    cand3_model = _find_bundled_asset(dist_dir, "models/learned_intent_candidate3.json")
    if cand3_model is None:
        raise FileNotFoundError(f"Bundled models/learned_intent_candidate3.json missing inside {dist_dir}")

    observed_sha = _sha256_file(cand3_model)
    sha_ok = observed_sha == ACCEPTED_CANDIDATE3_SHA256
    if not sha_ok:
        raise AssertionError(
            f"Bundled Candidate 3 SHA-256 mismatch! Expected {ACCEPTED_CANDIDATE3_SHA256}, got {observed_sha}"
        )

    total_bytes, file_count = _dir_size_bytes(dist_dir)
    info = {
        "exe_path": str(exe),
        "exe_bytes": exe.stat().st_size,
        "dist_dir": str(dist_dir),
        "dist_total_bytes": total_bytes,
        "dist_total_mb": round(total_bytes / (1024.0 * 1024.0), 2),
        "dist_file_count": file_count,
        "hand_landmarker_path": str(hand_model),
        "hand_landmarker_bytes": hand_model.stat().st_size,
        "candidate3_path": str(cand3_model),
        "candidate3_bytes": cand3_model.stat().st_size,
        "candidate3_sha256": observed_sha,
        "candidate3_sha256_match": sha_ok,
    }
    print(
        f"[ASSETS] Verified {exe.name} ({info['dist_total_mb']:.2f} MB across {file_count} files) | "
        f"hand_landmarker.task={info['hand_landmarker_bytes']:,} B | "
        f"Candidate3 SHA-256 MATCH ({observed_sha})"
    )
    return info


def run_exe_smoke_tests(exe_path: Path = EXE_PATH, target_frames: int = 8) -> Dict[str, Any]:
    """Execute automated headless .exe smoke checks from an isolated temp directory outside the repo."""
    if not exe_path.is_file():
        raise FileNotFoundError(f"Packaged executable not found: {exe_path}")

    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["AIRCONTROL_MOCK_BACKEND"] = "1"
    env.pop("AIRCONTROL_HAND_MODEL", None)

    results: Dict[str, Any] = {}

    with tempfile.TemporaryDirectory(prefix="aircontrol_exe_smoke_") as tmp_str:
        tmp_dir = Path(tmp_str)

        # Smoke 1: --help
        t0 = time.perf_counter()
        p_help = subprocess.run(
            [str(exe_path), "--help"],
            cwd=str(tmp_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        help_ok = (p_help.returncode == 0) and ("AirControl AI" in p_help.stdout)
        results["smoke_help"] = {
            "exit_code": p_help.returncode,
            "duration_s": round(time.perf_counter() - t0, 2),
            "passed": help_ok,
        }
        if not help_ok:
            raise RuntimeError(f"--help smoke failed (rc={p_help.returncode}): {p_help.stderr}")
        print(f"[SMOKE 1/3] --help -> PASS (rc=0, {results['smoke_help']['duration_s']}s)")

        # Smoke 2: Default safe startup (m4_calibrated interactive default, rule, DISABLED) from isolated cwd
        out_default = tmp_dir / "smoke_default.jsonl"
        t0 = time.perf_counter()
        p_def = subprocess.run(
            [
                str(exe_path),
                "--synthetic",
                "--mock-backend",
                "--ignore-user-settings",
                "--target-frames",
                str(target_frames),
                "--auto-stop",
                "--output",
                str(out_default),
            ],
            cwd=str(tmp_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )
        if p_def.returncode != 0 or not out_default.is_file():
            raise RuntimeError(
                f"Default safe startup smoke failed (rc={p_def.returncode}):\nSTDOUT:\n{p_def.stdout}\nSTDERR:\n{p_def.stderr}"
            )
        hdr_def, frames_def = _load_jsonl_records(out_default)
        intent_cfg_def = (hdr_def.get("config") or {}).get("intent") or {}
        all_disabled_def = len(frames_def) >= target_frames and all(
            f.get("control_state") == "DISABLED" for f in frames_def
        )
        def_ok = (
            p_def.returncode == 0
            and hdr_def.get("preset") == "m4_calibrated"
            and intent_cfg_def.get("mode") == "rule"
            and intent_cfg_def.get("shadow_mode") is False
            and all_disabled_def
        )
        results["smoke_default_safe"] = {
            "exit_code": p_def.returncode,
            "duration_s": round(time.perf_counter() - t0, 2),
            "frames_recorded": len(frames_def),
            "preset": hdr_def.get("preset"),
            "intent_mode": intent_cfg_def.get("mode"),
            "all_frames_disabled": all_disabled_def,
            "passed": def_ok,
        }
        if not def_ok:
            raise AssertionError(f"Default safe startup invariants failed: {results['smoke_default_safe']}")
        print(
            f"[SMOKE 2/3] Default safe startup -> PASS (rc=0, {len(frames_def)} frames, "
            f"preset={hdr_def.get('preset')}, mode=rule, all DISABLED)"
        )

        # Smoke 3: Opt-in --intent-mode learned_canary resolving bundled Candidate 3 from _MEIPASS
        out_canary = tmp_dir / "smoke_canary.jsonl"
        t0 = time.perf_counter()
        p_can = subprocess.run(
            [
                str(exe_path),
                "--synthetic",
                "--mock-backend",
                "--ignore-user-settings",
                "--preset",
                "m4_calibrated",
                "--intent-mode",
                "learned_canary",
                "--target-frames",
                str(target_frames),
                "--auto-stop",
                "--output",
                str(out_canary),
            ],
            cwd=str(tmp_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )
        if p_can.returncode != 0 or not out_canary.is_file():
            raise RuntimeError(
                f"Canary opt-in smoke failed (rc={p_can.returncode}):\nSTDOUT:\n{p_can.stdout}\nSTDERR:\n{p_can.stderr}"
            )
        hdr_can, frames_can = _load_jsonl_records(out_canary)
        arb_list = [f.get("intent_arbiter") for f in frames_can if isinstance(f.get("intent_arbiter"), dict)]
        sha_matches = all(
            str(a.get("model_sha256", "")).lower() == ACCEPTED_CANDIDATE3_SHA256
            and a.get("schema_version") == ARBITER_TELEMETRY_SCHEMA_VERSION
            and a.get("error") is None
            for a in arb_list
        )
        all_disabled_can = all(f.get("control_state") == "DISABLED" for f in frames_can)
        can_ok = (
            p_can.returncode == 0
            and len(frames_can) >= target_frames
            and len(arb_list) == len(frames_can)
            and sha_matches
            and all_disabled_can
        )
        results["smoke_learned_canary"] = {
            "exit_code": p_can.returncode,
            "duration_s": round(time.perf_counter() - t0, 2),
            "frames_recorded": len(frames_can),
            "arbiter_frames": len(arb_list),
            "bundled_candidate3_sha_verified": sha_matches,
            "all_frames_disabled": all_disabled_can,
            "passed": can_ok,
        }
        if not can_ok:
            raise AssertionError(f"Canary opt-in smoke invariants failed: {results['smoke_learned_canary']}")
        print(
            f"[SMOKE 3/3] Opt-in learned_canary -> PASS (rc=0, {len(frames_can)} frames, "
            f"bundled Candidate 3 SHA-256 verified in isolated cwd, all DISABLED)"
        )

    return results


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build and smoke-test AirControl AI Windows PyInstaller package")
    parser.add_argument("--verify-only", action="store_true", help="Skip PyInstaller build and verify existing dist/")
    parser.add_argument("--target-frames", type=int, default=8, help="Frames to process per headless smoke run (default: 8)")
    parser.add_argument("--report-json", type=Path, default=None, help="Optional path to save JSON build/smoke report")
    args = parser.parse_args(argv)

    summary: Dict[str, Any] = {}
    if not args.verify_only:
        summary["build"] = run_build(SPEC_PATH)
    summary["assets"] = verify_bundled_assets(DIST_DIR)
    summary["smoke_tests"] = run_exe_smoke_tests(EXE_PATH, target_frames=args.target_frames)
    summary["overall_passed"] = all(v["passed"] for v in summary["smoke_tests"].values()) and summary["assets"]["candidate3_sha256_match"]

    if args.report_json is not None:
        args.report_json.parent.mkdir(parents=True, exist_ok=True)
        args.report_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"[REPORT] Saved verification summary to {args.report_json}")

    print("=" * 72)
    print(f"  WINDOWS PACKAGE BUILD & SMOKE VERIFICATION: {'PASS' if summary['overall_passed'] else 'FAIL'}")
    print("=" * 72)
    return 0 if summary["overall_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
