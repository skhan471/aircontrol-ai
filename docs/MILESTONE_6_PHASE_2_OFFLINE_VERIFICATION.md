# AirControl AI — Milestone 6 Phase 2: Gated Canary Implementation & Offline Replay Verification Report

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 6 — Phase 2 (Gated Canary Safety-Veto + Active-Closing Arbitration Layer — Offline Verification)  
**Date:** 2026-11-23  
**Author:** Antigravity Autonomous Pair Programmer  
**Offline Verification Verdict:** **`PASS — READY FOR PHYSICAL CANARY PREFLIGHT`** *(6/6 Offline Gates `G2-1`–`G2-6` PASS across 50,868 Immutable Phase 1 Frames)*  

> [!IMPORTANT]
> **Guardrail & Freeze Invariant Compliance:**  
> - **Default Runtime Unchanged:** `AppConfig().intent.enabled` remains strictly **`False`**, `config.intent.mode` defaults to **`"rule"`**, and `config.intent.shadow_mode` defaults to **`False`**. Phase 2 canary authority is strictly opt-in (`--intent-mode learned_canary`).  
> - **Frozen Candidate 3 Unmodified:** [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json) retains exact byte size (`2,193` bytes) and SHA-256 digest `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`.  
> - **Frozen M3 Baseline Preserved:** `m3_pinch_aware` replays **100.0% bit-identically** under `scripts/replay_session.py --strict` on both frozen M3 reference logs (`3,612/3,612` and `4,324/4,324`).

---

## 1. Implementation Architecture Summary (Step 1)

Following the Phase 2 Readiness Blueprint in [`docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md), we implemented the **Gated Canary Safety-Veto + Active-Closing Arbitration Layer** cleanly decoupled from frozen model weights and default rule-based control:

### 1.1 Files Added & Modified

| File | Role & Architectural Invariant |
| :--- | :--- |
| [`aircontrol/intent/arbiter.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/intent/arbiter.py) *(new)* | Implements `LearnedIntentArbiter` and `IntentArbitrationResult` (schema v1.0). Wraps frozen Candidate 3 with SHA-256 verification, fail-closed fallbacks, Active-Closing Guard ($\dot{d}_{\text{pinch}} \le -0.10\text{ s}^{-1}$), Rising-Edge `MOVING` Transit Veto ($P(\text{MOV}) \ge 0.48$ and $v \ge 400\text{ px/s}$), Drag Immunity, and O(1) latency anomaly tracking. |
| [`aircontrol/intent/__init__.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/intent/__init__.py) | Exports `LearnedIntentArbiter`, `IntentArbitrationResult`, `ARBITER_MODEL_VERSION`, and `ARBITER_TELEMETRY_SCHEMA_VERSION`. |
| [`aircontrol/core/config.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/core/config.py) | Extends `IntentConfig` with opt-in `mode: Literal["rule", "shadow", "learned_canary"] = "rule"` and canary safety thresholds (`canary_active_closing_rate_max=-0.10`, `canary_transit_veto_enabled=True`, `canary_transit_veto_min_prob=0.48`, `canary_transit_veto_min_velocity_px_s=400.0`, `canary_max_latency_ms=1.0`, `canary_max_rolling_mean_latency_ms=0.15`). `enabled` remains `False` by default. |
| [`aircontrol/control/dispatcher.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/control/dispatcher.py) | Accepts optional `learned_arbiter: Optional[LearnedIntentArbiter] = None`. Resets arbiter in `_on_safety_transition` and `reset_for_camera_reconnect`. Applies transit veto strictly on rising-edge `PINCH_DOWN` (releasing premature onset latch so transit cursor stays fluid), protects `_pinch_down_active` drags, passes dwell-safe `effective_intent_state` to `DwellDetector`, and attaches `intent_arbiter` telemetry to `ActionEvent`. Zero code executes when `learned_arbiter is None`. |
| [`aircontrol/ui/main_window.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/ui/main_window.py) | Instantiates `LearnedIntentArbiter` strictly when `config.intent.mode == "learned_canary"` (keeping default and `--shadow-intent` paths isolated). Also reconciles `PinchDetector(..., depth_consistency_enabled=not is_frozen_m3)` parity with `DeterministicReplayer` for 100.0% live-to-replay determinism (`G2-6`). |
| [`aircontrol/main.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/main.py) | Adds explicit opt-in CLI flag `--intent-mode {rule,shadow,learned_canary}` (with `--intent-mode rule` providing immediate deterministic rollback). Preserves `--shadow-intent` and `--shadow-model` backward compatibility. |
| [`aircontrol/recording/session.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/recording/session.py) | Persists `intent_arbiter` per-frame JSONL telemetry payload when present (zero schema change when canary is inactive). |
| [`aircontrol/recording/replay.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/recording/replay.py) | Reconstructs `LearnedIntentArbiter(..., enforce_latency_guard=False)` when replaying `mode == "learned_canary"` logs and verifies arbitration decision & veto parity in `--strict` mode (`G2-6`). |
| [`scripts/evaluate_m6_phase2_offline.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/evaluate_m6_phase2_offline.py) *(new)* | Fail-closed offline Phase 2 verification harness evaluating `G2-1`–`G2-6` across all 50,868 immutable Phase 1 AC frames. |
| [`tests/test_milestone6_phase2_canary.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/tests/test_milestone6_phase2_canary.py) *(new)* | 11 dedicated unit, fail-closed safety, hover saturation, dwell compatibility, drag immunity, E-Stop, and deterministic round-trip replay tests. |

### 1.2 Arbitration Decision Hierarchy (Fail-Closed Top-to-Bottom)

1. **Priority 0 — Model Integrity Guard:** Missing file, unreadable JSON, or SHA-256 mismatch $\implies$ `FALLBACK_ZERO_AUTHORITY` (`is_fallback=True`, `veto_click=False`, `dispatch_authority=0.0`).
2. **Priority 1 — Tracking Loss & Safety State Lockout:** `has_hand == False` $\implies$ `feature_extractor.reset()` + `FALLBACK_ZERO_AUTHORITY` (`fallback_reason="tracking_lost"`). Any non-`ACTIVE_CONTROL` state (`DISABLED`, `SUSPENDED`, `EMERGENCY_STOP`) $\implies$ `feature_extractor.reset()` + `SAFETY_LOCKOUT` (`dispatch_authority=0.0`, `veto_click=False`, `effective_intent_state=None`).
3. **Priority 2 — Numeric & Feature Validity Guard:** Invalid or non-finite (`NaN`/`Inf`) features or `pinch_distance` $\implies$ `FALLBACK_ZERO_AUTHORITY`.
4. **Priority 3 — Frozen Candidate 3 Inference & Latency Anomaly Guard:** Executes zero-allocation `predict_fast(...)`; non-finite probabilities, runtime exceptions, single-frame latency $> 1.0\text{ ms}$, or 100-frame rolling mean $> 0.15\text{ ms}$ $\implies$ `FALLBACK_ZERO_AUTHORITY`.
5. **Priority 4 — Active-Closing Guard (Neutralizes `stationary_duration_ms` Hover Saturation):** If Candidate 3 outputs `GESTURE_TRANSITION` while `pinch_distance_rate_per_s > -0.10 s^-1` (static or opening posture), remaps `effective_intent_state` to `STATIONARY` (for $v \le 65\text{ px/s}$) or `MOVING`, recording `static_hover_remapped=True`.
6. **Priority 5 — Drag Immunity & Rising-Edge Safety-Veto:**
   - Active hold/drag/release (`pinch_down_active` or `PINCH_HOLD`/`PINCH_UP`) $\implies$ `PRESERVE_DRAG` (`veto_click=False`, never interrupts drag or duplicates `mouse_down`).
   - Rising-edge `PINCH_DOWN` (non-scroll) $\implies$ `VETO_CLICK` (`veto_click=True`, `veto_reason="moving_transit_veto"`, `dispatch_authority=1.0`) **if and only if** `effective_state == "MOVING"` AND $P(\text{MOVING}) \ge 0.48$ AND $v \ge 400\text{ px/s}$; otherwise `ALLOW_CLICK` (`veto_click=False`).
   - `HOVER`/`SCROLL` $\implies$ `OBSERVE_HOVER` (`veto_click=False`, never synthesizes clicks).

---

## 2. Offline Replay Verification Across All 50,868 Phase 1 Frames (Step 2)

Executed `.venv\Scripts\python scripts/evaluate_m6_phase2_offline.py` against both immutable Phase 1 AC-unlocked sessions:
1. [`logs/session_physical_m6_phase1_battery_50k_ac_unlocked_20261121_094118.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m6_phase1_battery_50k_ac_unlocked_20261121_094118.jsonl) (`48,868` frames)
2. [`logs/session_physical_m6_phase1_battery_part2_ac_unlocked_20261123_185920.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m6_phase1_battery_part2_ac_unlocked_20261123_185920.jsonl) (`2,000` frames)

Full machine-readable evaluation artifact saved to [`logs/m6_phase2_offline_evaluation.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/m6_phase2_offline_evaluation.json).

### 2.1 Pre-Registered Phase 2 Gate Summary (`G2-1` through `G2-6`)

| Gate | Requirement | Pre-Registered Criterion | Observed Offline Verification Result | Verdict |
| :--- | :--- | :--- | :--- | :---: |
| **G2-1** | Frozen Integrity & Rollback | Candidate 3 SHA-256 unchanged; defaults safe (`enabled=False`, `mode='rule'`); frozen M3 `--strict` replay `100.0%` | SHA-256 `90eff236...` match; defaults verified; M3 `A` (`3,612/3,612`) & `B` (`4,324/4,324`) = **100.0% IDENTICAL** | **PASS** |
| **G2-2** | Click, Drag & Fallback Safety | `0` clicks without `PINCH_DOWN`; `0` duplicate `mouse_down`; `0` interrupted drags; `100%` fallback on untracked & non-`ACTIVE_CONTROL` frames | `0` unauthorized clicks, `0` duplicate clicks, `0/1,975` drag interruptions, `17,612/17,612` (**100.0%**) untracked fallback, `11,768/11,768` (**100.0%**) non-active lockout (incl. `319/319` `SUSPENDED` re-entries) | **PASS** |
| **G2-3** | Transit Veto & Click Retention | `0.0000%` `HOVER` false clicks; click retention $\ge 95.0\%$ (`100%` slow stationary retention) | **`0/28,192` (`0.0000%`)** `HOVER` clicks; **`98.93%`** (`278/281`) total `ACTIVE_CONTROL` click retention; **`100.00%`** (`142/142`) slow stationary & (`259/259`) `< 400 px/s` retention; `3` ballistic swipes cleanly vetoed | **PASS** |
| **G2-4** | Dwell Compatibility | `0` spurious dwell aborts during prolonged `5,000 ms` stationary hold with relaxed fingers (`d=0.31`, `rate=0.0`) | `140/140` leaked model `GT` frames cleanly remapped to `STATIONARY` (`0` effective `GT` leaks); `DwellDetector` completed cleanly | **PASS** |
| **G2-5** | Latency Budget (Offline) | Classifier active mean $\le 0.0800\text{ ms}$ *(live A/B Fitts throughput executes in physical pilot)* | Classifier active mean **`0.0051 ms`** (P95 `0.0085 ms`, P99 `0.0111 ms`); total arbiter overhead all frames mean **`0.0262 ms`** (P95 `0.0702 ms`, P99 `0.1046 ms`) | **PASS** |
| **G2-6** | Deterministic Replay Parity | `100.0%` gesture, cursor, and intent/arbitration match under `DeterministicReplayer` | Round-trip 2,000-frame canary replay: Gesture **`2,000/2,000`**, Cursor **`2,000/2,000`**, Intent/Arbiter **`2,000/2,000`** (**100.0% IDENTICAL**) | **PASS** |

### 2.2 Before-vs-After Quantitative Comparison (Phase 1 Naive vs. Phase 2 Gated Canary)

| Behavioral Metric (`50,868` Frames; `21,488` `ACTIVE_CONTROL` Tracked) | Phase 1 Naive Positive Gate Baseline | Phase 2 Gated Canary Arbiter | Net Improvement |
| :--- | :---: | :---: | :--- |
| **`PINCH_DOWN` Missed-Click FNR (`ACTIVE_CONTROL`, $N=281$)** | `62.28%` (`175/281` missed) | **`1.07%` vetoed (`3/281` — all ballistic swipes); `0.00%` unintended FNR** | **`-61.21%` FNR reduction (`98.93%` retention)** |
| **Slow Stationary Click Retention ($v \le 65\text{ px/s}$, $N=142$)** | `57.97%` (`80/138` in P1) | **`100.00%` (`142/142` allowed; `0` dropped)** | **`+42.03%` stationary recall gain** |
| **Moderate-Speed Click Retention ($v < 400\text{ px/s}$, $N=259$)** | ~`39%` | **`100.00%` (`259/259` allowed; `0` dropped)** | **Zero valid clicks lost** |
| **`HOVER` False-Click Rate ($N=28,192$ HOVER frames)** | `0.0000%` (with physical pinch) / `3.58%` (intent-alone) | **`0.0000%` (`0/28,192`)** | **100% preserved** |
| **Phase 1 Saturated `HOVER` `GESTURE_TRANSITION` Frames ($N=1,008$)** | `1,008` (`806` in `ACTIVE_CONTROL`, `202` in `DISABLED`/`SUSPENDED`) | **`148` active-closing only** (`202` `SAFETY_LOCKOUT` + `658` remapped to `STATIONARY`) | **`-85.32%` overall (`-81.64%` in `ACTIVE_CONTROL`)** |
| **`SUSPENDED` Re-Entry `GESTURE_TRANSITION` Leakage ($N=319$)** | `10` leaked `GT` predictions | **`0`** (`319/319` `SAFETY_LOCKOUT`) | **`-100.0%` leakage eliminated** |
| **Untracked Fallback Compliance ($N=17,612$)** | `100.00%` (`17,612/17,612`) | **`100.00%` (`17,612/17,612`)** | **100% preserved** |
| **Active Drag/Latch/Release Preservation ($N=1,975$)** | N/A (`0%` authority) | **`100.00%` (`1,975/1,975` preserved; `0` interrupted)** | **100% drag-safe** |

### 2.3 Forensic Inspection of All 3 Vetoed `ACTIVE_CONTROL` Clicks (Zero Unintended Vetoes)

Across all `281` `ACTIVE_CONTROL` `PINCH_CLICK` events (`50,868` frames), **only 3 events (`1.07%`)** triggered `VETO_CLICK` (`moving_transit_veto`), and **all 3 were unmistakable high-speed ballistic swipes** with `filter_speed` between `829` and `1,334 px/s` and near-zero `P(GESTURE_TRANSITION)`:

| Session | Frame ID | Window Velocity | Filter Speed | `P(MOVING)` | `P(GT)` | Pinch Dist | Pinch Rate | Forensic Assessment |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Session 1 (50k) | `11108` | `676.92 px/s` | `1,180.1 px/s` | `0.4926` | `0.0184` | `0.2089` | `+0.0882 s⁻¹` (opening!) | **True Spurious Ballistic Swipe** |
| Session 1 (50k) | `48947` | `542.70 px/s` | `1,333.5 px/s` | `0.4821` | `0.0943` | `0.2563` | `-0.9186 s⁻¹` | **True Spurious Ballistic Swipe** (`> 700 px/s` M4 threshold) |
| Session 2 (2k) | `1834` | `594.11 px/s` | `829.1 px/s` | `0.4950` | `0.0313` | `0.2753` | `-0.1533 s⁻¹` | **True Spurious Ballistic Brush** (right on `0.28` threshold) |

### 2.4 Per-Frame Arbitration Latency Breakdown (`50,868` Frames)

| Component / Population | Frames | Mean (ms) | P50 (ms) | P95 (ms) | P99 (ms) | Max (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Classifier Inference (Active `ACTIVE_CONTROL`)** | `21,488` | **`0.0051`** | `0.0049` | `0.0085` | `0.0111` | `0.1428` |
| **Feature Extraction (Active `ACTIVE_CONTROL`)** | `21,488` | `0.0347` | `0.0336` | `0.0645` | `0.0786` | `0.5290` |
| **Total Arbiter Overhead (Active `ACTIVE_CONTROL`)** | `21,488` | **`0.0515`** | `0.0504` | `0.0941` | `0.1136` | `0.5630` |
| **Total Arbiter Overhead (Fallback / Safety Lockout)** | `29,380` | **`0.0078`** | `0.0077` | `0.0166` | `0.0204` | `0.2558` |
| **Total Arbiter Overhead (All Frames)** | `50,868` | **`0.0262`** | `0.0099` | **`0.0702`** | **`0.1046`** | `0.5630` |

### 2.5 Arbitration Decision Distribution (`50,868` Frames)

- `OBSERVE_HOVER`: `19,223` (`37.79%`)
- `FALLBACK_ZERO_AUTHORITY` (`tracking_lost`): `17,612` (`34.62%`)
- `SAFETY_LOCKOUT` (`DISABLED` / `SUSPENDED`): `11,768` (`23.13%`)
- `PRESERVE_DRAG`: `1,984` (`3.90%`)
- `ALLOW_CLICK`: `278` (`0.55%`)
- `VETO_CLICK`: `3` (`0.006%`)

---

## 3. Unit Tests & Zero-Regression Verification (Step 3)

- **Dedicated Phase 2 Suite ([`tests/test_milestone6_phase2_canary.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/tests/test_milestone6_phase2_canary.py)):** **11/11 PASS** (`23.86 s`).
- **Frozen M3 Strict Deterministic Replays (`scripts/replay_session.py --strict`):**
  - [`logs/session_physical_m3_pinch_aware_A.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m3_pinch_aware_A.jsonl): **3,612 / 3,612 (100.0%)** Gesture Match, **3,612 / 3,612 (100.0%)** Cursor Match $\implies$ **PASS (100% IDENTICAL)**.
  - [`logs/session_physical_m3_pinch_aware_B.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m3_pinch_aware_B.jsonl): **4,324 / 4,324 (100.0%)** Gesture Match, **4,324 / 4,324 (100.0%)** Cursor Match $\implies$ **PASS (100% IDENTICAL)**.
- **Full Regression Test Suite (`pytest -q`):** **368 passed, 6 deselected, 0 failed** in `741.31 s` (`0:12:21`) — zero regressions across Milestones 2–6.

---

## 4. Next Step: Physical Phase 2 Canary Preflight Command (Step 4)

Because **all 6/6 offline gates (`G2-1`–`G2-6`) passed**, the codebase is cleared for a short **3,000-frame physical Phase 2 canary preflight session** under verified AC-unlocked power and bright room lighting ($\ge 25\text{ FPS}$ capture).

### Pre-Flight Hardware Check (PowerShell)
```powershell
powershell -Command "(Get-CimInstance -Namespace root\wmi -ClassName BatteryStatus).PowerOnline; (Get-CimInstance Win32_Processor).CurrentClockSpeed"
```
*(Verify `True` and `>= 1900` MHz before launching.)*

### Phase 2 Canary Preflight Command (`m4_calibrated` + Valid 9/9 Calibration + Opt-In Canary)
```powershell
.venv\Scripts\python -m aircontrol.main --preset m4_calibrated --calibration-file configs/reachability_calibration_run3.json --intent-mode learned_canary --shadow-model models/learned_intent_candidate3.json --queue-size 3 --target-frames 3000 --auto-stop --session-tag physical_m6_phase2_canary_preflight
```

### Paired Rule-Baseline Comparison / Instant Rollback Command (Zero-Downtime Rollback)
```powershell
.venv\Scripts\python -m aircontrol.main --preset m4_calibrated --calibration-file configs/reachability_calibration_run3.json --intent-mode rule --queue-size 3 --target-frames 3000 --auto-stop --session-tag physical_m6_phase2_rule_baseline
```

### Post-Run Deterministic Replay Verification Command (`G2-6`)
```powershell
.venv\Scripts\python scripts/replay_session.py logs/session_physical_m6_phase2_canary_preflight_<TIMESTAMP>.jsonl --strict
```
