# AirControl AI: Nine-Week Development Plan & Milestone Roadmap

**Document Version:** 1.0.0  
**Status:** Approved Master Roadmap  
**Primary Reference:** `docs/aircontrol_proposal.pdf` (Table III & Section VII)  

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

### Milestone 7: Production PySide6 Desktop Application (Week 7)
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

### Milestone 8: Comprehensive 6-Configuration Evaluation (Week 8)
* **Core Objective:** Execute the formal research evaluation protocol comparing all six configurations across diverse environments.
* **Deliverables:**
  * Multi-participant evaluation (5–8 participants, 2 sessions on separate days).
  * 3 lighting conditions: Bright daylight, Dim room, Backlit / High-contrast.
  * 2 movement speeds: Slow deliberate pointing, Fast ballistic target acquisition.
  * Six-configuration ablation ladder run on identical recordings:
    1. Raw Baseline
    2. EMA Filter
    3. One Euro (Fixed)
    4. One Euro (Per-User Tuned)
    5. Tuned One Euro + Hysteresis FSM
    6. Full Engine (Tuned One Euro + FSM + Pinch Latch + Logistic Intent)
  * Statistical significance testing: paired Wilcoxon signed-rank tests, bootstrap 95% confidence intervals.
* **Definition of Done:** Formal evaluation report generated; pre-registered targets validated and published.

---

### Milestone 9: Release Packaging, Documentation & v1.1 Buffer (Week 9)
* **Core Objective:** Final polish, documentation, demonstration assets, and v1.1 stretch features.
* **Deliverables:**
  * User setup guide, operational documentation, and quick-start reference.
  * Video demonstration exhibiting zero-jitter pointing, pinch clicking, and distractor rejection.
  * Finalized code repository with CI/CD passing, mypy type verification, and ruff linting.
  * v1.1 Stretch Feature Exploration: Presentation mode (slide forward/backward gestures, virtual pointer spotlight).
* **Definition of Done:** Public release candidate tagged; complete documentation published; v1.1 roadmap drafted.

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
