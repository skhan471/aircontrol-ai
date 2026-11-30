# AirControl AI — Milestone 6 Phase 1 Formal Acceptance Report & Phase 2 Readiness Blueprint

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 6 — Phase 1 (Physical Shadow-Mode Integration & 50k-Frame Endurance Validation)  
**Date:** 2026-11-23  
**Author:** Antigravity Autonomous Pair Programmer  
**Phase 1 Status:** **`ACCEPTED`** *(8/8 Pre-Registered Acceptance Gates PASS under Homogeneous AC-Unlocked Conditions)*  
**Phase 2 Recommendation:** **`CONDITIONAL-GO`** *(Design Only — Production Learned Intent Remains Strictly `DISABLED`, Dispatch Authority `0.0%`)*  

> [!IMPORTANT]
> **Production Safety & Freeze Invariant Confirmation:**  
> - `config.intent.enabled` remains strictly **`False`**; learned dispatch authority remains **`0.0%`** (`0` injected clicks across `50,868` physical frames).  
> - Frozen baseline preset `m3_pinch_aware` and frozen model [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json) (SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`) remain completely unmodified.

---

## 1. Executive Summary

Milestone 6 Phase 1 physical shadow validation has formally **PASSED all 8/8 pre-registered acceptance gates** across **50,868 genuine physical camera frames** (**33,256 active classifications**, **17,612 tracking-loss fallback frames**) recorded under homogeneous AC-unlocked conditions (`m3_pinch_aware` + `--shadow-intent` + `--queue-size 3`), evaluated in [`logs/m6_phase1_battery_50k_combined_evaluation.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/m6_phase1_battery_50k_combined_evaluation.json):

| Gate | Requirement | Pre-Registered Threshold | Observed Result | Verdict |
| :--- | :--- | :--- | :--- | :---: |
| **GATE_1** | Physical Frame Count | $\ge 50,000$ physical frames | **50,868** (48,868 + 2,000) | **PASS** |
| **GATE_2** | Camera Provenance | Genuine camera (`source == "camera"`) | `camera` (640x480 MJPG, device 0) | **PASS** |
| **GATE_3** | Shadow Dispatch Authority | `0.0%` authority, `0` injected clicks | `0` non-zero dispatch, `0` injected clicks | **PASS** |
| **GATE_4** | Frozen Model Integrity | 100% SHA-256 match, `0` schema violations | `0` mismatches, `0` schema violations | **PASS** |
| **GATE_5** | Safety Configuration | `intent.enabled == False`, `shadow_mode == True` | Confirmed in both session headers | **PASS** |
| **GATE_6** | Classifier Active Latency | Active mean $\le 0.0800\text{ ms}$ | **0.0093 ms** (P50 `0.0059`, P95 `0.0214`, P99 `0.0287`) | **PASS** |
| **GATE_7** | Drops & Continuity | `0` duplicates, gap ratio $< 5.0\%$ | `0` duplicates, **446 gaps (`0.8768%`)** | **PASS** |
| **GATE_8** | Pipeline Error Records | `0` unhandled errors | **0** error records | **PASS** |

With all 8/8 operational and safety gates satisfied and **357/357 unit/integration tests passing**, **Milestone 6 Phase 1 is formally `ACCEPTED`**.

Simultaneously, our 50,868-frame behavioral audit of Candidate 3 against live `m3_pinch_aware` and deterministic `RuleBasedIntentClassifier` surfaced **critical behavioral dynamics** that directly govern Phase 2 architecture:
1. Candidate 3 exhibits **exceptional transit safety** (`0.0714%` false-transition rate during `MOVING` frames; `0` hover clicks under physical pinch double-confirmation) and **100.0% clean fallback** across all `17,612` tracking-loss frames and `148` `TRACKING_GRACE` frames.
2. However, wiring Candidate 3 into live clicks via the **literal exact-frame positive-confirmation barrier** (`MILESTONE_6_LIVE_INTEGRATION_PLAN.md` Section 4.1) would drop **62.28% of genuine `ACTIVE_CONTROL` clicks (`175/281`)**, while unbounded `stationary_duration_ms` growth drives overconfident `GESTURE_TRANSITION` predictions ($P(\text{GT}) \approx 0.99\text{--}1.00$) on **1,008 static `HOVER` frames** ($72.8\%$ with near-zero pinch rate $|\dot{d}_{\text{pinch}}| < 0.05\text{ s}^{-1}$).
3. Consequently, advancing Candidate 3 to Phase 2 receives a **`CONDITIONAL-GO`** verdict contingent on adopting a **Safety-Veto + Active-Closing Arbitration Layer** (preserving the frozen Candidate 3 JSON unmodified), synchronizing coordinator safety resets, reconciling live-vs-replay `PinchDetector.depth_consistency_enabled` parity, and running a controlled 30 FPS A/B physical pilot.

---

## 2. Immutable Provenance & Regression Verification (Step 1)

### 2.1 Artifact Sizes & Cryptographic SHA-256 Digests

All four canonical Phase 1 acceptance artifacts were hashed directly from disk on 2026-11-23:

| Artifact Path | Role | Exact Size (Bytes) | SHA-256 Digest (Lowercase) |
| :--- | :--- | :---: | :--- |
| [`logs/session_physical_m6_phase1_battery_50k_ac_unlocked_20261121_094118.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m6_phase1_battery_50k_ac_unlocked_20261121_094118.jsonl) | AC Session 1 (48,868 frames) | `174,571,804` | `d1b6d1db3ad7b9f309a2ea3f2b68d204806d250b8234ee510cbe98bdef7aa3b1` |
| [`logs/session_physical_m6_phase1_battery_part2_ac_unlocked_20261123_185920.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m6_phase1_battery_part2_ac_unlocked_20261123_185920.jsonl) | AC Session 2 (2,000 frames) | `9,545,021` | `b9594adc3b4e216012f6a8f3a7ad55dfbb007824fb26c1b36bc05bba92338277` |
| [`logs/m6_phase1_battery_50k_combined_evaluation.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/m6_phase1_battery_50k_combined_evaluation.json) | Formal 8-Gate Evaluator Report | `5,678` | `426166dbbc76dcd99885b06151b4f9f9314c6073db4077b9b970c901884d5b63` |
| [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json) | Frozen Candidate 3 Model | `2,193` | `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60` |

### 2.2 Automated Regression Suite (`pytest -q`)

Executed `.venv\Scripts\pytest -q` on Python 3.14.3 / Windows 11:
- **Result:** **`357 passed, 6 deselected, 0 failed`** in `489.73 s`.
- Confirms zero regressions across all Milestones 2–6 components (`test_detector.py`, `test_dispatcher.py`, `test_candidate3_kinematic_intent.py`, `test_milestone6_shadow_mode.py`, `test_replay.py`, `test_safety_hardening.py`, `test_shutdown_lifecycle.py`, `test_ui_smoke.py`).

### 2.3 Strict Deterministic Replay Verification (`scripts/replay_session.py --strict`)

#### Frozen Milestone 3 Baseline Sessions (`m3_pinch_aware`)

| Session Log | Recorded Preset | Frames | Gesture Match | Cursor Match | `--strict` Verdict |
| :--- | :--- | :---: | :---: | :---: | :---: |
| [`logs/session_physical_m3_pinch_aware_A.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m3_pinch_aware_A.jsonl) | `m3_pinch_aware` | `3,612` | **3,612 / 3,612 (100.0%)** | **3,612 / 3,612 (100.0%)** | **PASS (100% IDENTICAL)** |
| [`logs/session_physical_m3_pinch_aware_B.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m3_pinch_aware_B.jsonl) | `m3_pinch_aware` | `4,324` | **4,324 / 4,324 (100.0%)** | **4,324 / 4,324 (100.0%)** | **PASS (100% IDENTICAL)** |

#### Live-vs-Replay Parity Audit on Phase 1 AC Sessions (Pre-Existing Parity Finding)

Replaying the two Phase 1 AC sessions revealed an important pre-existing configuration discrepancy between live runtime and offline replay:
- Under stock `DeterministicReplayer` ([`aircontrol/recording/replay.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/recording/replay.py#L217-L223)), `PinchDetector` receives `depth_consistency_enabled = not is_frozen_m3_preset` (`False` for `m3_pinch_aware`, preserving 100% determinism on historical M3 logs `A` and `B`).
- In [`aircontrol/ui/main_window.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/ui/main_window.py#L451-L456), `MainWindow.__init__` omitted `depth_consistency_enabled`, causing live `m3_pinch_aware` runs to use `PinchDetector`'s default (`depth_consistency_enabled=True`).
- When replayed with `depth_consistency_enabled=True` (matching live `MainWindow`), **both Phase 1 AC sessions match 100.0000% identically**:
  - Session 1: **48,868 / 48,868 (100.0000%)** Gesture Match, **48,868 / 48,868 (100.0000%)** Cursor Match (vs. `95.19%` / `96.95%` with `False`).
  - Session 2: **2,000 / 2,000 (100.0000%)** Gesture Match, **2,000 / 2,000 (100.0000%)** Cursor Match (vs. `89.55%` / `86.70%` with `False`).
- Per Phase 1 freeze guardrails, no production code was altered during sign-off; reconciling `depth_consistency_enabled` in `MainWindow` vs. `DeterministicReplayer` is registered as an explicit Phase 2 prerequisite in Section 5.

---

## 3. Shadow Behavioral Audit Across All 50,868 Frames (Step 2)

### 3.1 Safe Fallback Verification (17,612 Fallback Frames)

Every single fallback frame across both sessions (`17,604` in Session 1 + `8` in Session 2 = **`17,612`** frames) passed all safety predicates with **100.00% compliance**:

| Fallback Invariant | Verified Count / Total | Compliance |
| :--- | :---: | :---: |
| `has_tracking == False` (zero unexpected fallbacks while tracked) | `17,612 / 17,612` | **100.00%** |
| `shadow_intent.state is None` and `raw_state is None` | `17,612 / 17,612` | **100.00%** |
| `shadow_intent.probabilities == {}` and `kinematic_gate_passed == False` | `17,612 / 17,612` | **100.00%** |
| `dispatch_authority == 0.0`, `classifier_ms == 0.0`, `error is None` | `17,612 / 17,612` | **100.00%** |
| `action_dispatched == False` (zero OS actions during fallback) | `17,612 / 17,612` | **100.00%** |
| Control State Breakdown | `SUSPENDED`: 9,825 · `DISABLED`: 7,639 · `ACTIVE_CONTROL` (`TRACKING_GRACE`): 148 | Clean |
| Gesture Breakdown | `NONE`: 17,464 · `TRACKING_GRACE`: 148 | Clean |

### 3.2 Three-Class Behavioral Agreement & Confusion Matrices (33,256 Active Frames)

Because `m3_pinch_aware` operates with `config.intent.enabled = False`, `RuleBasedIntentClassifier` ([`aircontrol/intent/classifier.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/intent/classifier.py)) was deterministically reconstructed over the exact same 33,256 active frames (using each session header's `IntentConfig` and mirroring `ActionDispatcher._on_safety_transition` resets) to establish a complete 3-class reference baseline alongside direct live `m3_pinch_aware` gesture telemetry.

#### A. Candidate 3 (Kinematic-Gated) vs. Deterministic `RuleBasedIntentClassifier` — All Active Frames ($N = 33,256$)

- **Overall Agreement Rate:** **`60.55%`** (`20,136 / 33,256` frames; Session 1: `60.58%`, Session 2: `59.99%`)
- **Overall Disagreement Rate:** **`39.45%`** (`13,120 / 33,256` frames)
- **Agreement Macro-F1 (vs. Rule Reference):** `0.4791` *(Note: agreement against rule baseline, not human ground truth)*
- **`ACTIVE_CONTROL`-Only Subset ($N = 21,488$):** Agreement rises to **`65.66%`** (`14,108 / 21,488`), Disagreement **`34.34%`**, Agreement Macro-F1 `0.5164`.

| RuleBased Reference \ Candidate 3 Gated | `STATIONARY` | `MOVING` | `GESTURE_TRANSITION` | Row Support | Agreement Recall |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **`STATIONARY`** | **7,579** | 4,158 | 1,628 | 13,365 | `56.71%` |
| **`MOVING`** | 4,685 | **12,118** | **12** | 16,815 | `72.07%` |
| **`GESTURE_TRANSITION`** | 1,103 | 1,534 | **439** | 3,076 | `14.27%` |
| **Column Predicted Total** | **13,367** | **17,810** | **2,079** | **33,256** | — |
| **Agreement Precision / F1** | `56.70%` / `0.5670` | `68.04%` / `0.7000` | `21.12%` / `0.1703` | — | **Acc: `60.55%`** |

#### B. Impact of Candidate 3's Kinematic Gate (`Raw` vs. `Gated`, $N = 33,256$)

| Metric | Candidate 3 Raw (Un-Gated) | Candidate 3 Gated (Deployed) | Kinematic Gate Effect |
| :--- | :---: | :---: | :--- |
| Overall 3-Class Agreement vs. Rule | `44.94%` (`14,945/33,256`) | **`60.55%`** (`20,136/33,256`) | **`+15.61%` agreement** |
| Total `GESTURE_TRANSITION` Predictions | `10,150` (`30.52%` of active) | **`2,079`** (`6.25%` of active) | **`8,071` suppressions (`-79.5%`)** |
| **`MOVING` False-Transition Rate** | `2.0577%` (`346 / 16,815`) | **`0.0714%`** (`12 / 16,815`) | **`-96.5%` fewer transit FPs** (`6/10,401 = 0.0577%` in `ACTIVE_CONTROL`) |
| Suppressed `HOVER` Raw Transitions | `8,344` raw `HOVER` GTs | `1,008` gated `HOVER` GTs | **`7,336` hover FPs blocked** |

Breakdown of the `8,071` kinematic gate suppressions:
- **By Live `m3_pinch_aware` Gesture:** `HOVER` `7,336` (`90.9%`), `PINCH_DRAG` `373`, `PINCH_CLICK` `118`, `PINCH_LATCH` `108`, `PINCH_RELEASE` `96`, `SCROLL_DOWN` `30`, `SCROLL_UP` `10`.
- **Remapped Target State:** `STATIONARY` `5,551` (`68.8%`), `MOVING` `2,520` (`31.2%`).

### 3.3 Direct Cross-Tabulation vs. Live `m3_pinch_aware` Gestures & Click/Selection Audit

#### A. Live `m3_pinch_aware` Gesture × Candidate 3 Gated State ($N = 33,256$ Active; `ACTIVE_CONTROL` in Parentheses, $N = 21,488$)

| Live `m3_pinch_aware` Gesture | `STATIONARY` | `MOVING` | `GESTURE_TRANSITION` | Total Frames |
| :--- | :---: | :---: | :---: | :---: |
| **`HOVER`** | 11,935 (7,682) | 15,249 (10,379) | **1,008** (**806**) | 28,192 (18,867) |
| **`PINCH_CLICK`** (`PINCH_DOWN`) | 156 (74) | 206 (101) | **160** (**106**) | **522** (**281**) |
| **`PINCH_LATCH`** | 44 (17) | 155 (85) | 179 (108) | 378 (210) |
| **`PINCH_DRAG`** | 545 (267) | 1,267 (685) | 718 (544) | 2,530 (1,496) |
| **`PINCH_RELEASE`** (`PINCH_UP`) | 131 (71) | 345 (194) | 5 (4) | 481 (269) |
| **`SCROLL_UP`** | 314 (78) | 331 (141) | 3 (2) | 648 (221) |
| **`SCROLL_DOWN`** | 242 (49) | 257 (93) | 6 (2) | 505 (144) |
| **Total Active Frames** | **13,367 (8,238)** | **17,810 (11,678)** | **2,079 (1,572)** | **33,256 (21,488)** |

#### B. False-Positive & False-Negative Click/Selection Rates (Operational Definitions)

Because click authority depends on *how* Candidate 3 is coupled to `ActionDispatcher`, we evaluate all three candidate coupling semantics:

| Coupling Semantic Evaluated | False-Positive Clicks (vs. `m3_pinch_aware`) | False-Negative (Missed `PINCH_CLICK`) Rate | Operational Assessment |
| :--- | :--- | :--- | :--- |
| **1. Intent-Alone (Single Confirmation: `state == GESTURE_TRANSITION`)** | **1,008 / 28,192 HOVER frames (`3.58%`)** (`806 / 18,867 = 4.27%` in `ACTIVE_CONTROL`; `902` completely isolated outside $\pm 3$ frames of any gesture) | **69.35%** (`362/522`) all active; **62.28%** (`175/281`) in `ACTIVE_CONTROL` | **UNSAFE** — Violates Double-Confirmation Invariant |
| **2. Literal Plan Sec. 4.1 (`state == GT` AND `pinch_dist <= 0.28`, NO edge trigger)** | **0 / 28,192 HOVER frames (`0.0000%`)**, **BUT fires on 828 non-click frames** (`676 PINCH_DRAG` + `145 PINCH_LATCH` + `7 SCROLL`; `619` in `ACTIVE_CONTROL`) | **69.35%** (`362/522`) all active; **62.28%** (`175/281`) in `ACTIVE_CONTROL` | **BUG RISK** — Would spam repeated clicks during held drags unless edge-triggered! |
| **3. Rising-Edge Double-Confirmation (`state == GT` AND `PINCH_DOWN`)** | **0 / 28,192 HOVER frames (`0.0000%`)**; strictly $\le$ `m3_pinch_aware` (`0` added FPs) | **69.35%** (`362/522`) exact-frame; **62.28%** (`175/281`) in `ACTIVE_CONTROL` (`55.52%` FNR even with `300 ms` lookback; `42.70%` FNR even across $\pm 3$ frames) | **HIGH FNR RISK** — Unacceptable click drop rate for primary click gating |
| **4. Transit-Veto Arbitration (`PINCH_DOWN` allowed UNLESS `MOVING` & $P(\text{MOV}) \ge 0.48$ & $v \ge 400\text{ px/s}$)** | **0 / 28,192 HOVER frames (`0.0000%`)**; suppresses high-speed transit clicks | **1.07%** (`3/281` high-speed clicks vetoed in `ACTIVE_CONTROL`; **`98.93%` click retention**) | **VIABLE PHASE 2 CANARY** |

#### C. Root-Cause Diagnosis of Both Failure Modes

1. **Why 62.28% of `ACTIVE_CONTROL` `PINCH_CLICK` Frames Were Missed by Exact-Frame `GESTURE_TRANSITION` (`175 / 281`):**
   - **36.6% (`64/175`; `115/362` overall):** Raw Candidate 3 **actually selected `GESTURE_TRANSITION` as its argmax**, but $P(\text{GT}) \in [0.34, 0.50)$ was suppressed by the `min_transition_prob = 0.50` gate!
   - **35.4% (`62/175`; `137/362` overall):** Raw argmax was `MOVING` because the user initiated clicks during moderate approach motion (`missed_vel` median `109.0 px/s` vs. `hit_vel` median `34.1 px/s`; Candidate 3 assigns a strong negative weight `-0.8101` to `cursor_velocity` for `GESTURE_TRANSITION`).
   - **26.3% (`46/175`; `107/362` overall):** Raw argmax was `STATIONARY` with $P(\text{GT}) < 0.50$ (`stationary_duration_ms` median `0.0 ms` on missed clicks vs. `97.1 ms` on hit clicks).
   - **Only 1.7% (`3/175`)** failed the closing-rate directional guard ($\dot{d}_{\text{pinch}} > +0.05\text{ s}^{-1}$).
   - **Temporal alignment:** Expanding from exact frame to a 300 ms pre-click lookback only lifted `ACTIVE_CONTROL` recall from `37.72%` to `44.48%` (`51.60%` for $\pm 150\text{ ms}$; `55.52%` across the full pinch episode). This is amplified by the ~11 FPS (`91 ms`) ambient exposure cadence, where quick tap-clicks span only 1–2 frames.

2. **Why 1,008 `HOVER` Frames Triggered Overconfident `GESTURE_TRANSITION` ($P(\text{GT})$ Median `0.9893`, P75 `1.0000`):**
   - In [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json), `stationary_duration_ms` has training mean `83.86 ms`, std `307.76 ms`, and weights `STATIONARY: -0.1963`, `MOVING: -0.3406`, **`GESTURE_TRANSITION: +0.5369`**.
   - In [`aircontrol/intent/features.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/intent/features.py), `stationary_duration_ms` accumulates **without an upper bound** during prolonged hand rest — reaching a mean of **`4,047.3 ms`** (median `2,177.8 ms`, P90 `10,740.2 ms`, max `19,295.8 ms` = $+62\sigma$) on those `1,008` `HOVER` frames (and up to `50,814.3 ms` = $+165\sigma$ on the `7,336` proximity-suppressed `HOVER` frames!).
   - Because the frozen kinematic gate accepts `pinch_distance_rate_per_s <= +0.05` (which admits **static zero pinch rate**, $\dot{d}_{\text{pinch}} \approx 0.0$), **100% (`1,008/1,008`)** occurred while fingers rested statically in the `(0.2801, 0.3598]` proximity band (`84.2%` with `stationary_duration_ms > 500 ms`; **`72.8%` with $|\dot{d}_{\text{pinch}}| < 0.05\text{ s}^{-1}$**).
   - **Crucial Consequence:** Raising `min_transition_prob` **cannot** solve this — in a sweep from `0.50` to `0.90`, `PINCH_CLICK` exact recall collapses from `30.65%` to `4.98%` while `639` saturated `HOVER` FPs still survive at $P(\text{GT}) \ge 0.90$. Conversely, requiring **active finger closure ($\dot{d}_{\text{pinch}} \le -0.10\text{ s}^{-1}$)** at the Phase 2 arbitration wrapper eliminates **78.6% (`1,008 -> 216`)** of `HOVER` FPs while preserving **97.2% (`103/106`)** of `PINCH_CLICK` TPs!

### 3.4 Confidence Score Distributions (Agreements vs. Disagreements)

| Population | Count | Mean | Std | P10 | P25 | P50 (Median) | P75 | P90 | P95 | Max |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Agreements (`max_prob`, raw argmax conf.)** | 20,136 | `0.5864` | `0.2122` | `0.4190` | `0.4465` | `0.4923` | `0.6212` | `0.9998` | `1.0000` | `1.0000` |
| **Disagreements (`max_prob`, raw argmax conf.)** | 13,120 | `0.5412` | `0.1672` | `0.3936` | `0.4315` | `0.4936` | `0.5765` | `0.8052` | `0.9998` | `1.0000` |
| **Agreements (`p(emitted_gated_state)`)** | 20,136 | `0.3661` | `0.1978` | `0.0002` | `0.3046` | `0.4453` | `0.4928` | `0.5202` | `0.5507` | `1.0000` |
| **Disagreements (`p(emitted_gated_state)`)** | 13,120 | `0.4993` | `0.1936` | `0.2998` | `0.3926` | `0.4719` | `0.5462` | `0.7904` | `0.9998` | `1.0000` |
| — `STATIONARY` Agreement (`p(STAT)`) | 7,579 | `0.1838` | `0.2067` | `0.0000` | `0.0001` | `0.0654` | `0.3924` | `0.4546` | `0.5577` | `0.8527` |
| — `STATIONARY` Disagreement (`p(STAT)`) | 5,788 | `0.5116` | `0.0910` | `0.4335` | `0.4630` | `0.5020` | `0.5540` | `0.6170` | `0.6606` | `1.0000` |
| — `MOVING` Agreement (`p(MOV)`) | 12,118 | `0.4682` | `0.0486` | `0.4184` | `0.4417` | `0.4720` | `0.5008` | `0.5184` | `0.5313` | `0.8035` |
| — `MOVING` Disagreement (`p(MOV)`) | 5,692 | `0.3728` | `0.0984` | `0.2305` | `0.3126` | `0.3867` | `0.4311` | `0.5017` | `0.5237` | `0.6778` |
| — `GESTURE_TRANSITION` Agreement (`p(GT)`) | 439 | `0.6952` | `0.1502` | `0.5227` | `0.5746` | `0.6510` | `0.7880` | `0.9511` | `0.9905` | `1.0000` |
| — `GESTURE_TRANSITION` Disagreement (`p(GT)`) | 1,640 | `0.8950` | `0.1557` | `0.6067` | `0.8125` | **`0.9947`** | **`1.0000`** | `1.0000` | `1.0000` | `1.0000` |
| **True `PINCH_CLICK` Hits (`p(GT)`)** | 160 | `0.7089` | `0.1537` | `0.5255` | `0.5856` | `0.6754` | `0.8150` | `0.9718` | `0.9911` | `1.0000` |
| **False `HOVER` `GT` Frames (`p(GT)`)** | 1,008 | `0.8774` | `0.1648` | `0.5854` | `0.7549` | **`0.9893`** | **`1.0000`** | `1.0000` | `1.0000` | `1.0000` |

> [!NOTE]
> Notice the inverted calibration signature caused by unbounded `stationary_duration_ms`: `STATIONARY` agreements show low `p(STATIONARY)` (median `0.0654`) because the raw softmax saturated toward `GESTURE_TRANSITION` before the proximity gate remapped them back to `STATIONARY`, while `GESTURE_TRANSITION` disagreements have higher `p(GT)` (median `0.9947`) than genuine `PINCH_CLICK` transitions (median `0.6754`).

### 3.5 Tracking-Loss (`ACTIVE_CONTROL -> SUSPENDED`) & Reacquisition Audit

Across both AC sessions, `118` state transitions occurred (`53` `ACTIVE_CONTROL -> SUSPENDED` tracking losses; `48` `SUSPENDED -> ACTIVE_CONTROL` via 300 ms open-hand reacquisition + `4` via `ui_arm_button`; `7` `DISABLED -> ACTIVE_CONTROL`; `5` `ACTIVE_CONTROL -> DISABLED`; `1` shutdown):

- **150 ms Grace Period (`TRACKING_GRACE`, `148` frames):** **148/148 (`100.0%`)** cleanly executed shadow fallback (`state=None`, `0` active predictions, `0` `GESTURE_TRANSITION`, `0` actions dispatched).
- **Suspended State (`SUSPENDED`, `10,144` frames):**
  - `9,825` frames had `has_tracking=False` $\implies$ **100.0% shadow fallback**.
  - `319` frames had `has_tracking=True` (open hand re-entering during the 300 ms reacquisition timer) $\implies$ **`0` actions dispatched** by `ActionDispatcher` (safety coordinator held lock cleanly). Because `ShadowIntentEngine` did not subscribe to `ControlCoordinator`, it logged observational predictions (`259 MOVING`, `50 STATIONARY`, `10 GESTURE_TRANSITION`) during re-entry — a Phase 2 live engine must explicitly reset/gate on `control_state != ACTIVE_CONTROL`.
- **Reacquisition Restoration (`SUSPENDED -> ACTIVE_CONTROL`, `52` transitions):**
  - **1st Reacquired Frame:** **`0 / 52`** emitted `GESTURE_TRANSITION` (`36 MOVING`, `12 STATIONARY`, `4 None`). Because the hand was continuously tracked during the 300 ms open-hand hold prior to restoration, the feature window was already smoothly populated without discontinuity spikes (`stationary_duration_ms == 0.0` on `40/52` moving re-entries).
  - **First 3 Reacquired Frames (`156` frames):** Only `2` `GESTURE_TRANSITION` frames occurred (Session 1 frames `7716`–`7717`, where the operator executed an intentional `PINCH_CLICK -> PINCH_RELEASE` at `pinch_dist = 0.0993`). Zero phantom clicks during reacquisition.

### 3.6 Gate 7 Continuity Breakdown & Quantitative Explanation of 11.00 FPS Throughput

| Continuity / Timing Metric | Session 1 (48,868 fr) | Session 2 (2,000 fr) | Combined Aggregate (50,868 fr) | Gate 7 Requirement |
| :--- | :---: | :---: | :---: | :---: |
| Captured Camera Frames (`frame_id` span) | `49,288` (`1..49288`) | `2,026` (`1..2026`) | **`51,314`** | — |
| Missing Frame IDs (`frame_id_gaps`) | `420` (366 instances) | `26` (22 instances) | **`446`** (388 instances) | — |
| **Evaluator Gap Ratio (`gaps / processed`)** | `0.8595%` | `1.3000%` | **`0.8768%`** | **`< 5.0%` (PASS)** |
| Gap Ratio of Captured (`gaps / captured`) | `0.8521%` | `1.2833%` | **`0.8692%`** | — |
| Duplicate Frames | `0` | `0` | **`0`** | **`0` (PASS)** |
| Max Gap Length | `3` frames | `5` frames | **`5` frames** | — |
| Gap Size Histogram (`gap_len: count`) | `{1: 322, 2: 34, 3: 10}` | `{1: 21, 5: 1}` | **`{1: 343 (88.4%), 2: 34 (8.8%), 3: 10 (2.6%), 5: 1 (0.3%)}`** | — |
| Stalls $> 100\text{ ms}$ (`capture_end_ns`, evaluator) | `9,795` | `63` | **`9,858`** | Diagnostic |
| Stalls $> 100\text{ ms}$ (`dispatch_end_ns`) | `11,746` | `64` | `11,810` | Diagnostic |
| Wall-Clock Duration / Processed FPS | `4,492.48 s` / `10.88 FPS` | `132.57 s` / `15.09 FPS` | **`4,625.05 s` / `11.00 FPS`** | — |
| **`capture_ms` (`cap.read()` blocking)** | mean `91.58` / P50 `95.82` | mean `65.54` / P50 `64.61` | **mean `90.56` / P50 `95.69` / P90 `111.56` ms** | — |
| **`queue_wait_ms`** | mean `2.52` / P50 `0.097` | mean `14.29` / P50 `0.156` | **mean `2.98` / P50 `0.097` / P90 `0.250` ms** | — |
| **`infer_ms` (MediaPipe Tasks)** | mean `20.50` / P50 `12.54` | mean `40.80` / P50 `37.55` | **mean `21.30` / P50 `12.69` / P95 `55.24` ms** | — |
| **`loop_ms` (Full PipelineWorker Loop)** | mean `21.04` / P50 `12.78` | mean `42.19` / P50 `38.91` | **mean `21.87` / P50 `12.94` / P95 `56.58` ms** | — |
| **`inter_frame_interval` (Evaluator)** | mean `91.93` / P50 `95.72` | mean `66.27` / P50 `64.95` | **mean `90.93` / P50 `95.74` / P95 `113.13` ms** | — |

#### Why Wall-Clock Throughput Averaged 11.00 FPS Despite 21.87 ms Mean Loop Latency (Methodological Transparency)

The `11.00 FPS` wall-clock rate (`90.93 ms` mean inter-frame interval) was **100% producer-paced by DirectShow webcam auto-exposure shutter integration**, **not** pipeline consumer saturation:
1. **`capture_ms` Matches Inter-Frame Interval 1:1:** `VideoCaptureThread` blocked inside `cv2.VideoCapture.read()` for a mean of **`90.56 ms`** (P50 **`95.69 ms`**, consecutive `capture_end_ns` delta mean **`91.03 ms`**) — corresponding directly to $\sim 1/11\text{ s}$ sensor exposure in ambient room light under Windows DirectShow auto-exposure (`exposure=None` $\to$ `CAP_PROP_AUTO_EXPOSURE=0.75`), even though the UVC driver reports nominal `actual_fps=30.0`. Session 2 ran in slightly brighter lighting (`capture_ms` mean `65.54 ms` $\to$ `15.09 FPS`).
2. **Consumer Queue Was Empty $> 90\%$ of the Time:** Aggregate `queue_wait_ms` P50 was **`0.097 ms`** (P75 `0.138 ms`, P90 `0.250 ms`), proving `PipelineWorker` completed inference in `12.94 ms` median (`21.87 ms` mean) and sat idle waiting on `frame_queue.get()` for $\sim 69\text{ ms}$ per frame.
3. **Localized Drop Concentration & Stalls Clarification:** Across the first `35,000` frames of Session 1, `loop_ms` averaged `12.0–17.1 ms` with only **`6` frame drops (`0.017%`)**. Nearly all drops (`409 / 446 = 91.7%`) occurred during a single transient thermal window (`frames 40,000–44,999`, where `loop_ms` rose to `44.46 ms` while `capture_ms` shortened to `73.65 ms`). Similarly, the `9,858` inter-frame deltas $> 100\text{ ms}$ reflect normal ambient auto-exposure pacing (`capture_ms` P90 = `111.56 ms`), not software lockups.

---

## 4. Formal Milestone 6 Phase 1 Acceptance Sign-Off (Step 3)

### Formal Verdict: **`ACCEPTED`**

- **Qualification Scope:** Milestone 6 Phase 1 (Observation-Only Shadow-Mode Integration of Candidate 3 under `m3_pinch_aware` with `0.0%` dispatch authority).
- **Evidence Basis:** `50,868` genuine physical camera frames across two homogeneous AC-unlocked sessions (`48,868` + `2,000`), verified against all 8 fail-closed gates (`logs/m6_phase1_battery_50k_combined_evaluation.json`), `357/357` passing automated tests, and `100.0%` strict deterministic replay on frozen M3 baseline logs `A` and `B`.
- **Operational Boundary Preserved:** Production learned intent remains strictly **`DISABLED`** (`config.intent.enabled = False`, `dispatch_authority = 0.0`). Phase 1 acceptance does **not** activate live learned dispatch authority; live activation requires explicit operator approval of Phase 2.

---

## 5. Milestone 6 Phase 2 Readiness Assessment & Implementation Plan — Design Only (Step 4)

### 5.1 Alignment with Existing Design Docs & Readiness Verdict

Comparing the 50,868-frame behavioral audit against [`docs/MILESTONE_6_LIVE_INTEGRATION_PLAN.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_6_LIVE_INTEGRATION_PLAN.md) and [`docs/MILESTONE_5_OFFLINE_ACCEPTANCE_REPORT.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_5_OFFLINE_ACCEPTANCE_REPORT.md):

#### Recommendation: **`CONDITIONAL-GO`** for Phase 2 (Gated Canary / Safety-Veto Authority + Controlled A/B Pilot)

Advancing directly to the **literal Section 4.1 positive click gate** (`click iff intent == GESTURE_TRANSITION AND pinch_distance <= press_threshold`) is **NO-GO** due to the empirically measured **62.28% click drop rate** and **drag-hold re-trigger risk**. However, advancing Candidate 3 into **Phase 2 under a Gated Canary Arbitration Architecture** — **without altering the frozen Candidate 3 JSON weights (`90eff236...`)** — is **`CONDITIONAL-GO`** subject to the five engineering conditions below.

### 5.2 Behavioral Risks & Required Arbitration Adjustments (From 50,868-Frame Audit)

| # | Audited Behavioral Risk | Quantitative Evidence (50,868 Frames) | Required Phase 2 Mitigation (Outside Frozen Model) |
| :--- | :--- | :--- | :--- |
| **R1** | **Severe False-Negative Click Drops Under Positive Gating** | Exact-frame `GESTURE_TRANSITION` misses **62.28%** (`175/281`) of `ACTIVE_CONTROL` `PINCH_CLICK`s (`55.52%` FNR even with `300 ms` lookback); `36.6%` had raw argmax `GT` with $P(\text{GT}) \in [0.34, 0.50)$, `35.4%` occurred during moderate-speed approach ($v_{\text{p50}} = 109\text{ px/s}$). | **Invert click role from Positive Gate to High-Confidence Transit Veto:** Preserve `PinchDetector`'s `PINCH_DOWN` rising-edge as primary click trigger, and use Candidate 3 to **veto accidental ballistic clicks** only when `learned_state == MOVING` AND `P(MOVING) >= 0.48` AND `cursor_velocity >= 400 px/s` (retains **`98.93%` (`278/281`)** of real clicks; vetoes `1.07%` high-speed transit clicks). |
| **R2** | **Unbounded `stationary_duration_ms` $\implies$ Overconfident Static `HOVER` `GT`** | `1,008` `HOVER` frames emitted `GESTURE_TRANSITION` with $P(\text{GT})$ median `0.9893`, `stationary_duration_ms` median `2,178 ms` (max `19,296 ms`), and `72.8%` near-zero pinch rate ($|\dot{d}_{\text{pinch}}| < 0.05\text{ s}^{-1}$). Would abort `DwellDetector` timers (`require_stationary_intent=True`)! | **Arbitration Active-Closing Guard:** In the Phase 2 `LearnedIntentArbiter` wrapper (keeping frozen model JSON bit-identical), require active closing ($\dot{d}_{\text{pinch}} \le -0.10\text{ s}^{-1}$) to expose `GESTURE_TRANSITION` to downstream consumers; otherwise remap static-rate `GT` to `STATIONARY` (cuts hover FPs by **`-78.6%`** [`1,008 -> 216`] while retaining **`97.2%`** [`103/106`] of `PINCH_CLICK` TPs, and protects dwell stability). |
| **R3** | **Drag/Hold Re-Trigger Hazard in Literal Sec. 4.1 Rule** | `state == GT AND pinch_dist <= 0.28` matched `676 PINCH_DRAG` + `145 PINCH_LATCH` + `7 SCROLL` frames (`828` non-click frames). During `2,530` `PINCH_DRAG` frames, Candidate 3 freely oscillates across all 3 classes. | **Rising-Edge Lock + Drag-State Immunity:** Click onset strictly requires `pinch_event == PinchEvent.PINCH_DOWN` AND `not self._pinch_down_active`. Once `_pinch_down_active == True`, learned intent **cannot** interrupt `PINCH_HOLD`/`PINCH_DRAG` or trigger duplicate `mouse_down`; only `PINCH_UP`, tracking loss ($> 150\text{ ms}$), or E-Stop releases the button. |
| **R4** | **Suspended-State Feature/Prediction Leakage** | `ShadowIntentEngine` emitted `10` `GESTURE_TRANSITION` predictions across `319` `SUSPENDED` re-entry frames because it was decoupled from `ControlCoordinator`. | **Coordinator Safety Callback Subscription:** Wire Phase 2 live learned intent into `ActionDispatcher._on_safety_transition` so any transition out of `ACTIVE_CONTROL` resets the feature window and forces `intent_state = STATIONARY` (zero dispatch authority while `DISABLED` / `SUSPENDED` / `EMERGENCY_STOP`). |
| **R5** | **Live-vs-Replay `PinchDetector` Parity & Ambient FPS Pacing** | `MainWindow.__init__` omitted `depth_consistency_enabled=not is_frozen_m3`, causing live `m3_pinch_aware` logs to differ from stock replay; ambient auto-exposure slowed capture to `11.0 FPS`, starving the `300 ms` feature window (`3` samples vs `9`). | **Parity Fix + Controlled 30 FPS Pilot Protocol:** Reconcile `PinchDetector(..., depth_consistency_enabled=not is_frozen_m3)` in `MainWindow` (or execute Phase 2 strictly on `m4_calibrated` where `depth_consistency_enabled=True` in both live and replay!). Mandate manual exposure / bright lighting (`actual_capture_fps >= 25.0 FPS`) for Phase 2 A/B pilots. |

### 5.3 Phase 2 Safety Invariants, Fallback Triggers & Pre-Registered Acceptance Gates

#### Non-Negotiable Safety Invariants
1. **Decoupled OS Boundary:** Learned intent never calls `ActionBackend` directly; it outputs only `(effective_intent_state, transit_veto_flag, telemetry)` to `ActionDispatcher`.
2. **Double-Confirmation & Edge Integrity:** No OS `mouse_down` without physical `PinchEvent.PINCH_DOWN` + `control_state == ControlState.ACTIVE_CONTROL` + valid coordinator safety epoch.
3. **Drag Immunity:** Active drags (`_pinch_down_active == True`) are 100% immune to learned intent state transitions or transit vetoes.
4. **Fail-Safe Auto-Fallback to Rule Baseline:** Any of the following immediately falls back to deterministic rule-based arbitration (`fallback_triggered=True`, logged in JSONL) with zero crash or stuck mouse button:
   - Model file missing or SHA-256 mismatch vs. `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`.
   - Tracking loss (`has_hand == False`), `TRACKING_GRACE`, `SUSPENDED`, `DISABLED`, or `EMERGENCY_STOP`.
   - Non-finite feature or probability (`NaN`/`Inf`).
   - Single-frame classifier anomaly latency $> 1.0\text{ ms}$ (or rolling mean $> 0.15\text{ ms}$ over 100 frames).
5. **Zero-Downtime Deterministic Rollback:** `--intent-mode rule` (default) or `config.intent.mode = "rule"` (and `config.intent.enabled = False`) instantaneously restores 100% bit-identical M3/M4 behavior.

#### Pre-Registered Phase 2 Acceptance Gates (Canary & A/B Comparative Pilot)

| Phase 2 Gate | Verification Scope | Pre-Registered Pass Criterion |
| :--- | :--- | :--- |
| **G2-1: Frozen Integrity & Rollback** | Unit + `--strict` replay | Frozen `m3_pinch_aware` and `m4_calibrated` (`--intent-mode rule`) replay `100.0%` identically; Candidate 3 SHA-256 unchanged. |
| **G2-2: Click & Drag Safety Harness** | Automated synthetic + recorded replay | `0` clicks without `PINCH_DOWN`; `0` duplicate clicks during `PINCH_HOLD`/`PINCH_DRAG`; `0` prematurely dropped drags; `100%` clean `mouse_up` on `> 150 ms` tracking loss and `Ctrl+Alt+Shift+Q` E-Stop (`< 10 ms`). |
| **G2-3: Transit False-Click Suppression** | Standardized ballistic distractor trial (30 min / 30 FPS) | Accidental ballistic clicks $\le 1$ per 10 min (strictly $\le$ rule baseline) AND intentional stationary/target click retention $\ge 95.0\%$ (FNR $\le 5.0\%$). |
| **G2-4: Dwell Compatibility** | Stationary hover + dwell task (`m4_full`/`m4_calibrated`) | Active-closing guard ensures `0` spurious dwell aborts during 1,000–5,000 ms stationary holds with relaxed fingers. |
| **G2-5: Controlled A/B Physical Pilot** | Paired 39-trial Fitts' Law + distractor battery (`--intent-mode rule` vs. `--intent-mode learned_canary`, $\ge 25\text{ FPS}$ capture) | Learned canary Fitts' throughput $\ge$ M4 rule baseline (non-inferiority margin $-0.05\text{ bits/s}$), target error rate $\le$ baseline, classifier mean latency $\le 0.08\text{ ms}$, Gate 7 drops $< 5.0\%$. |
| **G2-6: Deterministic Replay Parity** | `scripts/replay_session.py --strict` on Phase 2 logs | `100.0%` gesture, cursor, and intent match rate on newly recorded Phase 2 sessions. |

### 5.4 Concrete Engineering Plan (Ready Upon User Approval — Do Not Execute Until Approved)

1. **[`aircontrol/core/config.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/core/config.py):**
   - Extend `IntentConfig` (preserving `enabled: bool = False` and `shadow_mode: bool = False` defaults!) with opt-in `mode: Literal["rule", "shadow", "learned_canary"] = "rule"` plus explicit arbitration parameters (`canary_active_closing_rate_max: float = -0.10`, `canary_transit_veto_enabled: bool = True`, `canary_transit_veto_min_prob: float = 0.48`, `canary_transit_veto_min_velocity_px_s: float = 400.0`, `canary_max_latency_ms: float = 1.0`).
2. **New Module `aircontrol/intent/arbiter.py`:**
   - Implement `LearnedIntentArbiter` wrapping frozen `NumpyLogisticIntentClassifier` (`models/learned_intent_candidate3.json`, verified by SHA-256), enforcing the active-closing guard ($\dot{d}_{\text{pinch}} \le -0.10\text{ s}^{-1}$), high-confidence transit veto (`MOVING` & $P(\text{MOV}) \ge 0.48$ & $v \ge 400\text{ px/s}$), fail-open latency/NaN guard with automatic fallback to `RuleBasedIntentClassifier`, and explicit `reset(reason=...)` lifecycle hook.
3. **[`aircontrol/control/dispatcher.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/control/dispatcher.py):**
   - Accept optional `learned_arbiter: Optional[LearnedIntentArbiter] = None` (default `None`, leaving frozen M3/M4 paths byte-for-byte untouched).
   - Reset `learned_arbiter` inside `_on_safety_transition` and `reset_for_camera_reconnect` whenever `state != ACTIVE_CONTROL`.
   - Apply transit veto strictly on rising-edge `PINCH_DOWN` (never during `_pinch_down_active` / `PINCH_HOLD` / `PINCH_DRAG`) and pass dwell-safe `effective_intent_state` to `DwellDetector`; emit full arbitration telemetry (`arbiter_mode`, `vetoed_by_intent`, `fallback_to_rule`, `dispatch_authority`) in `ActionEvent`.
4. **[`aircontrol/ui/main_window.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/ui/main_window.py) & CLI entrypoint:**
   - Fix `PinchDetector(..., depth_consistency_enabled=not is_frozen_m3)` parity with `DeterministicReplayer`.
   - Wire opt-in CLI flag `--intent-mode {rule,shadow,learned_canary}` (default `rule`; requires explicit operator opt-in).
5. **[`aircontrol/recording/session.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/recording/session.py) & [`aircontrol/recording/replay.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/recording/replay.py):**
   - Record Phase 2 arbitration telemetry (`intent_arbiter`) per frame and replay `learned_canary` deterministically inside `DeterministicReplayer` for `--strict` 100.0% parity.
6. **New Test & Evaluator Suite (`tests/test_milestone6_phase2_canary.py` & `scripts/evaluate_m6_phase2_pilot.py`):**
   - Automated unit/safety tests covering all invariants G2-1 through G2-6 (edge-only gating, drag immunity, static-hover dwell safety, tracking-loss release, E-Stop latch, latency/NaN fallback, instant rollback) and a fail-closed A/B pilot evaluator script.
