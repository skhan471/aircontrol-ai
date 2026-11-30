"""Real-time rendering of 21 landmarks, skeletal graph, anchor target, and telemetry HUD."""

from __future__ import annotations

from typing import Any, List, Optional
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
    copy: bool = True,
) -> np.ndarray:
    """Draw 21 hand landmarks, bones, active region, and pinch anchor onto a copy of the frame."""
    canvas = image.copy() if copy else image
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
    low_fps_threshold: float = 20.0,
    task_overlay: Optional[dict] = None,
) -> np.ndarray:
    """Render semi-transparent telemetry overlay displaying FPS, latencies, gestures, filter info, and safety status."""
    canvas = image.copy()
    h, w = canvas.shape[:2]

    # HUD Box dimensions
    has_action = action_event is not None
    intent_str = getattr(action_event, "intent_state", None) if has_action else None
    dwell_prog = float(getattr(action_event, "dwell_progress", 0.0) or 0.0) if has_action else 0.0
    box_w = 310
    base_h = 152 if has_action else 130
    if preset_name:
        base_h += 18
    if has_action and getattr(action_event, "filter_cutoff_hz", 0.0) > 0.0:
        base_h += 18
    if intent_str:
        base_h += 18
    if dwell_prog > 0.0:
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
    if action_event is not None:
        lines.append(f"Gesture: {action_event.gesture_name} (d={action_event.pinch_distance:.2f})")
        if intent_str:
            lines.append(f"Intent: {intent_str}")
        if dwell_prog > 0.0:
            lines.append(f"Dwell Progress: {dwell_prog * 100.0:4.0f}%")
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

    # Circular dwell progress indicator around hand anchor / cursor preview
    if dwell_prog > 0.0:
        cx_arc, cy_arc = w // 2, h // 2
        if packet is not None and packet.primary_hand is not None:
            anchor_lm = packet.primary_hand.index_mcp
            cx_arc, cy_arc = anchor_lm.point2d.to_pixel(w, h)
        elif has_action:
            cur_x, cur_y = getattr(action_event, "cursor_pos", (0, 0))
            cx_arc = int(np.clip((cur_x / 1920.0) * w, 24, w - 24))
            cy_arc = int(np.clip((cur_y / 1080.0) * h, 24, h - 24))
        end_angle = int(round(min(1.0, max(0.0, dwell_prog)) * 360.0))
        cv2.circle(canvas, (cx_arc, cy_arc), 22, (80, 80, 95), 2, cv2.LINE_AA)
        cv2.ellipse(
            canvas,
            (cx_arc, cy_arc),
            (22, 22),
            -90,
            0,
            end_angle,
            (0, 230, 120),
            3,
            cv2.LINE_AA,
        )

    # Task overlay target and banner when --task-mode is active
    if task_overlay is not None:
        t_pos = task_overlay.get("target_pos", (960, 540))
        t_width = float(task_overlay.get("target_width_px", 48.0))
        scr_w, scr_h = task_overlay.get("screen_size", (1920, 1080))

        # Project screen target to preview canvas coordinates using inverse coordinate mapping
        # (accounting for mirroring, active interaction margins, and screen calibration)
        margin_x = float(task_overlay.get("active_margin_x", 0.15))
        margin_y = float(task_overlay.get("active_margin_y", 0.15))
        mirror_x = bool(task_overlay.get("mirror_x", True))
        mirror_y = bool(task_overlay.get("mirror_y", False))
        scale_x = float(task_overlay.get("calibration_scale_x", 1.0))
        scale_y = float(task_overlay.get("calibration_scale_y", 1.0))
        offset_x = float(task_overlay.get("calibration_offset_x", 0.0))
        offset_y = float(task_overlay.get("calibration_offset_y", 0.0))
        precision_enabled = bool(task_overlay.get("precision_gain_enabled", False))

        u_scr = np.clip(float(t_pos[0]) / max(1.0, float(scr_w - 1)), 0.0, 1.0)
        v_scr = np.clip(float(t_pos[1]) / max(1.0, float(scr_h - 1)), 0.0, 1.0)

        if precision_enabled and scale_x > 0.0 and scale_y > 0.0:
            u_scr = np.clip((u_scr / scale_x) + offset_x, 0.0, 1.0)
            v_scr = np.clip((v_scr / scale_y) + offset_y, 0.0, 1.0)

        x_m = margin_x + u_scr * (1.0 - 2.0 * margin_x)
        y_m = margin_y + v_scr * (1.0 - 2.0 * margin_y)

        anchor_x = (1.0 - x_m) if mirror_x else x_m
        anchor_y = (1.0 - y_m) if mirror_y else y_m

        tx_px = int(np.clip(anchor_x * (w - 1), 16, w - 16))
        ty_px = int(np.clip(anchor_y * (h - 1), 16, h - 16))

        # Scale target radius to preview canvas dimensions
        r_px = max(8, int(round((t_width / max(1.0, float(scr_w))) * (1.0 - 2.0 * margin_x) * (w - 1) * 0.5)))
        is_on_tgt = bool(task_overlay.get("is_on_target", False))
        target_color = (0, 255, 0) if is_on_tgt else (0, 215, 255)
        target_thick = 3 if is_on_tgt else 2
        render_in_viewport = bool(task_overlay.get("render_in_viewport", False))

        if not render_in_viewport:
            cv2.circle(canvas, (tx_px, ty_px), r_px, target_color, target_thick, cv2.LINE_AA)
            cv2.circle(canvas, (tx_px, ty_px), 3, target_color, -1, cv2.LINE_AA)
            cv2.line(canvas, (tx_px - 8, ty_px), (tx_px + 8, ty_px), target_color, 1, cv2.LINE_AA)
            cv2.line(canvas, (tx_px, ty_px - 8), (tx_px, ty_px + 8), target_color, 1, cv2.LINE_AA)

            # Draw dwell progress arc if in diagnostic dwell
            dwell_prog = float(task_overlay.get("dwell_progress", 0.0))
            if dwell_prog > 0.0:
                angle = int(round(360.0 * min(1.0, dwell_prog)))
                cv2.ellipse(
                    canvas,
                    (tx_px, ty_px),
                    (r_px + 4, r_px + 4),
                    -90,
                    0,
                    angle,
                    (0, 255, 0),
                    3,
                    cv2.LINE_AA,
                )

            # Draw mapped cursor position marker on preview canvas for closed-loop visual control
            if has_action and action_event is not None:
                cur_pos = getattr(action_event, "cursor_pos", None)
                if cur_pos is not None and cur_pos != (0, 0):
                    c_u = np.clip(float(cur_pos[0]) / max(1.0, float(scr_w - 1)), 0.0, 1.0)
                    c_v = np.clip(float(cur_pos[1]) / max(1.0, float(scr_h - 1)), 0.0, 1.0)
                    if precision_enabled and scale_x > 0.0 and scale_y > 0.0:
                        c_u = np.clip((c_u / scale_x) + offset_x, 0.0, 1.0)
                        c_v = np.clip((c_v / scale_y) + offset_y, 0.0, 1.0)
                    c_xm = margin_x + c_u * (1.0 - 2.0 * margin_x)
                    c_ym = margin_y + c_v * (1.0 - 2.0 * margin_y)
                    c_ax = (1.0 - c_xm) if mirror_x else c_xm
                    c_ay = (1.0 - c_ym) if mirror_y else c_ym
                    cx_px = int(np.clip(c_ax * (w - 1), 4, w - 4))
                    cy_px = int(np.clip(c_ay * (h - 1), 4, h - 4))
                    cur_color = (0, 255, 0) if is_on_tgt else (255, 80, 255)
                    cv2.drawMarker(canvas, (cx_px, cy_px), cur_color, cv2.MARKER_CROSS, 14, 2, cv2.LINE_AA)
                    cv2.circle(canvas, (cx_px, cy_px), 4, cur_color, 1, cv2.LINE_AA)

        tname = task_overlay.get("task_name", "")
        rem_s = float(task_overlay.get("remaining_s", 0.0))
        prog = task_overlay.get("trial_progress", "")
        if "HOVER" in tname:
            hov_s = float(task_overlay.get("hover_accum_s", 0.0))
            task_label = f"TASK: {tname} [{prog}] ({rem_s:.1f}s) | Hold: {hov_s:.1f}/3.0s"
        elif "DWELL" in tname:
            dw_p = float(task_overlay.get("dwell_progress", 0.0))
            task_label = f"TASK: {tname} [{prog}] ({rem_s:.1f}s) | Dwell: {dw_p*100:.0f}%"
        else:
            task_label = f"TASK: {tname} [{prog}] ({rem_s:.1f}s)"

        cv2.putText(
            canvas,
            task_label,
            (w - 340, h - 20),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            target_color,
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

    # Low camera FPS warning banner (Step 0.5)
    if metrics is not None and 0.0 < fps < low_fps_threshold:
        fps_warn = f"LOW CAMERA FPS WARNING: {fps:.1f} FPS (< {low_fps_threshold:.0f} FPS)"
        fw_sz = cv2.getTextSize(fps_warn, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)[0]
        fx = max(12, w - fw_sz[0] - 18)
        fy = 62 if control_state == ControlState.EMERGENCY_STOP else 28
        cv2.rectangle(canvas, (fx - 6, fy - 16), (fx + fw_sz[0] + 6, fy + 6), (0, 90, 200), -1)
        cv2.putText(canvas, fps_warn, (fx, fy), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)

    # Hand presence banner if no hand detected
    if packet is not None and not packet.has_hand:
        banner_text = "NO HAND DETECTED"
        text_size = cv2.getTextSize(banner_text, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)[0]
        bx = (w - text_size[0]) // 2
        by = h - 25
        cv2.putText(canvas, banner_text, (bx, by), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 165, 255), 2, cv2.LINE_AA)

    return canvas
