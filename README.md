# AirControl AI

> **Adaptive Gesture Stabilization and Intent Recognition Engine for Webcam-Based Desktop Control**

AirControl AI is a high-performance touchless desktop controller designed for Windows (with OS-agnostic abstractions for cross-platform portability). It uses standard consumer webcams, OpenCV, MediaPipe HandLandmarker, PySide6, and NumPy to provide low-latency, jitter-free cursor tracking and intent-gated desktop interactions.

---

## Technical Highlights

- **Decoupled Asynchronous Multi-Threading:** Camera acquisition, computer vision inference, signal stabilization, and UI rendering run in dedicated threads.
- **Zero-Lag Bounded Queues:** Custom `DropOldestQueue` with stale-frame dropping semantics guarantees latency never builds up during CPU load spikes.
- **Microsecond Timestamp Telemetry:** Frame packets record monotonic timestamps at capture start/end and inference start/end, yielding live capture latency, inference latency, total motion-to-action delay, and sustained FPS.
- **21-Landmark Visualization & HUD:** Real-time rendering of all 21 MediaPipe hand landmarks, skeletal connections, thumb-index pinch vector, and stable MCP cursor anchor.
- **Fail-Safe Startup & Emergency Stop:** Desktop OS control begins strictly in `DISABLED` safe preview mode. Global Emergency Stop halts injection and releases held buttons immediately.
- **Auto-Suspension on Tracking Loss:** Releases any depressed mouse buttons and suspends cursor updates if hand confidence drops or tracking is lost.

---

## Project Structure

```
aircontrol-ai/
├── aircontrol/                 # Core Python package
│   ├── core/                   # Typed data models, DropOldestQueue, Pydantic configs, logger
│   │   ├── types.py
│   │   ├── queue.py
│   │   ├── config.py
│   │   └── logger.py
│   ├── vision/                 # Video capture thread, MediaPipe detector, overlay HUD
│   │   ├── camera.py
│   │   ├── detector.py
│   │   └── overlay.py
│   ├── control/                # OS-independent ActionBackend, Windows and Mock implementations
│   │   ├── backend.py
│   │   ├── coordinator.py
│   │   ├── windows.py
│   │   └── mock.py
│   ├── ui/                     # PySide6 desktop interface, viewport, metrics dashboard
│   │   ├── main_window.py
│   │   ├── viewport.py
│   │   └── dashboard.py
│   └── main.py                 # Application entry point
├── docs/                       # Technical specifications & roadmap
│   ├── aircontrol_proposal.pdf # Primary technical specification
│   ├── IMPLEMENTATION_SPEC.md  # Detailed implementation specification
│   ├── ARCHITECTURE.md         # Threading model and data flow architecture
│   └── DEVELOPMENT_PLAN.md     # 9-week development roadmap & ablation protocol
├── models/                     # Model assets (hand_landmarker.task)
├── scripts/                    # Automation and smoke check scripts
│   └── smoke_check.py          # Automated pipeline smoke check
├── tests/                      # Automated test suite (pytest)
│   ├── test_backend.py
│   ├── test_config.py
│   ├── test_detector.py
│   ├── test_overlay.py
│   ├── test_queue.py
│   ├── test_types.py
│   └── test_ui_smoke.py
├── pyproject.toml              # Build definition and dependencies
└── README.md
```

---

## Quickstart & Launch Commands (Windows)

### 1. Environment Setup
```powershell
# Navigate to project root
cd "d:\Ms Data Science files\projects\aircontrol-ai"

# Activate the virtual environment
.\.venv\Scripts\Activate.ps1
```

### 2. Run Automated Test Suite
```powershell
.\.venv\Scripts\python.exe -m pytest
```

### 3. Run Pipeline Smoke Check (Headless Telemetry Test)
```powershell
.\.venv\Scripts\python.exe scripts/smoke_check.py
```

### 4. Launch Desktop GUI Application
```powershell
# Launch with default camera (device 0)
.\.venv\Scripts\python.exe -m aircontrol.main

# Or launch with custom parameters
.\.venv\Scripts\python.exe -m aircontrol.main --camera 0 --width 640 --height 480 --fps 30
```
