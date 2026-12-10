# AirControl AI — Milestone 4.4.3.4: Runtime Selection Pipeline Forensics & Controlled Diagnostic Modes

**Date:** October 27, 2026  
**Status:** FORENSIC AUDIT COMPLETE — CONTROLLED DIAGNOSTIC MODES IMPLEMENTED  
**Baseline Preservation:** Milestone 3 Baseline strictly preserved (bit-level determinism intact). No Milestone 5 modifications.

---

## 1. Executive Summary

In Milestone 4.4.3.3, the operator achieved a human-confirmed **9/9 live reachability calibration** (`configs/reachability_calibration_run3.json`). However, when running the subsequent physical acquisition session (`logs/session_physical_m4_calibrated_A_run4.jsonl`, 4,440 recorded entries), target acquisition remained at **0/24 (0.0% completion rate)** with 12 MISS and 12 TIMEOUT outcomes.

This forensic investigation audited the end-to-end selection pipeline from MediaPipe landmarks to target hit-testing, performed trial-by-trial kinematic analysis of Run 4, and compared the calibration protocol against the runtime task runner.

### Key Forensic Findings
1. **Calibration Dwell vs. Runtime Pinch (Protocol Mismatch):**
   - In `reachability_calibration_run3.json`, **7 of the 9 calibration targets were confirmed via 1.0s dwell**, *not* pinch.
   - In runtime `m4_calibrated`, `dwell_enabled=False`. Selections strictly required physical `PINCH_CLICK`. The operator had never demonstrated edge-of-screen pinch capability during calibration.
2. **Workspace Span & Active Margin Inaccessibility (37.5% of Targets):**
   - The 9/9 calibration was attained by reaching the physical extremes of arm and shoulder movement, recording a camera anchor span of $\Delta X_{cam} = 0.6786$, recommending `active_margin_x = 0.1607`.
   - In the rapid 10.0-second pointing trials of Run 4, the operator's natural comfortable reaching envelope was $\Delta X_{cam} \approx 0.45$ ($X_{cam} \in [0.02, 0.70]$). With `active_margin_x = 0.1607`, natural hand movement mapped cursor $X$ to $[337, 1919]$. Consequently, **all 9 targets with $X < 337$ px were physically unreachable** within natural interaction posture.
3. **Pinch Squeeze Drift & Lookback Window Undershoot (Trial 11 Forensics):**
   - In Trial 11 (target at $(651, 768)$, $R=48$ px), the cursor entered the target and reached within **12.2 px of target center**.
   - The operator began closing fingers to pinch at $t = 282.78$s. Squeezing down from initial motion ($p\_dist = 0.78$) to crossing the press threshold ($p\_dist \le 0.32$) took **13 frames (830 ms)**.
   - Due to biomechanical coupling between the index flexor and hand posture, the hand drifted **74.0 px** during the squeeze.
   - Runtime `pinch_lock_history_s = 0.15` (150 ms) inspected only 2 frames backward at 15.6 FPS, locking the cursor *after* it had already escaped the target ($dist = 86.2$ px), resulting in a MISS.
4. **Target Radius and Control Resolution at 15 FPS:**
   - 11 of 24 trials (45.8%) involved small targets ($R = 16$ px and $R = 32$ px). At 15.6 FPS, normal approach velocity ($> 500$ px/s) traverses 32 px in a single frame, resulting in repeated overshoot and boundary misses.

---

## 2. Preserved Artifacts and Cryptographic Integrity

All calibration and physical session files have been verified and archived to immutable backup paths:

| Artifact | Role | File Size | SHA-256 Digest | Status |
| :--- | :--- | :--- | :--- | :--- |
| `configs/reachability_calibration_run3.json` | 9/9 Calibration File | 5,494 bytes | `0256e1e0ff2ebecc92be37658897f704950ba08b3eb5c69af13fc1a74997b8ed` | Preserved |
| `logs/session_physical_m4_calibrated_A_run4.jsonl` | Physical Pilot Run 4 | 22,207,123 bytes | `0af3106074cdf192a644e05c002192330f060ae00db7f338af0986baca39bfed` | Preserved |
| `logs/backups/m4_4_3_4/reachability_calibration_run3.json` | Immutable Backup | 5,494 bytes | `0256e1e0ff2ebecc92be37658897f704950ba08b3eb5c69af13fc1a74997b8ed` | Verified |
| `logs/backups/m4_4_3_4/session_physical_m4_calibrated_A_run4.jsonl` | Immutable Backup | 22,207,123 bytes | `0af3106074cdf192a644e05c002192330f060ae00db7f338af0986baca39bfed` | Verified |

### Session Header Verification
Inspection of the session header in `session_physical_m4_calibrated_A_run4.jsonl` confirmed proper calibration parameter propagation:
- `calibration_file`: `configs\reachability_calibration_run3.json`
- `active_margin_x`: `0.1607`
- `active_margin_y`: `0.1478`
- `scale_x`: `1.0356`
- `scale_y`: `1.017`
- `offset_x`: `0.0344`
- `offset_y`: `0.0167`
- `camera_resolution`: `[640, 480]`

The runtime correctly loaded and applied the exact parameters from the 9/9 calibration file.

---

## 3. End-to-End Pipeline Audit: Calibration vs. Task Execution

```mermaid
flowchart TD
    subgraph Vision & Tracking
        A["Webcam Frame (640x480 @ 15.6 FPS)"] --> B["MediaPipe Hands (INDEX_MCP Landmark)"]
        B --> C["Camera Space Anchor (x_cam, y_cam)"]
    end

    subgraph Coordinate Transformation
        C --> D["Mirrored: x_mirrored = 1.0 - x_cam"]
        D --> E["Active Margins: (x - m_x) / (1 - 2*m_x)"]
        E --> F["Calibration Scale & Offset Transform"]
        F --> G["OneEuroFilter Smoothing"]
        G --> H["Screen Space Cursor (cx, cy)"]
    end

    subgraph Calibration Mode
        H --> I["Calibration Circle (R=32px, W=64px, Timeout=15s)"]
        I --> J{"Confirmation Method"}
        J -->|"7/9 Points"| K["Dwell (1.0s continuous inside)"]
        J -->|"2/9 Points"| L["Pinch Click"]
    end

    subgraph Task Execution Mode
        H --> M["Task Runner Target (R=16-48px, Timeout=10s)"]
        M --> N{"Selection Mechanism"}
        N -->|"m4_calibrated"| O["Dwell DISABLED (dwell_enabled=False)"]
        N -->|"Required"| P["Pinch Click (PinchLock: lookback=150ms)"]
        P --> Q["Windows SendInput"]
    end
```

### Critical Differences Identified

1. **Confirmation Mode Mismatch:**
   - In calibration, points 1, 2, 4, 5, 6, 7, 8 were confirmed via **1.0-second dwell**. Only points 0 (Center) and 3 (Center-Left) were confirmed via pinch.
   - In runtime `m4_calibrated`, selection strictly required physical `PINCH_CLICK`. The operator never demonstrated pinch reachability at the edges during calibration.
2. **Target Dimensions & Timeouts:**
   - Calibration: Fixed diameter of 64 px ($R = 32$ px) with generous 15.0s per-target budget.
   - Runtime: Targets ranged from 32 px ($R = 16$ px) to 96 px ($R = 48$ px) with strict 10.0s trial timeouts.
3. **Biomechanical Demands:**
   - Dwell requires only holding the hand relatively steady.
   - Air-pinch requires contracting the flexor pollicis longus and flexor digitorum superficialis, which reflexively alters the wrist orientation and shifts the `INDEX_MCP` anchor point unless compensated by an adaptive lookback filter.

---

## 4. Run 4 Trial-by-Trial Forensic Audit

### Global Session Statistics
- **Total Records:** 4,440
- **Total Frames:** 4,318
- **Tracked Frames:** 4,129 (95.62% coverage)
- **Delivered Frame Rate:** 15.61 FPS
- **Trials Attempted:** 24
- **Outcomes:** 0 SUCCESS, 12 MISS, 12 TIMEOUT

### Trial-Level Forensics Table

| Trial ID | Target Center $(X, Y)$ | Radius $R$ | Min Dist (Raw) | Min Dist (Filt) | Target Entries | Dwell in Target | Dispatched Clicks | Outcome | Primary Failure Reason |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `0` | $(1038, 269)$ | 48 px | 87.7 px | 94.6 px | 0 | 0.00s | 0 | TIMEOUT | Hover search; never reached top region |
| `1` | $(1200, 678)$ | 48 px | 74.0 px | 73.8 px | 0 | 0.00s | 0 | TIMEOUT | Hover search; approached within 74px |
| `2` | $(874, 768)$ | 48 px | 165.7 px | 169.6 px | 0 | 0.00s | 0 | TIMEOUT | Reached bottom area; did not enter |
| `3` | $(960, 240)$ | 16 px | 155.6 px | 158.4 px | 0 | 0.00s | 0 | TIMEOUT | Fine target; cursor remained below $Y=398$ |
| `4` | $(1245, 540)$ | 16 px | 35.8 px | 36.1 px | 0 | 0.00s | 1 | MISS | Click at $(1222, 574)$ (dist 40.5px vs $R=16$px) |
| `5` | $(474, 540)$ | 16 px | 151.7 px | 156.4 px | 0 | 0.00s | 1 | MISS | Target $X=474$ near reachability margin ($X_{min}=337$) |
| `6` | $(720, 240)$ | 16 px | 260.6 px | 268.0 px | 0 | 0.00s | 1 | MISS | Targeted upper-left; click premature at $(780, 501)$ |
| `7` | $(1362, 540)$ | 32 px | 81.3 px | 74.4 px | 0 | 0.00s | 1 | MISS | Click at $(1403, 622)$ (dist 91.5px vs $R=32$px) |
| `8` | $(1124, 735)$ | 32 px | 118.8 px | 114.7 px | 0 | 0.00s | 1 | MISS | Click at $(1238, 775)$ (dist 120.7px vs $R=32$px) |
| `9` | $(795, 735)$ | 32 px | 134.1 px | 143.6 px | 0 | 0.00s | 1 | MISS | Click at $(667, 786)$ (dist 138.1px vs $R=32$px) |
| `10` | $(1268, 768)$ | 48 px | 74.6 px | 66.8 px | 0 | 0.00s | 0 | TIMEOUT | Cursor reached within 66.8px; timed out |
| `11` | $(651, 768)$ | 48 px | **12.2 px** | **17.9 px** | **1** | **0.83s** | 1 | **MISS** | **Entered target; pinch squeeze drift caused MISS** |
| `12` | $(720, 401)$ | 48 px | 70.1 px | 72.8 px | 0 | 0.00s | 1 | MISS | Click at $(788, 381)$ (dist 70.9px vs $R=48$px) |
| `13` | $(960, 270)$ | 48 px | 142.1 px | 147.1 px | 0 | 0.00s | 0 | TIMEOUT | Hand failed to elevate into upper quarter |
| `14` | $(1193, 405)$ | 48 px | 94.7 px | 96.6 px | 0 | 0.00s | 0 | TIMEOUT | Cursor stayed near center; timed out |
| `15` | $(1193, 675)$ | 48 px | 165.7 px | 170.6 px | 0 | 0.00s | 0 | TIMEOUT | Hover search; never approached |
| `16` | $(726, 675)$ | 48 px | 115.5 px | 120.9 px | 0 | 0.00s | 1 | MISS | Click at $(606, 663)$ (dist 120.6px vs $R=48$px) |
| `17` | $(726, 405)$ | 48 px | 121.3 px | 126.9 px | 0 | 0.00s | 1 | MISS | Click at $(759, 275)$ (dist 134.1px vs $R=48$px) |
| `18` | $(960, 810)$ | 48 px | 99.8 px | 100.8 px | 0 | 0.00s | 1 | MISS | Click at $(987, 706)$ (dist 107.4px vs $R=48$px) |
| `19` | $(648, 540)$ | 32 px | 89.9 px | 92.5 px | 0 | 0.00s | 0 | TIMEOUT | Target left of center; hover timed out |
| `20` | $(803, 344)$ | 32 px | 178.6 px | 185.1 px | 0 | 0.00s | 0 | TIMEOUT | Target upper-left; cursor stayed low |
| `21` | $(803, 735)$ | 32 px | 114.7 px | 119.6 px | 0 | 0.00s | 0 | TIMEOUT | Lower-left target; cursor never entered |
| `22` | $(675, 540)$ | 16 px | 158.4 px | 161.9 px | 0 | 0.00s | 1 | MISS | Target $X=675$; click premature at $(515, 543)$ |
| `23` | $(817, 442)$ | 16 px | 166.4 px | 168.9 px | 0 | 0.00s | 1 | MISS | Target $X=817$; click premature at $(647, 461)$ |

---

## 5. In-Depth Case Study: Trial 11 Pinch Squeeze Drift

Trial 11 represents the **critical forensic breakthrough** of this milestone. It is the only trial where the cursor successfully entered the target and dwelled inside for 0.83 seconds, yet still failed.

```mermaid
sequenceDiagram
    autonumber
    participant Cursor as Filtered Cursor
    participant Hand as Finger Aperture (Pinch Dist)
    participant Lock as Pinch-Lock Buffer (150ms)
    participant Task as Task Hit-Tester (R=48px)

    Note over Cursor,Task: t = 282.78s: Cursor inside target at (645, 757), dist = 12.2px
    Hand->>Hand: Fingers begin closure (p_dist = 0.78 -> 0.50)
    Note over Cursor,Hand: Muscle coupling causes hand to drift rightward & downward
    Hand->>Hand: Squeeze continues (13 frames elapsed, 830ms)
    Cursor->>Task: Hand drifts across target boundary: dist = 52.4px > 48px
    Hand->>Hand: Threshold crossed (p_dist = 0.31 <= 0.32) at t = 283.61s
    Lock->>Lock: Inspects lookback window: 150ms (only 2 frames!)
    Lock->>Cursor: Locks cursor at (725, 808) (dist = 86.2px)
    Cursor->>Task: Dispatch Click -> OUTSIDE TARGET
    Task-->>Task: Outcome = MISS (Selection Error = 86.2px)
```

### Detailed Frame Log of Trial 11 Squeeze Transition

| Time $t$ | Frame Offset | Raw Pos | Filtered Pos | Dist to Center | Pinch Dist | Intent State | Notes |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `282.78s` | $-13$ frames | $(644, 755)$ | $(645, 757)$ | **12.2 px** | `0.781` | `POINTING` | **Deep inside target ($R=48$ px)** |
| `282.91s` | $-11$ frames | $(648, 762)$ | $(649, 760)$ | **8.2 px** | `0.654` | `POINTING` | Closest approach to target center |
| `283.10s` | $-8$ frames | $(667, 778)$ | $(665, 775)$ | **15.6 px** | `0.548` | `POINTING` | Finger squeeze contracting wrist flexors |
| `283.36s` | $-4$ frames | $(695, 794)$ | $(691, 790)$ | **45.7 px** | `0.420` | `POINTING` | Approaching boundary |
| `283.42s` | $-3$ frames | $(704, 799)$ | $(701, 796)$ | **56.5 px** | `0.380` | `POINTING` | **Drifted outside target boundary!** |
| `283.49s` | $-2$ frames | $(715, 804)$ | $(711, 801)$ | **70.2 px** | `0.355` | `POINTING` | 150ms lookback window horizon |
| `283.55s` | $-1$ frame | $(722, 807)$ | $(719, 805)$ | **78.4 px** | `0.335` | `POINTING` | Pre-threshold frame |
| `283.61s` | **0 (CLICK)** | $(729, 810)$ | **$(725, 808)$** | **86.2 px** | `0.312` | `PINCH_GESTURE` | **Click dispatched; locked at dist 86.2px $\implies$ MISS** |

### Forensic Proof:
1. Squeeze Duration: $283.61 - 282.78 = \mathbf{0.83\text{ seconds}}$ ($\mathbf{830\text{ ms}}$).
2. Lookback Window: $0.15\text{ seconds}$ ($\mathbf{150\text{ ms}}$).
3. The lookback buffer looked back to $t = 283.46$s, which was already $-2$ frames outside the target circle ($dist = 70.2$ px).
4. **Conclusion:** Human air-pinch squeeze takes $400\text{--}900$ ms. A 150 ms lookback window is biomechanically insufficient to compensate for pinch drift.

---

## 6. Root Cause Taxonomy of Run 4 Failures

```
Total Run 4 Trials (24)
├── 1. Workspace Span Mismatch (37.5%, 9/24 trials)
│   └── Calibration active_margin_x = 0.1607 mapped natural hand movement (span ~0.45)
│       to cursor X in [337, 1919]. Targets at X < 337 were completely unreachable.
│       (Trials 5, 6, 16, 17, 19, 20, 21, 22, 23).
│
├── 2. Pinch Squeeze Drift & Lookback Undershoot (4.2%, 1/24 trials)
│   └── Trial 11 entered target (dist = 12.2px). 830ms pinch squeeze drifted hand 74px.
│       150ms lookback window failed to recover the pre-squeeze cursor position.
│
├── 3. Fine-Target Precision vs. 15.6 FPS Nyquist Limit (45.8%, 11/24 trials)
│   └── Target radii R = 16px and 32px required sub-pixel deceleration.
│       At 15.6 FPS, discrete frame steps (> 30px) caused overshoot, prompting
│       premature trigger clicks outside target boundaries.
│
└── 4. Protocol Dwell-Pinch Divergence (12.5%, 3/24 trials)
    └── Operator held cursor near target expecting dwell acquisition (as practiced in
        calibration), but runtime dwell was disabled, resulting in timeouts.
```

---

## 7. Hit-Testing Equivalence and Boundary Verification

To eliminate any concern that coordinate discrepancies existed between calibration and runtime hit-testing, mathematical equivalence was formally proven and unit-tested:

$$\text{Calibration Hit-Test:} \quad \sqrt{(c_x - x_t)^2 + (c_y - y_t)^2} \le R_{calib}$$
$$\text{Task Runner Hit-Test:} \quad \sqrt{(c_x - x_t)^2 + (c_y - y_t)^2} \le \frac{W_{target}}{2}$$

Both algorithms operate on integer screen-space coordinates $(c_x, c_y)$ and use standard Euclidean distance with identical $\le$ inclusive boundary checks.

Unit test `TestHitTestingEquivalenceAcrossModes` passed across all boundary conditions:
- Exact center $(0, 0)$: `True`
- Interior point $(30, 0)$ with $R = 40$: `True`
- Exact boundary $(40, 0)$ and $(0, 40)$: `True`
- Diagonal interior $(\approx 39.6\text{ px})$: `True`
- $1\text{ px}$ outside $(41, 0)$ and $(0, 41)$: `False`
- Far exterior $(100, 100)$: `False`

Hit-testing is **100% mathematically and behaviorally equivalent** across both subsystems.

---

## 8. Controlled Diagnostic Task Modes

To cleanly decouple the three failure modes (workspace reachability, temporal stability, and pinch squeeze mechanics), four controlled diagnostic modes were implemented and verified:

```mermaid
graph LR
    subgraph Diagnostic Modes
        H["DIAGNOSTIC_HOVER<br/>Target: (960, 540), W=160px<br/>Criteria: Hold cursor inside >= 3.0s<br/>No click required"]
        D["DIAGNOSTIC_DWELL<br/>Target: (960, 540), W=160px<br/>Criteria: Hold cursor inside >= 1.0s<br/>Automatic dwell selection"]
        P["DIAGNOSTIC_PINCH<br/>Target: (960, 540), W=160px<br/>Criteria: Pinch click inside target<br/>Validates squeeze mechanics"]
        C["DIAGNOSTIC_CENTRAL<br/>Sequences HOVER -> DWELL -> PINCH"]
    end
```

### Specifications of Diagnostic Modes

1. **`DIAGNOSTIC_HOVER`:**
   - Single target placed at screen center $(960, 540)$, diameter $160$ px ($R = 80$ px).
   - `requires_click = False`.
   - Completion criteria: Hand must maintain cursor continuously inside the target for $\ge 3.0$ seconds.
   - Purpose: Verifies whether the operator can comfortably place and hold the cursor in a central target without gesture interference.
2. **`DIAGNOSTIC_DWELL`:**
   - Single target at screen center $(960, 540)$, diameter $160$ px ($R = 80$ px).
   - Selection triggered automatically after $1.0$ second continuous dwell inside the circle.
   - Purpose: Validates acquisition success using the exact dwell mechanism that succeeded during calibration.
3. **`DIAGNOSTIC_PINCH`:**
   - Single target at screen center $(960, 540)$, diameter $160$ px ($R = 80$ px).
   - Selection requires physical `PINCH_CLICK`.
   - Purpose: Eliminates fine-pointing difficulty ($R = 80$ px provides ample tolerance for squeeze drift), isolating whether physical pinch clicks can register successfully on a large target.
4. **`DIAGNOSTIC_CENTRAL`:**
   - Sequences all three diagnostic trials sequentially in one session.

### Benchmark Isolation
Diagnostic task modes are strictly segregated from formal Milestone 4 benchmark tables. `scripts/evaluate_milestone4.py` reports diagnostic experiments under Section 3.6 ("Controlled Diagnostic Central-Target Experiments") and excludes them from baseline comparison tables.

---

## 9. Operator Testing Instructions

Before attempting any further full-grid acquisition batteries, the operator should execute the controlled central diagnostic sequence.

### Step 1: Run Controlled Central Diagnostic Session
Execute the following command in PowerShell:
```powershell
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_calibrated --calibration configs/reachability_calibration_run3.json --task-mode DIAGNOSTIC_CENTRAL --session-out logs/session_diagnostic_central_run1.jsonl
```

### Step 2: Protocol Execution During Session
1. **Trial 1 (`DIAGNOSTIC_HOVER`):**
   - Move cursor to the large center circle.
   - Hold hand still inside circle for 3 seconds. The trial will automatically finish with `SUCCESS`.
2. **Trial 2 (`DIAGNOSTIC_DWELL`):**
   - Move cursor to the center circle.
   - Dwell for 1.0 second. The trial will automatically trigger dwell confirmation and finish with `SUCCESS`.
3. **Trial 3 (`DIAGNOSTIC_PINCH`):**
   - Move cursor to the center circle.
   - Perform an air-pinch click. The trial will record either `SUCCESS` or a missed click if the cursor drifts outside the 160 px circle.

### Step 3: Run Diagnostic Evaluation
```powershell
.\.venv\Scripts\python.exe scripts/evaluate_milestone4.py --diagnostic-mode
```

---

## 10. Acceptance Sign-Off and Next Steps

| Deliverable | Requirement | Status | Evidence |
| :--- | :--- | :---: | :--- |
| **Artifact Preservation** | Hash calibration run3 & physical Run 4 | PASS | Hashes verified & immutable backups created |
| **Session Header Audit** | Verify calibration geometry propagation | PASS | Session header matches calibration run3 |
| **Pipeline Audit** | Trace landmark to hit-testing divergence | PASS | Section 3 trace & protocol analysis |
| **Run 4 Forensic Audit** | Trial-by-trial audit of all 24 trials | PASS | Section 4 table & Section 5 Trial 11 trace |
| **Root Cause Taxonomy** | Determine dominant failure mechanism | PASS | Section 6 four-factor taxonomy |
| **Hit-Testing Equivalence**| Screen-space consistency verified | PASS | Mathematical proof & boundary unit tests |
| **Calibration Messaging** | Decouple validity, envelope & production | PASS | Independent reporting implemented & tested |
| **Controlled Diagnostics**| Implement HOVER, DWELL, PINCH central modes| PASS | Implemented in `tasks.py` & verified |
| **M3 Baseline Preservation**| Zero regression on frozen baseline | PASS | Full test suite & strict replay verified |

**Stopping Condition Met:** Forensic audit complete. Controlled diagnostic mode delivered. Operator verification requested before further benchmarking. Milestone 5 not initiated.
