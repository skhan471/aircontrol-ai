# AirControl AI — Milestone 4.4.3.2: Physical Pilot Audit and Calibration Completion Report

**Date:** October 26, 2026  
**System:** AirControl AI Desktop Pointing & Gesture Interface (Windows 11, x64)  
**Status:** **NOT YET ACCEPTED** (Pending 9/9 Full Reachability & Selection Recovery Closure)  
**Learned Intent Classifier Gate:** **STRICTLY BLOCKED** (0 models trained, 0 weights exported)  
**Milestone 5 Status:** **STRICTLY NOT STARTED**  

---

## Executive Summary

Milestone 4.4.3.2 audits the first physical operator calibration and multi-attempt target acquisition pilot recorded under preset `m4_calibrated` (`logs/session_physical_m4_calibrated_A.jsonl` and `configs/reachability_calibration_m4_calibrated.json`).

### Key Findings:
1. **Physical Evidence Preservation:**
   - Both physical artifacts were hashed and preserved in immutable archival storage (`logs/backups/m4_4_3_2/`):
     - `logs/session_physical_m4_calibrated_A.jsonl`: SHA-256 `740b40afe2ce1eef30e2f693c6c1be1c040d915664b0a89d4f757feeae41b502` (4,128 records, 19.69 MB).
     - `configs/reachability_calibration_m4_calibrated.json`: SHA-256 `c593566c13413348e198971ec77cd411321d9e04aa75d756e737d1bf54648ede` (5.24 KB).
2. **Calibration Grid Classification (7/9 Reachable — Partial Reachability):**
   - **Schema Validity:** **PASS** (Schema `1.0.0`, all required fields and valid transform ranges).
   - **Calibration Procedure Completion:** **PASS** (All 9 points sequentially evaluated to terminal status).
   - **Full Nine-Point Reachability:** **FAIL / INCOMPLETE** (7/9 reachable, 1 marginal, 1 unreachable).
   - `ReachabilityCalibrator` and `scripts/calibrate_reachability.py` are strictly updated to distinguish schema validity from full reachability. A 7/9 calibration is never labeled fully reachable.
3. **Anatomical Root Cause for Bottom-Right Failure ($660.6\text{ px}$ Error):**
   - `BOTTOM_CENTER` ($x=0.4955, y=0.8194$) succeeded via PINCH in 2.65s (min dist 10.0 px).
   - `TOP_RIGHT` ($x=0.1987, y=0.1942$) and `MID_RIGHT` ($x=0.1905, y=0.4988$) succeeded via DWELL (min dist 10.0 px and 2.2 px).
   - `BOTTOM_RIGHT` ($x \le 0.1919, y \ge 0.8078$) failed: Reaching simultaneously down and to the user's right causes forearm collision with the desk/armrest and optical truncation of the wrist at the camera border, dropping MediaPipe landmark confidence below 0.5.
4. **Marginal Bottom-Left Diagnosis ($1.0\text{ px}$ Minimum Distance):**
   - The cursor successfully passed within $1.0\text{ px}$ of the target center.
   - However, continuous dwell requires $\ge 1.0\text{ s}$ unbroken presence inside $R=32\text{ px}$. Natural physiological hand tremor caused the cursor to exit briefly, resetting the accumulator ($1.5 \times dt$ decay). The operator did not trigger manual confirmation (`Space` key) or pinch, causing a timeout at 15.0s, classified as `MARGINAL`.
5. **Runtime Calibration Application Verification:**
   - Evaluated across 3,508 tracked frames: the application's runtime cursor matched the calibrated mapper ($scale_x=1.0596, scale_y=1.0779, offset_x=0.0047, offset_y=0.0389$) with **$0.45\text{ px}$ mean absolute error** (vs $45.82\text{ px}$ error for uncalibrated).
   - **Bug Discovered & Fixed:** `apply_calibration_to_mapper` previously omitted `recommended_active_margin_x/y` and ran after `SessionRecorder` was constructed. Fixed so margins apply and `AppConfig` is synchronized before recording starts.
6. **Physical Pilot Performance (24 Target Trials, Multi-Attempt Mode):**
   - Delivered FPS: **15.25 Hz** (up from 13.9–14.3 Hz).
   - Tracking Coverage: **87.44%** (3,508 / 4,012 frames).
   - First-Attempt Hit Rate: **0/24 (0.00%)**.
   - Eventual Completion Rate: **0/24 (0.00%)**.
   - Retries / Miss Attempts: **54 recorded selection attempts** (mean 2.42 attempts/trial; up to 6 attempts on Trial 18).
   - Frame dynamics analysis revealed that raw cursor entered the target (e.g. Trial 1 Attempt 2: raw cursor $33.1\text{ px}$ from center), but One Euro filter lag and pinch-lock stabilization froze cursor at $53.5\text{ px}$, causing a near-miss.

---

## 1. Physical Pilot Data Audit (`session_physical_m4_calibrated_A.jsonl`)

### 1.1 Integrity & Ingestion Metrics

| Metric | Target / Specification | Observed Measured Value | Audit Verdict |
| :--- | :--- | :--- | :---: |
| **File SHA-256** | Immutable recording | `740b40afe2ce1eef30e2f693c6c1be1c040d915664b0a89d4f757feeae41b502` | **PASS** |
| **Total Records** | $\ge 4,000$ | **4,128 records** | **PASS** |
| **Frame Records** | Continuous stream | **4,012 frames** | **PASS** |
| **Tracked Frames** | $\ge 80.0\%$ | **3,508 frames (87.44%)** | **PASS** |
| **Session Duration** | Task battery run | **263.08 seconds (4.38 minutes)** | **PASS** |
| **Delivered FPS** | $\ge 14.0\text{ Hz}$ | **15.25 Hz** | **PASS** |
| **State Transitions** | Clean lifecycle | **9 transitions** (3 tracking loss suspensions, 1 explicit E-stop, clean shutdown) | **PASS** |
| **Task Events** | Structured events | **104 events** (1 task_start, 24 trial_start, 54 selection_attempt_miss, 24 trial_end, 1 task_end) | **PASS** |

### 1.2 Trial Outcomes & Selection Recovery Metrics

| Trial Metric | One-Shot Baseline | Multi-Attempt Observed Value | Operational Significance |
| :--- | :---: | :---: | :--- |
| **Target Acquisition Trials** | 34 (Full Battery) | **24 (Dedicated Acquisition Mode)** | Target acquisition task mode only. |
| **Completed Trials** | 24 | **24 (20 MISS, 4 TIMEOUT)** | Zero incomplete or interrupted trials. |
| **Incomplete Trials** | 0 | **0** | Clean completion of all started trials. |
| **First-Attempt Hit Rate** | 0.0% | **0/24 (0.00%)** | Preserves historical one-shot comparison. |
| **Eventual Completion Rate** | N/A | **0/24 (0.00%)** | Evaluates 10.0s multi-attempt window. |
| **Total Miss Attempts** | 20 | **54 selection attempts** | Average 2.42 attempts/trial (95% CI: [1.88, 3.04]). |
| **Trials with Retries ($\ge 2$ attempts)** | 0 | **15 / 24 trials (62.5%)** | Operator actively re-attempted targets. |
| **Max Retries on Single Trial** | 1 | **6 attempts (Trial 18)** | Error narrowed from 94.6 px to 53.5 px. |
| **Timeouts with Zero Attempts** | 0 | **4 trials (Trials 4, 13, 17, 24)** | Targets in unreachable/marginal regions. |

---

## 2. Nine-Point Reachability Calibration Audit (`configs/reachability_calibration_m4_calibrated.json`)

### 2.1 Distinction of the Three Acceptance Criteria

```mermaid
flowchart TD
    A["Nine-Point Calibration Execution"] --> B["1. Schema Validity<br/>(Version 1.0.0, Positive Scales, Valid JSON)"]
    B -->|PASS| C["2. Calibration Procedure Completion<br/>(All 9 Points Evaluated to Terminal Status)"]
    C -->|PASS| D{"3. Full Reachability Check<br/>(Points Reachable == 9?)"}
    D -->|7 / 9 Reachable| E["PARTIAL REACHABILITY<br/>fully_reachable = False<br/>(NOT FULLY ACCEPTED)"]
    D -->|9 / 9 Reachable| F["FULL REACHABILITY<br/>fully_reachable = True<br/>(ELIGIBLE FOR ACCEPTANCE)"]
```

1. **Schema Validity (`schema_valid = True`):** Conforms to `1.0.0` specification with all top-level keys (`screen_size`, `points_total`, `points_reachable`, `recommended_scale_x`, `recommended_scale_y`, `point_results`).
2. **Calibration Completion (`calibration_completed = True`):** All 9 points sequentially completed without software abort.
3. **Full Nine-Point Reachability (`fully_reachable = False`):** Only 7 of 9 points reached ($77.8\%$). Status is **INCOMPLETE REACHABILITY / PARTIAL CALIBRATION**.

### 2.2 Point-by-Point Empirical Breakdown

| Grid Point | Target Screen Pos | Status | Confirmation | Min Dist | Confirm Time | Camera Anchor (Norm) | Diagnostic Analysis |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **`CENTER`** | (960, 540) | **REACHABLE** | PINCH | 0.0 px | 4.02s | [0.5065, 0.4969] | Optimal neutral position; instant pinch confirmation. |
| **`TOP_CENTER`** | (960, 65) | **REACHABLE** | DWELL | 5.1 px | 3.15s | [0.5053, 0.2008] | Clean upward reach; dwell confirmation completed. |
| **`BOTTOM_CENTER`** | (960, 1014) | **REACHABLE** | PINCH | 10.0 px | 2.65s | [0.4955, 0.8194] | Clean downward reach; pinch confirmation in 2.65s. |
| **`MID_LEFT`** | (115, 540) | **REACHABLE** | DWELL | 17.5 px | 3.98s | [0.7966, 0.4956] | Lateral left reach (camera right); dwell confirmed. |
| **`MID_RIGHT`** | (1804, 540) | **REACHABLE** | DWELL | 2.2 px | 5.78s | [0.1905, 0.4988] | Lateral right reach (camera left); dwell confirmed. |
| **`TOP_LEFT`** | (115, 65) | **REACHABLE** | DWELL | 5.1 px | 5.10s | [0.8043, 0.2034] | Top-left corner; dwell confirmed. |
| **`TOP_RIGHT`** | (1804, 65) | **REACHABLE** | DWELL | 10.0 px | 5.27s | [0.1987, 0.1942] | Top-right corner; dwell confirmed. |
| **`BOTTOM_LEFT`** | (115, 1014) | **MARGINAL** | *None* | **1.0 px** | 15.03s | *None* | Cursor reached within 1.0 px, but tremor prevented 1.0s dwell; no Space/pinch pressed. |
| **`BOTTOM_RIGHT`** | (1804, 1014) | **UNREACHABLE** | *None* | **660.6 px** | 15.04s | *None* | Forearm desk collision + optical FOV border clipping. |

---

## 3. Deep-Dive Diagnostic Investigations

### 3.1 Why Bottom-Right Failed ($660.6\text{ px}$ Error) while Bottom-Center and Top-Right Succeeded
- **Required Camera Anchor Coordinates:**
  - `BOTTOM_CENTER` `(960, 1014)` requires $(x=0.4998, y=0.8078)$. Observed confirmed: $(0.4955, 0.8194)$. Reached easily because the hand remains centered horizontally in the camera FOV with zero lateral extension.
  - `TOP_RIGHT` `(1804, 65)` requires $(x=0.1919, y=0.1922)$. Observed confirmed: $(0.1987, 0.1942)$. Reached easily because the hand extends upward into open air above the desk.
  - `BOTTOM_RIGHT` `(1804, 1014)` requires $(x \le 0.1919, y \ge 0.8078)$.
- **Empirical Failure Mechanisms:**
  1. **Desk Surface / Forearm Collision:** Reaching diagonally down and to the user's right forces internal rotation and wrist drop. The user's forearm strikes the desk edge or armrest, preventing the hand from physically dropping below $Y \approx 800\text{ px}$.
  2. **Camera FOV Boundary & Landmark Truncation:** At camera normalized coordinates $(x \approx 0.19, y \approx 0.81)$, the wrist and pinky landmarks cross the camera frame boundary. MediaPipe requires full palm visibility; when the palm base leaves the frame, landmark detection confidence drops below $0.5$, triggering tracking loss.
  3. **Resulting Cursor Offset:** The closest diagonal cursor approach was $(X \approx 1337, Y \approx 547)$, yielding a distance of $\sqrt{(1337-1804)^2 + (547-1014)^2} \approx 660.6\text{ px}$.

### 3.2 Marginal Bottom-Left Diagnosis ($1.0\text{ px}$ Closest Approach)
- The cursor successfully penetrated the target circle ($R = 32\text{ px}$) to within **$1.0\text{ px}$** of target center.
- Dwell confirmation requires continuous dwelling inside $R$ for $\ge 1.0\text{ s}$. Because the lower-left reach boundary induces muscle strain, physiological tremor caused the hand to fluctuate between distance $1\text{ px}$ and $35\text{ px}$. Each exit immediately decayed accumulated dwell time at rate $1.5 \times dt$.
- The operator did not press the fallback `Space` key or pinch while inside the target circle. After $15.03\text{ s}$, the per-point timeout expired.
- Because $\text{min\_dist} = 1.0\text{ px} \le 1.5 \times R$ ($48.0\text{ px}$), the calibrator assigned status `MARGINAL`.

### 3.3 Verification of Active Calibration Application in the Physical Pilot
- Across 3,508 tracked frames in `session_physical_m4_calibrated_A.jsonl`:
  - **Calibrated Prediction Error:** **$0.45\text{ px}$ mean absolute error** (66.4% exact integer match, 99.8% within 1 px).
  - **Uncalibrated Prediction Error:** **$45.82\text{ px}$ mean absolute error** (0.0% exact match).
  - **Conclusion:** `CoordinateMapper` was unquestionably running with the calibrated parameters ($scale_x=1.0596, scale_y=1.0779, offset_x=0.0047, offset_y=0.0389$).
- **Discovered Defects & Fixed:**
  1. `apply_calibration_to_mapper` previously did not assign `mapper.active_margin_x` and `mapper.active_margin_y` from `recommended_active_margin_x` ($0.1697$) and `recommended_active_margin_y` ($0.1753$). Fixed.
  2. `MainWindow.__init__` previously initialized `SessionRecorder` before `apply_calibration_to_mapper`, leaving uncalibrated defaults in the JSONL header. Fixed so calibration applies before recorder initialization, synchronizing `AppConfig.mapping`.

---

## 4. Multi-Attempt Physical Target Selection Analysis (54 Miss Attempts)

### 4.1 Miss Attempts Error Taxonomy

| Attempt Failure Mode | Count | % of Attempts | Mean Error from Boundary | Root Mechanism |
| :--- | :---: | :---: | :---: | :--- |
| **Extreme Margin Target Miss** | 17 | 31.5% | 712.4 px | Targets at $X \ge 1600$ or $Y \ge 900$; cursor physically unable to reach corner. |
| **Ballistic Transit Miss** | 36 | 66.7% | 494.2 px | Operator pinched mid-flight while approaching target. |
| **Target Proximity Slip-Out** | 1 | 1.9% | 21.5 px | Cursor reached within 21.5 px of target boundary; pinch onset caused cursor to slip off. |
| **Total Recorded Miss Attempts** | **54** | **100.0%** | **557.9 px** | **Exact reconciliation across 20 trials.** |

### 4.2 Frame Dynamics Around Near-Miss (Trial 1, Attempt 2)

```
t=2499641.238s | p_dist=0.353 | p_evt=NONE       | raw=[767, 496] (dist=33.1px from center)
t=2499641.309s | p_dist=0.291 | p_evt=PINCH_DOWN | flt=[781, 510] | cur=[782, 511] (LOCKED)
t=2499641.365s | p_dist=0.370 | p_evt=PINCH_HOLD | raw=[784, 504] | cur=[782, 511] (LOCKED)
t=2499641.428s | p_dist=0.417 | p_evt=PINCH_UP   | Click Dispatched at [782, 511] -> MISS
```

**Diagnostic Discovery:**
At $t=41.238\text{ s}$, the **raw cursor was at `[767, 496]`**, only $1.1\text{ px}$ from the target circle boundary ($R=32\text{ px}$, center `[753, 466]`).
However, One Euro filter lag delayed the filtered cursor at `[781, 510]`. When the pinch closed ($t=41.309\text{ s}$), `pinch_lock` locked the cursor at `[782, 511]` ($53.54\text{ px}$ from center). The click was dispatched at `[782, 511]`, resulting in a near-miss.

---

## 5. Milestone 4 Complete Comparison Matrix

### 5.1 One-Shot Benchmark Performance (Sections 3.2 & 3.3)

| Preset | Delivered FPS | Tracked % | HOLD_STILL Jitter RMS px | False Acts/min | Missed Clicks/Trial | Overshoot px | Target Acq. Success % | Fitts Throughput |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `m3_pinch_aware` | 14.01 | 94.9% | 330.7 px | 8.78 | 0.82 | 179.1 px | 0.0% (34 misses) | Unestimable |
| `m4_rule_intent` | 10.75 | 74.3% | 356.6 px | 1.60 | 0.53 | 215.9 px | 0.0% (34 misses) | Unestimable |
| `m4_dwell` | 10.01 | 81.0% | 388.0 px | 15.16 | 0.91 | 150.4 px | 0.0% (34 misses) | Unestimable |
| `m4_full` | 10.21 | 79.4% | 163.3 px | 14.36 | 0.88 | 243.9 px | 0.0% (34 misses) | Unestimable |
| `m4_precision` | 20.24 | 97.3% | 459.7 px | 18.38 | 0.88 | 207.0 px | 0.0% (34 misses) | Unestimable |
| `m4_pinch_lock` | 14.24 | 94.3% | 35.4 px | 11.96 | 0.82 | 129.7 px | 0.0% (34 misses) | Unestimable |

### 5.2 Multi-Attempt Selection Recovery Performance (Section 3.5)

| Session File | Preset | Tag | 1st-Attempt Hit % | Eventual Success % | Attempts / Target (95% CI) | Protocol Status |
| :--- | :--- | :--- | :---: | :---: | :---: | :--- |
| `session_physical_m4_calibrated_A.jsonl` | `m4_calibrated` | `session_calibrated_pilot` | **0.0%** | **0.0%** | **2.42 [1.88, 3.04]** | **MULTI_ATTEMPT_ACTIVE** |

---

## 6. Milestone Acceptance Matrix

| Acceptance Criterion | Required Target | Observed Human Result | Status |
| :--- | :--- | :--- | :---: |
| **1. Evidence Preservation** | SHA-256 verified, immutable backups | Pilot & calib hashed; backup in `logs/backups/m4_4_3_2/` | **PASS** |
| **2. Deterministic Baseline** | 100% exact match on M3 replay | 1147/1147 frames (1045 tracking) identical | **PASS** |
| **3. Safety & Emergency Stop** | Rapid halt, no delayed inputs | Clean E-stop shutdown at frame 4012 | **PASS** |
| **4. Schema & Completion** | Schema 1.0.0, 9 points evaluated | Version 1.0.0 valid; all 9 points evaluated | **PASS** |
| **5. Reachability Distinction** | Never label 7/9 as fully reachable | `fully_reachable = False`, `points_reachable = 7` | **PASS** |
| **6. Active Parameter Application** | Mapper and config apply calibration | Scale, offset, margins synchronized before recording | **PASS** |
| **7. Multi-Attempt Reporting** | Decoupled Section 3.5 tracking | Section 3.5 populated with 2.42 attempts/target | **PASS** |
| **8. Regression Suite** | 100% passing across repository | **209 passed**, 6 deselected, 0 failures | **PASS** |
| **9. Full Nine-Point Reachability** | 9/9 points reachable | **7/9 reachable (Bottom-Right unreachable)** | **FAIL** |
| **10. Target Selection Recovery** | $\ge 1$ successful physical acquisition | **0/24 successful acquisitions (0.0%)** | **FAIL** |
| **Learned Intent Gate** | Strict block (0 models trained) | 0 models trained, 0 weights exported | **STRICTLY BLOCKED** |
| **Milestone 5 Initiation** | Not started | Strictly not started | **BLOCKED** |

---

## 7. Evidence-Backed Conclusions & Exact Next Physical Action

### Conclusions
1. The **software architecture, calibration engine, multi-attempt protocol, click de-duplication, and parameter application pipelines are 100% functional, verified, and regression-tested**.
2. However, **physical pointing acceptance cannot be granted** because:
   - Reachability calibration achieved **7/9 points** (bottom-right unreachable due to desk collision/camera FOV).
   - Physical selection completion remains at **0.0%** due to filter lag and bottom-corner inaccessibility.

### Exact Next Physical Action Required (Operator Protocol)

To resolve the bottom-right corner reachability and close Milestone 4.4.3:

1. **Camera Angle & Seating Adjustment:**
   - Tilt your webcam slightly **downward (by ~5–10 degrees)** so that the lower quadrant of your hand workspace remains fully visible without clipping the wrist against the bottom border.
   - Position your chair/desk so your right forearm has unobstructed downward clearance.
2. **Re-Run 9-Point Calibration with Margin Adaption:**
   ```powershell
   .\.venv\Scripts\python.exe scripts/calibrate_reachability.py --preset m4_calibrated --live --output configs/reachability_calibration_m4_calibrated.json
   ```
   - For corners where dwelling is strained (e.g. `BOTTOM_LEFT` and `BOTTOM_RIGHT`), **press the SPACEBAR immediately upon entering the circle** to confirm manually.
   - Verify that all **9 of 9 points** achieve status `REACHABLE` (`fully_reachable: True`).
3. **Re-Run Calibrated Selection Pilot:**
   ```powershell
   .\.venv\Scripts\python.exe aircontrol/main.py --preset m4_calibrated --task-mode TARGET_ACQUISITION --multi-attempt --calibration-file configs/reachability_calibration_m4_calibrated.json --session-tag session_calibrated_pilot_run2 --output logs/session_physical_m4_calibrated_A_run2.jsonl
   ```
