"""Script to generate a comprehensive 120-frame synthetic session fixture.

Covers all Milestone 2.1 scenarios:
- Smooth hand movement across screen bounds
- Pinch onset with target latching (<25 px drift check)
- Sustained drag beyond latch deadzone
- Pinch release with hysteresis and rearm requirement
- Tracking loss < 150 ms (grace period: no release, no cursor jump)
- Tracking loss > 150 ms (safe release, transition to SUSPENDED)
- Closed-hand re-entry (must NOT trigger reacquisition)
- Neutral open hand held for >= 300 ms (clean reacquisition to ACTIVE_CONTROL)
"""

from __future__ import annotations

from pathlib import Path
import numpy as np

from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher, ActionEvent
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
)
from aircontrol.gestures.pinch import PinchDetector
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.recording.session import SessionRecorder


def build_hand_landmarks(
    index_mcp_x: float,
    index_mcp_y: float,
    thumb_index_dist_norm: float,
    palm_scale: float = 0.20,
) -> list[LandmarkPoint]:
    """Construct 21 canonical 2D landmarks centered at index_mcp_x/y."""
    # Wrist is at (index_mcp_x, index_mcp_y + palm_scale)
    # Middle MCP is at (index_mcp_x + 0.04, index_mcp_y)
    wrist_x = index_mcp_x
    wrist_y = index_mcp_y + palm_scale

    # Middle MCP (index 9) defines palm scale with Wrist (index 0)
    # Palm scale in normalized coords: sqrt((middle_mcp_x - wrist_x)^2 + (middle_mcp_y - wrist_y)^2)
    # If wrist is at (cx, cy + s) and middle_mcp is at (cx, cy), dist = s = palm_scale.
    middle_mcp_x = index_mcp_x
    middle_mcp_y = index_mcp_y

    # Thumb tip (4) and Index tip (8) distance should equal thumb_index_dist_norm * palm_scale
    dist_px_norm = thumb_index_dist_norm * palm_scale
    thumb_x = index_mcp_x - 0.05
    thumb_y = index_mcp_y - 0.02
    index_tip_x = thumb_x + dist_px_norm
    index_tip_y = thumb_y

    lms = []
    for i in range(21):
        lms.append(
            LandmarkPoint(
                index=i,
                name=LANDMARK_NAMES[i],
                x=float(np.clip(index_mcp_x, 0.01, 0.99)),
                y=float(np.clip(index_mcp_y, 0.01, 0.99)),
                z=0.0,
                visibility=1.0,
                presence=1.0,
            )
        )

    # Set key landmarks
    lms[0] = LandmarkPoint(index=0, name="WRIST", x=float(np.clip(wrist_x, 0.01, 0.99)), y=float(np.clip(wrist_y, 0.01, 0.99)), z=0.0, visibility=1.0, presence=1.0)
    lms[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=float(np.clip(thumb_x, 0.01, 0.99)), y=float(np.clip(thumb_y, 0.01, 0.99)), z=0.0, visibility=1.0, presence=1.0)
    lms[5] = LandmarkPoint(index=5, name="INDEX_FINGER_MCP", x=float(np.clip(index_mcp_x, 0.01, 0.99)), y=float(np.clip(index_mcp_y, 0.01, 0.99)), z=0.0, visibility=1.0, presence=1.0)
    lms[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=float(np.clip(index_tip_x, 0.01, 0.99)), y=float(np.clip(index_tip_y, 0.01, 0.99)), z=0.0, visibility=1.0, presence=1.0)
    lms[9] = LandmarkPoint(index=9, name="MIDDLE_FINGER_MCP", x=float(np.clip(middle_mcp_x, 0.01, 0.99)), y=float(np.clip(middle_mcp_y, 0.01, 0.99)), z=0.0, visibility=1.0, presence=1.0)

    return lms


def generate_fixture(output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    config = AppConfig().apply_preset("m2_default")

    backend = MockActionBackend()
    coordinator = ControlCoordinator(
        backend=backend,
        initial_state=ControlState.ACTIVE_CONTROL,
        grace_period_s=0.15,
        reacquisition_hold_s=0.30,
    )
    mapper = CoordinateMapper(
        screen_size=(1920, 1080),
        screen_origin=(0, 0),
        anchor="index_mcp",
        active_margin_x=0.15,
        active_margin_y=0.15,
        mirror_x=True,
        mirror_y=False,
    )
    pinch_detector = PinchDetector(
        press_threshold=0.28,
        release_threshold=0.38,
        hysteresis_enabled=True,
        rearm_enabled=True,
    )
    scroll_detector = ScrollDetector()
    dispatcher = ActionDispatcher(
        backend=backend,
        coordinator=coordinator,
        mapper=mapper,
        pinch_detector=pinch_detector,
        scroll_detector=scroll_detector,
        latch_enabled=True,
        latch_radius_px=25.0,
        latch_timeout_s=0.25,
    )

    recorder = SessionRecorder(
        config=config,
        file_path=output_path,
        source="synthetic_fixture",
        camera_resolution=(640, 480),
        requested_fps=30,
    )
    coordinator.register_state_callback(recorder.record_state_transition)

    dt_ns = 33_333_333  # ~30 FPS
    dummy_img = np.zeros((480, 640, 3), dtype=np.uint8)

    # Scenarios:
    # 1. Frames 1-25: Smooth hover across screen bounds (Index MCP: 0.30 -> 0.70)
    # 2. Frames 26-35: Pinch onset at (0.50, 0.50) with small jitter (<25 px latching)
    # 3. Frames 36-50: Sustained drag (moves from 0.50 to 0.75, unlatching and dragging)
    # 4. Frames 51-65: Release with hysteresis (d=0.32 in 51-54, d=0.55 in 55-65)
    # 5. Frames 66-72: Pinch down (66-67), tracking loss < 150 ms (68-70: 3 frames = 100 ms), recovery (71-72)
    # 6. Frames 73-85: Pinch down (73), tracking loss > 150 ms (74-82: 9 frames = 300 ms -> SUSPENDED), remains lost (83-85)
    # 7. Frames 86-95: Closed-hand re-entry (d=0.15). Must NOT restore control (stays SUSPENDED)
    # 8. Frames 96-120: Neutral open hand (d=0.60) for 25 frames (>300 ms -> transitions to ACTIVE_CONTROL)

    total_frames = 120

    for frame_id in range(1, total_frames + 1):
        t_base = frame_id * dt_ns
        t_cap_start = t_base
        t_cap_end = t_base + 4_000_000
        t_infer_start = t_base + 5_000_000
        t_infer_end = t_base + 15_000_000

        has_hand = True
        pinch_dist = 0.55
        mcp_x = 0.50
        mcp_y = 0.50

        if 1 <= frame_id <= 25:
            # Phase 1: Smooth hover across bounds
            alpha = (frame_id - 1) / 24.0
            mcp_x = 0.30 + 0.40 * alpha
            mcp_y = 0.30 + 0.35 * alpha
            pinch_dist = 0.55
        elif 26 <= frame_id <= 35:
            # Phase 2: Pinch onset with small jitter (< 15 px)
            pinch_dist = 0.15
            # Small sub-pixel / few-pixel jitter within latch radius
            jitter = (frame_id % 3 - 1) * 0.002
            mcp_x = 0.50 + jitter
            mcp_y = 0.50 + jitter
        elif 36 <= frame_id <= 50:
            # Phase 3: Deliberate drag beyond 25 px
            pinch_dist = 0.15
            drag_progress = (frame_id - 36) / 14.0
            mcp_x = 0.50 + 0.20 * drag_progress  # Moves 0.20 * 1920 = ~384 px
            mcp_y = 0.50 + 0.15 * drag_progress
        elif 51 <= frame_id <= 65:
            # Phase 4: Release with hysteresis & rearm check
            mcp_x = 0.70
            mcp_y = 0.65
            if frame_id <= 54:
                pinch_dist = 0.32  # Within hysteresis (0.28 to 0.38) -> remains held in m2_default
            elif frame_id == 55:
                pinch_dist = 0.50  # Opens past 0.38 -> release
            else:
                pinch_dist = 0.33  # Flutters below 0.38 but > 0.28 -> should NOT re-click without rearm
        elif 66 <= frame_id <= 72:
            # Phase 5: Tracking loss < 150 ms (grace period)
            mcp_x = 0.60
            mcp_y = 0.60
            if frame_id in (66, 67):
                pinch_dist = 0.15  # Pinching
                has_hand = True
            elif 68 <= frame_id <= 70:
                # 3 frames dropout = 100 ms (< 150 ms grace)
                has_hand = False
            else:
                # Recovery at 71-72
                has_hand = True
                pinch_dist = 0.15
        elif 73 <= frame_id <= 85:
            # Phase 6: Tracking loss > 150 ms (auto-suspend)
            mcp_x = 0.60
            mcp_y = 0.60
            if frame_id == 73:
                pinch_dist = 0.15
                has_hand = True
            elif 74 <= frame_id <= 82:
                # 9 frames dropout = 300 ms (> 150 ms) -> transitions to SUSPENDED
                has_hand = False
            else:
                has_hand = False
        elif 86 <= frame_id <= 95:
            # Phase 7: Closed-hand re-entry (d=0.15) while SUSPENDED
            mcp_x = 0.50
            mcp_y = 0.50
            has_hand = True
            pinch_dist = 0.15  # Closed hand -> Reacquisition guard must block
        elif 96 <= frame_id <= 120:
            # Phase 8: Neutral open hand (d=0.60) held continuously
            mcp_x = 0.50
            mcp_y = 0.50
            has_hand = True
            pinch_dist = 0.60  # Open hand -> Satisfies 300 ms hold at frame 106+

        hands = []
        if has_hand:
            landmarks = build_hand_landmarks(mcp_x, mcp_y, pinch_dist)
            hands.append(
                HandLandmarks(
                    handedness="Right",
                    score=0.98,
                    landmarks=landmarks,
                    world_landmarks=None,
                )
            )

        packet = LandmarkPacket(
            frame_id=frame_id,
            image=dummy_img,
            width=640,
            height=480,
            hands=hands,
            t_capture_start_ns=t_cap_start,
            t_capture_end_ns=t_cap_end,
            t_infer_start_ns=t_infer_start,
            t_infer_end_ns=t_infer_end,
        )

        action_event = dispatcher.process_frame(packet)
        recorder.record_frame(packet, action_event)

    recorder.close()
    print(f"Successfully generated 120-frame synthetic session at: {output_path}")


if __name__ == "__main__":
    out = Path("tests/fixtures/synthetic_motion_session.jsonl")
    generate_fixture(out)
