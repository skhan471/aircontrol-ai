# AirControl AI — v1.1 Engineering & Research Roadmap

**Base Release:** `v1.0.0-rc1` (`1.0.0rc1`)  
**Date:** 2026-11-30  
**Reference:** [`DEVELOPMENT_PLAN.md`](DEVELOPMENT_PLAN.md) (Milestone 9 v1.1 Stretch Exploration)

This roadmap defines post-`v1.0.0` product and research extensions. Every `v1.1` feature MUST preserve AirControl AI's non-negotiable safety invariants: safe startup in `ControlState.DISABLED`, system-wide Global Emergency Stop (`Ctrl+Alt+Shift+Q`), auto-suspension on tracking loss (`150 ms` grace / `300 ms` open-hand reacquisition), and zero regressions to frozen Milestone 3 (`m3_pinch_aware`) and Milestone 5–6 (`learned_intent_candidate3.json`) baselines.

---

## 1. Presentation Mode (Opt-In Stretch Feature)

### Objective
Enable speakers and educators to control slide decks (PowerPoint, Google Slides, PDF viewers) touchlessly from `1–2.5 m` camera distance with deliberate gestures and zero accidental slide flips.

### Functional Specification
1. **Opt-In Mode Isolation (`--presentation-mode` / Settings Toggle):**
   - Strictly opt-in and disabled by default (`AppConfig().presentation.enabled == False`).
   - Completely isolated from standard cursor presets (`m3_pinch_aware`, `m4_calibrated`, `m4_full`) so frozen replay baselines remain `100.0%` bit-identical.
2. **Slide Forward / Backward Gestures with Refractory Cooldown:**
   - Dedicated `PresentationGestureFSM` triggered only when `ControlState == ACTIVE_CONTROL`:
     - **Next Slide (`Right` / `PageDown`):** High-velocity open-palm horizontal swipe left-to-right exceeding palm-normalized displacement threshold (`>= 1.8 * palm_scale`) within `<= 350 ms`.
     - **Previous Slide (`Left` / `PageUp`):** Mirrored open-palm swipe right-to-left with identical displacement/velocity gate.
     - **Refractory Cooldown (`1.2 s` default, configurable `0.8–2.5 s`):** Prevents bounce-back hand return strokes from double-advancing or reversing slides.
     - **Distractor Guard:** Suppresses swipes when the hand is entering/leaving the frame edge (`< 10%` margin) or when tracking confidence drops below `0.80`.
3. **Virtual Pointer Spotlight Overlay:**
   - Lightweight mouse-transparent Qt overlay (`Qt.WindowTransparentForInput | Qt.WindowStaysOnTopHint`) rendering a smooth, One-Euro-filtered translucent laser dot / dimmed spotlight ring around the current Index MCP cursor coordinate—without dispatching OS mouse clicks while spotlight-only submode is active.
4. **Safety & Backend Contract:**
   - Extend `ActionBackend` with explicit `send_key(key: str)` (implemented in `WindowsActionBackend` via Win32 `SendInput` `KEYBDINPUT` and logged in `MockActionBackend.events`).
   - All key events remain strictly gated by `ActionBackend.is_input_permitted()`, halted instantly by `Ctrl+Alt+Shift+Q` / `Esc`, and never emitted while `DISABLED`, `SUSPENDED`, or `EMERGENCY_STOP`.
5. **Verification Gate:**
   - Unit tests covering swipe thresholds, return-stroke cooldown rejection, `MockActionBackend` key logging, zero-emission under E-Stop, and strict replay parity on frozen M3 `A` & `B`.

---

## 2. External Multi-Participant Evaluation Study Execution

### Objective
Execute the pre-registered human-subjects protocol published in [`MILESTONE_8_STUDY_PROTOCOL.md`](MILESTONE_8_STUDY_PROTOCOL.md) using the already-verified Milestone 8 software pack.

### Execution Plan
1. **Cohort Recruitment & Ethics (`N = 5–8`, default `6` anonymized participants `P01`–`P08`):**
   - Obtain informed consent, verify zero-video / zero-PII logging, and generate the balanced Latin-square manifest via:
     ```powershell
     .\.venv\Scripts\python.exe scripts/run_m8_cohort.py --init-manifest reports/m8_study/study_manifest_6p.json --participants 6 --seed 42
     ```
2. **Controlled Recording Conditions:**
   - `2` sessions per participant separated by `>= 24 hours`, `3` lighting levels (`bright_daylight`, `dim_room`, `backlit_high_contrast`) with locked manual DirectShow exposure (`-6`, `-4`, `-5 EV`) to hold `>= 28 FPS`, `2` movement speeds (`slow_deliberate`, `fast_ballistic`), AC power enforced via `--require-ac-perf`, and `--ignore-user-settings` isolation.
3. **Publication Aggregation:**
   - Aggregate participant-level primary Wilcoxon / Holm-Bonferroni / seeded bootstrap 95% CIs and Lighting/Speed strata via `scripts/run_m8_cohort.py --manifest ...` to produce final thesis/IEEE `booktabs` LaTeX tables and offline HTML reports.

---

## 3. Learned Intent Phase 3 Promotion & Cross-Platform Packaging

### 3.1 Phase 3 Learned-Intent Promotion Criteria (Out of Scope for `v1.0.0`)
Before ever considering promoting `learned_canary` from opt-in to a default preset, a future Phase 3 study MUST satisfy:
- Multi-participant closed-loop A/B cohort (`N >= 6`, `>= 25–30 FPS` locked manual exposure across all lighting strata) confirming statistically significant false-click reduction and non-inferior Fitts' throughput (`p_Holm < 0.05` at the participant level).
- Zero safety regressions (`0` stuck OS buttons, `0` unauthorized `mouse_down`, `0` drag interruptions, `0` live dwell regressions) and sustained `classifier_ms < 0.08 ms` across diverse CPUs.
- Explicit user-facing rollback toggle preserved in `Settings -> Intent Mode` (`rule` rollback always one click away).

### 3.2 Packaging, Distribution & Cross-Platform Portability
- **Signed Windows Installer:** Wrap `dist/AirControlAI/` in an Inno Setup / MSIX installer with Authenticode code signing to eliminate Windows SmartScreen warnings for non-technical end users.
- **Automated Model First-Run Fetcher:** Optional verified SHA-256 download prompt for `models/hand_landmarker.task` when running from source without a pre-staged binary.
- **Opt-In Update Check:** Passive GitHub Releases version check (strictly opt-in, disabled in offline/benchmark CLI runs).
- **Linux / macOS `ActionBackend` Implementations:** Add `X11/Wayland (ydotool/xdotool)` and `macOS Quartz CGEvent` concrete subclasses behind the existing OS-agnostic `ActionBackend` ABC in [`aircontrol/control/backend.py`](../aircontrol/control/backend.py).
