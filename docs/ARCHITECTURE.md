# AirControl AI: System Architecture Specification

**Document Version:** 2.1.0  
**Status:** Approved Milestone 2.1 Architecture Specification  
**Primary Reference:** `docs/aircontrol_proposal.pdf` & `docs/IMPLEMENTATION_SPEC.md`  

---

## 1. High-Level Architectural Topology

AirControl AI is engineered around a **decoupled, multi-threaded, asynchronous processing pipeline**. The architecture separates high-speed image acquisition, intensive computer vision inference, stateful gesture tracking, and operating system input injection into isolated execution contexts.

The following diagram illustrates the thread architecture, data flow, and safety boundaries:

```mermaid
flowchart TD
    subgraph CaptureThread ["Thread 1: Capture Thread (VideoCaptureThread)"]
        Cam["Webcam (OpenCV / DirectShow)"] --> Grab["Grab & Retrieve Frame (cv2.CAP_DSHOW)"]
        Grab --> PackFrame["Create FramePacket<br/>(Record t_capture_start / end)"]
    end

    subgraph Queues1 ["Bounded Inter-Thread Buffers"]
        Q1["DropOldestQueue (Capacity: 1)<br/>Raw Video FramePackets"]
    end

    subgraph WorkerThread ["Thread 2: Vision & Dispatch Worker (PipelineWorker)"]
        UnpackFrame["Unpack FramePacket"]
        MP["MediaPipe HandLandmarker / Tasks API"]
        PinchGeom["3D Metric World / 2D Pixel Geometry"]
        PinchFSM["PinchDetector (Hysteresis & Rearm)"]
        ScrollDet["ScrollDetector (Posture & Delta)"]
        Mapper["CoordinateMapper (Multi-Monitor Virtual Desk)"]
        Dispatch["ActionDispatcher (Latch Deadzone)"]
        Coord["ControlCoordinator (Safety State Machine)"]
    end

    subgraph HotkeyThread ["Thread 3: Win32 Global Hotkey Listener"]
        Reg["Win32 RegisterHotKey<br/>Ctrl+Alt+Shift+Q"]
        Loop["Win32 Message Loop<br/>(GetMessageW / DispatchMessageW)"]
    end

    subgraph RecordingThread ["Thread 4: Asynchronous Session Recorder"]
        RecQueue["Bounded Telemetry Queue"]
        Disk["Streaming JSONL Writer<br/>logs/session_YYYYmmdd_HHMMSS.jsonl"]
    end

    subgraph OSInput ["OS Input Subsystem"]
        WinInput["WindowsActionBackend<br/>(Win32 SendInput / Per-Monitor V2 DPI)"]
        OSMouse["OS Cursor Move & Discrete Mouse Down/Up"]
    end

    subgraph UIThread ["Thread 5: PySide6 GUI Thread (Main)"]
        Render["Video Viewport (21 Landmarks & Skeletal Overlay)"]
        Dash["Live Metrics Dashboard (FPS, Pipeline Latency)"]
        Controls["State Controls & Hotkeys (Arm / Disarm / E-Stop)"]
    end

    PackFrame -->|Push latest| Q1
    Q1 -->|Pop newest| UnpackFrame
    UnpackFrame --> MP --> PinchGeom --> PinchFSM --> Dispatch
    PinchGeom --> ScrollDet --> Dispatch
    MP --> Mapper --> Dispatch
    Dispatch --> Coord
    Coord -->|Gated Action Injection| WinInput --> OSMouse
    Dispatch -->|Telemetry Signal| Render
    Dispatch -->|Telemetry Signal| Dash
    Dispatch -->|Async Push| RecQueue --> Disk
    Loop -->|Immediate Atomic E-Stop| Coord
    Controls -->|Atomic Arm / Disarm / Reset| Coord
```

---

## 2. Multi-Threading & Queue Semantics

To achieve sustained real-time performance ($\ge 30\text{ FPS}$) without latency creep, pipeline stages run concurrently with strictly bounded queuing:

### 2.1 The Stale-Frame Problem and `DropOldestQueue`
In real-time computer vision pipelines, standard unbounded or blocking FIFO queues cause latency buildup if any downstream stage (e.g. MediaPipe running on CPU) experiences a transient computation spike (e.g. 45 ms vs. 30 ms). If multiple frames buffer up, user hand movements lag significantly behind on-screen cursor motion.

**Architecture Solution:**
* The pipeline employs a thread-safe `DropOldestQueue` with capacity $N = 1$ for captured camera frames.
* When the producer attempts to push to a full queue, the oldest unread frame is atomically evicted before inserting the newest frame.
* The vision worker always processes the freshest available camera frame, bounding in-transit buffer delay to $< 1$ frame interval ($\approx 33\text{ ms}$).

### 2.2 Thread Lifecycles and Responsibilities
1. **`VideoCaptureThread`:**
   * Interfaces with the physical camera driver via DirectShow (`cv2.CAP_DSHOW` on Windows).
   * Enforces hardware settings (resolution, requested FPS, MJPG FOURCC, exposure).
   * Maintains process-wide device ownership tracking (`_ACTIVE_CAMERA_INDICES`) to prevent concurrent DirectShow filter graph conflicts during device enumeration.
   * Records high-precision monotonic timestamps ($t_{cap\_start\_ns}, t_{cap\_end\_ns}$) for each frame read operation.
2. **`PipelineWorker` (Vision & Action):**
   * Runs in a dedicated background `QThread`.
   * Pops `FramePacket` items, runs MediaPipe Hand Landmark detection, extracts 21 2D image coordinates and 21 3D metric world landmarks.
   * Evaluates coordinate mapping, target latching, pinch hysteresis, and gesture state.
   * Dispatches input commands through `ActionBackend` strictly subject to the safety coordinator.
   * Dispatches visual overlays and telemetry dictionaries to the GUI via Qt queued connections (`Signal`/`Slot`).
3. **`GlobalHotkeyListener` (Safety Guardian):**
   * Dedicated Win32 thread running an independent message loop (`GetMessageW`/`DispatchMessageW`).
   * Registers `Ctrl+Alt+Shift+Q` using Win32 `RegisterHotKey` (`MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT`).
   * Guarantees emergency stop execution even when the AirControl GUI loses focus, hangs, or another application runs full-screen.
4. **`SessionRecorder` Writer Thread:**
   * Asynchronous, non-blocking background thread consuming structured telemetry records.
   * Flushes records to a streaming `.jsonl` session file at least every 30 frames, and immediately on safety state transitions or pipeline exceptions.

---

## 3. Safety Architecture & State Machine

AirControl AI implements an explicit, thread-safe, fail-safe state machine to ensure the application never takes unauthorized control of the operating system.

```mermaid
stateDiagram-v2
    [*] --> DISABLED: Application Startup (Safe Default)
    
    DISABLED --> ACTIVE_CONTROL: User Arms Control (UI Button)
    ACTIVE_CONTROL --> DISABLED: User Disarms Control (UI Button)
    
    ACTIVE_CONTROL --> TRACKING_GRACE: Hand Tracking Lost (< 150 ms)
    TRACKING_GRACE --> ACTIVE_CONTROL: Tracking Restored (< 150 ms)
    TRACKING_GRACE --> SUSPENDED: Loss Duration >= 150 ms (release_all)
    
    SUSPENDED --> REACQUISITION: Hand Detected
    REACQUISITION --> ACTIVE_CONTROL: Open Hand Maintained >= 300 ms
    REACQUISITION --> SUSPENDED: Closed Pinch or Tracking Loss
    
    ACTIVE_CONTROL --> EMERGENCY_STOP: E-Stop (Ctrl+Alt+Shift+Q / Local Esc / UI Panic)
    TRACKING_GRACE --> EMERGENCY_STOP: E-Stop
    SUSPENDED --> EMERGENCY_STOP: E-Stop
    DISABLED --> EMERGENCY_STOP: E-Stop
    
    EMERGENCY_STOP --> DISABLED: Explicit Manual Reset
```

### 3.1 Safety Invariants and Guarantees
1. **Safe Startup Invariant:**
   * Upon initialization, the application starts strictly in `DISABLED`. Video capture, landmark detection, and preview HUD operate normally, but mouse input injection is entirely gated off.
2. **System-Wide Emergency Stop (`Ctrl+Alt+Shift+Q`):**
   * Registered via Win32 `RegisterHotKey`. Captures key presses regardless of foreground window focus.
   * Calling emergency stop immediately invokes `backend.release_all()`, latches into `EMERGENCY_STOP`, and suppresses all subsequent action execution until the user explicitly clicks "Reset E-Stop" in the UI.
   * Window-local `Esc` is retained as a GUI shortcut only. `Ctrl+Shift+Esc` was explicitly removed to avoid collision with the Windows Task Manager reserved shortcut.
3. **Monotonic Tracking-Loss Grace Period (150 ms):**
   * Tracking loss is governed by high-resolution monotonic timestamps (`time.perf_counter()`), not frame counts.
   * If hand tracking drops for $< 150\text{ ms}$ (e.g. 1–3 transient camera dropouts or lighting flickers):
     * The logical held-pinch state is **preserved**, preventing accidental drag drops.
     * New cursor motion, clicks, and scrolling are **suppressed**.
   * If tracking loss reaches or exceeds $150\text{ ms}$:
     * The coordinator transitions to `SUSPENDED`.
     * `backend.release_all()` is immediately executed, releasing any held mouse buttons.
4. **Reacquisition Safety Guard (300 ms Open-Hand Requirement):**
   * When tracking is recovered following suspension, new click actions are gated.
   * The user must maintain a detected hand with an **open pinch** ($d > 0.38$) continuously for at least $300\text{ ms}$ before clicks are re-armed.
   * An already-closed pinch entering the camera frame is never permitted to trigger an immediate accidental click.
5. **Guaranteed `release_all()` Cleanup Hooks:**
   * Handled through `try/finally` blocks in the pipeline worker, camera failure handlers, GUI window `closeEvent()`, global hotkey listener, and supplementary `atexit.register(backend.release_all)`.
   * Any unhandled pipeline exception immediately trips safe suspension, releases held buttons, surfaces the error in the GUI, and preserves diagnostic logs.

---

## 4. End-to-End Latency Tracking Model

AirControl AI maintains precise latency telemetry across every stage of the pipeline using monotonic nanosecond timestamps (`time.perf_counter_ns()`):

### 4.1 Latency Timestamp Definitions

| Stage | Timestamp Identifier | Definition |
| :--- | :--- | :--- |
| **Capture Start** | `t_capture_start_ns` | Monotonic timestamp immediately before `cv2.VideoCapture.read()` |
| **Capture End** | `t_capture_end_ns` | Monotonic timestamp when the raw camera frame matrix is returned to host memory |
| **Inference Start** | `t_infer_start_ns` | Monotonic timestamp when the vision worker begins MediaPipe inference |
| **Inference End** | `t_infer_end_ns` | Monotonic timestamp when landmark detection and landmark extraction complete |
| **Dispatch Start** | `t_dispatch_start_ns`| Monotonic timestamp when coordinate mapping and gesture evaluation commence |
| **Dispatch End** | `t_dispatch_end_ns` | Monotonic timestamp when OS input injection completes |

### 4.2 Calculated Metrics

1. **Software Pipeline Motion-to-Action Latency (`pipeline_ms`):**
   $$\text{pipeline\_ms} = \frac{t_{\text{dispatch\_end\_ns}} - t_{\text{capture\_end\_ns}}}{10^6}$$
   * **Includes:** Inter-thread queue waiting delay, MediaPipe landmark inference, coordinate mapping, gesture state evaluation, target latching, and OS input dispatch.
   * **Excludes:** Physical camera sensor exposure, hardware readout, USB transmission, and monitor display refresh.

2. **Inference Latency (`inference_ms`):**
   $$\text{inference\_ms} = \frac{t_{\text{infer\_end\_ns}} - t_{\text{infer\_start\_ns}}}{10^6}$$
   * Measures pure vision neural network inference and landmark extraction time.
   * Evaluated and reported separately for frames with detected hands vs. frames without hands.

3. **Frame-Read Wait Latency (`frame_read_wait_ms`):**
   $$\text{frame\_read\_wait\_ms} = \frac{t_{\text{capture\_end\_ns}} - t_{\text{capture\_start\_ns}}}{10^6}$$
   * Measures driver blocking duration in OpenCV/DirectShow awaiting camera sensor delivery.

4. **Queue In-Transit Delay (`queue_wait_ms`):**
   $$\text{queue\_wait\_ms} = \frac{t_{\text{infer\_start\_ns}} - t_{\text{capture\_end\_ns}}}{10^6}$$
   * Measures time spent by a frame waiting in `DropOldestQueue` before being popped by the worker.

### 4.3 Software Processing Latency vs. Physical Motion-to-Action Latency
> [!IMPORTANT]
> Software processing latency ($\approx 35\text{ ms}$) must **never** be labeled or equated with physical end-to-end motion-to-action latency.
>
> True physical motion-to-screen latency includes external physical delays outside the Python process:
> 1. **Sensor Optical Integration & Readout:** Sensor exposure time ($\approx 10\text{--}33\text{ ms}$) and rolling shutter readout.
> 2. **Hardware Transfer Latency:** Camera ISP processing, USB host controller scheduling, and DirectShow kernel streaming buffers ($\approx 10\text{--}25\text{ ms}$).
> 3. **OS Desktop Window Manager (DWM):** Windows compositor double-buffering and GPU queue delay ($\approx 8\text{--}16\text{ ms}$).
> 4. **Display Refresh & Scan-Out:** Monitor panel refresh interval ($16.6\text{ ms}$ at 60 Hz) and pixel response time.
>
> Therefore, physical end-to-end latency is typically $70\text{--}100\text{ ms}$, whereas software pipeline latency accounts for $30\text{--}40\text{ ms}$.

---

## 5. Windows Desktop Control Hardening & Multi-Monitor Mapping

### 5.1 Per-Monitor V2 DPI Awareness
AirControl AI initializes Windows DPI awareness before creating any Qt widgets or querying screen metrics:
```python
ctypes.windll.shcore.SetProcessDpiAwarenessContext(
    ctypes.c_void_p(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
)
```
This ensures screen coordinates are not subject to silent Windows GDI bitmap stretching or coordinate truncation across mixed-DPI display setups.

### 5.2 Multi-Monitor Virtual Desktop Bounds
In multi-monitor configurations, screen bounds may span multiple monitors and possess negative coordinate origins (e.g. secondary monitor positioned to the left of the primary display):
* Virtual desktop bounds are obtained via Win32:
  * Origin: `(SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN)`
  * Dimensions: `(SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN)`
* Input injection uses Win32 `SendInput` with `MOUSEINPUT`:
  $$\text{dx} = \text{round}\left( \frac{(x - \text{origin\_x}) \times 65535}{\text{width} - 1} \right)$$
  $$\text{dy} = \text{round}\left( \frac{(y - \text{origin\_y}) \times 65535}{\text{height} - 1} \right)$$
  Flags: `MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK | MOUSEEVENTF_MOVE`.

---

## 6. Baseline Integrity & Ablation Presets

To ensure scientific reproducibility and rigorous ablation evaluation, AirControl AI supports named presets selectable via CLI `--preset`:

| Parameter | `baseline_raw` | `m2_default` |
| :--- | :--- | :--- |
| **Tracking Anchor** | `INDEX_TIP` (Landmark 8) | `INDEX_MCP` (Landmark 5) |
| **Pinch Threshold** | Single ($0.28$) | Dual / Hysteresis ($0.28$ press / $0.38$ release) |
| **Hysteresis Enabled** | `False` (immediate release above $0.28$) | `True` (preserves hold in $[0.28, 0.38]$) |
| **Rearm Logic** | `False` (immediate re-click permitted) | `True` (requires full open before re-click) |
| **Pinch Target Latching**| `False` (no cursor freezing at onset) | `True` (freezes within $18\text{ px}$ for $200\text{ ms}$) |
| **Adaptive Smoothing** | $\beta = 0.0$ (no adaptive filter) | $\beta = 0.005$ (adaptive filter ready) |

* Both presets run on the identical safety controller, tracking grace machine, and recording engine.
* Replay of recorded landmark streams under different presets confirms deterministic behavioral ablation without modifying shared codebase invariants.

---

## 7. Streaming Session Recorder & Deterministic Replay Engine

### 7.1 Streaming JSONL Schema (Version 2.1)
Each session writes sequentially to a collision-safe path:
`logs/session_YYYYmmdd_HHMMSS[_NN].jsonl`

1. **Header Record (`session_header`):**
   * Operating system, Python version, library versions (NumPy, OpenCV, MediaPipe, PySide6, Pydantic).
   * Camera requested vs. actual resolution, FPS, FOURCC, and exposure.
   * Preset name and resolved configuration dictionary.
   * Session UUID and creation timestamp.
2. **Frame Records (`frame`):**
   * Frame ID, capture/infer/dispatch timestamps ($t_{cap\_start\_ns}, t_{cap\_end\_ns}, t_{infer\_start\_ns}, t_{infer\_end\_ns}, t_{dispatch\_end\_ns}$).
   * Full 21 2D image coordinates $[x, y, z, \text{vis}, \text{pres}]$ and 21 3D metric world landmarks $[x, y, z]$.
   * Normalized pinch distance, coordinate representation used (`world_3d` vs. `pixel_2d`).
   * Pinch event, gesture classification, cursor screen coordinates, action dispatched flag, and safety state.
3. **Event Records (`state_transition`, `error`, `session_end`):**
   * Structured records documenting safety state changes, triggers, reasons, and session metrics.

### 7.2 Deterministic Replay Harness
* `DeterministicReplayer` (`aircontrol/recording/replay.py`) and CLI `scripts/replay_session.py`.
* Operates completely offline without webcam hardware or OS mouse injection (using `MockActionBackend`).
* Reconstructs typed `LandmarkPacket` streams and processes them through `ActionDispatcher`.
* Computes exact match rates for gesture classifications and cursor coordinates.

---

## 8. Pinch Geometry & Mathematical Coordinate Robustness

### 8.1 3D Metric World Landmarks vs. 2D Fallback
Normalized pinch distance $d_{\text{pinch}}$ is calculated with prioritized 3D metric world coordinates:
$$d_{\text{pinch}} = \frac{\| \mathbf{w}_{\text{thumb\_tip}} - \mathbf{w}_{\text{index\_tip}} \|_2}{\| \mathbf{w}_{\text{wrist}} - \mathbf{w}_{\text{middle\_mcp}} \|_2}$$
Where $\mathbf{w}_i = (x_i, y_i, z_i)$ are MediaPipe world landmarks in true physical meters.

**Aspect-Ratio-Invariant 2D Pixel Fallback:**
When 3D world landmarks are missing or invalid, coordinates fall back to pixel space:
$$d_{\text{pinch}} = \frac{\sqrt{( (x_4 - x_8) \cdot W )^2 + ( (y_4 - y_8) \cdot H )^2}}{\sqrt{( (x_0 - x_9) \cdot W )^2 + ( (y_0 - y_9) \cdot H )^2}}$$
Accounting explicitly for frame aspect ratio $W/H$ (e.g. $640 \times 480$), eliminating skew from non-square frame dimensions.

### 8.2 Invariance Invariants
* **Degenerate Scale Rejection:** If palm scale $\| \mathbf{p}_{\text{wrist}} - \mathbf{p}_{\text{middle\_mcp}} \| < 10^{-4}$, the frame is safely rejected with $d_{\text{pinch}} = 1.0$ (open).
* **Rigid 3D Rotation Invariance:** Under pure Euclidean 3D rotation $\mathbf{R} \in \mathrm{SO}(3)$, world landmark distances are mathematically invariant:
  $$\| \mathbf{R} \mathbf{p}_1 - \mathbf{R} \mathbf{p}_2 \|_2 = \| \mathbf{p}_1 - \mathbf{p}_2 \|_2$$
