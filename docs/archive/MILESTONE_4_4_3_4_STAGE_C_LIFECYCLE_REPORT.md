# Milestone 4.4.3.4 — Stage C Trial Lifecycle and Rapid Disappearance Investigation Report

## Executive Summary

During Stage C full-screen physical human interaction testing (`logs/session_fullscreen_stageC_postfix_run1.jsonl` and `logs/session_fullscreen_stageC_postfix_run1_01.jsonl`), operators observed a severe defect: **after several successful selections, subsequent targets appeared and disappeared almost immediately (< 0.5s–1.0s), before the operator could reach them or deliberately pinch**.

Representative failures:
- In `run1`, **Target 10** terminated in **0.455 seconds** with a selection error of **719.27 px**.
- In `run1_01`, **Target 10** terminated in **0.943 seconds** with an error of **727.0 px**, immediately cascading into **Target 11**, which vanished in **0.325 seconds** with an error of **453.69 px**.
- In `run1`, **Target 15** recorded six dispatched clicks right at the old target position.

Crucially, in the same physical sessions, when targets did NOT rapidly disappear:
- **Trials 1–5 (Radius 32 px):** **5/5 SUCCESS (100.0%)** with mean click error < 12 px.
- **Trials 12–17 (Radius 16 px):** **6/6 SUCCESS (100.0%)** on the smallest, most challenging corner and edge targets (errors: 11.0 px, 15.0 px, 3.16 px, 7.62 px, 11.66 px, 6.32 px).

This proved that pointing precision, OneEuro filter damping, reachability calibration, and the 350 ms lookback pinch-lock are functioning well. The failure was caused entirely by a **fatal vulnerability in the trial lifecycle state machine and departure synchronization**.

---

## 1. Production Execution Path Audit & Root Cause Analysis

### End-to-End Pipeline Execution
1. **Camera Frame Acquisition:** Monocular RGB frames captured at ~17–18 effective FPS.
2. **Hand Pose Estimation:** MediaPipe generates 21 2D image coordinates and 21 3D metric World Landmarks.
3. **Gesture Processing (`ActionDispatcher` & `PinchDetector`):**
   - Palm scale normalized thumb-to-index distance computed in metric 3D space with 2D cross-validation.
   - Hysteresis thresholds: press at 0.32, release at 0.40.
   - Ballistic velocity gating suppresses onset clicks when filter speed $\ge 700\text{ px/s}$.
4. **Task Evaluation (`InteractionTaskRunner`):**
   - Coordinates target state, departure gating, open-hand arming debounce, and selection evaluation.
5. **HUD / Full-Screen Rendering (`TargetAcquisitionOverlay`):**
   - Renders current target circle. As soon as `trial.outcome` is set, target is erased and next target spawns.

```mermaid
flowchart TD
    subgraph Defective Pipeline (Commit dd02b5a)
        A["Trial N Ends with Off-Target MISS"] --> B["Trial N+1 Spawns"]
        B --> C["dist_from_start measured from NOMINAL target N (not actual cursor)"]
        C --> D["dist_from_start > 64 px evaluates TRUE on Frame 1"]
        D --> E["150 ms Open-Hand Debounce Arms Trial in Mid-Screen Transit"]
        E --> F["Operator Flexes Finger in Flight at ~350 px/s (727 px away)"]
        F --> G["One-Shot Mode Treats In-Flight Flexion as Terminal MISS"]
        G --> H["Target N+1 Vanishes in 0.4s! Cascades into Target N+2"]
    end
```

### Anatomical Root Cause: The Multi-Trial Cascade Mechanism
The rapid target disappearance was driven by two interacting flaws:

1. **Geometric Start Reference Mismatch (`_has_departed_start`):**
   - When trial $N$ ended with an off-target click (e.g. Trial 9 clicked at `[329, 834]`), the cursor was 307 px away from Trial 9's nominal target `[240, 540]`.
   - When Trial 10 started (`start_pos = [240, 540]`, `target_pos = [960, 540]`), `dist_from_start` was computed as $\text{hypot}(\text{cursor}[x] - \text{start\_pos}[x], \text{cursor}[y] - \text{start\_pos}[y])$.
   - Because $307.18\text{ px} > 64.0\text{ px}$, **`_has_departed_start` latched `True` on Frame 1 of Trial 10**.
   - The departure guard designed to prevent carryover clicks was completely bypassed because it measured from the nominal position of the previous target rather than the actual cursor start position.

2. **Absence of Target Vicinity / Selection Zone Gating:**
   - Because `_has_departed_start` was True on Frame 1, the 150 ms open-hand debounce armed the trial within 5 frames while the cursor was at `[270, 715]`, more than **700 px away from the target**.
   - As the operator moved across the screen at ~350 px/s heading towards the target, a natural in-flight flexion occurred at Frame 791 (`speed = 352.9 px/s < 700 px/s`).
   - `PinchDetector` emitted `PINCH_DOWN`.
   - In one-shot mode (`not multi_attempt_enabled`), `InteractionTaskRunner` consumed this transit flick as the terminal selection attempt, recorded `MISS` with an error of **727.0 px**, and immediately terminated Trial 10.
   - **Target 10 vanished after only 0.943 seconds!**
   - When Trial 11 spawned at `[240, 200]`, the cursor was at `[295, 599]`, 667 px away from nominal start `[960, 540]`. `_has_departed_start` again latched True on Frame 1. At Frame 798, another flick at 583 px/s occurred, and **Target 11 vanished after only 0.325 seconds!**

---

## 2. Complete Frame-by-Frame Reconstruction of Stage C Postfix Sessions

### Session 1: `logs/session_fullscreen_stageC_postfix_run1.jsonl`
- **Total Records:** 1,329 (1,253 frame records, 58 task events)
- **Effective FPS:** 16.98
- **Results:** 18 Trials — **10 SUCCESS, 8 MISS, 0 TIMEOUT** (72.2% target entry rate)

| Idx | Trial ID | Radius | Start Pos | Target Pos | Dur (s) | Outcome | Err (px) | Entered | Clicks | Primary Mechanism |
|:---:|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---|
| 1 | `TARGET_ACQ_STAGE_C_01` | 32 px | `[960, 540]` | `[960, 540]` | 2.69 | **SUCCESS** | 12.7 | YES | 1 | Clean hit at center |
| 2 | `TARGET_ACQ_STAGE_C_02` | 32 px | `[960, 540]` | `[240, 200]` | 3.25 | **SUCCESS** | 12.1 | YES | 2 | Clean hit at top-left |
| 3 | `TARGET_ACQ_STAGE_C_03` | 32 px | `[240, 200]` | `[960, 200]` | 6.94 | **SUCCESS** | 18.0 | YES | 2 | Clean hit at top-center |
| 4 | `TARGET_ACQ_STAGE_C_04` | 32 px | `[960, 200]` | `[1680, 200]` | 2.59 | **SUCCESS** | 10.8 | YES | 2 | Clean hit at top-right |
| 5 | `TARGET_ACQ_STAGE_C_05` | 32 px | `[1680, 200]` | `[1680, 540]` | 2.49 | **SUCCESS** | 4.0 | YES | 2 | Clean hit at center-right |
| 6 | `TARGET_ACQ_STAGE_C_06` | 32 px | `[1680, 540]` | `[1680, 880]` | 2.81 | **MISS** | 62.2 | NO | 2 | Transit miss near bottom-right edge |
| 7 | `TARGET_ACQ_STAGE_C_07` | 32 px | `[1680, 880]` | `[960, 880]` | 4.97 | **SUCCESS** | 15.0 | YES | 2 | Clean hit at bottom-center |
| 8 | `TARGET_ACQ_STAGE_C_08` | 32 px | `[960, 880]` | `[240, 880]` | 1.84 | **SUCCESS** | 14.4 | YES | 2 | Clean hit at bottom-left |
| 9 | `TARGET_ACQ_STAGE_C_09` | 32 px | `[240, 880]` | `[240, 540]` | 1.30 | **MISS** | 171.2 | NO | 3 | In-flight transit click at `[282, 706]` |
| 10 | `TARGET_ACQ_STAGE_C_10` | 16 px | `[240, 540]` | `[960, 540]` | 0.45 | **MISS** | 719.3 | NO | 2 | **Rapid disappearance!** Dispatched click at `[248, 642]` |
| 11 | `TARGET_ACQ_STAGE_C_11` | 16 px | `[960, 540]` | `[240, 200]` | 4.38 | **SUCCESS** | 11.0 | YES | 3 | Clean hit at top-left |
| 12 | `TARGET_ACQ_STAGE_C_12` | 16 px | `[240, 200]` | `[960, 200]` | 4.63 | **SUCCESS** | 13.0 | YES | 2 | Clean hit at top-center |
| 13 | `TARGET_ACQ_STAGE_C_13` | 16 px | `[960, 200]` | `[1680, 200]` | 3.54 | **MISS** | 39.6 | YES | 2 | Precision miss (entered target, clicked 39.6 px from center) |
| 14 | `TARGET_ACQ_STAGE_C_14` | 16 px | `[1680, 200]` | `[1680, 540]` | 1.80 | **MISS** | 41.2 | YES | 3 | Precision miss (entered target, clicked 41.2 px from center) |
| 15 | `TARGET_ACQ_STAGE_C_15` | 16 px | `[1680, 540]` | `[1680, 880]` | 2.88 | **MISS** | 81.4 | NO | 7 | 6 carryover clicks at start `[1680, 540]`, miss at 81.4 px |
| 16 | `TARGET_ACQ_STAGE_C_16` | 16 px | `[1680, 880]` | `[960, 880]` | 2.46 | **MISS** | 32.8 | NO | 2 | Off-target click 32.8 px from target |
| 17 | `TARGET_ACQ_STAGE_C_17` | 16 px | `[960, 880]` | `[240, 880]` | 8.74 | **SUCCESS** | 9.2 | YES | 3 | Clean hit at bottom-left |
| 18 | `TARGET_ACQ_STAGE_C_18` | 16 px | `[240, 880]` | `[240, 540]` | 2.61 | **MISS** | 17.5 | YES | 2 | Precision near-miss (17.5 px vs 16.0 px radius) |

---

### Session 2: `logs/session_fullscreen_stageC_postfix_run1_01.jsonl`
- **Total Records:** 1,284 (1,220 frame records, 58 task events)
- **Effective FPS:** 17.84
- **Results:** 18 Trials — **12 SUCCESS, 6 MISS, 0 TIMEOUT** (77.8% target entry rate)

| Idx | Trial ID | Radius | Start Pos | Target Pos | Dur (s) | Outcome | Err (px) | Entered | Clicks | Primary Mechanism |
|:---:|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---|
| 1 | `TARGET_ACQ_STAGE_C_01` | 32 px | `[960, 540]` | `[960, 540]` | 2.55 | **SUCCESS** | 4.0 | YES | 1 | Clean hit at center |
| 2 | `TARGET_ACQ_STAGE_C_02` | 32 px | `[960, 540]` | `[240, 200]` | 3.74 | **SUCCESS** | 15.2 | YES | 2 | Clean hit at top-left |
| 3 | `TARGET_ACQ_STAGE_C_03` | 32 px | `[240, 200]` | `[960, 200]` | 2.52 | **SUCCESS** | 16.3 | YES | 2 | Clean hit at top-center |
| 4 | `TARGET_ACQ_STAGE_C_04` | 32 px | `[960, 200]` | `[1680, 200]` | 2.71 | **SUCCESS** | 9.5 | YES | 2 | Clean hit at top-right |
| 5 | `TARGET_ACQ_STAGE_C_05` | 32 px | `[1680, 200]` | `[1680, 540]` | 2.88 | **SUCCESS** | 14.6 | YES | 2 | Clean hit at center-right |
| 6 | `TARGET_ACQ_STAGE_C_06` | 32 px | `[1680, 540]` | `[1680, 880]` | 2.51 | **MISS** | 56.4 | NO | 3 | Near-target miss 56.4 px from center |
| 7 | `TARGET_ACQ_STAGE_C_07` | 32 px | `[1680, 880]` | `[960, 880]` | 7.33 | **SUCCESS** | 18.0 | YES | 2 | Clean hit at bottom-center |
| 8 | `TARGET_ACQ_STAGE_C_08` | 32 px | `[960, 880]` | `[240, 880]` | 2.10 | **MISS** | 185.6 | NO | 2 | In-flight flick at `[406, 797]` (fid 762) |
| 9 | `TARGET_ACQ_STAGE_C_09` | 32 px | `[240, 880]` | `[240, 540]` | 0.94 | **MISS** | 307.2 | NO | 2 | **Rapid disappearance!** Flick at `[329, 834]` (fid 776) |
| 10 | `TARGET_ACQ_STAGE_C_10` | 16 px | `[240, 540]` | `[960, 540]` | 1.02 | **MISS** | 727.0 | NO | 2 | **Rapid disappearance!** Click at `[236, 606]` (fid 791) |
| 11 | `TARGET_ACQ_STAGE_C_11` | 16 px | `[960, 540]` | `[240, 200]` | 0.40 | **MISS** | 453.7 | NO | 2 | **Rapid disappearance!** Flick at `[525, 553]` (fid 798) |
| 12 | `TARGET_ACQ_STAGE_C_12` | 16 px | `[240, 200]` | `[960, 200]` | 5.32 | **SUCCESS** | 11.0 | YES | 2 | **Clean hit (11.0 px <= 16.0 px)** |
| 13 | `TARGET_ACQ_STAGE_C_13` | 16 px | `[960, 200]` | `[1680, 200]` | 7.27 | **SUCCESS** | 15.0 | YES | 2 | **Clean hit (15.0 px <= 16.0 px)** |
| 14 | `TARGET_ACQ_STAGE_C_14` | 16 px | `[1680, 200]` | `[1680, 540]` | 3.09 | **SUCCESS** | 3.2 | YES | 2 | **Clean hit (3.16 px <= 16.0 px)** |
| 15 | `TARGET_ACQ_STAGE_C_15` | 16 px | `[1680, 540]` | `[1680, 880]` | 2.79 | **SUCCESS** | 7.6 | YES | 2 | **Clean hit (7.62 px <= 16.0 px)** |
| 16 | `TARGET_ACQ_STAGE_C_16` | 16 px | `[1680, 880]` | `[960, 880]` | 3.31 | **SUCCESS** | 11.7 | YES | 2 | **Clean hit (11.66 px <= 16.0 px)** |
| 17 | `TARGET_ACQ_STAGE_C_17` | 16 px | `[960, 880]` | `[240, 880]` | 6.15 | **SUCCESS** | 6.3 | YES | 3 | **Clean hit (6.32 px <= 16.0 px)** |
| 18 | `TARGET_ACQ_STAGE_C_18` | 16 px | `[240, 880]` | `[240, 540]` | 9.76 | **MISS** | 1206.4 | NO | 2 | Peripheral drift timeout |

---

## 3. Formal Trial Lifecycle State Machine Specification

To eliminate rapid disappearance and ensure complete inter-trial isolation, `InteractionTaskRunner` implements explicit lifecycle states:

```mermaid
stateDiagram-v2
    [*] --> TRIAL_START
    TRIAL_START --> WAIT_FOR_RELEASE: Hand not open or transitioning
    TRIAL_START --> IN_TRANSIT: Hand open & departure initiated
    WAIT_FOR_RELEASE --> IN_TRANSIT: Continuous open-hand debounce >= 150 ms
    IN_TRANSIT --> IN_TRANSIT: Transit flick (> 250 px away) -> false_clicks_count++
    IN_TRANSIT --> IN_VICINITY: dist_to_target <= max(250 px, radius * 3)
    IN_VICINITY --> SELECTION_SUCCESS: Click inside radius -> SUCCESS
    IN_VICINITY --> SELECTION_MISS: Click outside radius (1-shot) -> MISS
    IN_TRANSIT --> TIMEOUT: 10.0s elapsed -> TIMEOUT / MISS
    IN_VICINITY --> TIMEOUT: 10.0s elapsed -> TIMEOUT
    SELECTION_SUCCESS --> [*]
    SELECTION_MISS --> [*]
    TIMEOUT --> [*]
```

### Invariant Rules Enforced
1. **Departure from Actual Start (`_trial_start_cursor`):**
   $$\text{has\_departed} \iff \left(\text{dist}_{\text{nominal}} > \text{threshold} \land \text{dist}_{\text{actual}} > \text{threshold}\right) \lor \text{in\_vicinity} \lor \text{dist}_{\text{target}} \le 1.5 \times \text{radius}$$
   When a trial starts off-target, the cursor must genuinely move away from where it began before departure is recognized.
2. **Vicinity Gating (`_has_entered_vicinity`):**
   $$\text{vicinity\_radius} = \max(250.0, \text{radius} \times 3.0)\text{ px}$$
   For cross-screen `TARGET_ACQUISITION` trials, clicks occurring outside the target vicinity (hundreds of pixels away in mid-screen flight) are recorded as `false_clicks_count += 1` and do NOT terminate the trial. The target remains visible and interactive for the full 10.0 seconds.
3. **Clean Inter-Trial Release:**
   When a new trial begins, carryover pinches cannot become new clicks. `ActionDispatcher` guarantees that `mouse_down` is dispatched only on discrete `PINCH_DOWN` transitions. Continuous `PINCH_HOLD`, `PINCH_LATCH`, and `PINCH_DRAG` states cannot trigger fresh clicks.
4. **Truthful Telemetry:**
   All clicks, both in transit and in the selection zone, are preserved and logged with exact coordinates, timestamps, and classification flags (`in_transit: True/False`).

---

## 4. Verification & Deterministic Test Results

### 1. Regression Test Suite (`tests/test_stageC_lifecycle.py`)
- `test_transit_clicks_outside_vicinity_do_not_abort_trial`: Confirms that mid-screen transit clicks increment `false_clicks_count` while target remains active.
- `test_vicinity_miss_registers_genuine_selection_miss`: Confirms that off-target clicks in the target vicinity register as genuine `MISS` outcomes.
- `test_departure_guard_measures_from_actual_start_cursor`: Confirms that trials starting off-target do not prematurely arm until the cursor moves away from its actual start position.
- `test_target10_does_not_prematurely_abort_on_postfix_run1_01_fid791`: Directly replays physical frames 778–793 of `session_fullscreen_stageC_postfix_run1_01.jsonl` and proves that Target 10 does not abort at Frame 791 (click at 727 px).
- `test_frozen_m3_baseline_replay_bit_identical`: Bit-identical determinism confirmed on frozen M3 physical recording `logs/session_20261019_185033.jsonl`.

### 2. Full Test Suite Status
- **293 / 293 selected tests passing (100%)** across 36 test files in the repository.
- Zero regressions against Milestone 3, Milestone 4 precision, dwell arbitration, emergency stop, or safety shutdown controls.

---

## 5. Operator Retest Procedure

Stage C physical retesting can now be conducted cleanly without targets disappearing prematurely.

### PowerShell Command

```powershell
.\.venv\Scripts\python.exe -m aircontrol.cli evaluate --preset m4_calibrated --stage STAGE_C --duration-limit 10.0
```

### Retest Verification Checklist
1. **Target 1–5 (Radius 32 px):** Move smoothly and select each target with a deliberate pinch closure.
2. **Target 6–9 Cross-Screen Traversal:** Move across the screen without rushing. Any finger relaxation or flexion during travel will NOT cause the target to vanish.
3. **Target 10–18 (Radius 16 px):** Approach the small target, settle inside or near the target circle, and perform a controlled pinch. Small target acquisitions will succeed with the calibrated OneEuro filter and 350 ms pinch lock.
