# AirControl AI — Milestone 4 Report: Intent-Aware Interaction and Dwell-Based Selection

**Date:** 2026-10-21  
**Project Directory:** `D:\Ms Data Science files\projects\aircontrol-ai`  
**Milestone Scope:** Step 0 through Step 6 of Milestone 4 (Engineering Gap Closure, Monotonic Temporal Intent Features, Rule-Based Intent Classifier, Optional Dwell-Based Selection, Controlled Interaction Evaluation, and Strictly Gated Learned Intent Recognition).

---

## 1. Executive Summary

Milestone 4 extends the validated Milestone 3.1 AirControl AI desktop application with a timestamp-aware temporal intent recognition pipeline (`aircontrol/intent/`), optional dwell-based target selection with centralized pinch-priority click arbitration (`aircontrol/gestures/dwell.py`), a standardized Fitts' Law and interaction evaluation suite (`aircontrol/evaluation/tasks.py`, `scripts/evaluate_milestone4.py`), and a strictly gated NumPy-only learned intent recognition framework (`aircontrol/intent/learned.py`, `scripts/train_intent_model.py`).

### Key Engineering & Scientific Outcomes
- **Frozen `m3_pinch_aware` Integrity (`100%` Exact Equivalence):** Replay of both recorded Milestone 3 physical camera sessions (`logs/session_20261019_185033.jsonl` and `logs/session_20261020_144134.jsonl`) under `m3_pinch_aware` achieved **100.0% frame-by-frame gesture and cursor match** and **identical SHA-256 semantic trace hashes** (`bc208596cc369ec23a2c2c624dacd5c577fb7398d8e4030872708aaa1f164073` and `f74f0fd80e4dfec7192776ac5b6350a0502ccd43a94cc047817db7adda50b1cb`) before and after all Milestone 4 changes.
- **Step 0 Engineering Gap Closure:** Decoupled `ControlCoordinator` state locking from blocking `ActionBackend` calls via epoch-synchronized admission (`try_admit_dispatch`, `is_epoch_valid`, `finalize_dispatch`), guaranteeing `< 1 ms` emergency-stop state transition latency even when a backend call blocks for `350 ms`. Enforced strict `HOLD_STILL`-only primary stationary jitter calculation and `< 80%` hand-presence benchmark invalidation.
- **Monotonic Temporal Intent Features & Rule-Based Classifier (`m4_rule_intent`):** Implemented 7 rolling-window (`300 ms`) monotonic features and a deterministic 3-state classifier (`STATIONARY`, `MOVING`, `GESTURE_TRANSITION`) with dual-threshold hysteresis (`40.0 px/s` vs `65.0 px/s`), `60.0 ms` minimum state duration, and Priority-1 gesture onset preemption.
- **Dwell-Based Selection & Click Arbitration (`m4_dwell`, `m4_full`):** Implemented a monotonic `800 ms` dwell selector with `22.0 px` movement-cancellation radius, `45.0 px` spatial re-arming requirement (preventing repeated clicks while stationary even after cooldown expiry), circular HUD progress rendering, and strict pinch-priority arbitration.
- **Strict Learned-Intent Gate Enforcement:** `scripts/train_intent_model.py` audited `logs/` against all 8 data-readiness prerequisites, detected `0/5` physical sessions with `human_task_protocol` labels, and **halted before training or integrating any learned model**, exporting the audit report to `logs/learned_intent_gate_report.json`.
- **Incremental Validation Gate Progression:** Automated test count grew cleanly across every step from **102 passed** (M3.1 baseline) $\to$ **112** (Step 0) $\to$ **121** (Step 1) $\to$ **127** (Step 2) $\to$ **140** (Step 3) $\to$ **144** (Step 4) $\to$ **149 passed** (Step 5 & Step 6, including `--run-windows-live` and `--run-hardware`).

---

## 2. Repository Audit and Baseline State

Prior to modifying code, the repository was audited and initialized under Git version control (`commit a5f55f4`):
- **Existing Modules Reused:** `aircontrol/control/coordinator.py`, `aircontrol/control/dispatcher.py`, `aircontrol/control/filter.py`, `aircontrol/control/mapping.py`, `aircontrol/gestures/pinch.py`, `aircontrol/gestures/scroll.py`, `aircontrol/recording/session.py`, `aircontrol/recording/replay.py`, `aircontrol/vision/camera.py`, `aircontrol/vision/overlay.py`, and `aircontrol/ui/main_window.py`.
- **Existing Physical Sessions in `logs/`:** 7 JSONL files (`session_20261019_023309.jsonl`, `session_20261019_023502.jsonl`, `session_20261019_100142.jsonl`, `session_20261019_100511.jsonl`, `session_20261019_184512.jsonl`, `session_20261019_185033.jsonl`, `session_20261020_144134.jsonl`). All 7 were recorded during Milestones 2 and 3 without `--task-mode` human protocol ground-truth labels.

---

## 3. Step 0 Engineering Fixes (`m3_pinch_aware` Frozen Foundation)

All 6 engineering gaps identified in the Milestone 3.1 Acceptance Audit were closed and locked in via `tests/test_step0_regressions.py` (`commit 2b72f81`):

1. **Lock-Free Emergency Stop Under Slow Backend Calls (Step 0.2):**
   - Refactored `ControlCoordinator` (`aircontrol/control/coordinator.py`) and `ActionDispatcher` (`aircontrol/control/dispatcher.py`) to use a monotonic `_safety_epoch` counter with `try_admit_dispatch()`, `is_epoch_valid(epoch)`, and `finalize_dispatch(epoch)`.
   - `ActionBackend` calls (`move_cursor`, `mouse_down`, `mouse_up`, `click`, `scroll`) execute **outside** `coordinator._lock`.
   - If `emergency_stop()` or `disarm_control()` occurs while an OS call is in flight, `_safety_epoch` increments immediately (`< 1 ms` state transition latency, verified against `BlockingMockActionBackend(block_duration_s=0.35)`), and `finalize_dispatch(epoch)` immediately invokes `backend.release_all()` upon return.
   - Added separate `last_state_transition_latency_ms` and `last_button_release_latency_ms` properties on `ControlCoordinator`.
2. **Monotonic Tracking-Loss Grace Audit at 14 Hz and 30 Hz (Step 0.3):**
   - Verified in `ControlCoordinator.update_tracking` that the `150.0 ms` monotonic deadline is strictly enforced regardless of camera frame rate (`~3 frames` at 14 Hz vs `~5 frames` at 30 Hz) and guarded against stale or reversed frame timestamps (`timestamp_s <= self._loss_start_time`).
3. **Standardized Interaction Task Runner (`--task-mode`, Step 0.4):**
   - Created `aircontrol/evaluation/tasks.py` (`InteractionTaskRunner`) supporting `HOLD_STILL` (three 10s trials), `SLOW_TRACE` (15s circular trace), `PINCH_ON_TARGET` (10 trials), `DISTRACTORS` (30s non-click movement), `TARGET_ACQUISITION` ($\ge 20$ Fitts' Law trials with Shannon $ID = \log_2(D/W + 1)$), and `ALL`.
   - Ground-truth task annotations are recorded under `task_ground_truth` with `label_source: "human_task_protocol"`, strictly separated from inferred gesture/intent states.
4. **Camera FOURCC Negotiation, Latency Instrumentation & Benchmark Validity (Step 0.5):**
   - `VideoCaptureThread` (`aircontrol/vision/camera.py`) applies `--fourcc MJPG` **before** width, height, and FPS negotiation, and records the actual hardware-negotiated FOURCC and FPS in `SessionRecorder`.
   - Added a HUD warning banner (`LOW CAMERA FPS WARNING`) in `aircontrol/vision/overlay.py` when camera FPS drops below `20.0 FPS`.
   - Added `evaluate_benchmark_validity()` in `scripts/benchmark_milestone2.py` to invalidate any physical benchmark run with `< 80.0%` hand presence.
5. **Strict `HOLD_STILL`-Only Primary Stationary Jitter (Step 0.6):**
   - Updated `extract_hold_still_mask()` in `scripts/evaluate_ablation.py` so primary stationary jitter is computed exclusively from explicitly labelled `HOLD_STILL` trials using identical frame masks across all presets (reporting `None` / `NO_HOLD_STILL_TRIALS` when a session contains no `HOLD_STILL` trials).

---

## 4. Temporal Intent Feature Design (Step 1)

Implemented in `aircontrol/intent/features.py` (`TemporalIntentFeatureExtractor` and `TemporalIntentFeatures`, `commit 54b3ce5`). Features are computed over a rolling monotonic timestamp window $[t - W, t]$ where $W = 0.300\text{ s}$ (`IntentConfig.window_ms = 300.0`), using zero wall-clock calls and zero constant-FPS assumptions:

| # | Feature Name | Mathematical Definition | Units | Edge-Case Handling |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `cursor_velocity_px_s` | $v_{\text{win}} = \frac{\sum_{i=1}^{k} \|\mathbf{p}_i - \mathbf{p}_{i-1}\|_2}{t_k - t_0}$ | $\text{px/s}$ | Returns $0.0$ when $k < 1$ or $\Delta t \le 10^{-6}\text{ s}$ |
| 2 | `cursor_acceleration_px_s2` | $a = \frac{v_{\text{last}} - v_{\text{prev}}}{t_{\text{mid,last}} - t_{\text{mid,prev}}}$ | $\text{px/s}^2$ | Requires $\ge 3$ samples ($2$ secant intervals) |
| 3 | `path_length_over_displacement` | $\eta = \frac{\sum_{i=1}^{k} \|\mathbf{p}_i - \mathbf{p}_{i-1}\|_2}{\max(\|\mathbf{p}_k - \mathbf{p}_0\|_2, 1.0)}$ | ratio ($\ge 1.0$) | Returns $1.0$ when path length $< 0.5\text{ px}$ |
| 4 | `direction_change_count` | Count of interior vertices with turn angle $\theta_i \ge 60^\circ$ and segment length $\ge 1.5\text{ px}$ | count ($\mathbb{Z}_{\ge 0}$) | Ignores sub-pixel tremor segments $< 1.5\text{ px}$ |
| 5 | `speed_variance` | $\sigma_v^2 = \frac{\sum w_i (v_i - \bar{v}_w)^2}{\sum w_i}$, $w_i = \Delta t_i$ | $(\text{px/s})^2$ | Time-weighted across irregular frame intervals |
| 6 | `stationary_duration_ms` | Continuous monotonic duration where $v_{\text{inst}} \le v_{\text{stat}}$ (`45.0 px/s`) | $\text{ms}$ | Resets to $0.0$ immediately when $v_{\text{inst}} > v_{\text{stat}}$ |
| 7 | `pinch_distance_rate_per_s` | $\dot{d}_{\text{pinch}} = \text{clip}\left(\frac{d_k - d_{k-1}}{t_k - t_{k-1}}, -20, 20\right)$ | $\text{s}^{-1}$ | Windowed blend over latest 100 ms of pinch closure/separation |

---

## 5. Rule-Based Intent Classifier Design (Step 2)

Implemented in `aircontrol/intent/classifier.py` (`RuleBasedIntentClassifier`, `commit 4e01700`). Classifies each frame into one of three canonical states (`IntentState.STATIONARY`, `IntentState.MOVING`, `IntentState.GESTURE_TRANSITION`):

```mermaid
stateDiagram-v2
    [*] --> STATIONARY : Initial / Tracking Loss Reset
    STATIONARY --> GESTURE_TRANSITION : Priority 1: Pinch/Scroll Event OR (|pinch_rate| >= 0.55/s AND d <= 0.36)
    MOVING --> GESTURE_TRANSITION : Priority 1: Pinch/Scroll Event OR (|pinch_rate| >= 0.55/s AND d <= 0.36)
    GESTURE_TRANSITION --> STATIONARY : Gesture complete & elapsed >= 60ms & v_eff <= 40 px/s & stat_dur >= 80ms
    GESTURE_TRANSITION --> MOVING : Gesture complete & elapsed >= 60ms & v_eff > 40 px/s
    STATIONARY --> MOVING : Priority 2: v_eff >= 65 px/s AND state_duration >= 60ms
    MOVING --> STATIONARY : Priority 2: v_eff <= 40 px/s AND stat_dur >= 80ms AND state_duration >= 60ms
```

- **Priority 1 (`GESTURE_TRANSITION`) Preemption:** Discrete gesture events (`PINCH_DOWN`, `PINCH_UP`, scroll) or rapid finger closure/separation (`|pinch_distance_rate_per_s| >= 0.55/s` while `pinch_distance <= 0.36`) immediately enter `GESTURE_TRANSITION`, preempting `min_state_duration_ms` so intentional clicks are never delayed.
- **Priority 2 Dual-Threshold Speed Hysteresis:** Entry into `MOVING` requires `eff_speed >= 65.0 px/s` (`moving_enter_speed_px_s`), whereas return to `STATIONARY` requires `eff_speed <= 40.0 px/s` (`stationary_enter_speed_px_s`) and `stationary_duration_ms >= 80.0 ms`, eliminating state chattering inside the `[40.0, 65.0) px/s` deadband.

---

## 6. Dwell-Based Selection and Click Arbitration (Step 3)

Implemented in `aircontrol/gestures/dwell.py` (`DwellDetector`) and integrated into `ActionDispatcher` (`aircontrol/control/dispatcher.py`, `commit d9143d3`):

1. **Dwell Accumulation & Completion:**
   - Starts accumulating when the cursor is stationary within `move_cancel_radius_px = 22.0 px` of the dwell anchor (and in `m4_full`, gated by `RuleBasedIntentClassifier` state `STATIONARY`).
   - Exposes `dwell_progress` $\in [0.0, 1.0]$ rendered as a circular progress arc around the hand anchor on the HUD (`aircontrol/vision/overlay.py`) and logged in `ActionEvent`.
   - Fires a single discrete left-click (`DwellEvent.DWELL_CLICK` $\to$ `backend.click(MouseButton.LEFT)`) when monotonic elapsed time reaches `dwell_duration_ms = 800.0 ms`.
2. **Repeat-Click Prevention (Spatial Re-Arming Lockout):**
   - Upon completing a dwell click (or a pinch click), `DwellDetector` enters `_is_rearmed = False` anchored at the click coordinates `_disarm_pos`.
   - A new dwell timer **cannot start** until the cursor moves at least `rearm_distance_px = 45.0 px` away from `_disarm_pos` **and** `cooldown_ms = 250.0 ms` has elapsed. Cooldown expiry alone **never** causes repeated clicking on a stationary hand.
3. **Centralized Pinch-Priority Click Arbitration:**
   - In `ActionDispatcher.process_frame`, `PinchEvent.PINCH_DOWN`, `PINCH_HOLD`, `PINCH_UP`, and `ScrollEvent` preempt and cancel any pending dwell immediately.
   - If `PINCH_DOWN` and dwell completion occur on the exact same frame, the `if / elif / elif` dispatch guard executes `PINCH_DOWN` only and cancels dwell, guaranteeing a single interaction never dispatches two clicks.

---

## 7. Configuration Presets

Defined in `aircontrol/core/config.py` (`AppConfig.apply_preset`):

| Preset Name | Filter Config | Pinch Latch | Rule Intent (`intent.enabled`) | Dwell Selection (`dwell.enabled`) | Intent-Gated Dwell (`require_stationary_intent`) | Role in Milestone 4 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `m3_pinch_aware` | One Euro (`fc=1.0`, `beta=0.005`, pinch stab.) | Enabled (`18 px`, `0.20 s`) | `False` | `False` | `False` | **Frozen Milestone 3.1 Baseline** |
| `m4_rule_intent` | Identical to `m3_pinch_aware` | Enabled (`18 px`, `0.20 s`) | `True` (Observational) | `False` | `False` | **Step 2: Rule-Based Intent Telemetry** |
| `m4_dwell` | Identical to `m3_pinch_aware` | Enabled (`18 px`, `0.20 s`) | `False` | `True` (`800 ms`) | `False` | **Step 3: Dwell Selection (Ungated)** |
| `m4_full` | Identical to `m3_pinch_aware` | Enabled (`18 px`, `0.20 s`) | `True` | `True` (`800 ms`) | `True` | **Step 3: Intent-Gated Dwell + Pinch** |

---

## 8. Safety Invariant Verification

All safety invariants were verified across unit, concurrency, and live-desktop suites:
- **Safe Startup:** Application boots in `ControlState.DISABLED` across all presets (`m3_pinch_aware`, `m4_rule_intent`, `m4_dwell`, `m4_full`); zero OS actions are dispatched until explicit arming.
- **Non-Blocking Emergency Stop (`< 200 ms` Requirement):** Verified in `tests/test_step0_regressions.py::test_emergency_stop_not_blocked_by_slow_backend` that `coordinator.emergency_stop()` transitions to `EMERGENCY_STOP` in **`< 1.0 ms`** even while `BlockingMockActionBackend` blocks for `350 ms`, and immediately releases any in-flight `mouse_down`.
- **Immediate Dwell Cancellation on Safety Events:** Verified in `tests/test_dwell.py` that tracking loss (`has_hand=False`), `emergency_stop()`, `disarm_control()`, `reset_for_camera_reconnect()`, and `shutdown()` immediately reset `dwell_progress` to `0.0` and dispatch zero clicks.

---

## 9. Deterministic Replay Verification

Strict deterministic replay (`.\.venv\Scripts\python.exe -m scripts.replay_session <session> --strict`) was verified on both Milestone 3 physical camera sessions (`logs/session_20261019_185033.jsonl` and `logs/session_20261020_144134.jsonl`) and on newly recorded `m4_rule_intent`, `m4_dwell`, and `m4_full` sessions (`tests/test_intent_classifier.py`, `tests/test_dwell.py`):

| Session File | Recorded Preset | Replay Preset | Total Frames | Gesture Match Rate | Cursor Match Rate | Core Trace SHA-256 | Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `logs/session_20261019_185033.jsonl` | `m3_pinch_aware` | `m3_pinch_aware` | `1147` | `1147/1147 (100.0%)` | `1147/1147 (100.0%)` | `bc208596cc369ec23a2c2c624dacd5c577fb7398d8e4030872708aaa1f164073` | **PASS (100% Exact)** |
| `logs/session_20261020_144134.jsonl` | `m3_pinch_aware` | `m3_pinch_aware` | `2817` | `2817/2817 (100.0%)` | `2817/2817 (100.0%)` | `f74f0fd80e4dfec7192776ac5b6350a0502ccd43a94cc047817db7adda50b1cb` | **PASS (100% Exact)** |

---

## 10. Synthetic Benchmark Results (`SYNTHETIC`)

Generated by `.\.venv\Scripts\python.exe -m scripts.evaluate_milestone4` (`logs/milestone4_evaluation_results.json`, `logs/milestone4_trials.csv`, and `docs/figures/m4_comparison.png`). All confidence intervals use **non-parametric trial-level bootstrap (`2000` resamples, `sampling_unit: "trial"`, `adjacent_frames_bootstrapped: false`)**:

| Preset | Evidence Type | Target Acq. Time ms (Mean, 95% CI) | Fitts' Throughput bits/s (Mean, 95% CI) | Target Success Rate % | Overshoot Count | Distractor False Clicks (30s) | Unintended Clicks/min | `HOLD_STILL` Jitter RMS px |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `m3_pinch_aware` | `SYNTHETIC` | `368.3` `[366.7, 371.7]` | `7.57` `[6.80, 8.38]` | `100.0%` | `0.0` | `0` | `0.00` | `1.34 px` |
| `m4_rule_intent` | `SYNTHETIC` | `368.3` `[366.7, 371.7]` | `7.57` `[6.80, 8.38]` | `100.0%` | `0.0` | `0` | `0.00` | `1.34 px` |
| `m4_dwell` | `SYNTHETIC` | `1126.7` `[1106.7, 1146.7]` | `2.47` `[2.22, 2.72]` | `100.0%` | `0.0` | `3` | `6.00` | `1.34 px` |
| `m4_full` | `SYNTHETIC` | `1356.7` `[1333.3, 1381.7]` | `2.05` `[1.85, 2.26]` | `100.0%` | `0.0` | `0` | `0.00` | `1.34 px` |

---

## 11. Physical Session Results (`PHYSICAL` Replay + `PENDING` Human Task Protocol)

### A. Observational Replay on Existing Physical Webcam Recordings (`PHYSICAL_REPLAY_OBSERVATIONAL`)

| Physical Session File | Preset | Evidence Type | Tracked / Total Frames | Pinch Click Frames | Dwell Click Frames | Intent State Counts (`STATIONARY` / `MOVING` / `GESTURE_TRANSITION`) | Primary `HOLD_STILL` Jitter Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `session_20261019_185033.jsonl` | `m3_pinch_aware` | `PHYSICAL` | `1045 / 1147` (`91.1%`) | `21` | `0` | N/A (Intent Disabled) | `NO_HOLD_STILL_TRIALS` |
| `session_20261019_185033.jsonl` | `m4_rule_intent` | `PHYSICAL` | `1045 / 1147` (`91.1%`) | `21` | `0` | `252` / `743` / `152` | `NO_HOLD_STILL_TRIALS` |
| `session_20261019_185033.jsonl` | `m4_dwell` | `PHYSICAL` | `1045 / 1147` (`91.1%`) | `21` | `3` | N/A (Intent Disabled) | `NO_HOLD_STILL_TRIALS` |
| `session_20261019_185033.jsonl` | `m4_full` | `PHYSICAL` | `1045 / 1147` (`91.1%`) | `21` | `1` | `252` / `743` / `152` | `NO_HOLD_STILL_TRIALS` |
| `session_20261020_144134.jsonl` | `m3_pinch_aware` | `PHYSICAL` | `2314 / 2817` (`82.1%`) | `64` | `0` | N/A (Intent Disabled) | `NO_HOLD_STILL_TRIALS` |
| `session_20261020_144134.jsonl` | `m4_rule_intent` | `PHYSICAL` | `2314 / 2817` (`82.1%`) | `64` | `0` | `1321` / `1219` / `277` | `NO_HOLD_STILL_TRIALS` |
| `session_20261020_144134.jsonl` | `m4_dwell` | `PHYSICAL` | `2314 / 2817` (`82.1%`) | `64` | `7` | N/A (Intent Disabled) | `NO_HOLD_STILL_TRIALS` |
| `session_20261020_144134.jsonl` | `m4_full` | `PHYSICAL` | `2314 / 2817` (`82.1%`) | `64` | `5` | `1321` / `1219` / `277` | `NO_HOLD_STILL_TRIALS` |

### B. Standardized Human-Operated Physical Protocol (`PHYSICAL_HUMAN_INTERACTION_PROTOCOL`: `PENDING`)

Because live human-subject target-acquisition and distractor sessions (`Session A` and `Session B` per preset using `--task-mode ALL`) require a physical human operator in front of the webcam, they are marked **`PENDING`** in accordance with scientific integrity rules. Run the following exact PowerShell commands to record `Session A` (`seed=42`) and `Session B` (`seed=43`) for each preset and re-run the evaluation script:

```powershell
# 1. Record Session A and Session B for each of the 4 presets:
.\.venv\Scripts\python.exe -m aircontrol.main --preset m3_pinch_aware --camera 0 --fourcc MJPG --task-mode ALL --task-seed 42
.\.venv\Scripts\python.exe -m aircontrol.main --preset m3_pinch_aware --camera 0 --fourcc MJPG --task-mode ALL --task-seed 43

.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_rule_intent --camera 0 --fourcc MJPG --task-mode ALL --task-seed 42
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_rule_intent --camera 0 --fourcc MJPG --task-mode ALL --task-seed 43

.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_dwell --camera 0 --fourcc MJPG --task-mode ALL --task-seed 42
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_dwell --camera 0 --fourcc MJPG --task-mode ALL --task-seed 43

.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_full --camera 0 --fourcc MJPG --task-mode ALL --task-seed 42
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_full --camera 0 --fourcc MJPG --task-mode ALL --task-seed 43

# 2. Recompute Milestone 4 evaluation tables and plots:
.\.venv\Scripts\python.exe -m scripts.evaluate_milestone4
```

---

## 12. Fitts' Law and Target-Acquisition Analysis

Across the 20 seeded Fitts' Law trials ($W \in \{32, 64, 96\}\text{ px}$, $D \in \{220, 360, 500\}\text{ px}$, $ID = \log_2(D/W + 1) \in [1.72, 4.06]\text{ bits}$):
- **Pinch Selection (`m3_pinch_aware` and `m4_rule_intent`):** Achieves a mean synthetic acquisition time of `368.3 ms` (`95% CI [366.7, 371.7] ms`) and Shannon throughput of `7.57 bits/s` (`95% CI [6.80, 8.38] bits/s`), because the user can trigger `PINCH_DOWN` immediately upon stabilizing inside the target (`~360 ms`).
- **Dwell Selection (`m4_dwell` and `m4_full`):** Requires the mandatory `800.0 ms` stationary dwell duration after arriving inside the target, resulting in `1126.7 ms` (`2.47 bits/s`) for `m4_dwell` and `1356.7 ms` (`2.05 bits/s`) for `m4_full`. While slower than immediate pinch clicking for rapid pointing, dwell selection eliminates biomechanical thumb-to-index pinch-impulse perturbation entirely and provides an ergonomic click-free alternative.

---

## 13. False Activation and Unintended Click Analysis

- **Synthetic Distractor Protocol (`DISTRACTORS` — 30s of movement + stationary pauses with non-click finger flexing):**
  - In `m4_dwell` (which triggers dwell purely on cursor position/speed without intent gating), pausing cursor motion for `~933 ms` while flexing the thumb and index finger above the `0.28` pinch threshold produces **3 false dwell clicks** (`6.00 unintended clicks/min`).
  - In `m4_full` (which gates dwell accumulation using `RuleBasedIntentClassifier`), the rapid finger motion (`|pinch_distance_rate_per_s| >= 0.55/s` at `pinch_distance <= 0.36`) is classified as `GESTURE_TRANSITION` (Priority 1), which immediately cancels pending dwell accumulation and reduces distractor false activations from **3 to 0** (`0.00 unintended clicks/min`).
- **Physical Session Replay Observation:**
  - Replaying `logs/session_20261019_185033.jsonl` and `logs/session_20261020_144134.jsonl` shows that `m4_full` reduces incidental dwell activations during natural pauses from `3 -> 1` and `7 -> 5` respectively compared to ungated `m4_dwell`.

---

## 14. Learned Intent Gate Decision and Results (Step 5)

Executed via `.\.venv\Scripts\python.exe -m scripts.train_intent_model` (`logs/learned_intent_gate_report.json`):

| Prerequisite # | Requirement | Observed Value in `logs/` | Gate Status |
| :--- | :--- | :--- | :--- |
| **1** | $\ge 5$ physical camera sessions with `human_task_protocol` labels | `0 / 5` sessions | **BLOCKED** |
| **2** | Labels strictly from `human_task_protocol` (never `RuleBasedIntentClassifier`) | `0` qualifying sessions | **BLOCKED** |
| **3** | Session-level train / val / test split with zero session overlap | `0` train, `0` test | **BLOCKED** |
| **4** | $\ge 2$ held-out physical test sessions | `0 / 2` sessions | **BLOCKED** |
| **5** | All 3 intent states (`STATIONARY`, `MOVING`, `GESTURE_TRANSITION`) in train & test | `{STATIONARY: 0, MOVING: 0, GESTURE_TRANSITION: 0}` | **BLOCKED** |
| **6** | Pure NumPy runtime inference (`NumpyLogisticIntentClassifier`) | Implemented (`aircontrol/intent/learned.py`) | **PASS** |
| **7** | Per-frame inference latency $< 0.20\text{ ms}$ | `0.05858 ms` (`< 0.20 ms`) | **PASS** |
| **8** | Outperforms `RuleBasedIntentClassifier` Macro-F1 on held-out physical test set | `NOT_EVALUATED_DATA_GATE_BLOCKED` | **BLOCKED** |

**Gate Decision:** Because Prerequisites 1–5 are unmet in the current `logs/` directory, **no learned model was trained, exported, or integrated into the live pipeline**. All gate logic, session-level split verification, and pure-NumPy multinomial logistic regression mathematics are validated on synthetic session-separated fixtures in `tests/test_learned_intent_gate.py`.

---

## 15. Runtime Throughput and Perceived Latency Analysis

- **Software Pipeline Overhead of Milestone 4 Additions:**
  - `TemporalIntentFeatureExtractor` + `RuleBasedIntentClassifier` + `DwellDetector` operate on in-memory `collections.deque` buffers of $\le 15$ samples (`300 ms` window), adding **`< 0.15 ms`** per frame to `ActionDispatcher.process_frame`.
- **Hardware Camera Cadence vs Software Latency:**
  - As established in Milestone 3.1 (`logs/session_20261019_185033.jsonl` at `14.12 Hz` and `logs/session_20261020_144134.jsonl` at `15.51 Hz`), end-to-end user-perceived responsiveness on the physical webcam is bounded by the camera's `~64–71 ms` inter-frame exposure/delivery interval (`YUY2` auto-exposure in indoor lighting) plus `~23 ms` MediaPipe inference.
  - Step 0.5 mitigated camera negotiation bottlenecks by setting `CAP_PROP_FOURCC = MJPG` before resolution and FPS negotiation in `VideoCaptureThread._open_camera` and surfacing a real-time `LOW CAMERA FPS WARNING` banner on the HUD whenever actual capture cadence falls below `20.0 FPS`.

---

## 16. Test Suite Summary

Every implementation step passed the full pytest suite (including `--run-windows-live` and `--run-hardware`) before advancing:

| Step | Commit | Description | Total Passing Tests | Failures |
| :--- | :--- | :--- | :--- | :--- |
| **Baseline (M3.1)** | `a5f55f4` | Verified Milestone 3.1 acceptance baseline | `102 passed` | `0` |
| **Step 0** | `2b72f81` | Non-blocking E-Stop, task runner, FOURCC/FPS telemetry, `HOLD_STILL` mask | `112 passed` | `0` |
| **Step 1** | `54b3ce5` | 7 monotonic rolling-window (`300 ms`) temporal intent features | `121 passed` | `0` |
| **Step 2** | `4e01700` | Deterministic rule-based intent classifier & `m4_rule_intent` preset | `127 passed` | `0` |
| **Step 3** | `d9143d3` | Optional dwell selection, spatial re-arming, click arbitration (`m4_dwell`, `m4_full`) | `140 passed` | `0` |
| **Step 4** | `d0d1e89` | Milestone 4 evaluation harness, Fitts' Law trial bootstrap CIs, plots | `144 passed` | `0` |
| **Step 5 & 6** | `7a624ba` | Strict learned-intent data-readiness gate & final verification | **`149 passed`** | **`0`** |

---

## 17. Known Limitations

1. **Pending Human-Subject Protocol Recordings (`Session A` & `Session B`):** Quantitative Fitts' Law throughput and distractor false-activation comparisons across `m3_pinch_aware`, `m4_rule_intent`, `m4_dwell`, and `m4_full` are currently verified on the deterministic `SYNTHETIC` benchmark and observational replay of Milestone 3 `PHYSICAL` sessions; live human-operated `--task-mode ALL` sessions remain `PENDING` human execution via the commands in Section 11.B.
2. **Learned Intent Model Blocked by Data-Readiness Gate:** Until $\ge 5$ independent physical camera sessions with `human_task_protocol` ground-truth labels (including $\ge 2$ held-out test sessions covering all 3 intent states) are recorded, the learned classifier remains intentionally disabled in favor of the deterministic `RuleBasedIntentClassifier`.

---

## 18. Readiness Decision for Milestone 5

**READY FOR MILESTONE 5 (System Polish, Calibration & Final Packaging):**
- All Milestone 4 functional, architectural, safety, and deterministic replay requirements are complete and verified by **149 passing automated tests** (`0` failures).
- `m3_pinch_aware` remains 100% bit-for-bit/SHA-256 unchanged, and the new presets (`m4_rule_intent`, `m4_dwell`, `m4_full`) are cleanly integrated into the CLI, GUI HUD, session recorder, deterministic replayer, and evaluation suite.
