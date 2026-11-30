# AirControl AI: Nine-Week Development Plan & Milestone Roadmap

**Document Version:** 2.0.0 *(Updated 2026-11-30 — ALL 9 Milestones M1–M9 CLOSED; `v1.0.0-rc1` Ready)*  
**Status:** Completed Nine-Week Master Roadmap — Release Candidate: **`v1.0.0-rc1`** *(Next: [`ROADMAP_V1_1.md`](ROADMAP_V1_1.md))*  
**Primary Reference:** `docs/aircontrol_proposal.pdf` (Table III & Section VII)  

---

## 0. Current Execution Status (As of 2026-11-30)

| Milestone | Scope | Status | Verification Artifact |
| :--- | :--- | :---: | :--- |
| **M1** | Threaded Vision Substrate & Telemetry | **CLOSED** | Unit tests & smoke checks PASS |
| **M2** | Basic Air Mouse, OS `ActionBackend` & Safe Startup | **CLOSED** | Win32 backend & Global E-Stop (`Ctrl+Alt+Shift+Q`) verified |
| **M3** | Deterministic Replay Harness, Fitts' Task Runner & Pinch-Aware Baseline | **CLOSED (FROZEN)** | Baselines `A` (`3,612/3,612`) & `B` (`4,324/4,324`) 100.0% strict replay |
| **M4** | One Euro Filter, Dwell/Scroll FSM & User Reachability Calibration (`m4_calibrated`) | **CLOSED** | Calibration `run3.json` & M4 benchmarks PASS |
| **M5** | Offline Learned Intent Training & Frozen Candidate 3 (`learned_intent_candidate3.json`) | **CLOSED (FROZEN)** | SHA-256 `90eff236...a60` offline acceptance PASS |
| **M6 Phase 1** | Live Shadow-Mode Integration (`50,868` AC-unlocked physical frames) | **CLOSED (`ACCEPTED`)** | [`MILESTONE_6_PHASE_1_ACCEPTANCE.md`](MILESTONE_6_PHASE_1_ACCEPTANCE.md) (8/8 gates PASS) |
| **M6 Phase 2** | Gated Canary Arbitration (`--intent-mode learned_canary`), Paired A/B & Live Dwell Closure | **CLOSED (`ACCEPTED WITH WAIVER`)** | [`MILESTONE_6_PHASE_2_ACCEPTANCE.md`](MILESTONE_6_PHASE_2_ACCEPTANCE.md) (`5/5` strict replays, `379/379` pytest) |
| **M7** | Production PySide6 Desktop Application, Settings/Canary UX, Report Export & Windows Packaging | **CLOSED (`ACCEPTED`)** | [`MILESTONE_7_ACCEPTANCE.md`](MILESTONE_7_ACCEPTANCE.md) (`406/406` pytest, PyInstaller `6.22.3` `.exe` `3/3` smoke PASS) |
| **M8** | Comprehensive 6-Configuration Ablation, Statistical Engine & Multi-Participant Protocol Pack | **CLOSED (`ACCEPTED — PROTOCOL & BASELINE ABLATION VERIFIED`)** | [`MILESTONE_8_ACCEPTANCE.md`](MILESTONE_8_ACCEPTANCE.md) (`419/419` pytest, `155` physical units `-90.6%` click offset, `6`-P cohort verified) |
| **M9** | Release Packaging (`v1.0.0-rc1`), CI (`mypy`/`ruff`), User Guide, Demo Script & `v1.1` Roadmap | **CLOSED (`ACCEPTED — v1.0.0-rc1 RELEASE CANDIDATE READY`)** | [`MILESTONE_9_ACCEPTANCE.md`](MILESTONE_9_ACCEPTANCE.md) (`ruff` 0, `mypy` 0, `419/419` pytest, `.zip` SHA-256 manifest) |

---

## 1. Roadmap Overview & Strategic Philosophy

AirControl AI follows an **evidence-driven engineering schedule** spanning nine progressive milestones. A fundamental tenet of the research methodology is that **the evaluation harness precedes the adaptive engine**. This guarantees that all stabilization algorithms (One Euro filter, MCP anchor rewind, intent scoring) are quantitatively benchmarked against identical baseline recordings rather than evaluated through subjective impressions.

The milestones preserve the 9-week work plan from the proposal while incorporating approved safety, stabilization, and architectural refinements:

```mermaid
gantt
    title AirControl AI 9-Week Milestone Roadmap
    dateFormat  YYYY-MM-DD
    section Phase 1: Capture & Baseline
    M1: Threaded Vision Substrate       :done,    m1, 2026-10-15, 7d
    M2: Basic Air Mouse & ActionBackend :active,  m2, after m1, 7d
    section Phase 2: Evaluation Substrate
    M3: Replay Harness & Fitts' Test    :         m3, after m2, 7d
    section Phase 3: Adaptive Engine
    M4-5: One Euro, FSM & Intent Engine :         m4, after m3, 14d
    M6: Calibration & Normalization     :         m6, after m4, 7d
    section Phase 4: Production GUI & Benchmarking
    M7: PySide6 Dashboard & Packaging   :         m7, after m6, 7d
    M8: 6-Configuration Ablation Study  :         m8, after m7, 7d
    M9: Documentation & v1.1 Buffer     :         m9, after m8, 7d
```

---

## 2. Detailed Milestone Breakdown

### Milestone 1: Threaded Vision Substrate & Telemetry (Week 1) — *Current Scope*
* **Core Objective:** Establish high-speed, non-blocking webcam capture, MediaPipe HandLandmarker inference, landmark overlay, and per-stage latency tracking inside a PySide6 GUI window.
* **Deliverables:**
  * Modular package structure: `aircontrol` with `core`, `vision`, `control`, `ui`.
  * `VideoCaptureThread`: OpenCV capture with DirectShow backend and camera selection.
  * `DropOldestQueue`: Thread-safe, bounded (size 1) queue dropping stale frames.
  * `MediaPipeHandDetector`: 21-landmark tracking and handedness extraction.
  * Real-time landmark and skeletal connection overlay rendering.
  * Monotonic stage timestamp recording ($t_{cap\_start}, t_{cap\_end}, t_{infer\_start}, t_{infer\_end}$).
  * Telemetry calculations: Pipeline FPS, Capture Latency, Inference Latency.
  * PySide6 preview window with camera selector dropdown and live performance overlay.
  * Unit test suite for queues, data types, detector logic, and headless mock verification.
* **Definition of Done:** Preview window runs at $\ge 30\text{ FPS}$ with sustained latency monitoring; all unit tests pass; control injection remains completely disabled.

---

### Milestone 2: Basic Air Mouse & OS Action Backend (Week 2)
* **Core Objective:** Implement direct coordinate mapping from index fingertip to screen coordinates, naive pinch detection, and OS input injection behind `ActionBackend`.
* **Deliverables:**
  * `ActionBackend` abstract base class with Windows native (`pynput` / Win32 `SendInput`) and `MockActionBackend`.
  * Direct coordinate mapping: camera normalized coordinates $(x, y) \to$ screen pixel resolution $(W_{screen}, H_{screen})$.
  * Naive thumb-index Euclidean pinch threshold for left click.
  * Scroll gesture based on vertical hand translation.
  * Configuration 1 (Raw Baseline) logging to establish baseline jitter and click error.
  * Safe Startup implementation: OS control disabled on startup until manually armed.
* **Definition of Done:** Hand movement moves cursor; raw pinch triggers mouse clicks; baseline jitter and click offset data recorded; emergency stop verified.

---

### Milestone 3: Replay Evaluation Harness & Dataset Recorder (Week 3)
* **Core Objective:** Build the automated evaluation and replay infrastructure prior to developing the adaptive engine.
* **Deliverables:**
  * Landmark and timestamp sequence recorder (`LandmarkRecorder`) saving JSON/Parquet logs without storing video.
  * Offline replay engine (`ReplayHarness`) streaming recorded landmark sequences through arbitrary processing pipelines.
  * Interactive Fitts' Law pointing test (ISO 9241-411 circular multi-directional tapping task).
  * Guided-pinch test (timed visual cues for precision/recall measurement).
  * Distractor task recorder (60–90 seconds of conversational gestures, face touches, typing).
  * Metrics calculation engine: Jitter standard deviation, Fitts' throughput (bits/s), false activation counter.
* **Definition of Done:** Replay harness processes recorded sessions identically and deterministically; baseline metrics for Config 1 and Config 2 (EMA) computed.

---

### Milestones 4 & 5: Adaptive Stabilization & Intent Engine (Weeks 4–5)
* **Core Objective:** Build the three-component Adaptive Gesture Stabilization and Intent Recognition Engine.
* **Deliverables:**
  * Vectorized One Euro filter with speed-adaptive cutoff frequency ($f_c = f_{c,min} + \beta |\dot{x}|$).
  * Stable MCP Cursor Anchor (Index MCP $p_5$ / Palm Centroid) replacing index fingertip.
  * Pinch-Onset Target Latching: circular rewind buffer (~100 ms) locking cursor position at initial pinch onset to eliminate click displacement.
  * Intent Finite State Machine (IDLE, CANDIDATE, ACTIVE, COOLDOWN, SUSPENDED) with hysteresis thresholds ($\theta_p, \theta_r$) and dwell persistence ($T_d$).
  * Logistic Intent Scorer ($P(\text{intent} \mid z)$) trained offline via scikit-learn and executed in real-time with NumPy.
  * Auto-suspension on tracking loss releasing active button states.
* **Definition of Done:** Cursor jitter reduced by $\ge 50\%$ vs raw baseline; click offset error minimized; false activations on distractor task $< 1.0\text{ / min}$.

---

### Milestone 6: User-Specific Calibration & Normalization (Week 6)
* **Core Objective:** Personalize tracking parameters to individual user hand geometry and workspace ergonomics.
* **Deliverables:**
  * Palm scale normalization ($\tilde{d}_{ij} = \|p_i - p_j\| / \|p_0 - p_9\|$).
  * Active interaction region calibration using movement percentile bounding boxes to combat arm fatigue ("gorilla arm").
  * Guided 2-minute calibration wizard in PySide6:
    1. Neutral rest hand pose.
    2. Open hand span and pinch closure distribution recording.
    3. Optimal threshold placement between open and pinch distributions.
    4. Residual jitter vs. lag optimization for per-user One Euro parameters ($f_{c,min}, \beta$).
  * User profile management: encrypted/validated JSON profile storage.
* **Definition of Done:** Calibration completed in under 2 minutes; profile successfully personalizes filters and thresholds; user profiles excluded from git tracking.

---

### Milestone 7: Production PySide6 Desktop Application (Week 7) — *CLOSED (`ACCEPTED`)*
* **Core Objective:** Deliver a polished, production-grade desktop interface with telemetry dashboard and configuration management.
* **Deliverables:**
  * Modern PySide6 main window with custom styling and responsive layout.
  * Real-time metrics dashboard: sustained FPS, per-stage latency breakdown (Capture, Inference, Total), landmark confidence meters.
  * Control Panel: Arm/Disarm toggle, Global Emergency Stop button, Pause/Resume button.
  * Settings modal for camera selection, resolution, FPS targets, filter profiles, and hotkey configuration.
  * Session report generator exporting benchmark summary PDFs / Markdown.
  * Standalone Windows executable smoke build via PyInstaller.
* **Definition of Done:** Application runs smoothly as a standalone Windows executable; dashboard updates at 30 FPS without GUI stutter.

---

### Milestone 8: Comprehensive 6-Configuration Evaluation (Week 8) — *CLOSED (`ACCEPTED — PROTOCOL & BASELINE ABLATION VERIFIED`)*
* **Core Objective:** Execute the formal research evaluation protocol comparing all six configurations across diverse environments.
* **Deliverables:**
  * Multi-participant evaluation protocol & counterbalanced manifest generator (5–8 participants, 2 sessions on separate days; 3 lighting conditions × 2 movement speeds × counterbalanced live A/B arm order; zero-PII enforced).
  * Six-configuration ablation ladder replayed deterministically on identical landmark streams (`C1` `baseline_raw` → `C2` `m3_fixed` → `C3` `m3_one_euro` → `C4` `m3_pinch_aware` → `C5` `m4_calibrated/rule` → `C6` `m4_calibrated/learned_canary`).
  * Non-parametric statistical testing: paired Wilcoxon signed-rank tests, Holm-Bonferroni correction, seeded `10,000`-resample bootstrap 95% CIs, rank-biserial `r`, Cliff's `δ`, and 5-format exporters (`JSON`, `CSV`, `Markdown`, IEEE `booktabs` `LaTeX`, offline `HTML`).
  * Multi-participant cohort aggregator (`cohort_m8.py`, `scripts/run_m8_cohort.py`) with participant-level primary statistics (anti-pseudo-replication) and stratified Lighting & Speed breakdowns.
* **Definition of Done:** Verified via [`docs/MILESTONE_8_ACCEPTANCE.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_8_ACCEPTANCE.md) (`419/419` pytest green; `22,522`-frame / `155`-unit physical baseline ablation exported; synthetic `6`-participant multi-condition cohort verified; external human recruitment optional future phase).

---

### Milestone 9: Release Packaging, Documentation & v1.1 Buffer (Week 9) — *CLOSED (`ACCEPTED — v1.0.0-rc1 RELEASE CANDIDATE READY`)*
* **Core Objective:** Final polish, documentation, demonstration assets, CI quality gates, and `v1.0.0-rc1` release candidate packaging.
* **Deliverables:**
  * User setup guide ([`USER_GUIDE.md`](USER_GUIDE.md)), operational quick-start ([`README.md`](../README.md)), and `90–120 s` video demonstration storyboard ([`DEMO_SCRIPT.md`](DEMO_SCRIPT.md)).
  * Finalized code repository with GitHub Actions CI ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)), `mypy` (`0` errors across `50` files), and `ruff` (`0` errors across `aircontrol`, `tests`, `scripts`).
  * `v1.0.0-rc1` (`1.0.0rc1`) Windows PyInstaller standalone `.zip` release archive, SHA-256 checksum manifest ([`reports/release_v1.0.0-rc1_manifest.json`](../reports/release_v1.0.0-rc1_manifest.json)), [`CHANGELOG.md`](../CHANGELOG.md), and [`RELEASE_NOTES_v1.0.0-rc1.md`](RELEASE_NOTES_v1.0.0-rc1.md).
  * `v1.1` Stretch Feature Roadmap ([`ROADMAP_V1_1.md`](ROADMAP_V1_1.md)): opt-in Presentation Mode, external 5–8 participant cohort execution, Phase 3 promotion criteria, and signed installer / cross-platform roadmap.
* **Definition of Done:** Verified via [`MILESTONE_9_ACCEPTANCE.md`](MILESTONE_9_ACCEPTANCE.md) (`419/419` pytest green, `ruff` `0`, `mypy` `0`, `3/3` `.exe` smoke PASS, `2/2` frozen M3 baselines `100.0%` `--strict` PASS).

---

## 3. Risk Management Matrix

| Risk Identified | Severity | Probability | Mitigation Strategy |
| :--- | :--- | :--- | :--- |
| **MediaPipe Python Version Incompatibility** | High | High | Confirmed supported wheels before implementation; locked virtual environment dependencies. |
| **Pipeline Latency Exceeding 50 ms** | High | Medium | Decoupled multithreaded architecture with `DropOldestQueue`; vectorized NumPy math; C++ DirectShow capture backend. |
| **Accidental OS Input Disruption (Rogue Clicks)** | High | Medium | Safe Startup (disabled by default); Global E-Stop (`Ctrl+Shift+Esc`); auto-suspension on landmark tracking loss. |
| **Cursor Drift During Pinch Closure** | High | High | Pinch-onset target latching (circular rewind buffer locking coordinate at pinch initiation). |
| **Arm Fatigue ("Gorilla Arm")** | Medium | High | Small calibrated active region; customizable cursor gain and acceleration mapping. |
| **Train/Test Data Leakage in Intent Model** | High | Low | User-isolated splitting; train on calibration participants, evaluate on unseen testing participants. |
