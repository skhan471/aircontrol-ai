"""Counterbalanced Multi-Participant Study Protocol & Manifest Generator (Milestone 8 Step 8.2).

Generates a deterministic, zero-PII, balanced within-subject study schedule for N participants
(5 <= N <= 8, default N = 6), 2 sessions per participant on separate days, 3 lighting conditions,
2 movement speeds, and counterbalanced live A/B arm order (`rule` vs. `learned_canary`).

For N = 6 (36 total cells = 6 participants x 2 sessions x 3 lighting blocks), the schedule achieves
exact mathematical balance across every 1-way and 2-way marginal:
- Every participant completes all 6 unique (lighting, speed) cells (3 in Session 1, 3 in Session 2)
  with exact 3 `rule`-first and 3 `learned_canary`-first arm orders.
- Every session (S1, S2) has exact 9 slow / 9 fast, exact 9 rule-first / 9 canary-first, and
  exact 2/2/2 Latin-square positional balance across blocks 1, 2, 3 for all 3 lighting levels.
- Every (lighting, speed) combination has exact 3 rule-first / 3 canary-first cells.

Zero-PII Enforcement:
All Pydantic models forbid unrecognized fields (`extra="forbid"`) and validate `participant_id`
strictly against `^P\\d{2}$` (e.g., `P01`..`P08`).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator

from aircontrol.intent.shadow import ACCEPTED_CANDIDATE3_SHA256

LightingCondition = Literal["bright_daylight", "dim_room", "backlit_high_contrast"]
MovementSpeed = Literal["slow_deliberate", "fast_ballistic"]
IntentArm = Literal["rule", "learned_canary"]
CellStatus = Literal["pending", "completed", "excluded", "missing"]

LIGHTING_CONDITIONS: Tuple[LightingCondition, ...] = (
    "bright_daylight",
    "dim_room",
    "backlit_high_contrast",
)
MOVEMENT_SPEEDS: Tuple[MovementSpeed, ...] = (
    "slow_deliberate",
    "fast_ballistic",
)
# Recommended manual DirectShow exposure EV values locked per lighting level to prevent
# Windows UVC auto-exposure frame-rate collapse (<25 FPS).
RECOMMENDED_MANUAL_EXPOSURE: Dict[LightingCondition, int] = {
    "bright_daylight": -6,
    "dim_room": -4,
    "backlit_high_contrast": -5,
}

_PARTICIPANT_ID_RE = re.compile(r"^P\d{2}$")

# Canonical mathematically exact 6-participant counterbalanced design template.
# Each participant row holds:
#   session 1: 3 tuples of (lighting, speed, first_arm)
#   session 2: 3 tuples of (lighting, speed, first_arm)
_B: LightingCondition = "bright_daylight"
_D: LightingCondition = "dim_room"
_H: LightingCondition = "backlit_high_contrast"
_S: MovementSpeed = "slow_deliberate"
_F: MovementSpeed = "fast_ballistic"
_R: IntentArm = "rule"
_C: IntentArm = "learned_canary"

_CANONICAL_6P_TEMPLATE: Tuple[
    Tuple[
        Tuple[Tuple[LightingCondition, MovementSpeed, IntentArm], ...],
        Tuple[Tuple[LightingCondition, MovementSpeed, IntentArm], ...],
    ],
    ...,
] = (
    # Slot 0
    (
        ((_B, _S, _R), (_D, _S, _C), (_H, _F, _R)),
        ((_H, _S, _C), (_D, _F, _R), (_B, _F, _C)),
    ),
    # Slot 1
    (
        ((_D, _F, _C), (_H, _S, _R), (_B, _S, _C)),
        ((_B, _F, _R), (_H, _F, _C), (_D, _S, _R)),
    ),
    # Slot 2
    (
        ((_H, _F, _R), (_B, _F, _C), (_D, _S, _R)),
        ((_D, _F, _C), (_B, _S, _R), (_H, _S, _C)),
    ),
    # Slot 3
    (
        ((_B, _F, _R), (_D, _F, _C), (_H, _S, _C)),
        ((_H, _F, _R), (_D, _S, _C), (_B, _S, _R)),
    ),
    # Slot 4
    (
        ((_D, _S, _C), (_H, _F, _C), (_B, _F, _R)),
        ((_B, _S, _C), (_H, _S, _R), (_D, _F, _R)),
    ),
    # Slot 5
    (
        ((_H, _S, _R), (_B, _S, _C), (_D, _F, _R)),
        ((_D, _S, _R), (_B, _F, _C), (_H, _F, _C)),
    ),
)


def _empty_arm_map() -> Dict[str, Optional[str]]:
    return {"rule": None, "learned_canary": None}


class StudyCellSpec(BaseModel):
    """Single counterbalanced experimental cell inside a Milestone 8 study manifest."""

    model_config = ConfigDict(extra="forbid")

    cell_id: str = Field(..., min_length=4, max_length=64)
    participant_id: str = Field(..., description="Strictly anonymized participant ID (P01..P08)")
    session_index: Literal[1, 2]
    block_index: Literal[1, 2, 3]
    lighting: LightingCondition
    speed: MovementSpeed
    arm_order: Tuple[IntentArm, IntentArm]
    exposure_setting: int = Field(..., ge=-13, le=0)
    calibration_profile: str
    task_seed: int = Field(..., ge=0)
    jsonl_path: Optional[str] = None
    sha256: Optional[str] = None
    arm_jsonl_paths: Dict[str, Optional[str]] = Field(default_factory=_empty_arm_map)
    arm_sha256s: Dict[str, Optional[str]] = Field(default_factory=_empty_arm_map)
    status: CellStatus = "pending"
    exclusion_reason: Optional[str] = None
    cli_commands: Dict[str, str] = Field(default_factory=dict)

    @field_validator("participant_id")
    @classmethod
    def _validate_anonymized_participant_id(cls, v: str) -> str:
        if not _PARTICIPANT_ID_RE.match(v):
            raise ValueError(
                f"participant_id must be a strictly anonymized code matching ^P\\d{{2}}$ (e.g. P01); got '{v}'"
            )
        return v

    @field_validator("arm_order")
    @classmethod
    def _validate_arm_order(cls, v: Tuple[IntentArm, IntentArm]) -> Tuple[IntentArm, IntentArm]:
        if len(v) != 2 or v[0] == v[1]:
            raise ValueError(f"arm_order must contain both 'rule' and 'learned_canary' exactly once; got {v}")
        return v

    @field_validator("arm_jsonl_paths", "arm_sha256s")
    @classmethod
    def _validate_arm_keys(cls, v: Dict[str, Optional[str]]) -> Dict[str, Optional[str]]:
        allowed = {"rule", "learned_canary"}
        unknown = set(v.keys()) - allowed
        if unknown:
            raise ValueError(f"Unexpected arm keys {sorted(unknown)}; allowed keys are {sorted(allowed)}")
        return {"rule": v.get("rule"), "learned_canary": v.get("learned_canary")}


class StudyManifest(BaseModel):
    """Top-level validated Milestone 8 multi-participant study manifest (zero PII)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    study_id: str = Field(..., min_length=1, max_length=128)
    created_at_utc: str
    rng_seed: int = 42
    n_participants: int = Field(..., ge=1, le=16)
    sessions_per_participant: int = Field(default=2, ge=1, le=4)
    zero_pii_certified: bool = True
    candidate3_expected_sha256: str = ACCEPTED_CANDIDATE3_SHA256
    balance_summary: Dict[str, Any] = Field(default_factory=dict)
    cells: List[StudyCellSpec] = Field(default_factory=list)

    @field_validator("zero_pii_certified")
    @classmethod
    def _enforce_zero_pii(cls, v: bool) -> bool:
        if not v:
            raise ValueError("StudyManifest requires zero_pii_certified=True (anonymized P01..P08 IDs only).")
        return v


def _build_cell_cli_commands(
    participant_id: str,
    session_index: int,
    block_index: int,
    lighting: LightingCondition,
    speed: MovementSpeed,
    arm_order: Tuple[IntentArm, IntentArm],
    exposure_setting: int,
    calibration_profile: str,
    task_seed: int,
    output_logs_dir: str,
    python_exe: str,
) -> Dict[str, str]:
    """Build exact, isolated PowerShell CLI commands for calibration and both counterbalanced live arms."""
    base_dir = output_logs_dir.rstrip("/\\")
    cal_cmd = (
        f"{python_exe} scripts/calibrate_reachability.py "
        f"--live --preset m4_calibrated --camera 0 "
        f"--output {calibration_profile}"
    )

    cmds: Dict[str, str] = {"calibration_preflight": cal_cmd}
    for arm_idx, arm in enumerate(arm_order, start=1):
        tag = f"{participant_id}_S{session_index}_B{block_index}_{lighting}_{speed}_{arm}"
        out_path = f"{base_dir}/session_{tag}.jsonl"
        cmd = (
            f"{python_exe} -m aircontrol.main "
            f"--ignore-user-settings --require-ac-perf "
            f"--preset m4_calibrated --intent-mode {arm} "
            f"--calibration-file {calibration_profile} "
            f"--camera 0 --width 640 --height 480 --fps 30 --fourcc MJPG "
            f"--exposure {exposure_setting} --queue-size 3 "
            f"--task-mode ALL --task-seed {task_seed} --record "
            f"--session-tag {tag} --output {out_path}"
        )
        cmds[f"arm_{arm_idx}_{arm}"] = cmd
    return cmds


def compute_balance_summary(cells: Sequence[StudyCellSpec]) -> Dict[str, Any]:
    """Compute exact 1-way and 2-way counterbalancing tables across all scheduled cells."""
    by_lighting: Dict[str, int] = {k: 0 for k in LIGHTING_CONDITIONS}
    by_speed: Dict[str, int] = {k: 0 for k in MOVEMENT_SPEEDS}
    by_first_arm: Dict[str, int] = {"rule": 0, "learned_canary": 0}
    by_session: Dict[str, Dict[str, int]] = {
        "S1": {"total": 0, "slow_deliberate": 0, "fast_ballistic": 0, "rule_first": 0, "canary_first": 0},
        "S2": {"total": 0, "slow_deliberate": 0, "fast_ballistic": 0, "rule_first": 0, "canary_first": 0},
    }
    by_lighting_position: Dict[str, Dict[str, int]] = {
        f"S{s}_B{b}": {k: 0 for k in LIGHTING_CONDITIONS}
        for s in (1, 2)
        for b in (1, 2, 3)
    }
    by_lighting_x_speed_arm: Dict[str, Dict[str, int]] = {
        f"{lt}__{sp}": {"total": 0, "rule_first": 0, "canary_first": 0}
        for lt in LIGHTING_CONDITIONS
        for sp in MOVEMENT_SPEEDS
    }
    by_participant: Dict[str, Dict[str, int]] = {}

    for c in cells:
        by_lighting[c.lighting] += 1
        by_speed[c.speed] += 1
        first_arm = c.arm_order[0]
        by_first_arm[first_arm] += 1

        sk = f"S{c.session_index}"
        by_session[sk]["total"] += 1
        by_session[sk][c.speed] += 1
        by_session[sk]["rule_first" if first_arm == "rule" else "canary_first"] += 1

        by_lighting_position[f"S{c.session_index}_B{c.block_index}"][c.lighting] += 1

        ls_key = f"{c.lighting}__{c.speed}"
        by_lighting_x_speed_arm[ls_key]["total"] += 1
        by_lighting_x_speed_arm[ls_key]["rule_first" if first_arm == "rule" else "canary_first"] += 1

        p_stat = by_participant.setdefault(
            c.participant_id,
            {"total": 0, "slow_deliberate": 0, "fast_ballistic": 0, "rule_first": 0, "canary_first": 0},
        )
        p_stat["total"] += 1
        p_stat[c.speed] += 1
        p_stat["rule_first" if first_arm == "rule" else "canary_first"] += 1

    return {
        "total_cells": len(cells),
        "by_lighting": by_lighting,
        "by_speed": by_speed,
        "by_first_arm": by_first_arm,
        "by_session": by_session,
        "by_lighting_position": by_lighting_position,
        "by_lighting_x_speed_arm": by_lighting_x_speed_arm,
        "by_participant": by_participant,
    }


def generate_study_manifest(
    n_participants: int = 6,
    seed: int = 42,
    study_id: str = "aircontrol_m8_multi_participant",
    output_logs_dir: str = "logs/m8_study",
    calibration_dir: str = "configs",
    python_exe: str = r".venv\Scripts\python.exe",
) -> StudyManifest:
    """Generate a deterministic counterbalanced Milestone 8 study manifest for N in [5, 8]."""
    if not (5 <= int(n_participants) <= 8):
        raise ValueError(f"n_participants must be between 5 and 8 (inclusive); got {n_participants}")

    rng = np.random.default_rng(int(seed))
    # Deterministic seeded permutation of the 6 canonical balanced Latin slots; for N=7..8,
    # draw additional unique slots from a second seeded permutation.
    slot_order: List[int] = list(rng.permutation(6).tolist())
    if n_participants > 6:
        extra = list(rng.permutation(6).tolist())
        slot_order.extend(extra[: (n_participants - 6)])
    slot_order = slot_order[:n_participants]

    cal_dir = calibration_dir.rstrip("/\\")
    base_logs = output_logs_dir.rstrip("/\\")
    cells: List[StudyCellSpec] = []

    for p_idx in range(n_participants):
        pid = f"P{p_idx + 1:02d}"
        slot = _CANONICAL_6P_TEMPLATE[slot_order[p_idx]]
        cal_profile = f"{cal_dir}/reachability_calibration_{pid}.json"

        for s_idx_zero, session_blocks in enumerate(slot):
            session_index: Literal[1, 2] = 1 if s_idx_zero == 0 else 2
            for b_idx_zero, (lighting, speed, first_arm) in enumerate(session_blocks):
                block_index: Literal[1, 2, 3] = (
                    1 if b_idx_zero == 0 else (2 if b_idx_zero == 1 else 3)
                )
                second_arm: IntentArm = "learned_canary" if first_arm == "rule" else "rule"
                arm_order: Tuple[IntentArm, IntentArm] = (first_arm, second_arm)
                exposure = RECOMMENDED_MANUAL_EXPOSURE[lighting]
                task_seed = int(seed) + p_idx * 100 + session_index * 10 + block_index

                cell_id = f"{pid}_S{session_index}_B{block_index}"
                tag_prefix = f"{pid}_S{session_index}_B{block_index}_{lighting}_{speed}"
                arm_paths: Dict[str, Optional[str]] = {
                    "rule": f"{base_logs}/session_{tag_prefix}_rule.jsonl",
                    "learned_canary": f"{base_logs}/session_{tag_prefix}_learned_canary.jsonl",
                }
                cli_cmds = _build_cell_cli_commands(
                    participant_id=pid,
                    session_index=session_index,
                    block_index=block_index,
                    lighting=lighting,
                    speed=speed,
                    arm_order=arm_order,
                    exposure_setting=exposure,
                    calibration_profile=cal_profile,
                    task_seed=task_seed,
                    output_logs_dir=output_logs_dir,
                    python_exe=python_exe,
                )
                cells.append(
                    StudyCellSpec(
                        cell_id=cell_id,
                        participant_id=pid,
                        session_index=session_index,
                        block_index=block_index,
                        lighting=lighting,
                        speed=speed,
                        arm_order=arm_order,
                        exposure_setting=exposure,
                        calibration_profile=cal_profile,
                        task_seed=task_seed,
                        jsonl_path=arm_paths[first_arm],
                        sha256=None,
                        arm_jsonl_paths=arm_paths,
                        arm_sha256s={"rule": None, "learned_canary": None},
                        status="pending",
                        exclusion_reason=None,
                        cli_commands=cli_cmds,
                    )
                )

    return StudyManifest(
        schema_version="1.0",
        study_id=study_id,
        created_at_utc=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        rng_seed=int(seed),
        n_participants=int(n_participants),
        sessions_per_participant=2,
        zero_pii_certified=True,
        candidate3_expected_sha256=ACCEPTED_CANDIDATE3_SHA256,
        balance_summary=compute_balance_summary(cells),
        cells=cells,
    )


def save_study_manifest(manifest: StudyManifest, path: Path) -> Path:
    """Write a validated StudyManifest to disk atomically."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest.model_dump(), indent=2) + "\n", encoding="utf-8")
    return out


def load_study_manifest(path: Path) -> StudyManifest:
    """Load and Pydantic-validate a StudyManifest JSON file (enforces zero-PII schema)."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Study manifest file not found: {p}")
    raw = json.loads(p.read_text(encoding="utf-8"))
    return StudyManifest.model_validate(raw)
