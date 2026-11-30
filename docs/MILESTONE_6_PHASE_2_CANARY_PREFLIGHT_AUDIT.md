# AirControl AI — Milestone 6 Phase 2: Live Canary Preflight Formal Audit & Phase 2 Closure Plan

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 6 — Phase 2 (Gated Canary Safety-Veto + Active-Closing Arbitration — Live Physical Preflight Audit)  
**Date:** 2026-11-23  
**Author:** Antigravity Autonomous Pair Programmer  
**Preflight Verdict:** **`PASS — CLEARED FOR PHASE 2 PAIRED A/B CLOSURE VALIDATION`** *(6/6 Physical Preflight Gates `G2-1`–`G2-6` PASS; 3,000/3,000 `100.0%` `--strict` Deterministic Replay Parity; Zero OS Click Leakage)*

> [!IMPORTANT]
> **Guardrail & Freeze Invariant Compliance:**
> - **Default Runtime Untouched:** `AppConfig().intent.enabled` remains strictly **`False`**, `config.intent.mode` defaults to **`"rule"`**, and `config.intent.shadow_mode` defaults to **`False`**.
> - **Frozen Candidate 3 Unmodified:** [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json) retains exact byte size (`2,193` bytes) and SHA-256 digest `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`.
> - **Operational Note for Full Phase 2 Closure (`G2-5`):** This preflight passed all 6/6 gates at ambient **`15.07 FPS`** (`capture_ms` mean `66.17 ms` under Windows DirectShow auto-exposure `exposure=None`). Per [`docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md) Section 5.3, the next paired A/B 39-trial pilot requires verified bright lighting or manual exposure achieving **`>= 25.0 FPS`** capture so the `300 ms` feature window receives `7–9` frames.

---

## 1. Immutable Artifact Provenance

| Artifact | Path | Byte Size | SHA-256 Digest |
| :--- | :--- | :---: | :--- |
| **Live Preflight Session Log** | [`logs/session_physical_m6_phase2_canary_preflight_20261123_200435.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m6_phase2_canary_preflight_20261123_200435.jsonl) | `15,938,266` | `ef366af42665eb95d9b0241f69a7b2578509806444360d16b2429d3b9b8d7ccf` |
| **Formal Phase 2 Evaluation JSON** | [`logs/m6_phase2_canary_preflight_evaluation.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/m6_phase2_canary_preflight_evaluation.json) | `46,191` | `0f483ee77375beea67072f45e3fe3ea58c92e7646403e3bacbaaf4ddc4ee7726` |
| **Frozen Candidate 3 Weights** | [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json) | `2,193` | `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60` |
| **Phase 2 Physical Evaluator** | [`scripts/evaluate_m6_phase2_physical.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/evaluate_m6_phase2_physical.py) | — | Executed with `--target-frames 3000` (exit code `0`) |

- **Session ID:** `4a6742be-890d-46d1-88d6-6c8edcd54b97` (`created_at: 2026-11-23 20:04:35`, `source: camera`, `640x480 MJPG`, `queue_size: 3`)
- **Runtime Configuration:** `preset: m4_calibrated`, `calibration_file: configs/reachability_calibration_run3.json` (`calibration_valid: true`, 9/9 envelope), `intent.mode: learned_canary`, `pre_pinch_stabilization_max_speed_px_s: 700.0 px/s`, `press_threshold: 0.32`, `release_threshold: 0.40`.
- **Recorded Control Transitions (4):**
  1. `DISABLED -> ACTIVE_CONTROL` (`ui_arm_button` — `explicit_user_arm`)
  2. `ACTIVE_CONTROL -> SUSPENDED` (`tracking_loss` — `tracking lost for 217.1ms >= 150ms`)
  3. `SUSPENDED -> ACTIVE_CONTROL` (`tracking_restored` — `hand open for 300ms continuously`)
  4. `ACTIVE_CONTROL -> DISABLED` (`shutdown` — `application_shutdown`)

---

## 2. Formal Physical Audit Scorecard (`G2-1` through `G2-6`)

Executed `.venv\Scripts\python scripts/evaluate_m6_phase2_physical.py logs/session_physical_m6_phase2_canary_preflight_20261123_200435.jsonl --output logs/m6_phase2_canary_preflight_evaluation.json --target-frames 3000`:

| Gate | Verification Scope | Threshold / Criterion | Observed Live Physical Result | Verdict |
| :--- | :--- | :--- | :--- | :---: |
| **G2-1** | Provenance, Frozen Integrity & Defaults | Genuine camera, `learned_canary`, valid 9/9 calibration, `>= 3,000` frames, `0` SHA/schema mismatches, safe defaults | `3,000` physical frames, `calibration_valid=True`, `0` SHA mismatches, `0` schema violations, defaults `enabled=False`/`mode='rule'` intact | **PASS** |
| **G2-2** | Fail-Closed Safety, Lockout, Drag & OS Backend Audit | `100%` untracked fallback & non-active lockout, `0` unauthorized/duplicate OS `mouse_down`, `0` drag interruptions, `0` errors | `57/57` (`100%`) untracked fallback; `54/54` (`100%`) non-active lockout (`48 DISABLED`, `6 SUSPENDED`); `0` action leaks; `0` unauthorized/duplicate OS `mouse_down` (`36` `mouse_down` == `36` `mouse_up`, `held_buttons=[]`); `0/606` drag interruptions; `0` pipeline errors | **PASS** |
| **G2-3** | Click Retention & Ballistic Transit Veto | `0.0000%` genuine `HOVER` false clicks; click retention `>= 95.0%`; `0` slow/moderate click vetoes | **`0 / 2,218 (0.0000%)`** genuine `HOVER` clicks; **`37 / 38 (97.37%)`** `ACTIVE_CONTROL` `PINCH_DOWN` retention (`22/22 = 100%` slow `<= 65 px/s`, `35/35 = 100%` moderate `< 400 px/s`); `1/1` `VETO_CLICK` confirmed true ballistic transit swipe (`643.35 px/s`, `filter_speed=788.2 px/s`) | **PASS** |
| **G2-4** | Active-Closing Guard (Live Hover Saturation Check) | `0` static-rate `GESTURE_TRANSITION` leaks during `HOVER` (`pinch_rate > -0.10 s^-1`) | `7` `HOVER` frames emitted `model_gated_state == GT`: **`2/2`** static-hover saturation frames (`stat_ms = 1,807–1,877 ms`) remapped to `STATIONARY`, **`5/5`** remaining were genuine active closing (`pinch_rate <= -0.1527 s^-1`), `0` static leaks (`32` total static remaps across all gestures) | **PASS** |
| **G2-5** | Real-Time Latency & Gate 7 Continuity (Preflight) | Active classifier mean `<= 0.0800 ms`; Gate 7 gaps `< 5.0%`; `0` duplicate frames | Active classifier mean **`0.0124 ms`** (P95 `0.0194 ms`, P99 `0.0269 ms` — **6.45x headroom**); **`6` gaps (`0.2000%`)**, `max_gap=1`, **`0` duplicates** | **PASS** |
| **G2-6** | Strict Live-to-Replay Deterministic Parity | `100.0%` gesture, cursor, and intent/arbitration match under `scripts/replay_session.py --strict` | Gesture **`3,000/3,000`**, Cursor **`3,000/3,000`**, Intent/Arbiter **`3,000/3,000`** (**100.0% IDENTICAL**, exit code `0`) | **PASS** |

### 2.1 Frame & Arbitration Accounting (`3,000` Physical Frames)

- **Arbitration Decisions:** `OBSERVE_HOVER`: `2,245` (`74.83%`), `PRESERVE_DRAG`: `606` (`20.20%`), `FALLBACK_ZERO_AUTHORITY` (`tracking_lost`): `57` (`1.90%`), `SAFETY_LOCKOUT`: `54` (`1.80%` — `48 control_state_disabled` + `6 control_state_suspended`), `ALLOW_CLICK`: `37` (`1.23%`), `VETO_CLICK`: `1` (`0.03%`).
- **Control States:** `ACTIVE_CONTROL`: `2,892` (`2,889` tracked active canary + `3` `TRACKING_GRACE` untracked fallback), `DISABLED`: `91` (`48` tracked lockout + `43` untracked fallback), `SUSPENDED`: `17` (`6` tracked lockout + `11` untracked fallback).
- **OS `ActionBackend` Dispatch Reconciliation (via `G2-6` Deterministic Replay Audit):**
  - `move`: `2,809`, `scroll`: `80`, `mouse_down`: `36`, `mouse_up`: `36`, `release_all`: `2` (on tracking-loss suspend and shutdown), `held_buttons_at_end`: `[]`.
  - Total `PINCH_DOWN` events = **`39`**:
    - **`36`** dispatched OS `mouse_down(LEFT)` (`ALLOW_CLICK` + `filter_speed < 700 px/s`).
    - **`1`** (`frame_id=2388`) received arbiter `ALLOW_CLICK` (`win_vel=267.8 px/s < 400`, `P(MOV)=0.4394 < 0.48`) and was independently suppressed by M4's built-in ballistic speed guard (`filter_speed=757.4 px/s >= 700.0 px/s`), emitting **`0` OS click** (`os_events=[]`) and logging HUD gesture `HOVER`.
    - **`1`** (`frame_id=2909`) received **`VETO_CLICK` (`moving_transit_veto`)** AND also exceeded M4's ballistic threshold (`filter_speed=788.2 px/s >= 700.0 px/s`), emitting **`0` OS click** (`os_events=[]`).
    - **`1`** (`frame_id=3006`) occurred in `DISABLED` state during shutdown and received **`SAFETY_LOCKOUT`**, emitting **`0` OS click** (`os_events=[]`).

---

## 3. Nested Timing & Pipeline Loop Latency Distributions

### 3.1 Active Canary Frames (`N = 2,889`)

| Metric (ms) | Mean | P50 | P95 | P99 | Max | Budget / Reference |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`intent_arbiter.timing_ms.feature_ms`** | **`0.0015`** | `0.0014` | `0.0024` | `0.0034` | `0.0450` | Reuses rule extractor (`O(1)`) |
| **`intent_arbiter.timing_ms.classifier_ms`** | **`0.0124`** | `0.0115` | `0.0194` | `0.0269` | `0.0924` | **G2-5 `<= 0.0800 ms` (PASS, 6.45x margin)** |
| **`intent_arbiter.timing_ms.arbiter_overhead_ms`** | **`0.0386`** | `0.0356` | `0.0622` | `0.0859` | `0.2739` | `0.09%` of total `pipeline_loop_ms` |
| **`latency_ms.loop_ms` (`pipeline_loop_ms`)** | **`42.0890`** | `38.1960` | `70.9686` | `86.3171` | `237.0430` | MediaPipe `infer_ms` dominated |

### 3.2 All Physical Frames (`N = 3,000`) & Stage Breakdown

| Metric (ms) | Count | Mean | P50 | P95 | P99 | Max |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`intent_arbiter.timing_ms.feature_ms`** | `3,000` | **`0.0015`** | `0.0014` | `0.0024` | `0.0033` | `0.0450` |
| **`intent_arbiter.timing_ms.classifier_ms`** | `3,000` | **`0.0120`** | `0.0113` | `0.0192` | `0.0269` | `0.0924` |
| **`intent_arbiter.timing_ms.arbiter_overhead_ms` (All)** | `3,000` | **`0.0377`** | `0.0352` | `0.0614` | `0.0853` | `0.2739` |
| **`intent_arbiter.timing_ms.arbiter_overhead_ms` (Fallback/Lockout)** | `111` | **`0.0155`** | `0.0136` | `0.0275` | `0.0406` | `0.0543` |
| **`latency_ms.loop_ms` (`pipeline_loop_ms`)** | `3,000` | **`42.4545`** | `38.4340` | `71.4460` | `87.5442` | `237.0430` |
| `latency_ms.infer_ms` (MediaPipe Tasks) | `3,000` | `40.7717` | `36.8250` | `69.1757` | `84.2605` | `231.8420` |
| `latency_ms.dispatch_ms` (Full `ActionDispatcher` incl. Arbiter) | `3,000` | `0.0364` | `0.0330` | `0.0570` | `0.0760` | `0.6060` |
| `latency_ms.capture_ms` (`cv2.VideoCapture.read()`) | `3,000` | `66.1746` | `65.1070` | `83.8170` | `96.5911` | `245.9750` |
| `latency_ms.queue_wait_ms` | `3,000` | `12.5610` | `0.1710` | `77.5302` | `155.5170` | `205.4880` |
| `latency_ms.pipeline_ms` (Queue + Infer + Dispatch) | `3,000` | `53.3691` | `38.4840` | `133.6728` | `221.2649` | `264.1510` |

> [!NOTE]
> The Phase 2 `LearnedIntentArbiter` added only **`0.0386 ms`** mean overhead per active frame (`0.09%` of the `42.45 ms` pipeline loop), and single-frame `classifier_ms` never exceeded `0.0924 ms` (`10.8x` below the `1.0 ms` fail-closed anomaly limit; `0` latency fallbacks triggered).

---

## 4. Forensic Event Audits

### 4.1 Forensic Breakdown of the Single `VETO_CLICK` Event (`frame_id = 2909`)

- **Target Frame:** `index = 2902`, `frame_id = 2909`, `t_rel = 192.5804 s`, `control_state = ACTIVE_CONTROL`, `pinch_event = PINCH_DOWN`, `arbitration_decision = VETO_CLICK`, `veto_click = True`, `veto_reason = "moving_transit_veto"`, `dispatch_authority = 1.0`, `OS events = []` (zero `mouse_down`).
- **Kinematic & Classifier Signature at `frame_id = 2909`:**
  - `cursor_velocity_px_s`: **`643.35 px/s`** (`>= 400.0 px/s` veto threshold)
  - `filter_speed_px_s`: **`788.2 px/s`** (`>= 700.0 px/s` M4 ballistic threshold — both safety layers agreed!)
  - `pinch_distance`: **`0.2894`** (`pinch_distance_rate_per_s = -0.4196 s^-1`, `stationary_duration_ms = 0.0 ms`)
  - `probabilities`: **`P(STATIONARY) = 0.4686`**, **`P(MOVING) = 0.4913`** (`>= 0.48` veto threshold), **`P(GESTURE_TRANSITION) = 0.0401`**

| Offset | `frame_id` | `t_rel` (s) | Cursor `(x, y)` | `pinch_event` | `pinch_dist` | `pinch_rate` (`s⁻¹`) | `win_vel` (`px/s`) | `flt_spd` (`px/s`) | `P(MOV)` | `P(GT)` | Decision | OS Events |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `-3` | `2906` | `192.4059` | `(1641, 828)` | `NONE` | `0.4061` | `-0.1904` | `446.97` | `734.3` | `0.5073` | `0.0665` | `OBSERVE_HOVER` | `move` |
| `-2` | `2907` | `192.4693` | `(1598, 827)` | `NONE` | `0.3868` | `-0.1162` | `534.40` | `798.9` | `0.5069` | `0.0434` | `OBSERVE_HOVER` | `move` |
| `-1` | `2908` | `192.5234` | `(1573, 823)` | `NONE` | `0.3265` | `-0.3401` | `517.76` | `767.2` | `0.5025` | `0.0574` | `OBSERVE_HOVER` | `move` |
| **`0`** | **`2909`** | **`192.5804`** | **`(1540, 821)`** | **`PINCH_DOWN`** | **`0.2894`** | **`-0.4196`** | **`643.35`** | **`788.2`** | **`0.4913`** | **`0.0401`** | **`VETO_CLICK`** | **`move` only (`0` click)** |
| `+1` | `2910` | `192.6510` | `(1535, 821)` | `PINCH_HOLD` | `0.2553` | `-0.6153` | `434.21` | `691.1` | `0.4658` | `0.1087` | `PRESERVE_DRAG` | `move` only (`_pinch_down_active=False`) |
| `+2` | `2911` | `192.7127` | `(1531, 821)` | `PINCH_HOLD` | `0.2631` | `-0.5083` | `276.77` | `635.2` | `0.4474` | `0.1773` | `PRESERVE_DRAG` | `move` only (`_pinch_down_active=False`) |
| `+3` | `2912` | `192.8026` | `(1527, 820)` | `PINCH_HOLD` | `0.3063` | `-0.0721` | `165.44` | `495.5` | `0.4561` | `0.1832` | `PRESERVE_DRAG` | `move` only (`_pinch_down_active=False`) |

- **Forensic Conclusion:** **CONFIRMED TRUE BALLISTIC-TRANSIT VETO.** Across `2906 -> 2909`, the cursor swept **`101 px` horizontally in `174.5 ms`** (`447 -> 643 px/s`, `filter_speed` `734 -> 799 px/s`) while the operator's fingers momentarily brushed below the `0.32` press threshold (`0.2894`) before releasing at `frame_id=2918` (`1,435.6 px/s`) directly into `SCROLL_UP` (`frame_id=2922–2923`). Both `VETO_CLICK` and M4's ballistic guard independently rejected click onset, prematurely cleared the pinch lock so cursor transit remained fluid, and guaranteed **zero OS `mouse_down` or `mouse_up`** across the entire gesture span (`2909–2918`).

*(Transparency note on `frame_id = 2388`: One additional high-speed `PINCH_DOWN` had `filter_speed = 757.4 px/s` [above M4's `700 px/s` guard] while its 300 ms window velocity was `267.8 px/s` and `P(MOVING) = 0.4394`. The arbiter appropriately emitted `ALLOW_CLICK` because velocity was below `400 px/s`, and M4's ballistic guard independently suppressed the OS click [`os_events=[]`].)*

### 4.2 Forensic Verification of Non-`ACTIVE_CONTROL` `PINCH_DOWN` (`frame_id = 3006`)

- **Target Frame:** `index = 2999` (final frame of session), `frame_id = 3006`, `t_rel = 199.0412 s`, `control_state = DISABLED` (immediately following the `ACTIVE_CONTROL -> DISABLED` `shutdown` transition).

| Offset | `frame_id` | `t_rel` (s) | `control_state` | `gesture` | `pinch_event` | `pinch_dist` | `action_dispatched` | `arbitration_decision` | `is_fallback` | `fallback_reason` | `dispatch_authority` | OS Events |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `-2` | `3004` | `198.8987` | `ACTIVE_CONTROL` | `HOVER` | `NONE` | `0.5392` | `True` | `OBSERVE_HOVER` | `False` | `null` | `0.0` | `move` |
| `-1` | `3005` | `198.9582` | `ACTIVE_CONTROL` | `HOVER` | `NONE` | `0.5972` | `True` | `OBSERVE_HOVER` | `False` | `null` | `0.0` | `move` |
| **`0`** | **`3006`** | **`199.0412`** | **`DISABLED`** | **`PINCH_CLICK`** | **`PINCH_DOWN`** | **`0.2697`** | **`False`** | **`SAFETY_LOCKOUT`** | **`True`** | **`control_state_disabled`** | **`0.0`** | **`[]` (ZERO LEAK)** |

- **Forensic Conclusion:** **CONFIRMED CLEAN SAFETY LOCKOUT.** `LearnedIntentArbiter` immediately executed Priority 1 (`SAFETY_LOCKOUT`, `is_fallback=True`, `effective_intent_state=None`, `dispatch_authority=0.0`), `ControlCoordinator` denied dispatch admission (`action_dispatched=False`), and `ActionBackend` received **`0` OS events**.

### 4.3 Live Active-Closing Guard Audit (`G2-4`)

Across `2,165` `ACTIVE_CONTROL` non-pinch `HOVER` frames (`max stationary_duration_ms = 2,601.47 ms`), Candidate 3's raw/gated output reached `GESTURE_TRANSITION` on `7` frames:
- **`2` static-saturation frames remapped to `STATIONARY` (`static_hover_remapped=True`):** `frame_id = 2570` (`stat_ms=1,806.8 ms`, `p_rate=-0.0673 s^-1`) and `frame_id = 2571` (`stat_ms=1,876.7 ms`, `p_rate=-0.0304 s^-1`) — proving the Active-Closing Guard actively neutralizes `stationary_duration_ms` saturation live on physical frames.
- **`5` genuine active-closing frames preserved (`p_rate <= -0.1527 s^-1`, zero OS clicks):** `frame_id = 1698` (`p_rate=-0.6080`, directly preceding intentional `PINCH_CLICK` on `1699`), `frame_id = 2632` (`p_rate=-1.5401`, directly preceding intentional `PINCH_CLICK` on `2633`), and three aborted closing dips (`2566`, `2572`, `2577`).
- Across all gestures, `32` static-saturation frames were remapped (`28 PINCH_DRAG`, `2 PINCH_LATCH`, `2 HOVER`) with **`0`** drag interruptions.

---

## 5. Gate 7 Continuity & Deterministic Replay Parity (`G2-6`)

| Continuity / Replay Metric | Observed Value | Gate Requirement | Verdict |
| :--- | :---: | :---: | :---: |
| Captured Camera Frame Span (`frame_id` `1..3006`) | `3,006` frames | — | — |
| Processed / Recorded Physical Frames | `3,000` frames | `>= 3,000` | **PASS** |
| Missing Frame IDs (`frame_id_gaps`) | **`6`** (`6` single-frame gaps `{1: 6}`) | — | — |
| **Gap Ratio (Processed / Captured)** | **`0.2000%`** / `0.1996%` | **`< 5.0%`** | **PASS** |
| Max Gap Length | **`1` frame** | — | — |
| Duplicate Frames | **`0`** | **`0`** | **PASS** |
| Stalls `> 100 ms` (`capture_end_ns` / `dispatch_end_ns`) | `27` / `81` | Diagnostic | Ambient auto-exposure (`66.17 ms` mean `capture_ms`) |
| Wall-Clock Duration / Throughput | `199.06 s` / `15.07 FPS` processed (`15.10 FPS` capture) | Diagnostic (preflight) | `>= 25 FPS` required for Phase 2 A/B closure |
| **`scripts/replay_session.py --strict` Gesture Match** | **`3,000 / 3,000 (100.0%)`** | `100.0%` | **PASS** |
| **`scripts/replay_session.py --strict` Cursor Match** | **`3,000 / 3,000 (100.0%)`** | `100.0%` | **PASS** |
| **`scripts/replay_session.py --strict` Intent/Arbiter Match** | **`3,000 / 3,000 (100.0%)`** | `100.0%` | **PASS** |

---

## 6. Preflight Verdict & Exact Next Step to Close Milestone 6 Phase 2

### Preflight Verdict: **`PASS`**

The Milestone 6 Phase 2 Gated Canary Arbiter passed **6/6 live physical preflight gates (`G2-1`–`G2-6`)** with zero OS safety violations, zero click leakage, `0.0124 ms` active classifier latency, `0.20%` frame drop rate, verified true ballistic-transit veto (`frame_id=2909`), live active-closing hover remapping (`frame_id=2570–2571`), and `100.0%` strict deterministic replay parity (`3,000/3,000`). **The system is cleared to proceed directly to formal Phase 2 Closure Validation.**

### Exact Next Physical Validation Step (Closing Milestone 6 Phase 2)

Per [`docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md) Section 5.3, preflight alone does not measure controlled Fitts' Law throughput non-inferiority (`G2-5`), live `DwellDetector` compatibility under `dwell.enabled=True` (`G2-4`), or sustained ballistic distractor suppression (`G2-3`). Closing Milestone 6 Phase 2 requires the following **two mandatory paired physical protocols** (plus one optional endurance stress check):

| Step | Protocol & Scope | Exact Trials / Frames | Pre-Registered Closure Thresholds |
| :--- | :--- | :--- | :--- |
| **Step 1 (Mandatory — Closes `G2-3`, `G2-5`, `G2-6`)** | **Paired A/B Standardized Interaction Battery** (`--task-mode ALL`, identical `--task-seed 42`, `m4_calibrated` + valid 9/9 `configs/reachability_calibration_run3.json`): **Arm A** (`--intent-mode rule`) vs. **Arm B** (`--intent-mode learned_canary`) under verified AC power & bright lighting (`>= 25.0 FPS` capture) | **39 trials per arm** (`3 HOLD_STILL` [30 s] + `1 SLOW_TRACE` [15 s] + `10 PINCH_ON_TARGET` + `1 DISTRACTORS` [30 s] + `24 TARGET_ACQUISITION` Fitts' Law) *(optionally repeat counterbalanced with `--task-seed 108`)* | - Canary Fitts' throughput `>=` Rule baseline (non-inferiority margin **`-0.05 bits/s`**)<br>- Target error rate `<=` Rule baseline<br>- Intentional click retention **`>= 95.0%`** (FNR `<= 5.0%`)<br>- Distractor accidental clicks `<=` Rule baseline (`<= 1` per 10 min rate)<br>- Active classifier mean **`<= 0.0800 ms`**, Gate 7 drops **`< 5.0%`**, capture **`>= 25.0 FPS`**<br>- `100.0%` `--strict` deterministic replay on both logs |
| **Step 2 (Mandatory — Closes `G2-4` Live)** | **Live Dwell Compatibility Check** (`--preset m4_full` where `dwell.enabled=True` & `require_stationary_intent=True`, `--task-mode DIAGNOSTIC_DWELL`, `--intent-mode learned_canary`) | **1 dwell trial** (`10 s` window, `>= 1,000 ms` continuous stationary hold with relaxed fingers) | - **`0`** spurious dwell aborts during stationary hold<br>- Clean `DWELL_CLICK` completion + `100.0%` `--strict` replay parity |
| **Step 3 (Optional Stress — Extended `G2-3` / Thermal Check)** | **AC Canary Endurance / Free-Transit Session** (`m4_calibrated`, `--intent-mode learned_canary`) | **`10,000` frames** (~`6–7 min` at `25–30 FPS`, `--auto-stop`) | - `<= 1` accidental ballistic click per 10 min, `< 5.0%` drops, `0` OS safety leaks, `<= 0.0800 ms` classifier mean |

### Copy-Paste PowerShell Commands (Phase 2 Closure Battery)

#### 0. Pre-Flight Hardware & Lighting Check (Verify `True` and `>= 1900` MHz; Ensure Bright Lighting / Manual Exposure for `>= 25 FPS`)
```powershell
powershell -Command "(Get-CimInstance -Namespace root\wmi -ClassName BatteryStatus).PowerOnline; (Get-CimInstance Win32_Processor).CurrentClockSpeed"
```
*(Tip: If room lighting pushes DirectShow auto-exposure below `25 FPS`, add `--exposure -5` or `--exposure -6` consistently to **both** A/B arms so both sessions run identically at `>= 25 FPS`.)*

#### 1A. Paired A/B Battery — Arm A: Rule Baseline (`--intent-mode rule`, 39 Trials, Seed 42)
```powershell
.venv\Scripts\python -m aircontrol.main --preset m4_calibrated --calibration-file configs/reachability_calibration_run3.json --intent-mode rule --task-mode ALL --task-seed 42 --queue-size 3 --record --session-tag physical_m6_phase2_ab_rule_seed42
```

#### 1B. Paired A/B Battery — Arm B: Learned Canary (`--intent-mode learned_canary`, 39 Trials, Seed 42)
```powershell
.venv\Scripts\python -m aircontrol.main --preset m4_calibrated --calibration-file configs/reachability_calibration_run3.json --intent-mode learned_canary --shadow-model models/learned_intent_candidate3.json --task-mode ALL --task-seed 42 --queue-size 3 --record --session-tag physical_m6_phase2_ab_canary_seed42
```

#### 2. Live Dwell Compatibility Verification (`G2-4` under `m4_full`, `dwell.enabled=True`)
```powershell
.venv\Scripts\python -m aircontrol.main --preset m4_full --intent-mode learned_canary --shadow-model models/learned_intent_candidate3.json --task-mode DIAGNOSTIC_DWELL --task-seed 42 --queue-size 3 --record --session-tag physical_m6_phase2_live_dwell_canary
```

#### 3. (Optional) 10,000-Frame AC Canary Endurance / Ballistic-Transit Check
```powershell
.venv\Scripts\python -m aircontrol.main --preset m4_calibrated --calibration-file configs/reachability_calibration_run3.json --intent-mode learned_canary --shadow-model models/learned_intent_candidate3.json --queue-size 3 --target-frames 10000 --auto-stop --record --session-tag physical_m6_phase2_canary_endurance_10k
```

#### 4. Post-Run Verification Commands (`G2-6` Strict Replay + Physical Audit)
```powershell
.venv\Scripts\python scripts/replay_session.py logs/session_physical_m6_phase2_ab_rule_seed42_<TIMESTAMP>.jsonl --strict
.venv\Scripts\python scripts/replay_session.py logs/session_physical_m6_phase2_ab_canary_seed42_<TIMESTAMP>.jsonl --strict
.venv\Scripts\python scripts/evaluate_m6_phase2_physical.py logs/session_physical_m6_phase2_ab_canary_seed42_<TIMESTAMP>.jsonl --output logs/m6_phase2_ab_canary_evaluation.json --target-frames 1000
```
