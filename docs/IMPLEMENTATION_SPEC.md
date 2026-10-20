# AirControl AI: Technical Implementation Specification

**Document Version:** 1.0.0  
**Status:** Approved Technical Specification  
**Primary Reference:** `docs/aircontrol_proposal.pdf` (Saqib Hussain, AirControl AI Project Proposal)  
**Author / Engineering Team:** AirControl AI Development Team  

---

## 1. Executive Summary & Core Mission

AirControl AI is an adaptive gesture stabilization and intent recognition engine designed for robust, touchless Windows desktop control using standard consumer webcams. Existing webcam air mouse solutions suffer from three fundamental usability flaws:
1. **Raw landmark jitter:** Hand tremors and detection noise cause cursor wobble even during stationary hand poses.
2. **Pinch-induced cursor displacement:** When a user pinches thumb and index finger to click, the index fingertip displaces significantly, missing the intended interface target.
3. **Midas touch problem & accidental activations:** Casual hand motions, conversational gestures, or reaching for objects trigger unintended desktop clicks and drags.

AirControl AI resolves these problems not by adding a fragile, complex gesture vocabulary, but through rigorous signal processing, temporal intent gating, hand-scale normalization, and user-tailored calibration.

---

## 2. Critical Review & Refinements to the Proposal

A critical engineering inspection of the baseline proposal identified several key gaps, architectural risks, and required refinements that are formalized in this specification:

### 2.1 Architectural Inconsistencies & Resolutions
* **Queue Blocking vs. Stale Frame Accumulation:** Standard FIFO queues accumulate latency if an inference or action cycle experiences transient stutter.  
  *Resolution:* All inter-thread queues are bounded (capacity = 1 or 2) with explicit *drop-oldest* semantics. If the inference or rendering stage is busy, older frames are immediately dropped so the pipeline always operates on real-time data.
* **Tight Coupling of MediaPipe and Replay:** The proposal's Figure 1 placed MediaPipe inside the general inference thread, which would impede offline replaying of recorded landmark sequences without running computer vision.  
  *Resolution:* The vision pipeline (`VisionPipeline`) is decoupled from the gesture and intent engine (`GestureEngine`). The vision pipeline consumes raw camera frames and outputs normalized landmarks. The gesture engine consumes landmark streams. Offline replay feeds recorded landmarks directly into `GestureEngine`, ensuring 100% deterministic reproduction without OpenCV or camera dependencies.
* **UI Calling OS Actions:** Direct execution from UI controls introduces race conditions with the background pipeline.  
  *Resolution:* Strict unilateral data flow. The UI receives preview images and telemetric metrics via Qt signals. The UI communicates control state changes (Enable/Disable, Pause/Resume, Emergency Stop) to a thread-safe `ControlStateCoordinator`.

### 2.2 Safety & Control Refinements (Mandatory)
* **Safe Startup State:** Desktop OS control is strictly **DISABLED** upon application launch. Tracking and visualization run immediately in preview mode, but mouse events cannot be dispatched until the user explicitly toggles control to **ACTIVE** via UI or a dedicated hotkey.
* **Global Emergency Stop & Pause/Resume:** A universal hotkey (default: `Ctrl + Shift + Esc` or UI toggle) immediately halts all OS injection, resets any active mouse button states (releasing clicks/drags), and shifts the engine to **STOPPED**.
* **Automatic Suspension on Tracking Loss:** If MediaPipe confidence drops below detection threshold or hand landmarks are lost for $\ge 3$ consecutive frames, the system immediately disengages any held mouse button (clearing active drags) and shifts state to **SUSPENDED**. No stale coordinate is ever projected onto the OS cursor.
* **Pinch-Onset Target Latching (Rewind Buffer):** During pinch closure, fingertip movement causes cursor drift. A circular rewind buffer stores the cursor anchor position over the last 100 ms ($~3\text{--}4$ frames at 30 FPS). When a pinch click is confirmed, the click coordinate is locked to the anchor position recorded at the **onset** of candidate pinch detection rather than the current displaced position.
* **Separation of Tuning and Evaluation Data (Zero Leakage):** The 6-configuration evaluation and logistic regression training enforce strict participant and session isolation. Filter tuning parameters ($f_{c,min}, \beta$) and logistic regression weights are fit strictly on calibration/training participants and tested across held-out evaluation participants.
* **Presentation Mode as v1.1 Stretch Feature:** Presentation mode (virtual laser pointer, slide flip gestures) is deferred to v1.1 to preserve relentless focus on achieving precision air-mouse pointing and reliable clicking in v1.0.

---

## 3. Mathematical & Algorithmic Foundations

### 3.1 Hand-Scale Normalization
To make gesture distances independent of user hand size and camera distance, all Euclidean spatial distances are normalized by the reference palm scale $S_{palm}$:

$$S_{palm} = \|p_0 - p_9\|_2$$

where $p_0$ is the wrist landmark and $p_9$ is the middle-finger metacarpophalangeal (MCP) joint. The normalized distance between any two landmarks $p_i$ and $p_j$ is given by:

$$\tilde{d}_{ij} = \frac{\|p_i - p_j\|_2}{S_{palm}}$$

MediaPipe 3D world landmarks ($x, y, z$ in metric coordinates) are utilized for depth-invariant calculations where camera distance variations require planar projection correction.

### 3.2 Stable Cursor Anchor
The system eliminates cursor jitter caused by fingertip motion by mapping screen coordinates from a stable hand anchor rather than the index fingertip ($p_8$). The default anchor is the **Index MCP joint ($p_5$)** or an ergonomically weighted palm centroid:

$$x_{anchor} = p_5$$

### 3.3 One Euro Adaptive Smoothing Filter
Cursor jitter at rest is eliminated while latency during rapid pointing is minimized using the One Euro filter. For coordinate signal $x_t$ arriving at sampling interval $T_e$:

$$\hat{\dot{x}}_t = \frac{x_t - \hat{x}_{t-1}}{T_e}$$

The adaptive cutoff frequency $f_c$ scales with estimated speed:

$$f_c = f_{c,min} + \beta \, |\hat{\dot{x}}_t|$$

The smoothing factor $\alpha$ is derived from time constant $\tau = \frac{1}{2\pi f_c}$:

$$\alpha = \frac{1}{1 + \tau / T_e}$$

Filtered coordinate estimate:

$$\hat{x}_t = \alpha \, x_t + (1 - \alpha) \, \hat{x}_{t-1}$$

* **$f_{c,min}$:** Minimum cutoff frequency (default: 1.0 Hz). Suppresses tremor when the hand is stationary.
* **$\beta$:** Speed coefficient (default: 0.005). Increases cutoff frequency proportionally to velocity to eliminate lag during ballistic movement.

### 3.4 Temporal Intent Recognition State Machine
To eradicate the "Midas touch" problem, clicking is governed by an explicit Finite State Machine (FSM) combined with hysteresis thresholds and dwell persistence:

```
               [Tracking Lost]
       +-------------------------------+
       |                               |
       v                               |
+--------------+   Pinch < θ_p   +---------------+   Dwell >= T_d   +------------+
|     IDLE     | ---------------> |   CANDIDATE   | ---------------> |   ACTIVE   |
| (Tracking Ok)|                  | (Hold / Check)|                  | (Click/Drag|
+--------------+                  +---------------+                  +------------+
       ^                                  |                                 |
       |         Pinch > θ_r (Abort)      |                                 | Pinch > θ_r
       +----------------------------------+                                 | (Release)
       |                                                                    v
       |                     Cooldown Timeout                        +--------------+
       +------------------------------------------------------------ |   COOLDOWN   |
                                                                     | (Lock Click) |
                                                                     +--------------+
```

1. **IDLE:** Normalized pinch distance $\tilde{d}_{thumb, index} > \theta_p$. Cursor tracks anchor position.
2. **CANDIDATE:** $\tilde{d}_{thumb, index} \le \theta_p$. Intent timer starts; rewind coordinate is locked. Cursor position is frozen or stabilized.
3. **ACTIVE:** If $\tilde{d}_{thumb, index} \le \theta_p$ persists for dwell time $T_d$ (default: 80 ms) with landmark detection confidence $\ge C_{min}$, the action triggers (MouseDown / Click at the locked rewind coordinate). If maintained beyond drag threshold $T_{drag}$ (default: 250 ms), state transitions to dragging.
4. **RELEASE & COOLDOWN:** Pinch release occurs when $\tilde{d}_{thumb, index} > \theta_r$ (where $\theta_r = \theta_p + \Delta_{hysteresis}$, $\Delta_{hysteresis} \approx 0.05$). MouseUp is dispatched. The state enters COOLDOWN for $T_{cooldown}$ (default: 150 ms) to prevent accidental double-clicks.

### 3.5 Logistic Intent Score (Explainable Intent Model)
To augment threshold-based FSM decisions, a feature vector $z$ is constructed per frame:

$$z = \begin{bmatrix} \tilde{d}_{pinch} \\ v_{pinch} \\ v_{hand} \\ c_{landmark} \\ \Delta t_{persist} \end{bmatrix}$$

The intent probability is evaluated at runtime using pure NumPy arithmetic:

$$P(\text{intent} \mid z) = \sigma(w^T z + b) = \frac{1}{1 + \exp\left(-\left(\sum_{i=1}^5 w_i z_i + b\right)\right)}$$

Transition from CANDIDATE to ACTIVE requires $P(\text{intent} \mid z) \ge P_{threshold}$ (default: 0.70).

---

## 4. Evaluation Methodology & Targets

### 4.1 Six-Configuration Ladder
To isolate the exact contribution of each architectural layer, identical recorded landmark sequences are replayed through six incremental configurations:
1. **Config 1: Raw Baseline:** Raw index fingertip coordinate, direct pixel mapping, bare threshold pinch.
2. **Config 2: Exponential Moving Average (EMA):** Fixed smoothing factor ($\alpha = 0.3$), raw fingertip, bare threshold pinch.
3. **Config 3: One Euro (Fixed Parameters):** Standard parameters ($f_{c,min} = 1.0\text{ Hz}, \beta = 0.005$), raw fingertip.
4. **Config 4: One Euro (Per-User Tuned):** Individually optimized ($f_{c,min}, \beta$) parameters from user calibration.
5. **Config 5: Tuned One Euro + Hysteresis FSM:** Adds dwell time $T_d$, release hysteresis $\theta_r > \theta_p$, and cooldown.
6. **Config 6: Full AirControl AI Engine:** Config 5 + Stable MCP Anchor + Pinch Rewind Latching + Logistic Intent Scoring.

### 4.2 Pre-Registered Metrics and Performance Targets
| Metric | Measurement Method | Target |
| :--- | :--- | :--- |
| **Cursor Jitter** | Standard deviation of cursor position (px) during 5s stationary hand pose | $\ge 50\%$ reduction vs Config 1 |
| **Click Offset Error** | Euclidean distance (px) between intended target and actual click dispatch | Documented & minimized |
| **False Activation Rate** | Unintended clicks/minute during 60–90s distractor tasks (speech, gesturing) | $< 1.0\text{ activations/min}$ |
| **Gesture Precision / Recall** | Ground-truth evaluated on guided-pinch and distractor datasets | Precision $\ge 95\%$, Recall $\ge 95\%$ |
| **Motion-to-Action Latency** | Software timestamp breakdown: Capture $\to$ Inference $\to$ OS Dispatch | Median $< 50\text{ ms}$, P95 $< 80\text{ ms}$ |
| **Sustained Frame Rate** | Pipeline execution speed under continuous tracking | $\ge 30\text{ FPS}$ sustained |
| **Calibration Duration** | Time required to record active bounds, open hand, and pinch baseline | $< 2\text{ minutes}$ |
| **Pointing Throughput** | ISO 9241-411 Fitts' tapping task throughput | Reported in bits/s |

---

## 5. Technology Stack & Environment

| Component | Selected Technology | Version / Rationale |
| :--- | :--- | :--- |
| **Language** | Python | 3.10 – 3.14 (Verified wheel compatibility) |
| **Vision & Capture** | OpenCV (`opencv-python`) | Threaded frame acquisition, DirectShow backend on Windows |
| **Hand Tracking** | MediaPipe | `HandLandmarker` Tasks API / Solutions API |
| **Numerics & Filtering** | NumPy | In-memory vectorized transformations, real-time math |
| **GUI & Visualization** | PySide6 (Qt 6) | Hardware-accelerated UI, decoupled via signals/slots |
| **OS Control Backend** | `ActionBackend` Interface | Abstract OS controller with Windows `pynput` / native Win32 SendInput |
| **Configuration** | Pydantic v2 | Strict schema validation, JSON serializable profiles |
| **Testing** | pytest | Unit, integration, and headless smoke suites |

---

## 6. Milestone 1 Scope & Acceptance Criteria

Milestone 1 implements the foundational real-time capture and tracking substrate:
* Multithreaded camera capture (`VideoCaptureThread`) supporting device enumeration and selection.
* MediaPipe Hand Landmark detection pipeline yielding 21 normalized landmarks per detected hand.
* Thread-safe, bounded, drop-oldest frame queues connecting capture and processing stages.
* Real-time landmark and connection overlay rendering.
* High-resolution stage timestamps (capture start, frame read, detection start, detection end).
* Real-time calculation and display of Pipeline FPS, Inference Latency, and Detection Latency.
* PySide6 GUI window displaying live camera feed, landmark overlay, camera selector, and performance metrics.
* Comprehensive unit test suite with mocking for headless execution.
* Explicit exclusion of mouse injection, clicking, and gesture actions.
