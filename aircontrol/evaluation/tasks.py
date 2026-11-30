"""Standardized physical and synthetic interaction task runner for AirControl AI.

Supports:
1. HOLD_STILL: Three 10-second stationary cursor trials.
2. SLOW_TRACE: Smooth continuous trajectory tracking trial.
3. PINCH_ON_TARGET: Ten target-directed selection trials.
4. DISTRACTORS: Thirty seconds of ordinary hand movement without intended clicking.
5. TARGET_ACQUISITION: Fitts' Law target-acquisition experiment (>= 20 trials, 3 widths,
   controlled distances, seeded positions, Shannon ID = log2(D/W + 1)).
6. ALL: Sequential execution of all standardized tasks.

Strictly separates human-task ground-truth labels (human_intent_label, intended_action)
from automatically inferred gesture/intent states.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import numpy as np

from aircontrol.core.logger import get_logger

logger = get_logger("evaluation.tasks")

TASK_MODES: Tuple[str, ...] = (
    "HOLD_STILL",
    "SLOW_TRACE",
    "PINCH_ON_TARGET",
    "DISTRACTORS",
    "TARGET_ACQUISITION",
    "DIAGNOSTIC_HOVER",
    "DIAGNOSTIC_DWELL",
    "DIAGNOSTIC_PINCH",
    "DIAGNOSTIC_CENTRAL",
    "ALL",
)

# Predefined Fitts' Law widths and distances in screen pixels
DEFAULT_TARGET_WIDTHS_PX: Tuple[float, float, float] = (32.0, 64.0, 96.0)
DEFAULT_TARGET_DISTANCES_PX: Tuple[float, float, float] = (220.0, 360.0, 500.0)


def compute_shannon_fitts_id(distance_px: float, width_px: float) -> float:
    """Compute Shannon formulation of Fitts' Index of Difficulty: ID = log2(D/W + 1)."""
    if width_px <= 0.0:
        raise ValueError(f"Target width must be positive, got {width_px}")
    if distance_px < 0.0:
        raise ValueError(f"Movement distance must be non-negative, got {distance_px}")
    return float(math.log2((distance_px / width_px) + 1.0))


@dataclass
class TaskTrialSpec:
    """Specification and runtime state of a single interaction trial."""
    task_name: str
    trial_id: str
    trial_index: int
    intended_action: str
    default_human_intent_label: str
    start_pos: Tuple[int, int]
    target_pos: Tuple[int, int]
    target_width_px: float
    movement_distance_px: float
    fitts_id: float
    duration_limit_s: float
    requires_click: bool = False
    random_seed: int = 42

    # Runtime fields populated during execution
    start_timestamp_s: Optional[float] = None
    end_timestamp_s: Optional[float] = None
    outcome: Optional[str] = None  # SUCCESS, MISS, TIMEOUT, COMPLETED
    selection_pos: Optional[Tuple[int, int]] = None
    selection_error_px: Optional[float] = None
    selection_gesture: Optional[str] = None
    max_overshoot_px: float = 0.0
    false_clicks_count: int = 0
    missed_clicks_count: int = 0
    pinch_onset_displacements_px: List[float] = field(default_factory=list)
    trace_errors_sq: List[float] = field(default_factory=list)
    frames_total: int = 0
    frames_tracked: int = 0
    tracking_loss_episodes: int = 0

    # Multi-attempt acquisition metrics (Milestone 4.4.3 Phase 3)
    attempts_count: int = 0
    first_attempt_outcome: Optional[str] = None
    first_attempt_time_s: Optional[float] = None
    first_attempt_error_px: Optional[float] = None
    first_attempt_pos: Optional[Tuple[int, int]] = None
    first_attempt_gesture: Optional[str] = None
    eventual_success: Optional[bool] = None
    target_entries_count: int = 0
    target_exits_count: int = 0
    time_to_first_entry_s: Optional[float] = None
    total_time_in_target_s: float = 0.0


class InteractionTaskRunner:
    """Deterministic state machine sequencing standardized interaction tasks and logging ground-truth events."""

    def __init__(
        self,
        task_mode: str = "HOLD_STILL",
        screen_size: Tuple[int, int] = (1920, 1080),
        random_seed: int = 42,
        event_sink: Optional[Callable[[Dict[str, Any]], None]] = None,
        target_acquisition_trials: int = 24,
        multi_attempt_enabled: bool = False,
        validation_stage: Optional[str] = None,
    ) -> None:
        mode_upper = task_mode.strip().upper()
        if mode_upper not in TASK_MODES:
            raise ValueError(f"Unsupported task_mode '{task_mode}'. Valid modes: {TASK_MODES}")
        stage_upper = validation_stage.strip().upper() if validation_stage else None
        if stage_upper is not None and stage_upper not in ("STAGE_A", "STAGE_B", "STAGE_C"):
            raise ValueError(f"Unsupported validation_stage '{validation_stage}'. Valid stages: STAGE_A, STAGE_B, STAGE_C")
        if mode_upper in ("TARGET_ACQUISITION", "ALL") and stage_upper is None and target_acquisition_trials < 20:
            raise ValueError(f"TARGET_ACQUISITION requires >= 20 trials, got {target_acquisition_trials}")

        self.task_mode = mode_upper
        self.screen_size = screen_size
        self.random_seed = int(random_seed)
        self.event_sink = event_sink
        self.target_acquisition_trials = target_acquisition_trials
        self.multi_attempt_enabled = bool(multi_attempt_enabled)
        self.validation_stage = stage_upper
        self._diagnostic_dwell_accum_s: float = 0.0

        self.trials: List[TaskTrialSpec] = self._build_trials()
        self._current_idx: int = 0
        self._started: bool = False
        self._finished: bool = False
        self._prev_has_hand: bool = True
        self._active_task_name: Optional[str] = None
        self._pinch_down_pos: Optional[Tuple[int, int]] = None
        self._trial_armed: bool = False
        self._trial_start_cursor: Optional[Tuple[int, int]] = None
        self._has_departed_start: bool = True
        self._has_entered_vicinity: bool = True
        self._open_hover_accum_s: float = 0.0
        self._prev_frame_open_hand: bool = False
        self._prev_is_on_target: bool = False
        self._trial_first_click_recorded: bool = False
        self._prev_step_time_s: Optional[float] = None
        self.emitted_events: List[Dict[str, Any]] = []

    def _emit(self, payload: Dict[str, Any]) -> None:
        """Send a ground-truth task event to the recorder sink and store locally."""
        event = {
            "label_source": "human_task_protocol",
            "random_seed": self.random_seed,
            **payload,
        }
        self.emitted_events.append(event)
        if self.event_sink is not None:
            self.event_sink(event)

    def _build_trials(self) -> List[TaskTrialSpec]:
        """Construct the sequence of trials for the configured task mode."""
        rng = np.random.default_rng(self.random_seed)
        w_scr, h_scr = self.screen_size
        cx, cy = w_scr // 2, h_scr // 2

        if self.task_mode == "ALL":
            sub_modes = ["HOLD_STILL", "SLOW_TRACE", "PINCH_ON_TARGET", "DISTRACTORS", "TARGET_ACQUISITION"]
        elif self.task_mode == "DIAGNOSTIC_CENTRAL":
            sub_modes = ["DIAGNOSTIC_HOVER", "DIAGNOSTIC_DWELL", "DIAGNOSTIC_PINCH"]
        else:
            sub_modes = [self.task_mode]

        trials: List[TaskTrialSpec] = []
        for mode in sub_modes:
            if mode == "HOLD_STILL":
                # Three 10-second stationary trials at distinct screen anchors
                anchors = [
                    (cx, cy),
                    (int(w_scr * 0.35), int(h_scr * 0.40)),
                    (int(w_scr * 0.65), int(h_scr * 0.60)),
                ]
                for idx in range(3):
                    tx, ty = anchors[idx]
                    trials.append(
                        TaskTrialSpec(
                            task_name="HOLD_STILL",
                            trial_id=f"HOLD_STILL_{idx + 1:02d}",
                            trial_index=idx + 1,
                            intended_action="HOLD_STILL",
                            default_human_intent_label="STATIONARY",
                            start_pos=(tx, ty),
                            target_pos=(tx, ty),
                            target_width_px=48.0,
                            movement_distance_px=0.0,
                            fitts_id=0.0,
                            duration_limit_s=10.0,
                            requires_click=False,
                            random_seed=self.random_seed,
                        )
                    )
            elif mode == "SLOW_TRACE":
                # 15-second continuous circular reference trajectory
                trials.append(
                    TaskTrialSpec(
                        task_name="SLOW_TRACE",
                        trial_id="SLOW_TRACE_01",
                        trial_index=1,
                        intended_action="FOLLOW_TRAJECTORY",
                        default_human_intent_label="MOVING",
                        start_pos=(cx + 250, cy),
                        target_pos=(cx + 250, cy),
                        target_width_px=56.0,
                        movement_distance_px=float(2.0 * math.pi * 250.0),
                        fitts_id=compute_shannon_fitts_id(2.0 * math.pi * 250.0, 56.0),
                        duration_limit_s=15.0,
                        requires_click=False,
                        random_seed=self.random_seed,
                    )
                )
            elif mode == "PINCH_ON_TARGET":
                # Ten target-directed pinch selections
                prev_x, prev_y = cx, cy
                for idx in range(10):
                    angle = float(rng.uniform(0.0, 2.0 * math.pi))
                    dist = float(rng.choice([220.0, 320.0, 420.0]))
                    width = 64.0
                    tx = int(np.clip(cx + math.cos(angle) * dist, 160, w_scr - 160))
                    ty = int(np.clip(cy + math.sin(angle) * dist, 140, h_scr - 140))
                    actual_d = math.hypot(tx - prev_x, ty - prev_y)
                    trials.append(
                        TaskTrialSpec(
                            task_name="PINCH_ON_TARGET",
                            trial_id=f"PINCH_ON_TARGET_{idx + 1:02d}",
                            trial_index=idx + 1,
                            intended_action="PINCH_SELECT_TARGET",
                            default_human_intent_label="MOVING",
                            start_pos=(prev_x, prev_y),
                            target_pos=(tx, ty),
                            target_width_px=width,
                            movement_distance_px=round(actual_d, 2),
                            fitts_id=round(compute_shannon_fitts_id(actual_d, width), 4),
                            duration_limit_s=8.0,
                            requires_click=True,
                            random_seed=self.random_seed,
                        )
                    )
                    prev_x, prev_y = tx, ty
            elif mode == "DISTRACTORS":
                # Thirty seconds of ordinary hand movement without intended clicking
                trials.append(
                    TaskTrialSpec(
                        task_name="DISTRACTORS",
                        trial_id="DISTRACTORS_01",
                        trial_index=1,
                        intended_action="NO_CLICK_MOVEMENT",
                        default_human_intent_label="MOVING",
                        start_pos=(cx, cy),
                        target_pos=(cx, cy),
                        target_width_px=64.0,
                        movement_distance_px=0.0,
                        fitts_id=0.0,
                        duration_limit_s=30.0,
                        requires_click=False,
                        random_seed=self.random_seed,
                    )
                )
            elif mode == "TARGET_ACQUISITION":
                if self.validation_stage is not None:
                    # Staged full-screen physical validation across 9 representative regions
                    # (Center, 4 Corners, 4 Edges) with safe margins away from UI bars
                    x_left = max(160, int(round(w_scr * 0.125)))
                    x_right = min(w_scr - 160, int(round(w_scr * 0.875)))
                    y_top = max(200, int(round(h_scr * 0.185)))
                    y_bot = min(h_scr - 200, int(round(h_scr * 0.815)))
                    grid_positions: List[Tuple[int, int]] = [
                        (cx, cy),          # 1. Center
                        (x_left, y_top),   # 2. Top-Left
                        (cx, y_top),       # 3. Top-Center
                        (x_right, y_top),  # 4. Top-Right
                        (x_right, cy),     # 5. Middle-Right
                        (x_right, y_bot),  # 6. Bottom-Right
                        (cx, y_bot),       # 7. Bottom-Center
                        (x_left, y_bot),   # 8. Bottom-Left
                        (x_left, cy),      # 9. Middle-Left
                    ]
                    if self.validation_stage == "STAGE_A":
                        stage_widths: List[float] = [160.0]  # 80 px radius
                    elif self.validation_stage == "STAGE_B":
                        stage_widths = [96.0]                # 48 px radius
                    else:
                        stage_widths = [64.0, 32.0]          # 32 px and 16 px radii

                    prev_x, prev_y = cx, cy
                    t_counter = 0
                    for w_val in stage_widths:
                        for tx, ty in grid_positions:
                            t_counter += 1
                            actual_d = math.hypot(tx - prev_x, ty - prev_y)
                            f_id = compute_shannon_fitts_id(actual_d, w_val) if actual_d >= 1.0 else 0.0
                            trials.append(
                                TaskTrialSpec(
                                    task_name="TARGET_ACQUISITION",
                                    trial_id=f"TARGET_ACQ_{self.validation_stage}_{t_counter:02d}",
                                    trial_index=t_counter,
                                    intended_action="ACQUIRE_AND_SELECT_TARGET",
                                    default_human_intent_label="MOVING",
                                    start_pos=(prev_x, prev_y),
                                    target_pos=(tx, ty),
                                    target_width_px=float(w_val),
                                    movement_distance_px=round(actual_d, 2),
                                    fitts_id=round(f_id, 4),
                                    duration_limit_s=10.0,
                                    requires_click=True,
                                    random_seed=self.random_seed,
                                )
                            )
                            prev_x, prev_y = tx, ty
                else:
                    # At least 20 Fitts' Law trials cycling across 3 widths and controlled distances
                    combos: List[Tuple[float, float]] = [
                        (w_val, d_val)
                        for w_val in DEFAULT_TARGET_WIDTHS_PX
                        for d_val in DEFAULT_TARGET_DISTANCES_PX
                    ]
                    trial_specs_raw: List[Tuple[float, float]] = []
                    while len(trial_specs_raw) < self.target_acquisition_trials:
                        perm = rng.permutation(len(combos))
                        for p_i in perm:
                            trial_specs_raw.append(combos[int(p_i)])
                            if len(trial_specs_raw) >= self.target_acquisition_trials:
                                break

                    prev_x, prev_y = cx, cy
                    for idx, (width, nominal_d) in enumerate(trial_specs_raw):
                        # Choose a deterministic angle that keeps target well inside screen bounds
                        placed = False
                        tx, ty = cx, cy
                        base_angle = float(rng.uniform(0.0, 2.0 * math.pi))
                        for step in range(16):
                            ang = base_angle + step * (2.0 * math.pi / 16.0)
                            cand_x = int(round(prev_x + math.cos(ang) * nominal_d))
                            cand_y = int(round(prev_y + math.sin(ang) * nominal_d))
                            margin = int(width) + 80
                            if margin <= cand_x <= (w_scr - margin) and margin <= cand_y <= (h_scr - margin):
                                tx, ty = cand_x, cand_y
                                placed = True
                                break
                        if not placed:
                            # Fallback radial placement from screen center
                            ang = base_angle
                            r_lim = min(nominal_d, min(w_scr, h_scr) * 0.35)
                            tx = int(round(cx + math.cos(ang) * r_lim))
                            ty = int(round(cy + math.sin(ang) * r_lim))

                        actual_d = math.hypot(tx - prev_x, ty - prev_y)
                        if actual_d < 1.0:
                            actual_d = nominal_d
                        f_id = compute_shannon_fitts_id(actual_d, width)
                        trials.append(
                            TaskTrialSpec(
                                task_name="TARGET_ACQUISITION",
                                trial_id=f"TARGET_ACQ_{idx + 1:02d}",
                                trial_index=idx + 1,
                                intended_action="ACQUIRE_AND_SELECT_TARGET",
                                default_human_intent_label="MOVING",
                                start_pos=(prev_x, prev_y),
                                target_pos=(tx, ty),
                                target_width_px=float(width),
                                movement_distance_px=round(actual_d, 2),
                                fitts_id=round(f_id, 4),
                                duration_limit_s=10.0,
                                requires_click=True,
                                random_seed=self.random_seed,
                            )
                        )
                        prev_x, prev_y = tx, ty
            elif mode == "DIAGNOSTIC_HOVER":
                # Single large central target, testing 3.0s stationary holding (no click required)
                trials.append(
                    TaskTrialSpec(
                        task_name="DIAGNOSTIC_HOVER",
                        trial_id="DIAG_HOVER_01",
                        trial_index=1,
                        intended_action="HOVER_ON_TARGET",
                        default_human_intent_label="STATIONARY",
                        start_pos=(cx, cy),
                        target_pos=(cx, cy),
                        target_width_px=160.0,
                        movement_distance_px=0.0,
                        fitts_id=0.0,
                        duration_limit_s=10.0,
                        requires_click=False,
                        random_seed=self.random_seed,
                    )
                )
            elif mode == "DIAGNOSTIC_DWELL":
                # Single large central target, testing 1.0s continuous dwell selection (no click required)
                trials.append(
                    TaskTrialSpec(
                        task_name="DIAGNOSTIC_DWELL",
                        trial_id="DIAG_DWELL_01",
                        trial_index=1,
                        intended_action="DWELL_SELECT_TARGET",
                        default_human_intent_label="STATIONARY",
                        start_pos=(cx, cy),
                        target_pos=(cx, cy),
                        target_width_px=160.0,
                        movement_distance_px=0.0,
                        fitts_id=0.0,
                        duration_limit_s=10.0,
                        requires_click=False,
                        random_seed=self.random_seed,
                    )
                )
            elif mode == "DIAGNOSTIC_PINCH":
                # Single large central target, testing pinch selection without reach strain
                trials.append(
                    TaskTrialSpec(
                        task_name="DIAGNOSTIC_PINCH",
                        trial_id="DIAG_PINCH_01",
                        trial_index=1,
                        intended_action="PINCH_SELECT_TARGET",
                        default_human_intent_label="STATIONARY",
                        start_pos=(cx, cy),
                        target_pos=(cx, cy),
                        target_width_px=160.0,
                        movement_distance_px=0.0,
                        fitts_id=0.0,
                        duration_limit_s=10.0,
                        requires_click=True,
                        random_seed=self.random_seed,
                    )
                )

        return trials

    @property
    def is_finished(self) -> bool:
        return self._finished

    @property
    def current_trial(self) -> Optional[TaskTrialSpec]:
        if self._finished or self._current_idx >= len(self.trials):
            return None
        return self.trials[self._current_idx]

    def _start_trial(self, trial: TaskTrialSpec, timestamp_s: float) -> None:
        if self._active_task_name != trial.task_name:
            if self._active_task_name is not None:
                self._emit({
                    "event_subtype": "task_end",
                    "task_name": self._active_task_name,
                    "timestamp_s": round(timestamp_s, 6),
                    "timestamp_ns": int(timestamp_s * 1e9),
                })
            self._active_task_name = trial.task_name
            self._emit({
                "event_subtype": "task_start",
                "task_name": trial.task_name,
                "timestamp_s": round(timestamp_s, 6),
                "timestamp_ns": int(timestamp_s * 1e9),
            })

        trial.start_timestamp_s = timestamp_s
        self._pinch_down_pos = None
        self._prev_has_hand = True
        self._trial_armed = False
        self._trial_start_cursor = None
        self._has_departed_start = (trial.movement_distance_px <= 100.0)
        self._has_entered_vicinity = (
            trial.movement_distance_px <= 100.0 or trial.task_name != "TARGET_ACQUISITION"
        )
        self._open_hover_accum_s = 0.0
        self._prev_is_on_target = False
        self._trial_first_click_recorded = False
        self._prev_step_time_s = timestamp_s
        self._diagnostic_dwell_accum_s = 0.0
        self._emit({
            "event_subtype": "trial_start",
            "task_name": trial.task_name,
            "trial_id": trial.trial_id,
            "trial_index": trial.trial_index,
            "timestamp_s": round(timestamp_s, 6),
            "timestamp_ns": int(timestamp_s * 1e9),
            "start_pos": list(trial.start_pos),
            "target_pos": list(trial.target_pos),
            "target_width_px": trial.target_width_px,
            "movement_distance_px": trial.movement_distance_px,
            "fitts_id": trial.fitts_id,
            "intended_action": trial.intended_action,
            "human_intent_label": trial.default_human_intent_label,
        })

    def _finish_trial(self, trial: TaskTrialSpec, timestamp_s: float, outcome: str) -> None:
        trial.end_timestamp_s = timestamp_s
        trial.outcome = outcome
        acq_time_s = (
            (trial.end_timestamp_s - trial.start_timestamp_s)
            if trial.start_timestamp_s is not None
            else 0.0
        )
        trace_rms_px = (
            round(float(math.sqrt(np.mean(trial.trace_errors_sq))), 3)
            if trial.trace_errors_sq
            else None
        )
        self._emit({
            "event_subtype": "trial_end",
            "task_name": trial.task_name,
            "trial_id": trial.trial_id,
            "trial_index": trial.trial_index,
            "timestamp_s": round(timestamp_s, 6),
            "timestamp_ns": int(timestamp_s * 1e9),
            "acquisition_time_s": round(max(0.0, acq_time_s), 6),
            "acquisition_time_ms": round(max(0.0, acq_time_s) * 1000.0, 3),
            "start_pos": list(trial.start_pos),
            "target_pos": list(trial.target_pos),
            "target_width_px": trial.target_width_px,
            "movement_distance_px": trial.movement_distance_px,
            "fitts_id": trial.fitts_id,
            "intended_action": trial.intended_action,
            "outcome": outcome,
            "selection_pos": list(trial.selection_pos) if trial.selection_pos else None,
            "selection_error_px": round(trial.selection_error_px, 2) if trial.selection_error_px is not None else None,
            "selection_gesture": trial.selection_gesture,
            "max_overshoot_px": round(trial.max_overshoot_px, 2),
            "trace_rms_error_px": trace_rms_px,
            "false_clicks_count": trial.false_clicks_count,
            "missed_clicks_count": trial.missed_clicks_count,
            "frames_total": trial.frames_total,
            "frames_tracked": trial.frames_tracked,
            "tracking_loss_episodes": trial.tracking_loss_episodes,
            "attempts_count": trial.attempts_count,
            "first_attempt_outcome": trial.first_attempt_outcome,
            "first_attempt_time_s": trial.first_attempt_time_s,
            "first_attempt_error_px": trial.first_attempt_error_px,
            "eventual_success": trial.eventual_success,
            "target_entries_count": trial.target_entries_count,
            "target_exits_count": trial.target_exits_count,
            "time_to_first_entry_s": trial.time_to_first_entry_s,
            "total_time_in_target_s": round(trial.total_time_in_target_s, 4),
            "diagnostic_dwell_accum_s": round(self._diagnostic_dwell_accum_s, 4) if trial.task_name == "DIAGNOSTIC_DWELL" else None,
        })

        self._current_idx += 1
        if self._current_idx >= len(self.trials):
            self._finished = True
            if self._active_task_name is not None:
                self._emit({
                    "event_subtype": "task_end",
                    "task_name": self._active_task_name,
                    "timestamp_s": round(timestamp_s, 6),
                    "timestamp_ns": int(timestamp_s * 1e9),
                })
                self._active_task_name = None
        else:
            self._start_trial(self.trials[self._current_idx], timestamp_s)

    def step(
        self,
        timestamp_s: float,
        cursor_pos: Tuple[int, int],
        has_hand: bool,
        gesture_name: str,
        action_dispatched: bool,
        is_pinch_transition: bool = False,
        is_open_hand: bool = True,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Advance task state for the current frame.

        Returns:
            (frame_task_info, hud_overlay_info)
        """
        if self._finished or not self.trials:
            return None, None

        if not self._started:
            self._started = True
            self._start_trial(self.trials[0], timestamp_s)

        trial = self.current_trial
        if trial is None:
            return None, None

        trial.frames_total += 1
        if has_hand:
            trial.frames_tracked += 1
            if self._trial_start_cursor is None:
                self._trial_start_cursor = cursor_pos
        elif self._prev_has_hand:
            trial.tracking_loss_episodes += 1
        self._prev_has_hand = has_hand

        elapsed_s = max(0.0, timestamp_s - (trial.start_timestamp_s or timestamp_s))

        # Dynamic reference target for SLOW_TRACE
        if trial.task_name == "SLOW_TRACE":
            cx, cy = self.screen_size[0] // 2, self.screen_size[1] // 2
            omega = (2.0 * math.pi) / max(1.0, trial.duration_limit_s)
            tx = int(round(cx + 250.0 * math.cos(omega * elapsed_s)))
            ty = int(round(cy + 250.0 * math.sin(omega * elapsed_s)))
            trial.target_pos = (tx, ty)

        tx, ty = trial.target_pos
        dist_to_target = math.hypot(cursor_pos[0] - tx, cursor_pos[1] - ty)
        radius = trial.target_width_px / 2.0
        dt = max(0.0, timestamp_s - (self._prev_step_time_s or timestamp_s))
        self._prev_step_time_s = timestamp_s

        # Target entry and exit tracking (Milestone 4.4.3 Phase 3)
        is_on_target = (dist_to_target <= radius) and has_hand
        was_on_target = self._prev_is_on_target
        if is_on_target and not was_on_target:
            trial.target_entries_count += 1
            if trial.time_to_first_entry_s is None:
                trial.time_to_first_entry_s = round(elapsed_s, 4)
            self._emit({
                "event_subtype": "target_entry",
                "task_name": trial.task_name,
                "trial_id": trial.trial_id,
                "timestamp_s": round(timestamp_s, 6),
                "timestamp_ns": int(timestamp_s * 1e9),
                "dist_to_target_px": round(dist_to_target, 2),
            })
        elif not is_on_target and was_on_target:
            trial.target_exits_count += 1
            self._emit({
                "event_subtype": "target_exit",
                "task_name": trial.task_name,
                "trial_id": trial.trial_id,
                "timestamp_s": round(timestamp_s, 6),
                "timestamp_ns": int(timestamp_s * 1e9),
                "dist_to_target_px": round(dist_to_target, 2),
            })
        if is_on_target:
            trial.total_time_in_target_s += dt
        self._prev_is_on_target = is_on_target

        # Controlled diagnostic mode evaluation (Milestone 4.4.3.4)
        diagnostic_succeeded = False
        selection_outcome: Optional[str] = None
        if trial.task_name == "DIAGNOSTIC_HOVER":
            if trial.total_time_in_target_s >= 3.0 and trial.outcome is None:
                trial.outcome = "SUCCESS"
                trial.eventual_success = True
                trial.selection_pos = cursor_pos
                trial.selection_error_px = dist_to_target
                trial.selection_gesture = "HOVER_STABILIZE"
                self._finish_trial(trial, timestamp_s, outcome="SUCCESS")
                selection_outcome = "SUCCESS"
                diagnostic_succeeded = True
        elif trial.task_name == "DIAGNOSTIC_DWELL":
            if is_on_target:
                self._diagnostic_dwell_accum_s += dt
                if self._diagnostic_dwell_accum_s >= 1.0 and trial.outcome is None:
                    trial.outcome = "SUCCESS"
                    trial.eventual_success = True
                    trial.selection_pos = cursor_pos
                    trial.selection_error_px = dist_to_target
                    trial.selection_gesture = "DIAGNOSTIC_DWELL_CONFIRM"
                    self._finish_trial(trial, timestamp_s, outcome="SUCCESS")
                    selection_outcome = "SUCCESS"
                    diagnostic_succeeded = True
            else:
                self._diagnostic_dwell_accum_s = max(0.0, self._diagnostic_dwell_accum_s - dt * 1.5)

        if diagnostic_succeeded:
            frame_task_info = {
                "label_source": "human_task_protocol",
                "task_name": trial.task_name,
                "trial_id": trial.trial_id,
                "trial_index": trial.trial_index,
                "intended_action": trial.intended_action,
                "human_intent_label": "STATIONARY",
                "start_pos": list(trial.start_pos),
                "target_pos": list(trial.target_pos),
                "target_width_px": trial.target_width_px,
                "movement_distance_px": trial.movement_distance_px,
                "fitts_id": trial.fitts_id,
                "elapsed_s": round(elapsed_s, 3),
                "dist_to_target_px": round(dist_to_target, 2),
                "is_on_target": is_on_target,
                "hover_accum_s": round(trial.total_time_in_target_s, 4),
                "diagnostic_dwell_accum_s": round(self._diagnostic_dwell_accum_s, 4) if trial.task_name == "DIAGNOSTIC_DWELL" else None,
                "selection_attempted": False,
                "selection_outcome": "SUCCESS",
            }
            hud_overlay = {
                "task_name": trial.task_name,
                "trial_id": trial.trial_id,
                "trial_progress": f"{min(self._current_idx + 1, len(self.trials))}/{len(self.trials)}",
                "target_pos": trial.target_pos,
                "target_width_px": trial.target_width_px,
                "screen_size": self.screen_size,
                "remaining_s": max(0.0, trial.duration_limit_s - elapsed_s),
                "intended_action": trial.intended_action,
                "is_on_target": is_on_target,
                "hover_accum_s": round(trial.total_time_in_target_s, 2),
                "dwell_progress": 1.0 if trial.task_name == "DIAGNOSTIC_DWELL" else 0.0,
            }
            return frame_task_info, hud_overlay

        if trial.task_name == "SLOW_TRACE" and has_hand:
            trial.trace_errors_sq.append(dist_to_target ** 2)

        # Track overshoot along movement axis for target-acquisition tasks
        if trial.movement_distance_px > 1.0 and has_hand:
            sx, sy = trial.start_pos
            vx, vy = (tx - sx), (ty - sy)
            v_norm = math.hypot(vx, vy)
            if v_norm > 1.0:
                proj = ((cursor_pos[0] - sx) * vx + (cursor_pos[1] - sy) * vy) / v_norm
                if proj > v_norm:
                    overshoot = proj - v_norm
                    if overshoot > trial.max_overshoot_px:
                        trial.max_overshoot_px = overshoot

        # Determine protocol-defined human intent label strictly from human action and task phase
        # (NEVER copied from the rule classifier, and decoupled from target-hit success)
        if trial.task_name in ("HOLD_STILL", "DIAGNOSTIC_HOVER", "DIAGNOSTIC_DWELL"):
            human_intent_label = "STATIONARY"
        elif trial.task_name in ("SLOW_TRACE", "DISTRACTORS"):
            human_intent_label = "MOVING"
        else:
            # Target-selection trial (PINCH_ON_TARGET or TARGET_ACQUISITION or DIAGNOSTIC_PINCH):
            # Ground-truth human intent depends on user action:
            # - If performing pinch transition (initiating/releasing selection): GESTURE_TRANSITION (independent of hit)
            # - If holding/settling on or near target: STATIONARY
            # - Otherwise during ballistic/corrective movement: MOVING
            if is_pinch_transition:
                human_intent_label = "GESTURE_TRANSITION"
            elif dist_to_target <= radius * 1.25:
                human_intent_label = "STATIONARY"
            else:
                human_intent_label = "MOVING"

        # Target approach and start departure synchronization for cross-screen acquisition
        if self._trial_start_cursor is None and has_hand:
            self._trial_start_cursor = cursor_pos

        vicinity_radius = max(250.0, radius * 3.0)
        if dist_to_target <= vicinity_radius:
            self._has_entered_vicinity = True

        sx, sy = trial.start_pos
        dist_from_nom = math.hypot(cursor_pos[0] - sx, cursor_pos[1] - sy)
        dist_from_act = (
            math.hypot(cursor_pos[0] - self._trial_start_cursor[0], cursor_pos[1] - self._trial_start_cursor[1])
            if self._trial_start_cursor is not None
            else 0.0
        )
        min_dep = max(64.0, radius * 1.25)
        if (
            (dist_from_nom > min_dep and dist_from_act > min_dep)
            or dist_to_target <= radius * 1.5
            or self._has_entered_vicinity
        ):
            self._has_departed_start = True

        # Arm trial selection after initial open-hand settling debounce (>= 0.15s of open-hand HOVER/SCROLL)
        # to prevent carryover pinch hold or un-pinching release bounce from preceding trial/frame
        # without resetting on unrelated open-hand scroll displacement.
        current_frame_open_hand = (
            has_hand
            and gesture_name in ("HOVER", "NONE", "SCROLL_UP", "SCROLL_DOWN")
            and not is_pinch_transition
            and is_open_hand
        )
        if not self._trial_armed:
            if current_frame_open_hand:
                self._open_hover_accum_s += dt
                if (self._open_hover_accum_s >= 0.15 or not action_dispatched) and self._has_departed_start:
                    self._trial_armed = True
            elif self._prev_frame_open_hand and dt >= 0.15 and self._has_departed_start:
                self._trial_armed = True
            elif self._current_idx == 0 and not action_dispatched:
                self._trial_armed = True
            else:
                self._open_hover_accum_s = 0.0
        self._prev_frame_open_hand = current_frame_open_hand

        click_occurred = (
            action_dispatched
            and gesture_name in ("PINCH_CLICK", "DWELL_CLICK")
            and self._trial_armed
            and trial.outcome is None
        )

        selection_attempted = False
        selection_outcome = None

        if click_occurred:
            is_target_acq = (trial.task_name == "TARGET_ACQUISITION")
            is_in_selection_zone = (not is_target_acq) or self._has_entered_vicinity or is_on_target

            if not trial.requires_click or not is_in_selection_zone:
                trial.false_clicks_count += 1
                self._emit({
                    "event_subtype": "false_click",
                    "task_name": trial.task_name,
                    "trial_id": trial.trial_id,
                    "timestamp_s": round(timestamp_s, 6),
                    "timestamp_ns": int(timestamp_s * 1e9),
                    "cursor_pos": list(cursor_pos),
                    "dist_to_target_px": round(dist_to_target, 2),
                    "gesture": gesture_name,
                    "in_transit": not self._has_entered_vicinity,
                })
            else:
                selection_attempted = True
                trial.attempts_count += 1

                # Record first attempt telemetry (preserved regardless of multi-attempt setting)
                if not self._trial_first_click_recorded:
                    self._trial_first_click_recorded = True
                    trial.first_attempt_outcome = "SUCCESS" if is_on_target else "MISS"
                    trial.first_attempt_time_s = round(elapsed_s, 4)
                    trial.first_attempt_error_px = round(dist_to_target, 2)
                    trial.first_attempt_pos = cursor_pos
                    trial.first_attempt_gesture = gesture_name

                if not self.multi_attempt_enabled:
                    # Strict historical one-shot benchmark mode (exact M4 baseline behavior)
                    trial.selection_pos = cursor_pos
                    trial.selection_error_px = dist_to_target
                    trial.selection_gesture = gesture_name
                    if is_on_target:
                        selection_outcome = "SUCCESS"
                        trial.eventual_success = True
                        self._finish_trial(trial, timestamp_s, outcome="SUCCESS")
                    else:
                        selection_outcome = "MISS"
                        trial.eventual_success = False
                        trial.missed_clicks_count += 1
                        self._finish_trial(trial, timestamp_s, outcome="MISS")
                else:
                    # Optional multi-attempt acquisition mode (Phase 3 recovery)
                    if is_on_target:
                        selection_outcome = "SUCCESS"
                        trial.eventual_success = True
                        trial.selection_pos = cursor_pos
                        trial.selection_error_px = dist_to_target
                        trial.selection_gesture = gesture_name
                        self._finish_trial(trial, timestamp_s, outcome="SUCCESS")
                    else:
                        selection_outcome = "MISS"
                        trial.missed_clicks_count += 1
                        self._emit({
                            "event_subtype": "selection_attempt_miss",
                            "task_name": trial.task_name,
                            "trial_id": trial.trial_id,
                            "attempt_index": trial.attempts_count,
                            "timestamp_s": round(timestamp_s, 6),
                            "timestamp_ns": int(timestamp_s * 1e9),
                            "selection_pos": list(cursor_pos),
                            "selection_error_px": round(dist_to_target, 2),
                            "selection_gesture": gesture_name,
                        })
        elif trial.outcome is None and elapsed_s >= trial.duration_limit_s:
            if trial.requires_click:
                outcome = "TIMEOUT" if (trial.attempts_count == 0 and trial.false_clicks_count == 0) else "MISS"
                trial.eventual_success = False
            elif trial.task_name in ("DIAGNOSTIC_HOVER", "DIAGNOSTIC_DWELL"):
                outcome = "TIMEOUT"
                trial.eventual_success = False
            else:
                outcome = "COMPLETED"
            self._finish_trial(trial, timestamp_s, outcome=outcome)

        frame_task_info = {
            "label_source": "human_task_protocol",
            "task_name": trial.task_name,
            "trial_id": trial.trial_id,
            "trial_index": trial.trial_index,
            "intended_action": trial.intended_action,
            "human_intent_label": human_intent_label,
            "start_pos": list(trial.start_pos),
            "target_pos": list(trial.target_pos),
            "target_width_px": trial.target_width_px,
            "movement_distance_px": trial.movement_distance_px,
            "fitts_id": trial.fitts_id,
            "elapsed_s": round(elapsed_s, 3),
            "dist_to_target_px": round(dist_to_target, 2),
            "is_on_target": is_on_target,
            "hover_accum_s": round(trial.total_time_in_target_s, 4),
            "diagnostic_dwell_accum_s": round(self._diagnostic_dwell_accum_s, 4) if trial.task_name == "DIAGNOSTIC_DWELL" else None,
            "selection_attempted": selection_attempted,
            "selection_outcome": selection_outcome,
        }

        hud_overlay = {
            "task_name": trial.task_name,
            "trial_id": trial.trial_id,
            "trial_progress": f"{min(self._current_idx + 1, len(self.trials))}/{len(self.trials)}",
            "target_pos": trial.target_pos,
            "target_width_px": trial.target_width_px,
            "screen_size": self.screen_size,
            "remaining_s": max(0.0, trial.duration_limit_s - elapsed_s),
            "intended_action": trial.intended_action,
            "is_on_target": is_on_target,
            "hover_accum_s": round(trial.total_time_in_target_s, 2),
            "dwell_progress": min(1.0, max(0.0, self._diagnostic_dwell_accum_s / 1.0)) if trial.task_name == "DIAGNOSTIC_DWELL" else 0.0,
        }
        return frame_task_info, hud_overlay


MINIMAL_REQUIRED_TRIAL_IDS: Tuple[str, ...] = tuple(
    [f"HOLD_STILL_{i:02d}" for i in range(1, 4)]
    + ["SLOW_TRACE_01"]
    + [f"PINCH_ON_TARGET_{i:02d}" for i in range(1, 11)]
    + ["DISTRACTORS_01"]
    + [f"TARGET_ACQ_{i:02d}" for i in range(1, 21)]
)

EXPECTED_ALL_TRIAL_IDS: Tuple[str, ...] = tuple(
    [f"HOLD_STILL_{i:02d}" for i in range(1, 4)]
    + ["SLOW_TRACE_01"]
    + [f"PINCH_ON_TARGET_{i:02d}" for i in range(1, 11)]
    + ["DISTRACTORS_01"]
    + [f"TARGET_ACQ_{i:02d}" for i in range(1, 25)]
)

VALID_TRIAL_OUTCOMES: Tuple[str, ...] = ("SUCCESS", "MISS", "TIMEOUT", "COMPLETED")


def validate_session_trial_sequence(
    trial_end_events: List[Dict[str, Any]],
    expected_ids: Optional[Sequence[str]] = None,
) -> Tuple[bool, List[str]]:
    """Verify that a recorded session contains all expected trial IDs and valid terminal events."""
    errors: List[str] = []
    seen_ids = set()
    for idx, te in enumerate(trial_end_events):
        tid = te.get("trial_id")
        outcome = te.get("outcome")
        if not tid:
            errors.append(f"Trial end at index {idx} missing 'trial_id'.")
            continue
        if tid in seen_ids:
            errors.append(f"Duplicate trial_id '{tid}' at index {idx}.")
        seen_ids.add(tid)
        if outcome not in VALID_TRIAL_OUTCOMES:
            errors.append(f"Trial '{tid}' has invalid outcome '{outcome}'. Expected one of {VALID_TRIAL_OUTCOMES}.")

    # If specific expected IDs were provided, require all of them;
    # otherwise require at least the minimal required suite (35 trials)
    required = expected_ids if expected_ids is not None else MINIMAL_REQUIRED_TRIAL_IDS
    missing = [tid for tid in required if tid not in seen_ids]
    if missing:
        errors.append(f"Missing {len(missing)} expected trial IDs: {missing[:5]}{'...' if len(missing) > 5 else ''}")

    return (len(errors) == 0, errors)


@dataclass
class StationaryJitterAuditResult:
    """Quantitative stationary jitter metrics audited on valid, contiguous, tracked intervals."""
    total_frames: int
    tracked_frames: int
    valid_sample_count: int
    contiguous_segments_count: int
    historical_rms_px: float
    raw_rms_px: float
    raw_median_dev_px: float
    raw_p95_dev_px: float
    raw_mean_f2f_step_px: float
    raw_median_f2f_step_px: float
    filtered_rms_px: float
    filtered_median_dev_px: float
    filtered_p95_dev_px: float
    filtered_mean_f2f_step_px: float
    filtered_median_f2f_step_px: float


def calculate_stationary_jitter_audit(
    frames: List[Dict[str, Any]],
    settling_time_s: float = 2.0,
    min_segment_frames: int = 5,
) -> StationaryJitterAuditResult:
    """Compute audited stationary jitter using only valid, contiguous, tracked, stationary intervals after target settling.

    Excludes initial approach movements (elapsed < settling_time_s), tracking dropout gaps,
    reacquisition jumps, and coordinate resets.
    Preserves historical RMS for clear side-by-side comparison.
    """
    total_frames = len(frames)
    tracked_frames = [f for f in frames if f.get("has_tracking")]

    # Historical baseline calculation (from evaluate_milestone4: pts[10:])
    pts_all_tracked = [f.get("cursor_screen", [0, 0]) for f in tracked_frames]
    if len(pts_all_tracked) > 10:
        hist_pts = np.asarray(pts_all_tracked[10:], dtype=np.float64)
        hist_mean = np.mean(hist_pts, axis=0)
        hist_rms = float(np.sqrt(np.mean(np.sum((hist_pts - hist_mean) ** 2, axis=1))))
    else:
        hist_rms = 0.0

    # Group into contiguous tracked segments
    segments: List[List[Dict[str, Any]]] = []
    cur_seg: List[Dict[str, Any]] = []
    for f in frames:
        if f.get("has_tracking"):
            cur_seg.append(f)
        else:
            if cur_seg:
                segments.append(cur_seg)
                cur_seg = []
    if cur_seg:
        segments.append(cur_seg)

    # Filter for segments occurring after target settling time
    settled_segments: List[List[Dict[str, Any]]] = []
    for seg in segments:
        valid_seg = [
            f for f in seg
            if (f.get("task_info") or {}).get("elapsed_s", 0.0) >= settling_time_s
        ]
        if len(valid_seg) >= min_segment_frames:
            settled_segments.append(valid_seg)

    raw_f2f_diffs: List[float] = []
    filt_f2f_diffs: List[float] = []
    raw_deviations: List[float] = []
    filt_deviations: List[float] = []

    for seg in settled_segments:
        r_pts = np.asarray([f.get("raw_screen", f.get("cursor_screen", [0, 0])) for f in seg], dtype=np.float64)
        f_pts = np.asarray([f.get("filtered_screen", f.get("cursor_screen", [0, 0])) for f in seg], dtype=np.float64)

        if len(r_pts) >= 2:
            r_diff = np.sqrt(np.sum(np.diff(r_pts, axis=0) ** 2, axis=1))
            f_diff = np.sqrt(np.sum(np.diff(f_pts, axis=0) ** 2, axis=1))
            raw_f2f_diffs.extend(r_diff.tolist())
            filt_f2f_diffs.extend(f_diff.tolist())

        r_mean = np.mean(r_pts, axis=0)
        f_mean = np.mean(f_pts, axis=0)
        r_dev = np.sqrt(np.sum((r_pts - r_mean) ** 2, axis=1))
        f_dev = np.sqrt(np.sum((f_pts - f_mean) ** 2, axis=1))
        raw_deviations.extend(r_dev.tolist())
        filt_deviations.extend(f_dev.tolist())

    sample_count = len(raw_deviations)
    if sample_count > 0:
        raw_rms = float(np.sqrt(np.mean(np.array(raw_deviations) ** 2)))
        raw_med = float(np.median(raw_deviations))
        raw_p95 = float(np.percentile(raw_deviations, 95))
        raw_f2f_mean = float(np.mean(raw_f2f_diffs)) if raw_f2f_diffs else 0.0
        raw_f2f_med = float(np.median(raw_f2f_diffs)) if raw_f2f_diffs else 0.0

        filt_rms = float(np.sqrt(np.mean(np.array(filt_deviations) ** 2)))
        filt_med = float(np.median(filt_deviations))
        filt_p95 = float(np.percentile(filt_deviations, 95))
        filt_f2f_mean = float(np.mean(filt_f2f_diffs)) if filt_f2f_diffs else 0.0
        filt_f2f_med = float(np.median(filt_f2f_diffs)) if filt_f2f_diffs else 0.0
    else:
        raw_rms = raw_med = raw_p95 = raw_f2f_mean = raw_f2f_med = 0.0
        filt_rms = filt_med = filt_p95 = filt_f2f_mean = filt_f2f_med = 0.0

    return StationaryJitterAuditResult(
        total_frames=total_frames,
        tracked_frames=len(tracked_frames),
        valid_sample_count=sample_count,
        contiguous_segments_count=len(settled_segments),
        historical_rms_px=round(hist_rms, 2),
        raw_rms_px=round(raw_rms, 2),
        raw_median_dev_px=round(raw_med, 2),
        raw_p95_dev_px=round(raw_p95, 2),
        raw_mean_f2f_step_px=round(raw_f2f_mean, 2),
        raw_median_f2f_step_px=round(raw_f2f_med, 2),
        filtered_rms_px=round(filt_rms, 2),
        filtered_median_dev_px=round(filt_med, 2),
        filtered_p95_dev_px=round(filt_p95, 2),
        filtered_mean_f2f_step_px=round(filt_f2f_mean, 2),
        filtered_median_f2f_step_px=round(filt_f2f_med, 2),
    )
