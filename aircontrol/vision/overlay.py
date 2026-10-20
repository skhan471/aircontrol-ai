"""Real-time rendering of 21 landmarks, skeletal graph, anchor target, and telemetry HUD."""

from __future__ import annotations

from typing import List, Optional, Tuple
import cv2
import numpy as np

from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    HAND_CONNECTIONS,
    LandmarkPacket,
    LatencyMetrics,
)

# Color constants in BGR format
COLOR_BONE = (200, 200, 200)             # Pale grey for skeletal bones
COLOR_LANDMARK = (255, 180, 0)           # Cyan/Aqua for landmarks
COLOR_MCP_ANCHOR = (0, 140, 255)         # Vibrant orange for stable MCP anchor (Landmark 5)
COLOR_THUMB_TIP = (50, 220, 50)          # Green for thumb tip (Landmark 4)
COLOR_INDEX_TIP = (255, 80, 80)          # Magenta/Pink for index tip (Landmark 8)
COLOR_PINCH_LINE = (0, 255, 255)         # Yellow for pinch distance indicator
COLOR_HUD_BG = (20, 20, 24)              # Dark slate for HUD background
COLOR_TEXT_WHITE = (245, 245, 245)
COLOR_TEXT_DIM = (160, 160, 160)
COLOR_STATE_ACTIVE = (50, 205, 50)       # Green
COLOR_STATE_SAFE = (240, 160, 30)        # Amber / Orange
COLOR_STATE_STOP = (50, 50, 240)         # Crimson / Red


def draw_active_region(
    image: np.ndarray,
    margin_x: float = 0.15,
    margin_y: float = 0.15,
) -> np.ndarray:
    """Draw a bounding box representing the active interaction region."""
    h, w = image.shape[:2]
    x1 = int(margin_x * w)
    y1 = int(margin_y * h)
    x2 = int((1.0 - margin_x) * w)
    y2 = int((1.0 - margin_y) * h)

    # Subtle boundary rectangle
    cv2.rectangle(image, (x1, y1), (x2, y2), (60, 60, 75), 1, cv2.LINE_AA)
    cv2.putText(
        image,
        "ACTIVE REGION",
        (x1 + 4, y1 + 12),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.32,
        (120, 120, 140),
        1,
        cv2.LINE_AA,
    )
    return image


def draw_landmarks_on_image(
    image: np.ndarray,
    hands: List[HandLandmarks],
    draw_connections: bool = True,
    highlight_anchor: bool = True,
    highlight_pinch: bool = True,
    draw_region: bool = True,
    margin_x: float = 0.15,
    margin_y: float = 0.15,
) -> np.ndarray:
    """Draw 21 hand landmarks, bones, active region, and pinch anchor onto a copy of the frame."""
    canvas = image.copy()
    h, w = canvas.shape[:2]

    # Draw active interaction region bounds
    if draw_region:
        draw_active_region(canvas, margin_x, margin_y)

    for hand in hands:
        # 1. Draw skeletal bones
        if draw_connections:
            for start_idx, end_idx in HAND_CONNECTIONS:
                p_start = hand.get_landmark(start_idx).point2d.to_pixel(w, h)
                p_end = hand.get_landmark(end_idx).point2d.to_pixel(w, h)
                cv2.line(canvas, p_start, p_end, COLOR_BONE, 2, cv2.LINE_AA)

        # 2. Draw pinch distance indicator line between Thumb Tip (4) and Index Tip (8)
        if highlight_pinch:
            pt4 = hand.thumb_tip.point2d.to_pixel(w, h)
            pt8 = hand.index_tip.point2d.to_pixel(w, h)
            cv2.line(canvas, pt4, pt8, COLOR_PINCH_LINE, 2, cv2.LINE_AA)
            pinch_dist_norm = hand.palm_scale
            # Display normalized pinch distance near midpoint
            mid_x = (pt4[0] + pt8[0]) // 2
            mid_y = (pt4[1] + pt8[1]) // 2
            cv2.circle(canvas, (mid_x, mid_y), 3, COLOR_PINCH_LINE, -1)

        # 3. Draw landmark nodes
        for lm in hand.landmarks:
            px = lm.point2d.to_pixel(w, h)
            if lm.index == 5 and highlight_anchor:
                # Stable MCP Cursor Anchor: Draw double ring target
                cv2.circle(canvas, px, 8, COLOR_MCP_ANCHOR, -1, cv2.LINE_AA)
                cv2.circle(canvas, px, 12, (255, 255, 255), 2, cv2.LINE_AA)
            elif lm.index == 4:
                # Thumb tip
                cv2.circle(canvas, px, 6, COLOR_THUMB_TIP, -1, cv2.LINE_AA)
            elif lm.index == 8:
                # Index tip
                cv2.circle(canvas, px, 6, COLOR_INDEX_TIP, -1, cv2.LINE_AA)
            else:
                # Standard landmark node
                cv2.circle(canvas, px, 4, COLOR_LANDMARK, -1, cv2.LINE_AA)

        # Handedness and confidence label near wrist
        wrist_px = hand.wrist.point2d.to_pixel(w, h)
        label_text = f"{hand.handedness} ({hand.score:.0%})"
        cv2.putText(
            canvas,
            label_text,
            (max(10, wrist_px[0] - 40), min(h - 10, wrist_px[1] + 25)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )

    return canvas


def draw_telemetry_hud(
    image: np.ndarray,
    metrics: Optional[LatencyMetrics] = None,
    control_state: ControlState = ControlState.DISABLED,
    packet: Optional[LandmarkPacket] = None,
    action_event: Optional[Any] = None,
    preset_name: Optional[str] = None,
    debug_mode: bool = False,
) -> np.ndarray:
    """Render semi-transparent telemetry overlay displaying FPS, latencies, gestures, filter info, and safety status."""
    canvas = image.copy()
    h, w = canvas.shape[:2]

    # HUD Box dimensions
    has_action = action_event is not None
    box_w = 310
    base_h = 152 if has_action else 130
    if preset_name:
        base_h += 18
    if has_action and getattr(action_event, "filter_cutoff_hz", 0.0) > 0.0:
        base_h += 18
    if debug_mode and has_action:
        base_h += 18
    box_h = base_h
    box_x = 12
    box_y = 12

    # Semi-transparent overlay box
    overlay = canvas.copy()
    cv2.rectangle(
        overlay,
        (box_x, box_y),
        (box_x + box_w, box_y + box_h),
        COLOR_HUD_BG,
        -1,
    )
    cv2.addWeighted(overlay, 0.75, canvas, 0.25, 0, canvas)
    cv2.rectangle(
        canvas,
        (box_x, box_y),
        (box_x + box_w, box_y + box_h),
        (60, 60, 70),
        1,
    )

    # State Badge
    state_color = COLOR_STATE_SAFE
    state_text = f"STATE: {control_state.value}"
    if control_state == ControlState.ACTIVE_CONTROL:
        state_color = COLOR_STATE_ACTIVE
    elif control_state == ControlState.EMERGENCY_STOP:
        state_color = COLOR_STATE_STOP
        state_text = "STATE: EMERGENCY STOP (BLOCKED)"

    cv2.putText(
        canvas,
        state_text,
        (box_x + 10, box_y + 22),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.52,
        state_color,
        2,
        cv2.LINE_AA,
    )

    # Metrics
    fps = metrics.fps if metrics else 0.0
    cap_lat = packet.capture_latency_ms if packet else 0.0
    inf_lat = packet.inference_latency_ms if packet else 0.0
    tot_lat = packet.total_latency_ms if packet else 0.0

    lines = []
    if preset_name:
        lines.append(f"Preset: {preset_name}")
    lines.extend([
        f"Pipeline FPS: {fps:5.1f} fps",
        f"Software Latency: {tot_lat:5.1f} ms",
        f"Inference Latency: {inf_lat:5.1f} ms",
        f"Frame Read Wait: {cap_lat:5.1f} ms",
    ])
    if has_action:
        lines.append(f"Gesture: {action_event.gesture_name} (d={action_event.pinch_distance:.2f})")
        fc = getattr(action_event, "filter_cutoff_hz", 0.0)
        spd = getattr(action_event, "filter_speed", 0.0)
        if fc > 0.0:
            lines.append(f"Filter: fc={fc:.1f}Hz, v={spd:.0f}px/s")
        if debug_mode:
            raw_pos = getattr(action_event, "raw_screen_pos", (0, 0))
            disp_pos = getattr(action_event, "cursor_pos", (0, 0))
            lines.append(f"Raw: {raw_pos} | Dispatched: {disp_pos}")
        if control_state == ControlState.EMERGENCY_STOP:
            lines.append("Desktop Input: BLOCKED (E-Stop)")
        elif control_state == ControlState.ACTIVE_CONTROL:
            lines.append("Desktop Input: DISPATCHING LIVE")
        else:
            lines.append("Desktop Input: PREVIEW ONLY (Safe)")

    for i, line in enumerate(lines):
        y_pos = box_y + 44 + (i * 20)
        line_col = COLOR_TEXT_WHITE
        if "BLOCKED" in line:
            line_col = (50, 50, 255)
        cv2.putText(
            canvas,
            line,
            (box_x + 10, y_pos),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            line_col,
            1,
            cv2.LINE_AA,
        )

    # Prominent header banner during emergency stop
    if control_state == ControlState.EMERGENCY_STOP:
        estop_banner = "EMERGENCY STOP ENGAGED -- DESKTOP ACTIONS BLOCKED"
        t_sz = cv2.getTextSize(estop_banner, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)[0]
        ex = (w - t_sz[0]) // 2
        ey = 30
        cv2.rectangle(canvas, (ex - 8, ey - 20), (ex + t_sz[0] + 8, ey + 8), (0, 0, 160), -1)
        cv2.putText(canvas, estop_banner, (ex, ey), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2, cv2.LINE_AA)

    # Hand presence banner if no hand detected
    if packet is not None and not packet.has_hand:
        banner_text = "NO HAND DETECTED"
        text_size = cv2.getTextSize(banner_text, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)[0]
        bx = (w - text_size[0]) // 2
        by = h - 25
        cv2.putText(canvas, banner_text, (bx, by), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 165, 255), 2, cv2.LINE_AA)

    return canvas
