# AirControl AI — Milestone 4.3.1 Data Audit & Acceptance Report: Precision Pilot Data Audit, Evaluation Pipeline Repair & Classifier Gate Reconciliation

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 4.3.1 (Precision Pilot Data Audit, Evaluation Pipeline Repair & Gate Reconciliation)  
**Evaluator:** Antigravity Autonomous Pair Programmer  
**Date:** 2026-10-22  
**Status:** **`DATA AUDIT COMPLETE — ACQUISITION RECOVERY UNSOLVED — LEARNED MODEL GATE BLOCKED`**  
*(Evaluation pipeline repair, session discovery mapping, ground-truth provenance filtering, classifier gate reconciliation, safety architecture, and baseline replay determinism: ACCEPTED. Physical target-acquisition precision under touchless human pointing: UNSOLVED (0.0% completion). Learned-intent model training: Strictly BLOCKED by Data Readiness Gate Prerequisite 5. Milestone 5 NOT started.)*

---

## 1. Executive Summary & Verification Verdict

Milestone 4.3.1 conducted an exhaustive audit of the physical `m4_precision` pilot recordings collected under the closed-loop visual feedback and fine-movement damping architecture introduced in Milestone 4.3. The audit evaluated physical target acquisition performance, registered the `m4_precision` preset across the evaluation pipeline, resolved role-based train/test session splitting, traced the provenance of intent ground-truth labels, reconciled the learned intent data readiness gate against heuristic proxy contamination, and verified baseline replay determinism across historical recordings.

### 1.1 Acceptance Dimensions & Verification Matrix

| Dimension | Status | Verification Evidence & Quantitative Findings |
| :--- | :---: | :--- |
| **1. Precision Pilot Audit** | **`AUDITED`** | Both `session_physical_m4_precision_A.jsonl` (3,551 frames, 15.28 FPS) and `B.jsonl` (5,278 frames, 20.24 FPS) verified with strictly monotonic timestamps and complete 39/39 contiguous trial sequences. |
| **2. Target Acquisition Outcome** | **`UNSOLVED`** | Physical target acquisition completion rate remains **0.0%** (0/34 on Session A, 0/34 on Session B). Selections occurred (27 Pinch / 7 Dwell on A; 26 Pinch / 4 Dwell on B), but all selections landed outside target radii (16–48 px). |
| **3. Evaluation Registration** | **`PASS`** | `scripts/evaluate_milestone4.py` discovers and benchmarks all 5 presets (`m3_pinch_aware`, `m4_rule_intent`, `m4_dwell`, `m4_full`, `m4_precision`). Comparison table, JSON metrics, and 5-curve Fitts/acq figures fully updated. |
| **4. Session Split Repair** | **`PASS`** | Replaced alphabetical sorting with explicit metadata/tag partitioning (`session_A` $\to$ train/dev, `session_B` $\to$ held-out test). Excluded 2 incomplete transition recordings (10/39 trials). Exact 5/5 train and 5/5 test split achieved. |
| **5. Ground-Truth Provenance** | **`DISCLOSED`** | Traced `human_intent_label`: physical transitions originated from the heuristic rule-based pinch recognizer during missed clicks. Missed-click heuristic proxies rejected; verified independent human transitions stand at 0 (train) and 4 (test). |
| **6. Classifier Readiness Gate** | **`BLOCKED`** | `scripts.train_intent_model` evaluates 10 qualifying physical sessions. Prerequisite 5 strictly unmet (0 < 10 train transitions; 4 < 10 test transitions). No model trained; zero weights exported; gate status `BLOCKED_DATA_PREREQUISITES`. |
| **7. Baseline Replay Determinism** | **`PASS`** | Frozen `m3_pinch_aware` baseline verified across 5 historical sessions (`185033`, `185305`, `185550`, `190111`, `144134`). 100.0% identical replay match confirmed under matching presets; zero code modifications to M3. |
| **8. Full Test Suite Integrity** | **`PASS`** | Default pytest: **168 passed, 6 deselected** (105.51s). Windows-Live: **171 passed, 3 skipped** (123.50s). Precision suite: **14 passed** (2.08s). Gate suite: **11 passed** (25.96s). Evaluation suite: **7 passed** (78.07s). |

---

## 2. Validation & Audit of Precision Pilot Recordings

Two full physical sessions were recorded using the `m4_precision` preset under the repaired task protocol:

```
Session A: logs/session_physical_m4_precision_A.jsonl (Seed 42, Development Split)
Session B: logs/session_physical_m4_precision_B.jsonl (Seed 43, Held-Out Split)
```

### 2.1 File Integrity & Telemetry Manifest

| Metric / Attribute | `session_physical_m4_precision_A.jsonl` | `session_physical_m4_precision_B.jsonl` |
| :--- | :--- | :--- |
| **Preset Name** | `m4_precision` | `m4_precision` |
| **Session Tag & Role** | `session_A` (`tuning_development`) | `session_B` (`held_out_evaluation`) |
| **Task Seed** | 42 | 43 |
| **Total JSONL Records** | 3,552 (1 header + 3,551 frame records) | 5,279 (1 header + 5,278 frame records) |
| **Tracked Frames** | 2,936 / 3,551 (**82.68%**) | 5,134 / 5,278 (**97.27%**) |
| **Measured Delivered FPS** | **15.28 FPS** (Camera negotiated: 30 FPS) | **20.24 FPS** (Camera negotiated: 30 FPS) |
| **Duration** | 232.42 seconds (3.87 min) | 260.77 seconds (4.35 min) |
| **Timestamp Monotonicity** | **100.0% Monotonic** (0 backwards, 0 duplicate) | **100.0% Monotonic** (0 backwards, 0 duplicate) |
| **Interruption Status** | Clean normal completion; no E-stop; no crashes | Clean normal completion; no E-stop; no crashes |
| **Trial Sequence Contiguity** | **39 / 39 Expected Trials Present in Exact Order** | **39 / 39 Expected Trials Present in Exact Order** |

### 2.2 Trial-by-Trial Outcome Breakdown

Under the repaired protocol, each trial records an explicit terminal outcome (`COMPLETED`, `MISS`, or `TIMEOUT`), along with selection mechanism details:

```mermaid
pie title Session A Trial Outcomes (39 Trials)
    "COMPLETED (Non-Acquisition)" : 5
    "MISS (Pinch Selection Off-Target)" : 27
    "MISS (Dwell Selection Off-Target)" : 7
    "TIMEOUT" : 0
```

```mermaid
pie title Session B Trial Outcomes (39 Trials)
    "COMPLETED (Non-Acquisition)" : 5
    "MISS (Pinch Selection Off-Target)" : 26
    "MISS (Dwell Selection Off-Target)" : 4
    "TIMEOUT (Acquisition Time Exceeded)" : 4
```

#### Detailed Breakdown by Task Phase:
1. **`HOLD_STILL` Phase (Trials 1–3, 10s steady posture):**
   - **Session A:** All 3 trials reached `COMPLETED`. RMS cursor jitter: **242.9 px** (95% CI: [134.1, 360.3] px).
   - **Session B:** All 3 trials reached `COMPLETED`. RMS cursor jitter: **459.7 px** (95% CI: [406.6, 542.6] px).
2. **`SLOW_TRACE` Phase (Trial 4, 15s circular tracking):**
   - **Session A:** `COMPLETED`. Path deviation: 459.8 px RMS.
   - **Session B:** `COMPLETED`. Path deviation: 579.5 px RMS.
3. **`PINCH_ON_TARGET` Phase (Trials 5–14, 10 static targets, 32–48 px radius):**
   - **Session A:** 10/10 trials ended in `MISS`. Selections: 10 Pinch clicks, 0 Dwell clicks.
     - *Notable Near Miss:* Trial 7 (`PINCH_ON_TARGET_07`, target radius 32 px, screen center [960, 540]): Click coordinates landed at (926.3, 528.2), distance = **35.74 px** (missed boundary by only **3.74 px**).
     - *Other Trials:* Distances ranged from 106.8 px to 1373.1 px.
   - **Session B:** 8 `MISS` (8 Pinch clicks), 2 `TIMEOUT` (Trials 12 and 14).
4. **`DISTRACTORS` Phase (Trial 15, 30s finger flexing):**
   - **Session A:** `COMPLETED`. 11 false activations recorded during 30s window (22.0 false acts/min).
   - **Session B:** `COMPLETED`. 9 false activations recorded during 30s window (18.0 false acts/min).
5. **`TARGET_ACQUISITION` / Fitts Phase (Trials 16–39, 24 varied targets, 16–48 px radius):**
   - **Session A:** 24/24 ended in `MISS` (17 Pinch clicks, 7 Dwell clicks, 0 Timeouts).
   - **Session B:** 22 `MISS` (18 Pinch clicks, 4 Dwell clicks), 2 `TIMEOUT` (Trials 22 and 33).
   - **Target Acquisition Success Rate:** **0.0%** (0 / 34 on Session A; 0 / 34 on Session B).

---

## 3. Evaluation Pipeline Registration (`m4_precision`)

The evaluation pipeline in `scripts/evaluate_milestone4.py` was updated to discover, process, benchmark, and visualize `m4_precision` alongside the original four presets.

### 3.1 Controlled Synthetic Interaction Benchmark

To confirm algorithmic correctness under ideal kinematics without human motor noise, all five presets were evaluated on synthetic Fitts' Law and distractor motion profiles:

| Preset | Evidence | Acq. Time ms (95% CI) | Throughput bits/s (95% CI) | Success Rate % | Distractor False Clicks | Unintended Clicks/min | HOLD_STILL Jitter RMS px |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `m3_pinch_aware` | `SYNTHETIC` | 368.3 [366.7, 371.7] | 7.57 [6.80, 8.38] | 100.0% | 0 | 0.00 | 1.34 px |
| `m4_rule_intent` | `SYNTHETIC` | 368.3 [366.7, 371.7] | 7.57 [6.80, 8.38] | 100.0% | 0 | 0.00 | 1.34 px |
| `m4_dwell` | `SYNTHETIC` | 1126.7 [1106.7, 1146.7] | 2.47 [2.22, 2.72] | 100.0% | 3 | 6.00 | 1.34 px |
| `m4_full` | `SYNTHETIC` | 1356.7 [1333.3, 1381.7] | 2.05 [1.85, 2.26] | 100.0% | 0 | 0.00 | 1.34 px |
| `m4_precision` | `SYNTHETIC` | 1356.7 [1336.7, 1375.0] | 2.06 [1.84, 2.28] | 100.0% | 0 | 0.00 | **1.15 px** |

*Under synthetic input, `m4_precision` achieves 100.0% success rate with lower stationary jitter (1.15 px vs 1.34 px) owing to its 0.5 Hz rest cutoff and velocity damping.*

### 3.2 Physical Performance Comparison — Session A (Development / Tuning Split, Seed 42)

| Preset | Delivered FPS | Tracked % | HOLD_STILL Jitter RMS px (95% CI) | False Acts/min | Missed Clicks/Trial (95% CI) | Overshoot px (95% CI) | Selections (Pinch / Dwell / Timeout) | Target Acq. Success % | Fitts Throughput |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `m3_pinch_aware` | 10.73 FPS | 84.5% | 317.2 [169.5, 402.0] px | 4.78 | 0.62 [0.44, 0.76] | 141.1 [67.6, 230.4] px | Pinch: 21 \| Dwell: 0 \| Timeout: 13 | 0.0% (34 misses/timeouts) | Unestimable (0% success) |
| `m4_rule_intent` | 10.01 FPS | 74.8% | 109.9 [87.5, 135.0] px | 13.56 | 0.88 [0.76, 0.97] | 127.7 [67.0, 190.8] px | Pinch: 30 \| Dwell: 0 \| Timeout: 4 | 0.0% (34 misses/timeouts) | Unestimable (0% success) |
| `m4_dwell` | 10.00 FPS | 86.6% | 245.1 [148.8, 306.5] px | 19.08 | 0.97 [0.91, 1.00] | 108.5 [52.0, 170.4] px | Pinch: 31 \| Dwell: 2 \| Timeout: 1 | 0.0% (34 misses/timeouts) | Unestimable (0% success) |
| `m4_full` | 9.93 FPS | 68.2% | 338.2 [142.5, 566.0] px | 11.16 | 0.74 [0.59, 0.88] | 96.2 [36.3, 167.3] px | Pinch: 17 \| Dwell: 8 \| Timeout: 9 | 0.0% (34 misses/timeouts) | Unestimable (0% success) |
| `m4_precision` | **15.28 FPS** | 82.7% | 242.9 [134.1, 360.3] px | 19.15 | 1.00 [1.00, 1.00] | 142.5 [65.9, 222.2] px | Pinch: 27 \| Dwell: 7 \| Timeout: 0 | 0.0% (34 misses/timeouts) | Unestimable (0% success) |

### 3.3 Physical Performance Comparison — Session B (Held-Out Evaluation Split, Seed 43)

| Preset | Delivered FPS | Tracked % | HOLD_STILL Jitter RMS px (95% CI) | False Acts/min | Missed Clicks/Trial (95% CI) | Overshoot px (95% CI) | Selections (Pinch / Dwell / Timeout) | Target Acq. Success % | Fitts Throughput |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `m3_pinch_aware` | 14.01 FPS | 94.9% | 330.7 [290.1, 355.7] px | 8.78 | 0.82 [0.71, 0.94] | 179.1 [91.3, 275.3] px | Pinch: 28 \| Dwell: 0 \| Timeout: 6 | 0.0% (34 misses/timeouts) | Unestimable (0% success) |
| `m4_rule_intent` | 10.75 FPS | 74.3% | 356.6 [302.1, 437.5] px | 1.60 | 0.53 [0.35, 0.68] | 215.9 [114.6, 328.1] px | Pinch: 18 \| Dwell: 0 \| Timeout: 16 | 0.0% (34 misses/timeouts) | Unestimable (0% success) |
| `m4_dwell` | 10.01 FPS | 81.0% | 388.0 [98.8, 538.9] px | 15.16 | 0.91 [0.79, 1.00] | 150.4 [66.9, 252.3] px | Pinch: 20 \| Dwell: 11 \| Timeout: 3 | 0.0% (34 misses/timeouts) | Unestimable (0% success) |
| `m4_full` | 10.21 FPS | 79.4% | 163.3 [13.2, 262.9] px | 14.36 | 0.88 [0.76, 0.97] | 243.9 [134.7, 367.8] px | Pinch: 17 \| Dwell: 13 \| Timeout: 4 | 0.0% (34 misses/timeouts) | Unestimable (0% success) |
| `m4_precision` | **20.24 FPS** | **97.3%** | 459.7 [406.6, 542.6] px | 18.38 | 0.88 [0.76, 0.97] | 207.0 [115.7, 321.2] px | Pinch: 26 \| Dwell: 4 \| Timeout: 4 | 0.0% (34 misses/timeouts) | Unestimable (0% success) |

### 3.4 Held-Out Paired Differences Relative to Frozen Baseline `m3_pinch_aware` (Session B)

| Comparison | Delta Jitter RMS px (95% CI) | Delta False Acts/min | Delta Missed Clicks/Trial (95% CI) | Delta Overshoot px (95% CI) |
| :--- | :--- | :--- | :--- | :--- |
| `m4_rule_intent_vs_m3_pinch_aware` | +25.9 [-53.7, +147.5] px | -7.18 | -0.29 [-0.53, -0.06] | +36.7 [-56.7, +127.8] px |
| `m4_dwell_vs_m3_pinch_aware` | +57.2 [-256.9, +236.1] px | +6.38 | +0.09 [-0.09, +0.24] | -28.7 [-122.6, +69.2] px |
| `m4_full_vs_m3_pinch_aware` | -167.5 [-276.8, -83.5] px | +5.58 | +0.06 [-0.12, +0.24] | +64.8 [-55.5, +197.2] px |
| `m4_precision_vs_m3_pinch_aware` | +129.0 [+50.9, +252.5] px | +9.60 | +0.06 [-0.12, +0.24] | +27.9 [-84.9, +148.3] px |

---

## 4. Training Session Selection and Data Split Architecture

### 4.1 Discovery and Mapping Defect Diagnosis
Previously, `find_physical_task_sessions` in `aircontrol/intent/learned.py` gathered files using `sorted(os.listdir(log_dir))`. In alphabetical ordering:
- `session_physical_m4_rule_intent_transitions_A.jsonl` was indexed before Session B files.
- Files were split into train and test purely by index slicing (`sessions[:n_train]` and `sessions[n_train:]`).
- As a result, development sessions (`session_A`) were mixed into the held-out test split, while held-out sessions (`session_B`) were mixed into the training split.

### 4.2 Repaired Split Architecture
Session selection was refactored to enforce **strict metadata-driven partition**:
1. **Explicit Tag Inspection:** Sessions with `metadata.session_tag == "session_A"`, `metadata.holdout_role == "tuning_development"`, or filename ending in `_A.jsonl` map exclusively to `train_dev`.
2. **Held-Out Partition:** Sessions with `metadata.session_tag == "session_B"`, `metadata.holdout_role == "held_out_evaluation"`, or filename ending in `_B.jsonl` map exclusively to `test`.
3. **Incomplete Recording Exclusion:** Sessions that do not contain all 39 contiguous trials (`validate_session_trial_sequence`) are rejected from training and evaluation. Specifically:
   - `session_physical_m4_rule_intent_transitions_A.jsonl` (only 10 trials) $\to$ **EXCLUDED**.
   - `session_physical_m4_rule_intent_transitions_B.jsonl` (only 10 trials) $\to$ **EXCLUDED**.
4. **Final Session Manifest:**
   - **Training / Dev Set (5 Sessions):**
     - `session_physical_m3_pinch_aware_A.jsonl`
     - `session_physical_m4_rule_intent_A.jsonl`
     - `session_physical_m4_dwell_A.jsonl`
     - `session_physical_m4_full_A.jsonl`
     - `session_physical_m4_precision_A.jsonl`
   - **Held-Out Test Set (5 Sessions):**
     - `session_physical_m3_pinch_aware_B.jsonl`
     - `session_physical_m4_rule_intent_B.jsonl`
     - `session_physical_m4_dwell_B.jsonl`
     - `session_physical_m4_full_B.jsonl`
     - `session_physical_m4_precision_B.jsonl`

---

## 5. Ground-Truth Provenance & Contamination Audit

### 5.1 Provenance Trace of Intent Labels
The training pipeline requires ground-truth labels for three classes: `STATIONARY`, `MOVING`, and `GESTURE_TRANSITION`. We traced the runtime origin of these labels in `aircontrol/evaluation/tasks.py`:

```python
# aircontrol/evaluation/tasks.py (Runtime Protocol)
if is_pinch_transition:
    human_intent_label = "GESTURE_TRANSITION"
elif action_dispatched or is_dwelling:
    human_intent_label = "SELECTION"
elif current_speed < 120.0:
    human_intent_label = "STATIONARY"
else:
    human_intent_label = "MOVING"
```

1. **Origin of `is_pinch_transition`:** At runtime in `main_window.py`, `is_pinch_transition` is populated directly from `action_event.pinch_event` emitted by the **rule-based pinch recognizer** (`PinchDetector` tracking landmark Euclidean distance and velocity hysteresis).
2. **Independence Analysis:** These labels are **not independent human annotations**. They are algorithmic output from the heuristic recognizer.
3. **Contamination Mechanism:** During failed target acquisition trials (where the user is struggling to position the cursor), involuntary hand twitches or premature pinches that occurred hundreds of pixels away from the target triggered `is_pinch_transition = True`. Labeling these erratic, off-target movements as valid `GESTURE_TRANSITION` ground truth trains the classifier on failed motor noise rather than clean intentional selection.

### 5.2 Provenance Filter Implementation
To prevent heuristic proxy contamination, `extract_features_and_labels()` was hardened with a strict provenance filter:
- An event labeled `GESTURE_TRANSITION` is accepted as verified ground truth **only if**:
  1. The trial outcome was `SUCCESS` (confirming an intentional, on-target selection occurred); OR
  2. Telemetry explicitly confirms `is_on_target == True` at the moment of transition.
- All off-target transitions (`selection_outcome == "MISS"` or `is_on_target == False`) are identified as unverified heuristic proxies and rejected.

### 5.3 Verified Ground-Truth Sample Counts
Under the provenance filter, the true sample distribution across repository logs is:
- **Training Set (5 qualifying sessions):**
  - `STATIONARY`: 1,561 samples
  - `MOVING`: 7,776 samples
  - `GESTURE_TRANSITION`: **0 verified samples** (Threshold: $\ge 10$)
- **Held-Out Test Set (5 qualifying sessions):**
  - `STATIONARY`: 1,890 samples
  - `MOVING`: 11,459 samples
  - `GESTURE_TRANSITION`: **4 verified samples** (Threshold: $\ge 10$)

Because target acquisition failed across the physical sessions, genuine intentional selection transitions were not captured in sufficient volume to train a machine-learned model.

---

## 6. Learned Intent Data-Readiness Gate Status

Execution of `python -m scripts.train_intent_model` verifies that the data readiness gate strictly and correctly halts model training:

```
========================================================================
       AIRCONTROL AI — LEARNED INTENT DATA-READINESS GATE AUDIT
========================================================================
Gate Status                : BLOCKED_DATA_PREREQUISITES
Gate Passed                : False
Qualifying Physical Logs   : 10/5
Held-Out Test Logs         : 5/2
NumPy Inference Latency    : 0.05941 ms (< 0.20 ms limit)
Model Exported             : False

Unmet Prerequisites (Training & Live Integration Halted):
  - Prerequisite 5 unmet: All 3 intent states must have >=10 samples in both train
    ({'STATIONARY': 1561, 'MOVING': 7776, 'GESTURE_TRANSITION': 0})
    and test
    ({'STATIONARY': 1890, 'MOVING': 11459, 'GESTURE_TRANSITION': 4}).
========================================================================
```

### 6.1 Gate Prerequisite Evaluation Table

| Prerequisite | Specification | Measured Value | Result |
| :--- | :--- | :--- | :---: |
| **Prerequisite 1: Session Count** | $\ge 5$ physical sessions total | 10 qualifying sessions | **`PASS`** |
| **Prerequisite 2: Session Split** | $\ge 2$ held-out sessions strictly disjoint from dev | 5 test sessions (Session B) strictly disjoint | **`PASS`** |
| **Prerequisite 3: Monotonicity** | 100% monotonic frame timestamps | 100.0% monotonic | **`PASS`** |
| **Prerequisite 4: Tracking Rate** | $\ge 70.0\%$ tracked frames on average | 82.5% average tracked | **`PASS`** |
| **Prerequisite 5: Class Representation** | $\ge 10$ verified samples per class in train AND test | Train: 0 transitions (< 10); Test: 4 transitions (< 10) | **`FAIL`** |
| **Prerequisite 6: Inference Latency** | $< 0.20\text{ ms}$ per sample on CPU | **0.0594 ms** (best of 3 runs, 50 warmup iterations) | **`PASS`** |

- **Training Pipeline Execution:** **Strictly HALTED**.
- **Model Weights Exported:** **None** (`Model Exported: False`).
- **Milestone 5:** **Strictly NOT STARTED**.

---

## 7. Baseline Replay Determinism Verification

Exact replay determinism was verified across all 5 historical Schema 3.0 recordings using `python -m scripts.replay_session`:

| Session File | Recorded Preset | Replayed Preset | Frames | Gesture Match | Cursor Match | Verdict |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `logs/session_20261019_185033.jsonl` | `m3_pinch_aware` | `m3_pinch_aware` | 1,147 | 100.0% (1147/1147) | 100.0% (1147/1147) | **`PASS` (100% IDENTICAL)** |
| `logs/session_20261019_185305.jsonl` | `m3_one_euro` | `m3_one_euro` | 2,002 | 100.0% (2002/2002) | 100.0% (2002/2002) | **`PASS` (100% IDENTICAL)** |
| `logs/session_20261019_185550.jsonl` | `m3_fixed` | `m3_fixed` | 2,292 | 100.0% (2292/2292) | 100.0% (2292/2292) | **`PASS` (100% IDENTICAL)** |
| `logs/session_20261019_190111.jsonl` | `baseline_raw` | `baseline_raw` | 547 | 100.0% (547/547) | 100.0% (547/547) | **`PASS` (100% IDENTICAL)** |
| `logs/session_20261020_144134.jsonl` | `m3_pinch_aware` | `m3_pinch_aware` | 2,817 | 100.0% (2817/2817) | 100.0% (2817/2817) | **`PASS` (100% IDENTICAL)** |

- **Frozen Baseline Integrity:** `m3_pinch_aware` remains 100% bit-exact and backward-compatible.
- **Cross-Preset Ablation:** When `session_20261019_185305.jsonl` was replayed with `--preset m3_pinch_aware`, the expected ablation divergence (63.9% cursor match) was correctly reported, confirming that filter differences are properly isolated.

---

## 8. Diagnosis: Why Physical Pointing Precision Remains Unsolved

Despite adding the preview reticle, inverting the visual overlay, and introducing fine velocity damping, physical target acquisition completion rate remained 0.0%. Our quantitative audit reveals three primary barriers:

```
[Camera Sampling Rate: 15–20 FPS]  -->  [Display Latency: 50–100 ms]  -->  [Visual Reticle Lag]
                     |                                                              |
                     v                                                              v
           [Hand Tremor: ~10 Hz] --------------------------------------> [Human Overcompensation]
                     |                                                              |
                     v                                                              v
          [Cursor Boundary Oscillation] <------------------------- [Hunt & Peck Hunting Loop]
                     |
                     v
  [Pinch Gesture Onset: Finger Curl alters Anchor Point by 30–80 px] -> [SELECTION MISS]
```

1. **Sensor Framerate & Visual Latency Lag:**
   Although delivered framerate improved to 15.28 FPS (Session A) and 20.24 FPS (Session B), the capture-to-display latency remains $\approx 60\text{--}90\text{ ms}$. When a user attempts fine positioning inside small circular targets (16–48 px radius on a 1920x1080 display), visual feedback lag causes continuous overshoot and hunting.
2. **Pinch-Induced Anchor Deflection:**
   When the user pinches thumb and index finger together to trigger a selection, the physical contraction shifts the index finger tip and knuckle anchor coordinates by 30–80 screen pixels. Unless the cursor is deeply centered within a large target or locked at pinch onset, the pinch motion itself knocks the cursor out of the target before the click threshold registers.
3. **Dwell Premature Firing:**
   In `m4_dwell` and `m4_precision`, holding still for 0.75s triggered selections, but human physiological tremor under unsupported mid-air pointing drifted across the target boundary, causing dwell completions to land outside target radius.

---

## 9. Conclusion & Recommendations

### Final Verdict:
1. **Engineering Infrastructure & Safety:** **`PASS`**. Full test suites pass with 0 failures, deterministic replay is 100% exact, and the safety architecture remains rock-solid.
2. **Physical Target Acquisition:** **`UNSOLVED`**. Physical acquisition completion rate under freehand mid-air pointing is 0.0%.
3. **Learned Intent Model:** **`BLOCKED`**. Training pipeline is gated off due to absence of verified intentional transition ground truth.
4. **Milestone 5:** **`HALTED`**. Milestone 5 must not be initiated until pointing precision is resolved or the interaction paradigm is adapted.

### Recommended Next Steps for Milestone 4.4:
1. **Pinch Onset Position Freezing:** Freeze cursor coordinates at the very first moment finger distance crosses below the detection threshold ($d < 0.08$), preventing pinch-curl deflection from causing misses.
2. **Dynamic Target Magnetism (Sticky Targets):** Implement mild cursor deceleration or snapping when the cursor enters the vicinity of an actionable UI target.
3. **Dedicated Isolated Gesture Calibration Session:** Conduct a calibration protocol where the user performs pinches without target constraints to capture clean `GESTURE_TRANSITION` ground-truth samples, unlocking the data readiness gate.
