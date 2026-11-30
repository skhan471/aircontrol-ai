# AirControl AI — Video Demonstration Storyboard (`90–120 s`)

**Purpose:** Ready-to-record 5-scene showcase script demonstrating AirControl AI's safety-first design, jitter-free pointing, pinch-click stability, distractor rejection (`learned_canary`), live dwell compatibility, and one-click offline benchmark reporting.  
**Recording Format:** `1920x1080 @ 30 FPS` desktop capture (e.g., OBS Studio) showing the AirControl AI window alongside a small picture-in-picture hand view (optional; AirControl AI's own viewport already shows the 21-landmark skeleton).  
**Pre-Recording Checklist:**
1. Connect AC power (`Best performance` power mode).
2. Ensure uniform front/desk lighting and lock manual DirectShow exposure (`--exposure -5`, adjust `-6..-3` so the HUD reads **Capture FPS >= 28** with zero amber auto-exposure badge).
3. Verify [`configs/reachability_calibration_run3.json`](../configs/reachability_calibration_run3.json) (or your freshly calibrated 9/9 profile) exists.
4. Keep `Ctrl+Alt+Shift+Q` (Global Emergency Stop) ready throughout the recording.

---

## Scene 1 — Safe Startup, Telemetry HUD & Emergency Stop (`0:00 – 0:20`, ~20 s)

- **Launch Command:**
  ```powershell
  .\.venv\Scripts\python.exe -m aircontrol.main `
    --ignore-user-settings --require-ac-perf `
    --preset m4_calibrated `
    --calibration-file configs/reachability_calibration_run3.json `
    --intent-mode learned_canary `
    --exposure -5 --queue-size 3
  ```
- **On-Screen Actions:**
  1. App opens in **`STATE: DISABLED`** (Safe Mode) — wave hand in front of the camera to show real-time 21-landmark skeletal tracking, orange **Index MCP** anchor ring (Landmark `5`), and live **Capture FPS / Processed FPS / Infer Capacity** cards while the OS mouse cursor remains completely stationary.
  2. Briefly open **Settings (`Ctrl+,`)** to show Manual DirectShow Exposure (`-5 EV`), Calibration badge (`LOADED`), and opt-in `learned_canary` SHA-256 verification (`VERIFIED`), then click **Cancel**.
  3. Click **`ARM DESKTOP CONTROL`** -> status turns green (`ACTIVE_CONTROL`), then press **`Ctrl+Alt+Shift+Q`** (Global Emergency Stop) to show instant crimson lockout (`EMERGENCY STOP ENGAGED`), then reset and re-arm.
- **Narration / Overlay Callout:**
  > *"AirControl AI always boots safely disabled. Live telemetry separates camera capture FPS from MediaPipe inference latency, and a system-wide Win32 Emergency Stop (`Ctrl+Alt+Shift+Q`) halts all OS input immediately from any application."*

---

## Scene 2 — Zero-Jitter Pointing & Full-Screen Reachability (`0:20 – 0:40`, ~20 s)

- **On-Screen Actions:**
  1. Hold your hand motionless over a small desktop icon or browser tab for 3–4 seconds -> cursor remains rock-steady without raw-landmark tremor (adaptive One Euro filter + fine-movement precision gain).
  2. Sweep comfortably from the **top-left corner** to the **bottom-right corner** (Windows taskbar/clock) using small wrist-level movements, demonstrating the 9-point calibrated workspace without raising your shoulder ("zero gorilla arm").
- **Overlay Callout (Verified M8 Ablation Stat):**
  > *"Adaptive One Euro filtering + Index MCP anchoring + 9-point calibration cut jitter energy by **59.7%** (`29.08 -> 11.71 px/fr²`, `p_Holm < 0.0001`) and boost path efficiency from `0.365` to `0.548`."*

---

## Scene 3 — Pinch Click, Target Latch & Drag Continuity (`0:40 – 1:05`, ~25 s)

- **On-Screen Actions:**
  1. Move cursor onto small UI buttons (e.g., toolbar buttons or checkboxes) and execute 3 crisp thumb-index pinch clicks -> cursor stays locked onto the target center during finger closure (Pinch-Onset Target Latch).
  2. Pinch-and-hold on a desktop window title bar or slider, smoothly drag it across the screen, and release cleanly -> highlight the Canary HUD showing `PRESERVE_DRAG` with zero mid-drag drops.
  3. Briefly lower your hand out of the camera frame for `0.5 s` -> HUD transitions to `SUSPENDED` (`release_all` fires after `150 ms`), then hold an open hand for `300 ms` to seamlessly resume.
- **Overlay Callout (Verified M8 & M6.2 Stats):**
  > *"Pinch-onset target latching reduces click displacement by **-90.6%** (`105.18 px -> 9.85 px`, `p_Holm < 0.0001`), while `PRESERVE_DRAG` guarantees `0` drag interruptions and `0` stuck mouse buttons."*

---

## Scene 4 — Distractor Rejection (`VETO_CLICK`) & Dwell Compatibility (`1:05 – 1:30`, ~25 s)

- **On-Screen Actions:**
  1. Perform natural non-click movements—waving open hand, shifting posture, and executing a fast ballistic hand sweep with a brief incidental pinch -> watch the Canary HUD counter increment **`VETO_CLICK`** (blocking the fast-transit accidental click) and **`static_hover_remapped`** (Active-Closing protection) with `0.0056 ms` mean classifier inference.
  2. *(Optional 10-second cut)* Switch to `m4_full` + `learned_canary` to show a clean **Dwell Click** filling the circular progress gauge to `100%` without pinching:
     ```powershell
     .\.venv\Scripts\python.exe -m aircontrol.main `
       --ignore-user-settings --preset m4_full `
       --intent-mode learned_canary --exposure -5 --queue-size 3
     ```
- **Overlay Callout (Verified M6 Phase 2 Paired A/B Stats):**
  > *"In paired 39-trial live A/B testing (`seed=42`), opt-in `learned_canary` improved target completion **`+11.76%`** (`82.35% -> 94.12%`), increased Fitts' throughput **`+0.2897 bits/s`**, eliminated missed clicks (`3 -> 0`), and cut non-click false activations by **`-66.7%`** (`-75%` on `DISTRACTORS`)."*

---

## Scene 5 — One-Click Offline Benchmark Report Export (`1:30 – 1:50`, ~20 s)

- **On-Screen Actions:**
  1. Press **`Ctrl+E`** (`File -> Export Session Report...`) — point out that AirControl AI automatically disarms control (`DISABLED`) before opening the dialog.
  2. Select a baseline Arm A `.jsonl` log and candidate Arm B `.jsonl` log (or a single recorded session), choose **`Both (Markdown + Offline HTML)`**, click **Export Report**, and click **Open Output Folder**.
  3. Open the exported `.html` report in a browser -> scroll briefly through the `PASS` badges, paired `B - A` deltas, OS button balance audit (`0` stuck / `0` unauthorized), and open `Ctrl+P` Print Preview to show clean `@media print` PDF formatting.
- **Closing Callout:**
  > *"Every session is deterministically replayable (`100.0%` `--strict` parity), exportable in one click to offline HTML/Markdown/LaTeX, and packaged as a standalone Windows executable—backed by `419/419` automated tests and CI quality gates."*

---

## Post-Recording Verification References

- Full User & Operations Guide: [`USER_GUIDE.md`](USER_GUIDE.md)
- Milestone 6 Phase 2 Paired A/B Evidence: [`MILESTONE_6_PHASE_2_ACCEPTANCE.md`](MILESTONE_6_PHASE_2_ACCEPTANCE.md)
- Milestone 7 Packaging & UI Evidence: [`MILESTONE_7_ACCEPTANCE.md`](MILESTONE_7_ACCEPTANCE.md)
- Milestone 8 Ablation & Cohort Evidence: [`MILESTONE_8_ACCEPTANCE.md`](MILESTONE_8_ACCEPTANCE.md)
