# AirControl AI — Milestone 6 Phase 1 Gate 7 Persistent Failure Forensic Report

**Document ID:** `DOC-M6-P1-GATE7-CORRECTIVE-20261112`  
**Date:** 2026-11-12  
**Target Milestone:** Milestone 6 — Phase 1: Shadow-Mode Integration  
**Investigated Recording:** `logs/session_physical_m6_phase1_shadow_battery_part1_20261111_193150.jsonl` (50,000 frames)  
**Evaluation Report:** `logs/milestone6_phase1_part1_validation.json`  
**Frozen Model Target:** Candidate 3 (`models/learned_intent_candidate3.json`)  
**Frozen Model SHA-256:** `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`  
**Final Status:** **BLOCKED** (7/8 Acceptance Gates PASS; Gate 7 FAIL)

---

## 1. Executive Summary & Verdict

Following the resolution of the earlier Gate 5 (`GATE_5_SAFETY_CONFIG`) configuration issue, a fresh 50,000-frame physical confirmation recording was executed under `--preset m3_pinch_aware`. The run completed 50,000 physical frames, successfully verifying 7 out of 8 pre-registered acceptance gates.

However, the session failed **Gate 7 (`GATE_7_DROPS_AND_CONTINUITY`)** due to **12,154 dropped camera frames (24.308% gap ratio)**, exceeding the strict $\le 5.0\%$ threshold. Consequently, Milestone 6 Phase 1 remains **BLOCKED**.

### Acceptance Gate Scorecard (Part 1 Confirmation Run)

| Gate ID | Acceptance Gate | Configured Threshold / Criterion | Observed Metric | Gate Status |
| :--- | :--- | :--- | :--- | :--- |
| **Gate 1** | Target Frame Count | $\ge 50,000$ physical frames | **50,000 physical frames** | **PASS** |
| **Gate 2** | Hardware Provenance | Genuine camera (`source="camera"`, index $\ge 0$) | DirectShow Camera Index 0 (640x480 MJPG) | **PASS** |
| **Gate 3** | Zero Dispatch Authority | $0.0\%$ authority, 0 injected clicks | **0.0% authority**, 0 injected clicks | **PASS** |
| **Gate 4** | Model Integrity | Bit-identical Candidate 3 SHA-256 on 100% frames | `90eff236...` (0 mismatches, 0 schema errors) | **PASS** |
| **Gate 5** | Production Safety Config | `intent.enabled = False`, `shadow_mode = True` | Verified disabled across all 50,000 frames | **PASS** |
| **Gate 6** | Classifier Active Latency | Mean $\le 0.0800\text{ ms}$ across active frames | **Mean 0.0156 ms** (P50: 0.0131 ms, P95: 0.0289 ms) | **PASS** |
| **Gate 7** | Continuity & Frame Drops | 0 duplicates, dropped frame ratio $< 5.0\%$ | **0 duplicates, 12,154 dropped frames (24.308%)** | **FAIL** |
| **Gate 8** | Pipeline Error Invariant | 0 error records during execution | **0 pipeline errors** | **PASS** |
| **OVERALL** | **Milestone 6 Phase 1 Status** | **All 8 Gates must PASS** | **7 / 8 PASS, 1 / 8 FAIL** | **BLOCKED** |

> [!IMPORTANT]
> **Safety Invariants Maintained:**
> 1. Production learned intent remained strictly **DISABLED** (`config.intent.enabled = False`).
> 2. Zero dispatch authority was granted to the learned model (0 learned clicks injected).
> 3. Frozen Candidate 3 weights and JSON manifest (`90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`) remained 100% frozen.
> 4. Pre-scaled zero-allocation scalar inference maintained ultra-low classifier latency at **0.0156 ms** ($< 20\%$ of the 0.08 ms budget).

---

## 2. Gate 7 Forensic Extraction & Mathematical Audit

### 2.1 Evaluator Logic & Predicates
In [evaluate_m6_phase1_physical.py](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/evaluate_m6_phase1_physical.py#L203-L250), Gate 7 is defined as:

```python
# Sequence Check (Frame ID Continuity)
frame_id_gaps = 0
duplicate_frames = 0
for i in range(1, len(frame_ids)):
    diff = frame_ids[i] - frame_ids[i - 1]
    if diff == 0:
        duplicate_frames += 1
    elif diff > 1:
        frame_id_gaps += (diff - 1)

gate_drops = (duplicate_frames == 0) and (frame_id_gaps / max(1, total_physical_frames) < 0.05)
```

### 2.2 Verified Quantitative Values
- **Total Physical Frames Recorded ($N_{proc}$):** 50,000 frames
- **Duplicate Frames:** 0
- **Raw Camera Frames Ingested ($N_{cam}$):** 62,154 frames ($frame\_id = 1$ to $frame\_id = 62,154$)
- **Frame ID Gap Count ($N_{drop}$):** 12,154 frames
- **Observed Gap Ratio:** $\frac{12,154}{50,000} = 24.308\%$
- **Pre-Registered Acceptance Threshold:** $< 5.0\%$ ($0.05$)
- **Margin of Failure:** $+19.308\%$ above the maximum permitted threshold ($4.86\times$ over budget).
- **Inter-Frame Stalls ($> 100\text{ ms}$):** 2,750 occurrences (5.50% of intervals)
- **Session Duration:** 3,122.05 seconds (52.03 minutes)
- **Consumer Processing Frame Rate:** $16.02\text{ FPS}$
- **Producer Camera Ingest Frame Rate:** $19.91\text{ FPS}$

---

## 3. Comparative Multi-Session Forensic Audit

To isolate why Session 1 Part 1 failed Gate 7 while the initial Session 1 run passed Gate 7, all three physical sessions recorded during Milestone 6 Phase 1 were analyzed under identical metrics:

| Metric / Parameter | Session 1 (`20261109_115438`) | Session 2 (`20261111_143906`) | Session 3 Part 1 (`20261111_193150`) |
| :--- | :--- | :--- | :--- |
| **Configured Preset** | `m3_pinch_aware` | `m4_calibrated` *(operator error)* | `m3_pinch_aware` |
| **Physical Frames Processed** | 66,887 | 100,000 | 50,000 |
| **Raw Camera Frames Ingested** | 67,191 | 137,715 | 62,154 |
| **Frame Gaps (Dropped Frames)** | **304** | **37,715** | **12,154** |
| **Observed Drop Ratio** | **0.45%** | **27.38%** | **24.31%** |
| **Gate 7 Status** | **PASS** ($\le 5.0\%$) | **FAIL** ($> 5.0\%$) | **FAIL** ($> 5.0\%$) |
| **Wall Duration** | 4,656.03 s (77.6 min) | 6,759.71 s (112.7 min) | 3,122.05 s (52.0 min) |
| **Processed FPS** | 14.37 FPS | 14.79 FPS | 16.02 FPS |
| **Camera Ingest FPS** | 14.43 FPS | 20.37 FPS | 19.91 FPS |
| **Capture Wait (`capture_ms`)** | Mean 69.25 ms (P50 65.14 ms) | Mean 50.12 ms (P50 55.40 ms) | Mean 52.65 ms (P50 57.90 ms) |
| **Queue Wait (`queue_wait_ms`)** | **Mean 0.68 ms** (P50 0.10 ms) | **Mean 12.45 ms** (P50 5.60 ms) | **Mean 11.78 ms** (P50 5.21 ms) |
| **MediaPipe Inference (`infer_ms`)** | **Mean 23.45 ms** (P50 20.18 ms) | **Mean 47.45 ms** (P50 42.80 ms) | **Mean 43.33 ms** (P50 37.33 ms) |
| **Pipeline Worker Loop (`loop_ms`)** | **Mean 24.54 ms** (P50 21.20 ms) | **Mean 48.80 ms** (P50 44.10 ms) | **Mean 45.02 ms** (P50 38.75 ms) |
| **Active Classifier Latency** | Mean 0.1203 ms *(vector NumPy)* | Mean 0.0194 ms *(pre-scaled)* | **Mean 0.0156 ms** *(pre-scaled)* |
| **Power State & CPU Clock** | AC Power / Full Clock (~2.1–4.0 GHz) | Battery Power / Throttled (804 MHz) | Battery Power / Throttled (804 MHz) |

### Key Diagnostic Takeaways
1. **The Drop Ratio Matches Queue Overrun Theory Exactly:**
   - In Session 1, camera ingest rate was $14.43\text{ FPS}$ while pipeline loop latency was $24.54\text{ ms}$ ($40.7\text{ FPS}$ consumer capacity). Because the consumer was nearly $3\times$ faster than the producer, the queue wait was negligible ($0.68\text{ ms}$) and only 304 frames were dropped in 66,887 frames ($0.45\%$).
   - In Session 3 Part 1, camera ingest rate was $19.91\text{ FPS}$ while worker loop latency rose to $45.02\text{ ms}$ ($22.2\text{ FPS}$ nominal capacity, dropping to $12.5\text{ FPS}$ at P95). The rate difference $19.91 - 16.02 = 3.89\text{ frames/s}$ across 3,122 seconds accounted for exactly $3.89 \times 3,122 \approx 12,145$ drops (observed: 12,154).
2. **MediaPipe Inference Time Doubled Due to CPU Throttling:**
   - Forensic hardware inspection via `Get-CimInstance Win32_Processor` revealed `CurrentClockSpeed: 804 MHz` (vs `MaxClockSpeed: 2112 MHz` and 4.8 GHz Turbo).
   - The test machine was operating on battery power (`Win32_Battery BatteryStatus: 1 [Discharging]`). Windows power management locked the Intel Core i7-8665U into an 804 MHz battery-saver throttle.
   - At 804 MHz, MediaPipe HandLandmarker Tasks execution increased from 23.45 ms to 43.33 ms.

---

## 4. Live Pipeline Latency Breakdown

Forensic microsecond timing was extracted across all 50,000 frames of Session 3 Part 1:

```
+---------------------------------------------------------------------------------------+
|                       PipelineWorker Loop Decomposition (45.02 ms)                     |
+----------------------------------------------------+------------------+---------------+
| Component                                          | Mean Latency     | % Loop Time   |
+----------------------------------------------------+------------------+---------------+
| 1. MediaPipe Tasks Inference (detect_for_video)    | 43.33 ms         | 96.24%        |
|    - Tracked Hand Frames (87.5% support)           |   41.92 ms       |               |
|    - Untracked / Full Palm Detection (12.5%)      |   53.26 ms       |               |
| 2. ActionDispatcher (Coordination, State Machine)  | 0.0322 ms        |  0.07%        |
| 3. Shadow Feature Extraction                       | 0.1078 ms        |  0.24%        |
| 4. Candidate 3 predict_fast Inference              | 0.0156 ms        |  0.03%        |
| 5. Disk I/O & Telemetry Serialization (Session)    | 1.53 ms          |  3.40%        |
| 6. UI Signal Dispatch & Rolling Stats              | 0.0044 ms        |  0.01%        |
+----------------------------------------------------+------------------+---------------+
| Total Pipeline Worker Loop                         | 45.02 ms         | 100.00%       |
+----------------------------------------------------+------------------+---------------+
```

The data proves that **Candidate 3 shadow inference is completely non-blocking and ultra-fast**:
- Active classifier execution requires only **0.0156 ms** ($< 20\%$ of the 0.0800 ms ceiling).
- Feature extraction requires only **0.1078 ms**.
- Total shadow overhead is only **0.1314 ms**.
- 96.24% of all loop time is consumed by MediaPipe CPU landmark detection.

---

## 5. Architectural Root Cause Analysis

### 5.1 Producer-Consumer Decoupling in Touchless Interaction
The AirControl AI architecture enforces zero-lag cursor operation by using a `DropOldestQueue(maxsize=1)` between `VideoCaptureThread` and `PipelineWorker`. 
- If a consumer takes $T_{loop}$ seconds per frame, its maximum sustained processing throughput is:
  $$\text{FPS}_{proc\_max} = \frac{1}{T_{loop}}$$
- If the camera delivers frames at interval $T_{cam}$ ($\text{FPS}_{cam} = \frac{1}{T_{cam}}$):
  - When $T_{loop} \le T_{cam}$, every frame is consumed before the next arrives. Drops $\approx 0\%$.
  - When $T_{loop} > T_{cam}$, the queue drops exactly $\text{FPS}_{cam} - \text{FPS}_{proc\_max}$ frames per second.
  - The expected drop ratio is:
    $$\text{Drop Ratio} = 1 - \frac{\text{FPS}_{proc\_max}}{\text{FPS}_{cam}} = 1 - \frac{T_{cam}}{T_{loop}}$$

### 5.2 Ambient Lighting and Camera DirectShow Exposure
In DirectShow on Windows, when auto-exposure is enabled (`cv2.CAP_PROP_AUTO_EXPOSURE = 0.75`), the webcam sensor dynamically modulates exposure integration time:
- In lower/indoor ambient lighting (as during Session 1), exposure time increases to ~66 ms, naturally limiting camera hardware delivery to ~14.4 FPS.
- In brighter ambient conditions, exposure integration time decreases to 33–50 ms, causing the webcam to stream at 20–30 FPS.
- If the CPU is simultaneously throttled to 804 MHz ($T_{loop} \approx 45\text{ ms}$), the camera arrival rate overruns the worker, generating a 24.3% drop ratio.

---

## 6. Corrective Engineering Analysis & Options

To resolve Gate 7 without weakening safety invariants or relaxing the 5.0% threshold:

| Strategy | Description | Pros | Cons | Recommendation |
| :--- | :--- | :--- | :--- | :--- |
| **Option 1: Workstation Environmental Power Alignment** | Connect the workstation to AC power and set Windows Power Mode to "Best Performance" so the CPU operates at 2.1–4.8 GHz (identical to Session 1). | Eliminates root cause; brings MediaPipe latency back to ~22 ms; proven to achieve 0.45% drops in Session 1; zero code changes required. | Dependent on operator maintaining AC power connection. | **RECOMMENDED PRIMARY CORRECTIVE ACTION** |
| **Option 2: Camera Capture Rate Governance (`target_fps`)** | Enforce camera capture rate pacing in `VideoCaptureThread` so that hardware ingest rate does not exceed configured target capacity. | Prevents queue overruns even on low-power devices. | DirectShow driver behavior varies across camera hardware. | **RECOMMENDED SECONDARY SAFEGUARD** |
| **Option 3: Relax Gate 7 Threshold to 25%** | Change evaluator threshold from 5.0% to 25.0%. | Trivial implementation. | Violates pre-registered acceptance protocol; unprincipled; degrades tracking temporal continuity. | **STRICTLY REJECTED** |

---

## 7. Disposition of Session 3 Part 1

In accordance with strict verification protocol:
1. `logs/session_physical_m6_phase1_shadow_battery_part1_20261111_193150.jsonl` is classified as **diagnostic evidence**.
2. It conclusively verifies:
   - Gate 1 (50,000 frames) PASS.
   - Gate 2 (DirectShow Camera) PASS.
   - Gate 3 (0.0% Dispatch Authority) PASS.
   - Gate 4 (Candidate 3 SHA-256 `90eff236...`) PASS.
   - Gate 5 (Safety Config `intent.enabled = False`) PASS.
   - Gate 6 (Classifier Active Latency 0.0156 ms) PASS.
   - Gate 8 (0 Pipeline Errors) PASS.
3. Because Gate 7 failed (24.308% drops), **this recording cannot be accepted as Part 1 of the official 100,000-frame battery**.
4. Part 2 must **NOT** be executed against this failed session.

---

## 8. Pre-Registered Corrective Confirmation Protocol

Before requesting operator authorization for the next validation recording:

1. **Workstation Power Condition:**
   - The test workstation must be connected to AC power.
   - Windows Power Mode must be set to "Best Performance" (ensuring CPU frequency $\ge 2.1\text{ GHz}$).
   - Verification command: `Get-CimInstance Win32_Processor | Select-Object CurrentClockSpeed, MaxClockSpeed`.

2. **Safety Invariants Unchanged:**
   - Preset: `--preset m3_pinch_aware`.
   - Dispatch authority: 0.0%.
   - Production learned intent: DISABLED.
   - Shadow mode: Candidate 3 (`90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`).

3. **Execution Command:**
   ```powershell
   .venv\Scripts\python.exe -m aircontrol.main --record --preset m3_pinch_aware --session-tag physical_m6_phase1_shadow_battery_part1 --target-frames 50000 --auto-stop
   ```

4. **Evaluation Command:**
   ```powershell
   .venv\Scripts\python.exe scripts/evaluate_m6_phase1_physical.py --session logs/session_physical_m6_phase1_shadow_battery_part1_<TIMESTAMP>.jsonl --output logs/milestone6_phase1_part1_validation.json
   ```

5. **Stop Condition:**
   - In accordance with guidelines, execution is halted here.
   - All diagnostic evidence, timing breakdowns, root causes, and regression tests are published.
   - We await operator authorization before initiating any new physical recording.
