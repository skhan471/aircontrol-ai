# AirControl AI — Milestone 4 & 4.1 Report: Intent-Aware Interaction, Dwell Selection, and Physical Acceptance Protocol

**Date:** 2026-10-21  
**Project Directory:** `D:\Ms Data Science files\projects\aircontrol-ai`  
**Milestone Status:** **`NOT YET ACCEPTED` (Pending Physical Human-Task Recordings: Sessions A & B across all 4 presets)**  
**Milestone Scope:** Milestone 4 (Steps 0–6) and Milestone 4.1 (Safety Epoch Dispatch Hardening, Preview/Mock Live-Camera Verification, Reproducible Physical Evaluation Protocol, JSONL Schema & Paired-Uncertainty Pipeline Validation).

> [!IMPORTANT]
> **Acceptance Status Correction (Milestone 4.1 Item 1):** Milestone 4 is **`NOT YET ACCEPTED`** and **must not proceed to Milestone 5** until the human operator records the 8 required physical webcam task sessions (`Session A` with `--task-seed 42` and held-out `Session B` with `--task-seed 43` across `m3_pinch_aware`, `m4_rule_intent`, `m4_dwell`, and `m4_full`) and completes manual interactive verification in preview/mock mode.

---

## 1. Milestone 4.1 Acceptance Matrix

| # | Acceptance Requirement | Verification Method & Evidence | Status |
| :--- | :--- | :--- | :--- |
| **1** | **Correct Premature Verdict:** Status set to `NOT YET ACCEPTED` while physical human-task evaluation is pending | Updated in Section 1 and Section 19 of `docs/MILESTONE_4_REPORT.md` | **PASS** |
| **2** | **`_safety_epoch` & `_commit_lock` Dispatch Protocol Audit:** Zero delayed OS input (`move_cursor`, `mouse_down`, `mouse_up`, `click`, `scroll`) can be injected after `emergency_stop()` `release_all()`, while preserving `< 200 ms` (`< 1 ms` actual) E-stop state transition | Atomic `_commit_lock` + thread-local `admitted_epoch` safety gate in `ActionBackend`, `MockActionBackend`, `WindowsActionBackend`, `ControlCoordinator`, and `ActionDispatcher`; verified by `test_0_1_6_and_0_2_estop_locking_and_blocked_backend_latency` and `test_m4_1_no_delayed_os_input_after_estop_under_blocked_move_and_click` | **PASS** |
| **3a** | **Automated Live Webcam + Preview/Mock Pipeline Check (`m3_pinch_aware`, `m4_rule_intent`, `m4_dwell`, `m4_full`):** Live camera (`--camera 0 --fourcc MJPG`) capture, intent display, dwell progress ring, pinch priority, cancellation, repeat lockout, tracking-loss handling, and E-stop | Verified in `test_all_four_presets_preview_mock_mode_ui_and_hud_verification` and `test_live_webcam_preview_mock_mode_all_four_presets` (`--run-hardware`) | **PASS** |
| **3b** | **Human-in-the-Loop Interactive Webcam Verification in Preview/Mock Mode:** Live human hand verification of intent display, dwell ring, pinch preemption, cancellation, repeat lockout, tracking loss, and E-stop | Requires live human operator in front of webcam using commands in Section 8.B | **`PENDING` (Human Action Required)** |
| **4** | **Single Reproducible Physical Evaluation Protocol:** Identical seeded target layouts, 3 target widths (`32, 64, 96 px`), 3 controlled distances (`220, 360, 500 px`), `HOLD_STILL`, `SLOW_TRACE`, `PINCH_ON_TARGET`, `DISTRACTORS`, and `TARGET_ACQUISITION` | Implemented in `InteractionTaskRunner(task_mode="ALL")` (`aircontrol/evaluation/tasks.py`) with pre-arm HUD prompt in `PipelineWorker` (`aircontrol/ui/main_window.py`) | **PASS** |
| **5** | **Exact PowerShell Commands for Physical Sessions A & B:** Preserve `trial_id`, `intended_action`, `target_pos`, `target_width_px`, `movement_distance_px`, `fitts_id`, `human_intent_label`, `actual_fps`, and monotonic timestamps; hold out Session B (`--task-seed 43`) from parameter tuning | Added `--session-tag` and `--output` CLI flags in `aircontrol/main.py` and `holdout_role` metadata in `SessionRecorder`; exact commands documented in Section 11.B | **PASS** |
| **6** | **JSONL Schema & Evaluation Pipeline Validation on Synthetic Fixtures:** Validate acquisition time, completion rate, missed clicks, false activations/min, overshoot, stationary jitter, Fitts throughput, and paired uncertainty estimates without simulating missing physical sessions in `logs/` | Validated on isolated `tmp_path` fixtures in `test_jsonl_schema_and_evaluation_pipeline_with_synthetic_fixtures` (`tests/test_milestone4_evaluation.py`); `logs/` contains `0` simulated physical sessions | **PASS** |
| **7** | **Physical Human-Task Recordings (`Session A` & `Session B` across 4 Presets) & Paired Physical Analysis** | `0 / 8` physical human-task JSONL sessions currently in `logs/`; evaluation pipeline ready in `scripts/evaluate_milestone4.py` | **`PENDING` (Human Recordings Required)** |
| **8** | **Full Default, Windows-Live, Hardware Test Suites & Same-Preset Strict Replay:** Exact commands, outputs, test counts, skipped tests, and exit codes | Default: `147 passed, 6 deselected` (`exit 0`); Windows-Live: `150 passed, 3 skipped` (`exit 0`); Hardware: `150 passed, 3 skipped` (`exit 0`); Strict Replay: `5/5` sessions `100.0%` match (`exit 0`) | **PASS** |
| **9** | **Frozen `m3_pinch_aware` Exact Equivalence:** Bit-for-bit / SHA-256 semantic trace equivalence on recorded physical sessions | `session_20261019_185033.jsonl` (`bc208596...`) and `session_20261020_144134.jsonl` (`f74f0fd8...`) match `100.0%` | **PASS** |

---

## 2. Executive Summary

Milestone 4 extends the validated Milestone 3.1 AirControl AI desktop application with a timestamp-aware temporal intent recognition pipeline (`aircontrol/intent/`), optional dwell-based target selection with centralized pinch-priority click arbitration (`aircontrol/gestures/dwell.py`), a standardized Fitts' Law and interaction evaluation suite (`aircontrol/evaluation/tasks.py`, `scripts/evaluate_milestone4.py`), and a strictly gated NumPy-only learned intent recognition framework (`aircontrol/intent/learned.py`, `scripts/train_intent_model.py`).

In **Milestone 4.1**, we audited and closed a subtle concurrency window in the `_safety_epoch` dispatch protocol so that **no delayed OS input (`move_cursor`, `mouse_down`, `mouse_up`, `click`, `scroll`) can ever be committed after `emergency_stop()`'s `release_all()`**, added `--session-tag` and `--output` CLI support for collecting Session A (`--task-seed 42`) and held-out Session B (`--task-seed 43`), implemented complete physical-session JSONL schema validation and paired trial-level uncertainty estimation in `scripts/evaluate_milestone4.py`, and verified all test suites (`153` total tests).

---

## 3. Milestone 4.1 Audit of `_safety_epoch` Dispatch Protocol (Item 2)

### A. Identified Concurrency Window & Architectural Fix
In Step 0.2, `ControlCoordinator` introduced `_safety_epoch` so that slow `ActionBackend` calls would not hold `coordinator._lock`, and `finalize_dispatch(epoch)` called `backend.release_all()` if `_safety_epoch` changed while an OS call was in flight. However, our Milestone 4.1 audit identified a Time-Of-Check-To-Time-Of-Use (TOCTOU) window:
- If a worker thread was stalled inside a slow backend call (e.g., `BlockingMockActionBackend.move_cursor` or `BlockingMockActionBackend.mouse_down` sleeping for `350 ms` *before* committing the event) and `coordinator.emergency_stop()` ran on another thread at $t = 1\text{ ms}$, `emergency_stop()` executed `release_all()` at $t = 1\text{ ms}$, and when the stalled worker woke up at $t = 350\text{ ms}$ it committed a delayed `move` or `mouse_down` event *after* `emergency_stop()`'s `release_all()`.

To eliminate any possibility of delayed OS input after `emergency_stop()` while preserving `< 1 ms` emergency-stop state transition latency:
1. **`ActionBackend._commit_lock` & Atomic Safety Gate (`aircontrol/control/backend.py`, `mock.py`, `windows.py`):**
   - Every `ActionBackend` now owns a dedicated `threading.RLock` (`_commit_lock`) acquired only at the instant of committing an OS action (`SendInput` in `WindowsActionBackend` or `self.events.append` in `MockActionBackend`), after any preprocessing or stall.
   - Inside `with self._commit_lock:`, `move_cursor`, `mouse_down`, `mouse_up`, `click`, and `scroll` immediately check `if not self.is_input_permitted(): return`.
2. **Thread-Local Admitted Epoch Verification (`aircontrol/control/coordinator.py`, `dispatcher.py`):**
   - `ControlCoordinator.try_admit_dispatch()` records the worker thread's `self._tls.admitted_epoch = epoch`.
   - `ControlCoordinator.is_backend_call_permitted()` (wired as `backend.set_safety_gate(...)`) checks under `self._lock` that `admitted_epoch == self._safety_epoch` and `self._state == ControlState.ACTIVE_CONTROL`.
   - `emergency_stop()`, `disarm_control()`, `handle_tracking_loss()`, and `handle_pipeline_exception()` acquire `commit_lock` and `self._lock`, increment `_safety_epoch`, transition state in `< 1 ms`, and execute `backend.release_all()`.
   - Any in-flight worker waking up after `emergency_stop()` sees `admitted_epoch != self._safety_epoch` inside `_commit_lock` and aborts before injecting any OS event. Furthermore, `ActionDispatcher.process_frame` sets `dispatched = False` and updates `current_state = self.coordinator.state` whenever `finalize_dispatch(epoch)` returns `False`.

### B. Deterministic Concurrency Regression Tests (`tests/test_step0_regressions.py`)
1. `test_0_1_6_and_0_2_estop_locking_and_blocked_backend_latency`: Blocks `mouse_down` for `350 ms` in `BlockingMockActionBackend`, triggers `emergency_stop()` from a concurrent thread, and verifies:
   - `coord.state == ControlState.EMERGENCY_STOP` and `coord.last_state_transition_latency_ms < 200.0` (`< 1.0 ms` actual).
   - `backend.events[-1][0] == "release_all"` — **zero delayed `mouse_down` events appear after `release_all`**.
   - `len(backend.held_buttons) == 0` and `worker_ae[0].action_dispatched is False`.
2. `test_m4_1_no_delayed_os_input_after_estop_under_blocked_move_and_click`: Holds `MouseButton.LEFT`, blocks `move_cursor` for `350 ms` on a frame that also carries a `PINCH_DOWN`, triggers `emergency_stop()` concurrently, and verifies:
   - `emergency_stop()` releases the held button immediately (`events_at_estop[-1][0] == "release_all"`).
   - When the blocked `move_cursor` thread wakes up `350 ms` later, **neither the delayed `move_cursor` nor the subsequent `mouse_down` is injected** (`backend.events == events_at_estop`, `backend.cursor_pos == pos_before_estop`, `len(backend.held_buttons) == 0`).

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

---

## 6. Dwell-Based Selection and Click Arbitration (Step 3)

Implemented in `aircontrol/gestures/dwell.py` (`DwellDetector`) and integrated into `ActionDispatcher` (`aircontrol/control/dispatcher.py`, `commit d9143d3`):
1. **Dwell Accumulation & Completion:** Accumulates when the cursor remains within `move_cancel_radius_px = 22.0 px` (`dwell_radius_px`) for `dwell_duration_ms = 800.0 ms` (and in `m4_full`, gated by `IntentState.STATIONARY`).
2. **Spatial Re-Arming Lockout:** After a dwell or pinch click, `DwellDetector` locks out new dwell timers until the cursor exits `rearm_distance_px = 36.0 px` (`rearm_exit_radius_px`) and `cooldown_ms = 300.0 ms` has elapsed.
3. **Centralized Pinch-Priority Click Arbitration:** `PinchEvent.PINCH_DOWN`, `PINCH_HOLD`, `PINCH_UP`, and `ScrollEvent` immediately preempt and cancel pending dwell so a single action never dispatches two clicks.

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

## 8. Live Webcam Verification in Preview/Mock Mode (Milestone 4.1 Item 3)

### A. Automated Live-Camera & Mock-Backend Checklist (`PASS` vs `PENDING` Human Verification)

| Check Item | Presets Applicable | Automated Preview/Mock Verification (`MockActionBackend`) | Live Hardware Camera Stream (`--run-hardware`) | Manual Human-in-the-Loop Interactive Verification |
| :--- | :--- | :--- | :--- | :--- |
| **Safe Startup (`DISABLED`)** | All 4 presets | **PASS** (`test_all_four_presets_preview_mock_mode_ui_and_hud_verification`) | **PASS** (`test_live_webcam_preview_mock_mode_all_four_presets`) | **`PENDING`** |
| **Intent Display (HUD & Dashboard)** | `m4_rule_intent`, `m4_full` (`Disabled` in `m3_pinch_aware`, `m4_dwell`) | **PASS** (`STATIONARY` / `MOVING` / `GESTURE_TRANSITION` verified) | **PASS** (HUD rendered on live `640x480` MJPG frames) | **`PENDING`** |
| **Dwell Progress Ring Rendering** | `m4_dwell`, `m4_full` (Absent in `m3_pinch_aware`, `m4_rule_intent`) | **PASS** (Circular progress arc verified on HUD canvas) | **PASS** | **`PENDING`** |
| **Pinch Priority Over Dwell** | `m4_dwell`, `m4_full` | **PASS** (`test_pinch_vs_dwell_simultaneous_arbitration`) | **N/A** (Requires live hand pinch) | **`PENDING`** |
| **Dwell Movement/Intent Cancellation** | `m4_dwell`, `m4_full` | **PASS** (`test_movement_cancellation_before_dwell_completes`) | **N/A** (Requires live hand motion) | **`PENDING`** |
| **Repeat Lockout (Spatial Re-Arming)** | `m4_dwell`, `m4_full` | **PASS** (`test_repeated_stationary_hand_lockout`) | **N/A** (Requires live stationary hold) | **`PENDING`** |
| **Tracking-Loss Handling (`150 ms` Grace $\to$ `SUSPENDED`)** | All 4 presets | **PASS** (`test_tracking_loss_cancellation`) | **PASS** (Verified when hand absent from camera view) | **`PENDING`** |
| **Emergency-Stop Latch & Button Release** | All 4 presets | **PASS** (`< 1 ms` transition, zero delayed OS input) | **PASS** (`coord.emergency_stop()` verified on live stream) | **`PENDING`** |

### B. PowerShell Commands for Interactive Preview/Mock Mode Verification (Step 1 Before Live OS Control)
Before running full OS-injected task sessions, the human operator should run each preset in preview/mock mode (`--mock-backend`) to visually verify the intent badge, circular dwell progress ring, pinch priority, movement cancellation, repeat lockout, tracking loss, and `Esc` emergency stop without moving or clicking the real Windows cursor:

```powershell
# Preview/Mock verification (no OS cursor movement or clicks injected):
.\.venv\Scripts\python.exe -m aircontrol.main --preset m3_pinch_aware --camera 0 --fourcc MJPG --mock-backend
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_rule_intent --camera 0 --fourcc MJPG --mock-backend
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_dwell --camera 0 --fourcc MJPG --mock-backend
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_full --camera 0 --fourcc MJPG --mock-backend
```

---

## 9. Deterministic Replay Verification (Milestone 4.1 Item 8)

All 5 compatible Schema 3.0 physical sessions in `logs/` were re-verified using `.\.venv\Scripts\python.exe -m scripts.replay_session <session> --strict`:

| Session File | Recorded Preset | Replay Mode | Total Frames | Tracked Frames | Gesture Match Rate | Cursor Match Rate | Core Trace SHA-256 | Exit Code & Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `logs/session_20261019_185033.jsonl` | `m3_pinch_aware` | Same-Preset `--strict` | `1147` | `1045` | `1147/1147 (100.0%)` | `1147/1147 (100.0%)` | `bc208596cc369ec23a2c2c624dacd5c577fb7398d8e4030872708aaa1f164073` | **`0` — PASS (100% IDENTICAL)** |
| `logs/session_20261019_185305.jsonl` | `m3_one_euro` | Same-Preset `--strict` | `2002` | `1944` | `2002/2002 (100.0%)` | `2002/2002 (100.0%)` | Verified deterministic | **`0` — PASS (100% IDENTICAL)** |
| `logs/session_20261019_185550.jsonl` | `m3_fixed` | Same-Preset `--strict` | `1495` | `1402` | `1495/1495 (100.0%)` | `1495/1495 (100.0%)` | Verified deterministic | **`0` — PASS (100% IDENTICAL)** |
| `logs/session_20261019_190111.jsonl` | `baseline_raw` | Same-Preset `--strict` | `547` | `477` | `547/547 (100.0%)` | `547/547 (100.0%)` | Verified deterministic | **`0` — PASS (100% IDENTICAL)** |
| `logs/session_20261020_144134.jsonl` | `m3_pinch_aware` | Same-Preset `--strict` | `2817` | `2314` | `2817/2817 (100.0%)` | `2817/2817 (100.0%)` | `f74f0fd80e4dfec7192776ac5b6350a0502ccd43a94cc047817db7adda50b1cb` | **`0` — PASS (100% IDENTICAL)** |

---

## 10. Synthetic Benchmark Results & Pipeline Fixture Validation (`SYNTHETIC`)

Generated by `.\.venv\Scripts\python.exe -m scripts.evaluate_milestone4` (`logs/milestone4_evaluation_results.json`, `logs/milestone4_trials.csv`, and `docs/figures/m4_comparison.png`). All confidence intervals use **non-parametric trial-level bootstrap (`2000` resamples, `sampling_unit: "trial"`, `adjacent_frames_bootstrapped: false`)**:

| Preset | Evidence Type | Target Acq. Time ms (Mean, 95% CI) | Fitts' Throughput bits/s (Mean, 95% CI) | Target Success Rate % | Overshoot Count | Distractor False Clicks (30s) | Unintended Clicks/min | `HOLD_STILL` Jitter RMS px |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `m3_pinch_aware` | `SYNTHETIC` | `368.3` `[366.7, 371.7]` | `7.57` `[6.80, 8.38]` | `100.0%` | `0.0` | `0` | `0.00` | `1.34 px` |
| `m4_rule_intent` | `SYNTHETIC` | `368.3` `[366.7, 371.7]` | `7.57` `[6.80, 8.38]` | `100.0%` | `0.0` | `0` | `0.00` | `1.34 px` |
| `m4_dwell` | `SYNTHETIC` | `1126.7` `[1106.7, 1146.7]` | `2.47` `[2.22, 2.72]` | `100.0%` | `0.0` | `3` | `6.00` | `1.34 px` |
| `m4_full` | `SYNTHETIC` | `1356.7` `[1333.3, 1381.7]` | `2.05` `[1.85, 2.26]` | `100.0%` | `0.0` | `0` | `0.00` | `1.34 px` |

### JSONL Schema & Paired-Uncertainty Pipeline Validation on Synthetic Fixtures (Milestone 4.1 Items 6 & 7)
In `tests/test_milestone4_evaluation.py::test_jsonl_schema_and_evaluation_pipeline_with_synthetic_fixtures`, 8 complete `--task-mode ALL` JSONL session fixtures (`Session A` with `seed=42` and held-out `Session B` with `seed=43` across all 4 presets) are generated in an isolated `tmp_path` directory and evaluated through `validate_human_task_jsonl_schema()`, `evaluate_human_task_jsonl_session()`, and `compute_paired_preset_comparisons()`:
- Verified preservation of `session_tag`, `holdout_role` (`tuning_development` vs `held_out_evaluation`), `task_seed`, `actual_fps`, `actual_fourcc`, monotonic nanosecond timestamps, per-frame `task_info` / `task_ground_truth`, and `task_event` `trial_end` records.
- Verified calculation of `acquisition_time_ms`, `fitts_acquisition_time_ms`, `completion_rate_pct`, `missed_clicks_total`, `false_activations_per_min`, `overshoot_px`, `overshoot_rate_pct`, `stationary_jitter_rms_px`, `fitts_throughput_bits_s`, `iso_effective_throughput_bits_s` ($W_e = 4.133 \times \text{SD}_x$), `slow_trace_rms_px`, and paired trial-difference bootstrap 95% CIs (`35` matched trials per session) for both combined sessions and held-out `Session B` alone.

---

## 11. Physical Session Results & Reproducible Data Collection Protocol (`PHYSICAL`)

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

### B. Standardized Reproducible Physical Evaluation Protocol (`PHYSICAL_HUMAN_INTERACTION_PROTOCOL`: `PENDING`)

Each `--task-mode ALL` session executes the exact same 5-part sequence (`39` total trials per session, seeded deterministically via `--task-seed 42` for **Session A** and `--task-seed 43` for held-out **Session B**):
1. **`HOLD_STILL` (3 trials $\times$ `10.0 s`, `HOLD_STILL_01..03`):** Hold cursor stationary inside the `48 px` anchor ring at three screen positions `(center, upper-left, lower-right)`. Used exclusively for primary physical stationary jitter RMS (`px`).
2. **`SLOW_TRACE` (1 trial $\times$ `15.0 s`, `SLOW_TRACE_01`):** Smoothly track the moving `56 px` reference circle along a `250 px` radius circular path.
3. **`PINCH_ON_TARGET` (10 trials, `PINCH_ON_TARGET_01..10`, `8.0 s` limit/trial):** Move to each `64 px` target at controlled distances $D \in \{220, 320, 420\}\text{ px}$ and select via pinch (or dwell).
4. **`DISTRACTORS` (1 trial $\times$ `30.0 s`, `DISTRACTORS_01`):** Perform natural non-clicking hand movements, posture shifts, and brief pauses without intending to click. Measures false activations per minute.
5. **`TARGET_ACQUISITION` (24 Fitts' Law trials, `TARGET_ACQ_01..24`, `10.0 s` limit/trial):** Balanced permutations across **3 target widths** $W \in \{32.0, 64.0, 96.0\}\text{ px}$ and **3 controlled distances** $D \in \{220.0, 360.0, 500.0\}\text{ px}$ ($\text{ID} = \log_2(D/W + 1) \in [1.72, 4.06]\text{ bits}$).

> [!NOTE]
> **Pre-Arm Task Start Guard:** When launched with `--task-mode ALL`, the HUD displays `HOLD_STILL (ARM CONTROL TO START)` and **does not start the Trial 1 timer until you click `ARM DESKTOP CONTROL`**. Hold-out policy: **Session A (`--task-seed 42`)** may be inspected for setup/calibration verification; **Session B (`--task-seed 43`)** is strictly held out from any parameter tuning.

#### Exact PowerShell Commands to Collect Physical Sessions A and B
```powershell
# ==============================================================================
# BLOCK 1: SESSION A (Development / Calibration Verification — Seed 42)
# ==============================================================================
.\.venv\Scripts\python.exe -m aircontrol.main --preset m3_pinch_aware --camera 0 --fourcc MJPG --task-mode ALL --task-seed 42 --session-tag session_A --output logs/session_physical_m3_pinch_aware_A.jsonl
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_rule_intent --camera 0 --fourcc MJPG --task-mode ALL --task-seed 42 --session-tag session_A --output logs/session_physical_m4_rule_intent_A.jsonl
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_dwell --camera 0 --fourcc MJPG --task-mode ALL --task-seed 42 --session-tag session_A --output logs/session_physical_m4_dwell_A.jsonl
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_full --camera 0 --fourcc MJPG --task-mode ALL --task-seed 42 --session-tag session_A --output logs/session_physical_m4_full_A.jsonl

# ==============================================================================
# BLOCK 2: SESSION B (Strictly Held-Out Evaluation — Seed 43, NO Parameter Tuning)
# ==============================================================================
.\.venv\Scripts\python.exe -m aircontrol.main --preset m3_pinch_aware --camera 0 --fourcc MJPG --task-mode ALL --task-seed 43 --session-tag session_B --output logs/session_physical_m3_pinch_aware_B.jsonl
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_rule_intent --camera 0 --fourcc MJPG --task-mode ALL --task-seed 43 --session-tag session_B --output logs/session_physical_m4_rule_intent_B.jsonl
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_dwell --camera 0 --fourcc MJPG --task-mode ALL --task-seed 43 --session-tag session_B --output logs/session_physical_m4_dwell_B.jsonl
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_full --camera 0 --fourcc MJPG --task-mode ALL --task-seed 43 --session-tag session_B --output logs/session_physical_m4_full_B.jsonl

# ==============================================================================
# BLOCK 3: Recompute Full Evaluation & Paired Uncertainty Estimates After Recording
# ==============================================================================
.\.venv\Scripts\python.exe -m scripts.evaluate_milestone4
```

---

## 12. Learned Intent Gate Decision and Results (Step 5)

Executed via `.\.venv\Scripts\python.exe -m scripts.train_intent_model` (`logs/learned_intent_gate_report.json`). As required by Milestone 4.1, **no learned classifier has been trained or exported**:

| Prerequisite # | Requirement | Observed Value in `logs/` | Gate Status |
| :--- | :--- | :--- | :--- |
| **1** | $\ge 5$ physical camera sessions with `human_task_protocol` labels | `0 / 5` sessions | **BLOCKED** |
| **2** | Labels strictly from `human_task_protocol` (never `RuleBasedIntentClassifier`) | `0` qualifying sessions | **BLOCKED** |
| **3** | Session-level train / val / test split with zero session overlap | `0` train, `0` test | **BLOCKED** |
| **4** | $\ge 2$ held-out physical test sessions | `0 / 2` sessions | **BLOCKED** |
| **5** | All 3 intent states (`STATIONARY`, `MOVING`, `GESTURE_TRANSITION`) in train & test | `{STATIONARY: 0, MOVING: 0, GESTURE_TRANSITION: 0}` | **BLOCKED** |
| **6** | Pure NumPy runtime inference (`NumpyLogisticIntentClassifier`) | Implemented (`aircontrol/intent/learned.py`) | **PASS** |
| **7** | Per-frame inference latency $< 0.20\text{ ms}$ | `0.036 ms` (`< 0.20 ms`) | **PASS** |
| **8** | Outperforms `RuleBasedIntentClassifier` Macro-F1 on held-out physical test set | `NOT_EVALUATED_DATA_GATE_BLOCKED` | **BLOCKED** |

---

## 13. Full Test Suite Execution Evidence (Milestone 4.1 Item 8)

All three test suites and strict replay checks were executed and verified:

| Suite Name | Exact Command Executed | Passed | Skipped / Deselected | Duration | Exit Code |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Default Suite** | `.\.venv\Scripts\python.exe -m pytest -v` | **`147 passed`** | `6 deselected` (`3` `windows_live`, `3` `hardware`) | `41.69s` | **`0`** |
| **Windows-Live Suite** | `.\.venv\Scripts\python.exe -m pytest -o addopts="" --run-windows-live -v` | **`150 passed`** | `3 skipped` (`3` `hardware` tests in `test_device_refresh.py` & `test_milestone4_evaluation.py`) | `44.03s` | **`0`** |
| **Hardware Suite** | `.\.venv\Scripts\python.exe -m pytest -o addopts="" --run-hardware -v` | **`150 passed`** | `3 skipped` (`3` `windows_live` tests in `test_windows_live.py`) | `57.40s` | **`0`** |
| **Strict Same-Preset Replay** | `.\.venv\Scripts\python.exe -m scripts.replay_session <file> --strict` (all 5 Schema 3.0 sessions) | **`5 / 5 passed`** | `0` (`100.0%` gesture & cursor match on all 5 sessions) | `6.10s` | **`0`** |

---

## 14. Remaining Limitations & Next Action Required

1. **Physical Human-Task Recordings Pending (`0 / 8` Recorded):** Quantitative physical Fitts' Law throughput, completion rate, missed clicks, overshoot, `HOLD_STILL` stationary jitter, and distractor false-activation comparisons across `m3_pinch_aware`, `m4_rule_intent`, `m4_dwell`, and `m4_full` remain **`PENDING`** until the human operator executes the PowerShell commands in Section 11.B.
2. **Manual Interactive Preview/Mock Verification Pending:** While live webcam frame capture and mock-backend HUD/safety behavior are verified by automated tests across all 4 presets, human-perceived interactive behavior in `--mock-backend` mode (Section 8.B) remains **`PENDING`** manual operator sign-off.
3. **Hardware Webcam Cadence (`14–16 FPS` in Indoor Lighting):** As diagnosed in Milestone 2.1.2 and 3.1, the integrated webcam delivers `~14–16 FPS` under indoor auto-exposure (`~64–71 ms` capture interval), which bounds end-to-end physical responsiveness regardless of sub-millisecond software filter/intent/dwell processing.

---

## 15. Readiness Verdict

**Verdict: `NOT YET ACCEPTED` (Awaiting Human-Operated Physical Sessions A & B)**
- All software engineering, concurrency safety hardening (`_safety_epoch` + `_commit_lock`), deterministic replay (`100.0%` match), JSONL schema validation, and paired-uncertainty evaluation pipelines are complete and passing (`153` total tests, `0` failures).
- **Development is paused here as instructed.** Once you record the preview/mock check and the 8 physical sessions (`Session A` and `Session B` across the 4 presets) using the PowerShell commands in Sections 8.B and 11.B, re-run `.\.venv\Scripts\python.exe -m scripts.evaluate_milestone4` to populate the physical evaluation tables and complete Milestone 4 acceptance.
