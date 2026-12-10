# AirControl AI — Milestone 5 Safety Correction & Forensics Report

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 5 (Learned Intent Recognition Engine — Safety Correction Stage)  
**Date:** 2026-11-06  
**Evaluator:** Antigravity Autonomous Pair Programmer  
**Current Milestone 5 Verdict:** **`BLOCKED`**  
*(Production learned intent remains strictly `DISABLED`. Candidate 2 remains frozen as historical evidence. Candidate 3 has been developed, verified on development data, and frozen under SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60` pending prospective physical confirmation.)*

---

## 1. Executive Summary

Following the Seed 45 prospective confirmation failure (Report Commit `fc3badb`), where Candidate 2 achieved Macro-F1 superiority (`0.4633` vs `0.3315`) but violated the Transit Safety Gate with a `16.42%` false transition rate during `MOVING` (169 / 1,029 frames, with 139 frames concentrated in `DISTRACTORS_01`), a focused safety-correction investigation was executed.

### Core Discoveries:
1. **Support Discrepancy Forensic Resolution (Seed 44 [26] vs Seed 45 [545]):**
   - **Operator Behavior:** In Seed 44, the human operator performed rapid ballistic clicks (taps completed in $\approx 100$ ms). In Seed 45, the operator performed long sustained pinches and drags on target (lingering in `PINCH_DRAG` for up to 4.5 seconds per trial in `TARGET_ACQ_11`, `14`, and `24`).
   - **Labeling Mechanism Defect:** In [`aircontrol/ui/main_window.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/ui/main_window.py#L137-L141), `is_pinch_trans` was defined as `action_event.pinch_event in (PINCH_DOWN, PINCH_HOLD, PINCH_UP)`. This grouped steady-state continuous pinch holding (`PINCH_HOLD`) into the transition label, repeatedly assigning `GESTURE_TRANSITION` to hundreds of consecutive frames on target rather than only the true transition edge (onset/release).
2. **DISTRACTORS_01 Mechanism:**
   - In `DISTRACTORS_01` (`intended_action = "NO_CLICK_MOVEMENT"`), all 422 frames are protocol-labeled `MOVING`.
   - The human operator performed exploratory hand motions while keeping thumb and index fingers in close contact (`mean pinch distance = 0.4883`, with 167 frames having $d \le 0.36$), executing 10 physical pinch-clicks (recorded as false clicks) and 135 frames of `PINCH_DRAG`.
   - Candidate 2, possessing only a static finger-proximity constraint ($d \le 0.36$), fired `GESTURE_TRANSITION` on all 135 drag frames because the fingers were physically close and moving.
   - In contrast, the rule-based baseline requires active kinematic onset ($|\dot{d}| \ge 0.55$ / s) and rate-release hysteresis; it fired only 19 transition frames during click edges and immediately exited to `MOVING` during the drag.
3. **Quarantine Enforcement:**
   - Both Seed 44 ([`logs/session_physical_m5_confirmation_B.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m5_confirmation_B.jsonl)) and Seed 45 ([`logs/session_physical_m5_confirmation_B_02_01.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m5_confirmation_B_02_01.jsonl)) are permanently quarantined as diagnostic evidence. Zero model weights or thresholds were tuned against quarantined sessions.
4. **Development-Only Candidate Comparison:**
   - On the 7 held-out physical development test sessions (18,077 frames), Candidate 3 achieved:
     - **Macro-F1:** **`0.4486`** (vs Rule Baseline **`0.3544`**, $\Delta = \mathbf{+0.0942}$)
     - **False Transition Rate during MOVING:** **`2.25%`** (330 / 14,641, vs Rule Baseline **`6.44%`**)
     - **False Transition Reduction:** **`65.0%`** reduction in false transitions compared to Rule Baseline
     - **Inference Latency:** **`0.02306 ms`** per frame (pure NumPy runtime, budget $< 0.20$ ms)
5. **Freeze & Next Step:**
   - Candidate 3 is exported to [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json) and frozen under SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`.
   - Milestone 5 gate status retains **`BLOCKED`** until prospective physical confirmation (Seed 46) is conducted.

---

## 2. Quarantine of Diagnostic Confirmation Sessions

In accordance with strict empirical validation standards, the prospective confirmation sessions collected during prior evaluation rounds are quarantined as burned diagnostic evidence:

| Session File | Seed | Trial Count | Qualifying Frames | Quarantined Role | Eligibility Status |
| :--- | :---: | :---: | :---: | :--- | :--- |
| `logs/session_physical_m5_confirmation_B.jsonl` | 44 | 39 / 39 | 2,033 | Diagnostic Evidence (Round 1 Failure) | **Permanently Ineligible** |
| `logs/session_physical_m5_confirmation_B_02_01.jsonl` | 45 | 39 / 39 | 2,281 | Diagnostic Evidence (Round 2 Failure) | **Permanently Ineligible** |

Neither session was used to optimize candidate weights, fit scalers, or select threshold parameters.

---

## 3. Investigation of GESTURE_TRANSITION Support Discrepancy

A major question emerged from Round 1 and Round 2 prospective confirmations: why did Seed 44 contain only **26** qualifying `GESTURE_TRANSITION` frames, while Seed 45 contained **545** qualifying frames?

### 3.1 Provenance and Pipeline Tracing

Inspection of the recording and extraction code revealed two interacting factors:

#### Factor A: Operator Behavioral Variance
- **Seed 44 (Nov 4):** The operator performed rapid ballistic taps on targets. The total time on target was brief ($\approx 0.5$ s per trial in `TARGET_ACQ_14`), with pinch duration lasting 1–3 frames before release.
- **Seed 45 (Nov 6):** The operator performed sustained pinch-holds and drags on target (`PINCH_DRAG` lasting 2.5–4.5 s per trial in `TARGET_ACQ_11`, `TARGET_ACQ_14`, `TARGET_ACQ_24`).

#### Factor B: Labeling Mechanism in `aircontrol/ui/main_window.py`
In [`aircontrol/ui/main_window.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/ui/main_window.py#L137-L141):
```python
is_pinch_trans = action_event.pinch_event in (
    PinchEvent.PINCH_DOWN,
    PinchEvent.PINCH_HOLD,
    PinchEvent.PINCH_UP,
)
```
When `is_pinch_trans` is passed to [`InteractionTaskRunner.step`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/evaluation/tasks.py#L149), target-selection trials assign `human_intent_label = "GESTURE_TRANSITION"` for every frame where `is_pinch_transition` is True.

Because `PINCH_HOLD` was included:
- In Seed 44: Few frames were held on target, so only **25 `PINCH_DOWN` and 1 `PINCH_UP`** frames survived the `outcome != "MISS"` and `is_on_target == True` filter (total: **26 frames**).
- In Seed 45: The operator held pinches on target across multiple trials (`TARGET_ACQ_14` contributed 120 frames; `TARGET_ACQ_24` contributed 137 frames; `TARGET_ACQ_11` contributed 103 frames). This admitted **504 `PINCH_HOLD` frames**, alongside 30 `PINCH_DOWN` and 11 `PINCH_UP` frames (total: **545 frames**).

### 3.2 Breakdown of Admitted Transition Frames

| Session | Total Raw `GESTURE_TRANSITION` | Filtered: `is_on_target == False` | Filtered: `outcome == "MISS"` | Admitted Transition Frames | Admitted `PINCH_DOWN` | Admitted `PINCH_HOLD` | Admitted `PINCH_UP` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Seed 44** | 202 | 167 | 9 | **26** | 25 | 0 | 1 |
| **Seed 45** | 1,214 | 663 | 6 | **545** | 30 | 504 | 11 |

**Conclusion:** The support difference is driven by operator drag duration combined with the labeling defect of grouping continuous `PINCH_HOLD` into the transition state.

---

## 4. Forensic Investigation of DISTRACTORS_01

In Seed 45, **139 out of Candidate 2's 169 false transition predictions (82.2%)** occurred during `DISTRACTORS_01`.

### 4.1 Timeline and Telemetry Audit

| Metric | Observed Value in `DISTRACTORS_01` (Seed 45) |
| :--- | :--- |
| **Total Frames** | 422 |
| **Task Intended Action** | `NO_CLICK_MOVEMENT` (no clicks instructed) |
| **Protocol Ground Truth Label** | `MOVING` (100% of frames) |
| **Dispatched Gestures** | `HOVER`: 251, `PINCH_DRAG`: 135, `PINCH_LATCH`: 16, `PINCH_RELEASE`: 10, `PINCH_CLICK`: 10 |
| **Pinch Events** | `NONE`: 251, `PINCH_HOLD`: 151, `PINCH_UP`: 10, `PINCH_DOWN`: 10 |
| **Pinch Distance** | Min: `0.2142`, Max: `0.8395`, Mean: `0.4883` |
| **Frames with $d_{\text{pinch}} \le 0.36$** | 167 frames (39.6%) |
| **False Clicks Recorded by Task Runner** | 10 false clicks |

### 4.2 Forensic Diagnosis:
1. **Actual Human Physical Action:** The human operator physically performed 10 pinch-clicks and 135 frames of continuous pinch-drag while moving across the screen in `DISTRACTORS_01`.
2. **Ground Truth Assignment:** The task generator assigns `human_intent_label = "MOVING"` across the entire duration of `DISTRACTORS_01`.
3. **Candidate 2 Failure Mode:** Candidate 2's decision mechanism was `if state == "GESTURE_TRANSITION" and d_pinch > 0.36: fallback`. Because the operator physically pinched ($d = 0.26 \le 0.36$), Candidate 2 evaluated the raw logistic model. The logistic model predicted `GESTURE_TRANSITION` on all 135 `PINCH_DRAG` frames. Since the protocol label was `MOVING`, each frame was scored as a false transition.
4. **Why Rule Baseline Succeeded (19 vs 139):** `RuleBasedIntentClassifier` requires active kinematic onset:
   $$\text{kinematic\_gesture\_onset} = (|\dot{d}_{\text{pinch}}| \ge 0.55\text{ / s}) \land (d_{\text{pinch}} \le 0.36)$$
   Once fingers are closed and dragging, $|\dot{d}_{\text{pinch}}| \approx 0 < 0.55$. The rule baseline exits `GESTURE_TRANSITION` to `MOVING` after `min_state_duration_ms` (60 ms), preventing continuous false alarms during dragging.

---

## 5. Development-Only Safety Mechanism Comparison

A predeclared set of safety mechanisms was evaluated on development data without touching quarantined sessions:
1. **7 Held-Out Physical Development Sessions** (`session_physical_m3_pinch_aware_B.jsonl` to `session_physical_m5_eval_B.jsonl`, $N = 18,077$).
2. **Development 5-Fold Cross-Validation** on Session 8 (`session_physical_m5_train_A.jsonl`, $N = 18,457$).

### 5.1 Predeclared Candidates
- **Rule-Based Baseline:** Frozen Milestone 4 heuristic classifier.
- **Candidate 2 (Reference):** L2 logistic model + static proximity gate ($d \le 0.36$).
- **Candidate 2A:** Proximity ($d \le 0.36$) + deliberate pinch closing rate ($\dot{d} \le -0.20$ or $|\dot{d}| \ge 0.40$ / s).
- **Candidate 2B:** Proximity ($d \le 0.36$) + high-speed velocity invariant ($v > 65 \implies \dot{d} \le -0.40$).
- **Candidate 2C:** Strict rule-aligned kinematic onset guard ($|\dot{d}| \ge 0.55 \land d \le 0.36$).
- **Candidate 3 (Selected Correction):** Kinematic-Gated Intent Classifier combining proximity ($d \le 0.36$), directional closing onset ($\dot{d} \le 0.05$ / s), probability confidence ($P(\text{GT}) \ge 0.50$), and high-speed ballistic invariant ($v > 65 \implies |\dot{d}| \ge 0.40$).

---

### 5.2 Results on 7 Held-Out Development Sessions ($N = 18,077$)

| Candidate Mechanism | Macro-F1 | GT F1 | GT Precision | GT Recall | False GT during `MOVING` | Safety Gate Status |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Rule-Based Baseline** | 0.3544 | 0.0473 | 0.0316 | 0.0939 | 943 / 14,641 (6.44%) | PASS ($\le 10\%$) |
| **Candidate 2 (Reference)** | 0.4579 | 0.4153 | 0.2805 | 0.7995 | 638 / 14,641 (4.36%) | PASS ($\le 10\%$) |
| **Candidate 2A** | 0.3687 | 0.1460 | 0.1294 | 0.1675 | 356 / 14,641 (2.43%) | PASS ($\le 10\%$) |
| **Candidate 2B** | 0.4579 | 0.4153 | 0.2805 | 0.7995 | 638 / 14,641 (4.36%) | PASS ($\le 10\%$) |
| **Candidate 2C (Strict Onset)** | 0.3422 | 0.0664 | 0.0668 | 0.0660 | 282 / 14,641 (1.93%) | FAIL (Macro-F1 $<$ Rule) |
| **Candidate 3 (Selected)** | **0.4486** | **0.3818** | **0.3256** | **0.4619** | **330 / 14,641 (2.25%)** | **PASS ($\Delta = +0.0942$, 2.25% FT)** |

### 5.3 Results on Development 5-Fold Cross-Validation (Session 8, $N = 18,457$)

| Candidate Mechanism | CV Macro-F1 | CV GT F1 | CV GT Precision | CV GT Recall | CV False GT during `MOVING` | Safety Gate Status |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Rule-Based Baseline** | 0.3887 | 0.1837 | 0.1698 | 0.2000 | 136 / 1,279 (10.63%) | FAIL ($> 10\%$) |
| **Candidate 2 (Reference)** | 0.5457 | 0.6107 | 0.5261 | 0.7278 | 97 / 1,279 (7.58%) | PASS ($\le 10\%$) |
| **Candidate 3 (Selected)** | **0.4874** | **0.4369** | **0.4897** | **0.3944** | **55 / 1,279 (4.30%)** | **PASS ($\Delta = +0.0987$, 4.30% FT)** |

---

## 6. Selected Architecture: Candidate 3 (Kinematic-Gated Intent Classifier)

Candidate 3 resolves the distractor and incidental proximity defects while maintaining strong Macro-F1 superiority:

```
                                    7-D Feature Vector x_vec
                                               │
                                               ▼
                              Softmax Logistic Regression P(c)
                                               │
                                               ▼
                                 argmax_c P(c) == GESTURE_TRANSITION?
                                        │                      │
                                        │ No                   │ Yes
                                        │                      ▼
                                        │          Kinematic Safety Invariants:
                                        │          1. Proximity: d_pinch <= 0.36
                                        │          2. Directional: d_rate <= 0.05 / s
                                        │          3. Confidence: P(GT) >= 0.50
                                        │          4. Speed Invariant: (v > 65) ==> (|d_rate| >= 0.40)
                                        │                      │
                                        │            All Met?  │
                                        │           ┌──────────┴──────────┐
                                        │           ▼ Yes                 ▼ No
                                        ▼           ▼                     ▼
                                    State c    GESTURE_TRANSITION     argmax(STAT, MOV)
```

### 6.1 Pure NumPy Implementation Invariants
1. `x_vec[0]` provides `cursor_velocity_px_s`.
2. `x_vec[6]` provides `pinch_distance_rate_per_s`.
3. `pinch_distance` provides absolute separation.
4. Latency benchmarked at **`0.02306 ms`** across 10,000 warm iterations (11.5% of the 0.20 ms budget).
5. Zero runtime dependencies on external ML frameworks.

---

## 7. Model Freeze & Cryptographic Verification

Candidate 3 has been serialized and cryptographically frozen:

- **File Path:** [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json)
- **Model Type:** `numpy_multinomial_logistic_regression_kinematic_gated`
- **SHA-256 Digest:** `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`

All weights, biases, normalization scalers, and kinematic safety parameters are completely frozen.

---

## 8. Automated Regression Test Suite

A dedicated regression suite has been implemented in [`tests/test_candidate3_kinematic_intent.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/tests/test_candidate3_kinematic_intent.py) verifying all 8 safety invariants:

| Test Name | Verified Property | Status |
| :--- | :--- | :---: |
| `test_candidate3_model_file_sha256_integrity` | Model file exists and matches frozen SHA-256 | **PASS** |
| `test_incidental_close_finger_poses_suppressed_when_opening_or_stationary` | $d \le 0.36$ with $\dot{d} > 0.05$ suppressed | **PASS** |
| `test_distractor_high_speed_movement_suppresses_false_transition` | $v > 65$ px/s without rapid onset suppressed to `MOVING` | **PASS** |
| `test_deliberate_pinch_onset_permitted` | $d \le 0.36 \land \dot{d} \le -0.40 \land P \ge 0.50$ admitted | **PASS** |
| `test_tracking_loss_and_invalid_feature_safety` | Invalid features / tracking loss resets safely | **PASS** |
| `test_deterministic_replay_and_serialization_round_trip` | Bit-identical predictions across 1,000 iterations | **PASS** |
| `test_candidate3_inference_latency_under_budget` | Pure NumPy latency $< 0.20$ ms (observed 0.023 ms) | **PASS** |
| `test_backward_compatibility_with_candidate0_and_candidate2` | Candidate 0 and Candidate 2 configurations preserved | **PASS** |

The entire repository intent regression suite (55 tests) passes cleanly in 4.25 seconds.

---

## 9. Pre-Registered Prospective Physical Confirmation Protocol (Seed 46)

Because Seed 44 and Seed 45 are quarantined diagnostic sessions, final acceptance strictly requires a **genuinely untouched physical recording session**:

### 9.1 Physical Recording Command
```powershell
.venv\Scripts\python.exe -m aircontrol.main `
    --task-mode ALL `
    --task-seed 46 `
    --session-tag session_B `
    --preset m4_calibrated `
    --output logs/session_physical_m5_confirmation_B_03.jsonl
```

### 9.2 Independent Confirmation Evaluation Command
```powershell
.venv\Scripts\python.exe scripts/evaluate_m5_confirmation.py `
    --session logs/session_physical_m5_confirmation_B_03.jsonl `
    --model models/learned_intent_candidate3.json `
    --expected-sha256 90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60 `
    --expected-seed 46 `
    --json-out logs/m5_confirmation_candidate3_report.json
```

### 9.3 Pre-Registered Acceptance Criteria (Frozen)
1. **Trial Completeness:** Exactly 39/39 valid trials in sequence (`EXPECTED_ALL_TRIAL_IDS`).
2. **Provenance Verification:** 100% `label_source == "human_task_protocol"`.
3. **Class Representation:** All 3 canonical classes present ($N \ge 10$ frames per class).
4. **Performance Gate:** Candidate 3 unweighted Macro-F1 strictly exceeds `RuleBasedIntentClassifier` on identical qualifying frames ($\Delta \text{Macro-F1} > 0.0$).
5. **Transit Safety Gate:** False `GESTURE_TRANSITION` rate during `MOVING` frames must not exceed 10.0%.
6. **Latency Gate:** NumPy inference latency $< 0.20$ ms.

If any criterion fails, the gate fails closed and production learned intent remains strictly `DISABLED`.

---

## 10. Current Gate Verdict

**Milestone 5 Gate Status:** **`BLOCKED`**  
*(Pending prospective physical confirmation of Candidate 3. Production learned intent remains disabled; Milestone 6 remains unstarted.)*
