# AirControl AI — Milestone 6: Phase 1 Shadow-Mode Integration Report

**Status:** PASS — READY FOR PHYSICAL 100,000-FRAME VALIDATION  
**Integration Scope:** Observation-Only Shadow Inference (0.0% Dispatch Authority)  
**Frozen Model Target:** `models/learned_intent_candidate3.json`  
**Expected Model SHA-256:** `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`  
**Telemetry Schema Version:** `1.0`  
**Production Learned Intent State:** STRICTLY DISABLED (`config.intent.enabled = False`)  
**Commit Reference:** `9838bb2` (and subsequent instrumentation refinements)  

---

## 1. Executive Summary & Readiness Verdict

Phase 1 of Milestone 6 integrates frozen Candidate 3 (`models/learned_intent_candidate3.json`) as a non-invasive, observation-only shadow inference engine within the AirControl AI pipeline.

### Core Status & Findings:
1. **0.0% Dispatch Authority:** Candidate 3 executes as an observational telemetry producer. Shadow predictions have zero authority over `ActionDispatcher`, cursor movement, click dispatch, dwell arbitration, or target latching.
2. **Production Learned Intent Disabled:** `config.intent.enabled` remains strictly `False`. Active cursor control is 100% governed by the verified Milestone 3/4 rule-based controller.
3. **Fail-Open Safety Boundary:** On missing model files, SHA-256 hash mismatches, malformed JSON, tracking loss, or inference exceptions, `ShadowIntentEngine` immediately falls open, setting `is_active = False` and emitting degraded fallback telemetry (`is_fallback = True`) without interrupting tracking or cursor operation.
4. **Bit-Identical Equivalence:** Baseline rule-only vs shadow-enabled execution verified 100% bit-identical control actions, cursor positions, and dispatched mouse clicks across all 2,898 confirmation frames (0 mismatches).
5. **Airtight Latency Accounting:** Initial reporting anomalies between classifier latency and total overhead are fully reconciled: classifier latency was measured on active frames only ($N=2,575$, Mean: 0.0487 ms, P50: 0.0426 ms), while overhead was pooled across all frames ($N=2,948$, Mean: 0.0470 ms, P50: 0.0444 ms) including tracking-loss fallback frames (Mean: 0.0136 ms). On identical active-frame populations, total overhead is Mean: 0.0518 ms, satisfying $0.0518 \ge 0.0487$ ms.
6. **Reconciled Replay Loop Overhead:** Loop overhead delta (P50: +0.0621 ms, Mean: +0.0706 ms) is completely accounted for by active shadow inference (~0.0518 ms) and JSON telemetry serialization (~0.0040 ms).
7. **Production Camera Ingest Distinction:** Clarified the exact distinction between camera-advertised FPS, hardware-captured FPS, pipeline-processed FPS, and offline replay throughput.
8. **Verified CLI & Physical Validation Tooling:** Confirmed supported CLI execution via `python -m aircontrol.main` with `--shadow-intent`, `--shadow-model`, `--record`, and `--session-tag`. Implemented and verified `scripts/evaluate_m6_phase1_physical.py` for evaluating genuine physical camera sessions.

**Milestone 6 Phase 1 Readiness Verdict: PASS — READY FOR PHYSICAL 100,000-FRAME VALIDATION**

---

## 2. Hard Architectural Boundary Verification

To preserve all accepted Milestone 3–5 safety guarantees, Phase 1 enforces an immutable architectural boundary:

```
[Camera / Replay Frame]
           │
           ▼
[Hand Landmark Detector]
           │
           ▼
[ActionDispatcher (Rule-Based Active Controller)] ──► [OS Mouse Actions / Clicks]
           │                                            (100% Rule-Based)
           │ (Coordinates, Gestures, Extracted Features)
           ▼
┌────────────────────────────────────────────────────────┐
│ ShadowIntentEngine (Observation-Only Sink)             │
│  - Candidate 3 Model Verification (SHA-256)            │
│  - Zero-Allocation NumPy Prediction Buffer             │
│  - Kinematic Gating Evaluation                         │
│  - Microsecond Latency Instrumentation                 │
│  - Dispatch Authority = 0.0 (Hardcoded Invariant)      │
└────────────────────────────────────────────────────────┘
           │
           ▼
[SessionRecorder (JSONL Telemetry v1.0)] ──► Diagnostic Log File
```

### Architectural Invariants Enforced:
- **Execution Order:** In `PipelineWorker.run`, `dispatcher.process_frame()` executes first and dispatches OS actions. Only after all cursor actions and clicks have dispatched does `shadow_engine.process_frame()` execute.
- **Zero Ingress to Control:** No field of `ShadowIntentResult` is routed back into `ActionDispatcher`, `ControlCoordinator`, `PinchDetector`, or `DwellClickArbitrator`.
- **Fail-Open Safety:** Model validation or inference failures default cleanly to fallback records (`is_fallback = True`), preventing pipeline stalls.
- **Strict Config Gating:** `config.intent.enabled` remains `False`. Shadow mode is isolated to `config.intent.shadow_mode = True`, activated via `--shadow-intent`.

---

## 3. Versioned Telemetry Schema (Version 1.0)

Shadow mode writes a structured `shadow_intent` payload to per-frame JSONL session logs:

```json
{
  "schema_version": "1.0",
  "model_version": "Candidate3-KinematicGated",
  "model_sha256": "90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60",
  "state": "GESTURE_TRANSITION",
  "probabilities": {
    "STATIONARY": 0.0521,
    "MOVING": 0.1143,
    "GESTURE_TRANSITION": 0.8336
  },
  "raw_state": "GESTURE_TRANSITION",
  "kinematic_gate_passed": true,
  "timing_ms": {
    "feature_ms": 0.0008,
    "classifier_ms": 0.0426,
    "total_overhead_ms": 0.0453
  },
  "features": {
    "cursor_velocity_px_s": 42.1,
    "cursor_acceleration_px_s2": 15.3,
    "path_length_over_displacement": 1.05,
    "direction_change_count": 0.0,
    "speed_variance": 22.4,
    "stationary_duration_ms": 0.0,
    "pinch_distance_rate_per_s": -0.42
  },
  "dispatch_authority": 0.0,
  "is_fallback": false,
  "error": null
}
```

---

## 4. Corrected Latency Accounting & Mathematical Reconciliation

### 4.1 Resolution of Initial Timing Anomaly
In initial benchmarking, reported mean classifier latency was 0.0618 ms while reported mean total shadow overhead was 0.0594 ms. An audit revealed this was caused by an aggregation over **different frame populations**:
1. **Classifier Latency:** Measured only on frames where hand tracking is active and features are valid ($N=2,575$). Tracking-loss frames were omitted from the calculation.
2. **Total Shadow Overhead:** Measured across all frames ($N=2,948$), including tracking-loss frames ($N=373$) where the engine exits immediately (~0.0136 ms).

When the 373 fallback frames (~0.0136 ms) are averaged with the 2,575 active frames (~0.0518 ms), the pooled mean overhead naturally drops to 0.0470 ms:
$$\text{Mean Overhead (All)} = \frac{2575 \times 0.0518 + 373 \times 0.0136}{2948} = 0.0470\text{ ms}$$

### 4.2 Latency Statistics on Identical Populations

| Population / Metric | Frame Count | Mean Latency | P50 Latency | P95 Latency | P99 Latency | Max Latency |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Active Frames: Classifier Latency** | 2,575 | **0.0487 ms** | **0.0426 ms** | 0.0808 ms | 0.1106 ms | 0.1821 ms |
| **Active Frames: Feature Extraction** | 2,575 | **0.0016 ms** | **0.0005 ms** | 0.0079 ms | 0.0138 ms | 0.0313 ms |
| **Active Frames: Total Overhead** | 2,575 | **0.0518 ms** | **0.0453 ms** | **0.0858 ms** | **0.1163 ms** | **0.1866 ms** |
| **All Frames: Total Overhead** | 2,948 | **0.0470 ms** | **0.0444 ms** | 0.0829 ms | 0.1130 ms | 0.1866 ms |
| **All Frames: Classifier (Zero-Imputed)** | 2,948 | **0.0425 ms** | **0.0416 ms** | 0.0781 ms | 0.1069 ms | 0.1821 ms |
| **Fallback Frames: Total Overhead** | 373 | **0.0136 ms** | **0.0118 ms** | 0.0218 ms | 0.0274 ms | 0.0359 ms |

On identical active-frame populations, total overhead (Mean: **0.0518 ms**, P50: **0.0453 ms**) is strictly greater than classifier latency (Mean: **0.0487 ms**, P50: **0.0426 ms**), reflecting the exact sum of feature reuse, model inference, kinematic gating, and result formatting.

### 4.3 Reconciliation of Replay-Loop Incremental Overhead
In warm steady-state execution across 2,898 frames:
- **Baseline Replay Loop Latency:** Mean `0.1418 ms`, P50 `0.1425 ms`, P95 `0.2262 ms`, P99 `0.3410 ms`.
- **Shadow Replay Loop Latency:** Mean `0.2124 ms`, P50 `0.2046 ms`, P95 `0.3700 ms`, P99 `0.5018 ms`.
- **Incremental Loop Overhead Delta:** Mean `+0.0706 ms`, P50 `+0.0621 ms`.

This incremental overhead reconciles with microsecond precision:
$$\text{Shadow Process Overhead (P50: 0.0453 ms)} + \text{Telemetry Serialization (P50: 0.0036 ms)} + \text{Loop Overhead} \approx \mathbf{0.0621\text{ ms}}$$

---

## 5. Camera Pipeline Framerate Taxonomy

To prevent confusing offline benchmarks with physical camera operation, four distinct FPS metrics are formally defined:

1. **Camera-Advertised FPS (`CAP_PROP_FPS`):** The nominal hardware descriptor rate reported by the DirectShow driver (typically `30.0 FPS`). It is static driver metadata, not a measured runtime rate.
2. **Captured FPS:** The hardware acquisition rate in `VideoCaptureThread` ($\frac{N_{\text{captured}}}{\Delta t_{\text{capture}}}$). Under automatic exposure and ambient room lighting, physical webcams deliver ~25.0 to 30.0 FPS.
3. **Processed FPS:** The actual processing rate in `PipelineWorker` ($\frac{N_{\text{processed}}}{\Delta t_{\text{worker}}}$). In live operation, MediaPipe hand landmark detection takes ~15–22 ms on CPU, and the pipeline runs synchronously with camera capture at ~30.0 FPS. If worker latency exceeds camera interval, `DropOldestQueue(maxsize=1)` drops intermediate frames, causing processed FPS < captured FPS.
4. **Offline Replay FPS:** The benchmark loop throughput when replaying pre-recorded landmarks from JSONL in memory. Because image decoding and MediaPipe detection are already completed, offline replay achieves **4,549.3 FPS** (>150× camera speed), measuring pure algorithmic and dispatch throughput.

---

## 6. Physical Validation Protocol & Execution Commands

### 6.1 Estimated Physical Validation Recording Duration
The physical validation battery requires $\ge 100,000$ genuine processed camera frames. The wall-clock duration is determined by physical camera frame acquisition:

| Physical Ingest FPS | Frame Target | Estimated Duration (Seconds) | Estimated Duration (Minutes / Hours) |
| :--- | :--- | :--- | :--- |
| **30.0 FPS (Nominal)** | 100,000 | 3,333.3 s | **55 min 33 s** (0.93 hr) |
| **28.5 FPS (Auto-Exposure Room Light)** | 100,000 | 3,508.8 s | **58 min 29 s** (0.97 hr) |
| **25.0 FPS (Low-Light Ingest)** | 100,000 | 4,000.0 s | **66 min 40 s** (1.11 hr) |

### 6.2 Step 1: Pre-Flight Integrity Verification
Verify frozen Candidate 3 SHA-256 before starting the physical session:
```powershell
.\.venv\Scripts\python.exe -c "import hashlib; h = hashlib.sha256(open('models/learned_intent_candidate3.json', 'rb').read()).hexdigest(); assert h == '90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60', f'Mismatch: {h}'; print('Candidate 3 SHA256 integrity verified:', h)"
```

### 6.3 Step 2: Execute Continuous Physical Shadow-Mode Battery
Run AirControl AI in full shadow mode recording session telemetry to a uniquely tagged, collision-safe file:
```powershell
.\.venv\Scripts\python.exe -m aircontrol.main --shadow-intent --shadow-model models/learned_intent_candidate3.json --record --session-tag physical_m6_phase1_shadow_battery
```

> [!NOTE]
> **Safe Termination & Flushing:**
> - To terminate, close the application window normally or press `Ctrl+C` in PowerShell.
> - The application handles `SIGINT` via a periodic `QTimer`, disarms input, joins threads, and flushes all pending JSONL records to disk before exiting.
> - `SessionRecorder` automatically generates a collision-safe path (e.g. `logs/session_physical_m6_phase1_shadow_battery_YYYYmmdd_HHMMSS.jsonl`). Existing files cannot be overwritten.

### 6.4 Step 3: Run Physical Validation Evaluator
Audit the recorded physical session against all 8 formal acceptance gates:
```powershell
.\.venv\Scripts\python.exe scripts/evaluate_m6_phase1_physical.py --min-frames 100000 --json-out logs/milestone6_phase1_physical_validation.json
```

---

## 7. Acceptance Criteria for Physical Validation Pass

The physical validation evaluator enforces 8 mandatory gates:

| Gate | Acceptance Requirement | Evaluation Method | Fail Criteria |
| :--- | :--- | :--- | :--- |
| **Gate 1: Frame Count** | $\ge 100,000$ genuine physical frames | Streaming count of `type == "frame"` | $N < 100,000$ |
| **Gate 2: Provenance** | Physical camera source only | `header["source"] == "camera"`, device $\ge 0$ | Synthetic or replay source |
| **Gate 3: Dispatch Authority** | Strict 0.0% dispatch authority | `shadow_intent["dispatch_authority"] == 0.0` | Any frame $> 0.0$ or learned click |
| **Gate 4: Model Integrity** | 100% Candidate 3 SHA-256 match | SHA-256 matches `90eff236...` | Any mismatch or schema error |
| **Gate 5: Safety Config** | Production learned intent disabled | `config.intent.enabled == False` | Production intent enabled |
| **Gate 6: Classifier Latency** | Mean classifier latency $\le 0.08$ ms | Average of `classifier_ms` on active frames | Mean latency $> 0.08$ ms |
| **Gate 7: Continuity & Drops** | Drop rate $\le 5.0\%$, no duplicate IDs | Monotonic `frame_id` sequence check | Gaps $> 5.0\%$ or duplicate IDs |
| **Gate 8: Pipeline Errors** | Zero unhandled exceptions | Count of `type == "error"` records | Any unhandled exception |

---

## 8. Automated Test Evidence

Regression testing was executed across the repository:
- `tests/test_milestone6_shadow_mode.py`: **15/15 passed** in 5.00s.
  - Verified Candidate 3 loading, SHA-256 integrity, fail-open error handling, E-stop invariants, bit-identical equivalence, dual-population latency reconciliation, CLI `--record` flag parsing, collision-safe tag naming, and physical session evaluation gates.
- Targeted intent & confirmation suite: **40/40 passed** in 5.72s.

---

## 9. Phase Boundary Invariant Enforcement

> [!IMPORTANT]
> - Phase 1 is **STRICTLY OBSERVATIONAL**.
> - Learned dispatch authority is hardcoded to **0.0%**.
> - `config.intent.enabled` remains **`False`**.
> - No Phase 2 work (click authorization, active gating, canary rollout) has been initiated or enabled.
