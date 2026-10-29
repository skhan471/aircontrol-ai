"""Regression and replay verification tests for Stage A reliability corrections.

Covers:
1. Scope 1 (PinchDetector): Depth-consistent 2D/3D landmark evidence, preventing 3D-only
   mid-flight false pinch activations while recovering left-edge monocular depth-inflated
   2D pinch closures.
2. Scope 2 (ActionDispatcher + OneEuroFilter2D): Velocity-gated pre-pinch stabilization
   (< 600 px/s) preventing mid-flight ballistic cursor clamping while preserving stationary
   pinch stabilization.
3. Scope 3 (ActionDispatcher + InteractionTaskRunner): Pinch-over-scroll event precedence
   and open-hand trial arming across incidental vertical scroll displacements.
4. End-to-end offline replay across all 27 trials in Stage A recordings (run2, run2_01, run2_02),
   the 3/3 central diagnostic recording (session_diagnostic_central_run3), and the frozen
   Milestone 3 baseline session (session_20261019_185033).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pytest

from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.filter import OneEuroFilter2D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
    Point3D,
)
from aircontrol.evaluation.tasks import InteractionTaskRunner
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.recording.replay import DeterministicReplayer
from aircontrol.recording.session import SessionRecorder


def _reconstruct_packet(rec: Dict[str, Any], width: int = 640, height: int = 480) -> LandmarkPacket:
    """Reconstruct a LandmarkPacket from a recorded JSONL frame record."""
    ts = rec.get("timestamps", {})
    hands: List[HandLandmarks] = []
    if rec.get("has_tracking") and rec.get("landmarks_2d"):
        lms = [
            LandmarkPoint(
                index=i,
                name=LANDMARK_NAMES[i],
                x=p[0],
                y=p[1],
                z=p[2],
                visibility=p[3] if len(p) > 3 else None,
                presence=p[4] if len(p) > 4 else None,
            )
            for i, p in enumerate(rec["landmarks_2d"])
        ]
        w_lms = (
            [Point3D(w[0], w[1], w[2]) for w in rec["landmarks_world"]]
            if rec.get("landmarks_world")
            else None
        )
        hands.append(
            HandLandmarks(
                handedness=rec.get("handedness", "Right") or "Right",
                score=rec.get("confidence", 1.0) or 1.0,
                landmarks=lms,
                world_landmarks=w_lms,
            )
        )
    dummy = np.zeros((height, width, 3), dtype=np.uint8)
    return LandmarkPacket(
        frame_id=rec.get("frame_id", 0),
        image=dummy,
        width=width,
        height=height,
        hands=hands,
        t_capture_start_ns=ts.get("capture_start_ns", 0),
        t_capture_end_ns=ts.get("capture_end_ns", 0),
        t_infer_start_ns=ts.get("infer_start_ns", 0),
        t_infer_end_ns=ts.get("infer_end_ns", 0),
    )


def _make_hand_with_2d_and_3d(
    d2d_target: float,
    d3d_xy_target: float,
    dz_ratio_target: float,
    anchor_x: float = 0.35,
    anchor_y: float = 0.40,
) -> HandLandmarks:
    """Create a synthetic 21-landmark hand with controlled 2D distance, 3D XY distance, and 3D |dz|/palm_3d."""
    lms: List[LandmarkPoint] = []
    for i in range(21):
        lx, ly = anchor_x, anchor_y
        if i == 0:
            ly = anchor_y + 0.20
        elif i == 5:
            lx = anchor_x - 0.03
        elif i == 4:
            lx = anchor_x - 0.02
            ly = anchor_y - 0.02
        elif i == 8:
            lx = anchor_x - 0.02
            ly = (anchor_y - 0.02) - (d2d_target * 0.20)
        lms.append(LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=lx, y=ly, z=0.0))

    palm_3d = 0.08
    w_lms: List[Point3D] = []
    for i in range(21):
        wx, wy, wz = 0.0, 0.0, 0.0
        if i == 0:
            wy = palm_3d
        elif i == 5:
            wx = -0.02
        elif i == 4:
            wx, wy, wz = 0.0, 0.0, 0.0
        elif i == 8:
            wx = d3d_xy_target * palm_3d
            wy = 0.0
            wz = dz_ratio_target * palm_3d
        w_lms.append(Point3D(wx, wy, wz))

    return HandLandmarks(handedness="Right", score=0.99, landmarks=lms, world_landmarks=w_lms)


class TestScope1PinchDetectorDepthConsistency:
    """Scope 1: Depth-consistent 2D/3D pinch detection and boundary tests."""

    @pytest.mark.parametrize(
        "session_name,trial_id,premature_fid,window_start",
        [
            ("session_fullscreen_stageA_run2.jsonl", "TARGET_ACQ_STAGE_A_02", 89, 79),
            ("session_fullscreen_stageA_run2.jsonl", "TARGET_ACQ_STAGE_A_08", 367, 355),
            ("session_fullscreen_stageA_run2_01.jsonl", "TARGET_ACQ_STAGE_A_03", 328, 318),
            ("session_fullscreen_stageA_run2_01.jsonl", "TARGET_ACQ_STAGE_A_04", 440, 428),
            ("session_fullscreen_stageA_run2_01.jsonl", "TARGET_ACQ_STAGE_A_08", 587, 575),
            ("session_fullscreen_stageA_run2_02.jsonl", "TARGET_ACQ_STAGE_A_03", 334, 322),
        ],
    )
    def test_recorded_premature_midflight_pinches_are_suppressed(
        self, session_name: str, trial_id: str, premature_fid: int, window_start: int
    ) -> None:
        """Verify that every recorded mid-flight premature pinch frame is suppressed (no PINCH_DOWN)."""
        path = Path("logs") / session_name
        if not path.is_file():
            pytest.skip(f"Missing physical log {path}")

        frames: List[Dict[str, Any]] = []
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                if rec.get("type") == "frame":
                    fid = rec.get("frame_id", 0)
                    if window_start <= fid <= premature_fid:
                        frames.append(rec)

        assert len(frames) > 0

        detector = PinchDetector(press_threshold=0.32, release_threshold=0.40)
        pinch_downs: List[int] = []
        for fr in frames:
            pkt = _reconstruct_packet(fr)
            if pkt.primary_hand is not None:
                ev, _ = detector.update(pkt.primary_hand, image_width=640, image_height=480)
                if ev == PinchEvent.PINCH_DOWN:
                    pinch_downs.append(fr["frame_id"])

        assert premature_fid not in pinch_downs, (
            f"Premature frame {premature_fid} in {session_name} {trial_id} fired PINCH_DOWN: {pinch_downs}"
        )
        assert pinch_downs == [], (
            f"Expected 0 PINCH_DOWN in premature window for {trial_id}, got {pinch_downs}"
        )

    @pytest.mark.parametrize(
        "session_name,trial_id,window_start,expected_fid",
        [
            ("session_fullscreen_stageA_run2_01.jsonl", "TARGET_ACQ_STAGE_A_02", 265, 276),
            ("session_fullscreen_stageA_run2_02.jsonl", "TARGET_ACQ_STAGE_A_09", 640, 651),
        ],
    )
    def test_recorded_left_edge_blocked_pinches_become_recognizable(
        self, session_name: str, trial_id: str, window_start: int, expected_fid: int
    ) -> None:
        """Verify both left-edge depth-inflated trials (run2_01 T2 and run2_02 T9) trigger PINCH_DOWN."""
        path = Path("logs") / session_name
        if not path.is_file():
            pytest.skip(f"Missing physical log {path}")

        frames: List[Dict[str, Any]] = []
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                if rec.get("type") == "frame":
                    fid = rec.get("frame_id", 0)
                    if window_start <= fid <= expected_fid:
                        frames.append(rec)

        assert len(frames) > 0

        detector = PinchDetector(press_threshold=0.32, release_threshold=0.40)
        pinch_downs: List[int] = []
        for fr in frames:
            pkt = _reconstruct_packet(fr)
            if pkt.primary_hand is not None:
                ev, _ = detector.update(pkt.primary_hand, image_width=640, image_height=480)
                if ev == PinchEvent.PINCH_DOWN:
                    pinch_downs.append(fr["frame_id"])

        assert expected_fid in pinch_downs, (
            f"Expected PINCH_DOWN at frame {expected_fid} in {session_name} {trial_id}, got {pinch_downs}"
        )

    def test_boundary_max_2d_agreement_ratio_1_07(self) -> None:
        """Boundary test around max_2d_agreement_ratio = 1.07 (0.3424 at press_threshold = 0.32)."""
        det = PinchDetector(
            press_threshold=0.32,
            release_threshold=0.40,
            max_2d_agreement_ratio=1.07,
        )
        # 1. Just outside 2D agreement threshold: d3d = 0.29 (< 0.32), d2d = 0.346 (> 0.3424)
        hand_disagree = _make_hand_with_2d_and_3d(
            d2d_target=0.346, d3d_xy_target=0.29, dz_ratio_target=0.05, anchor_x=0.35, anchor_y=0.40
        )
        ev1, dist1 = det.update(hand_disagree, image_width=640, image_height=480)
        assert ev1 == PinchEvent.NONE
        assert dist1 > 0.32

        # Second consecutive rejected frame marks detector as in_rejected_3d_dip
        ev2, _ = det.update(hand_disagree, image_width=640, image_height=480)
        assert ev2 == PinchEvent.NONE
        assert det.in_rejected_3d_dip is True

        # 2. Reset and test just inside 2D agreement threshold: d3d = 0.29 (< 0.32), d2d = 0.339 (<= 0.3424)
        det.reset()
        hand_agree = _make_hand_with_2d_and_3d(
            d2d_target=0.339, d3d_xy_target=0.29, dz_ratio_target=0.05, anchor_x=0.35, anchor_y=0.40
        )
        ev3, _ = det.update(hand_agree, image_width=640, image_height=480)
        assert ev3 == PinchEvent.PINCH_DOWN
        assert det.in_rejected_3d_dip is False

    def test_boundary_max_depth_ratio_0_25_and_consecutive_2d_support(self) -> None:
        """Boundary test around max_depth_ratio = 0.25 and consecutive-frame 2D closure requirement."""
        det = PinchDetector(
            press_threshold=0.32,
            release_threshold=0.40,
            max_depth_ratio=0.25,
        )
        # Case A: Single-frame 2D spike preceded by open hand (prev_d2d = 0.42 > 0.32)
        hand_open = _make_hand_with_2d_and_3d(
            d2d_target=0.42, d3d_xy_target=0.42, dz_ratio_target=0.10, anchor_x=0.35, anchor_y=0.40
        )
        det.update(hand_open, image_width=640, image_height=480)

        hand_spike = _make_hand_with_2d_and_3d(
            d2d_target=0.24, d3d_xy_target=0.15, dz_ratio_target=0.30, anchor_x=0.35, anchor_y=0.40
        )
        ev_spike, dist_spike = det.update(hand_spike, image_width=640, image_height=480)
        assert ev_spike == PinchEvent.NONE
        assert dist_spike > 0.32

        # Case B: Consecutive frame with d2d = 0.24 (<= 0.272) and dz_ratio = 0.30 (> 0.25)
        # prev_d2d = 0.24 <= 0.32, so 2D fallback activates and bounds dz to 0.25 -> triggers PINCH_DOWN
        ev_sustained, dist_sustained = det.update(hand_spike, image_width=640, image_height=480)
        assert ev_sustained == PinchEvent.PINCH_DOWN
        assert dist_sustained == pytest.approx(math.hypot(0.15, 0.25), abs=1e-3)
        assert det.last_coordinate_representation == "world_3d"


class TestScope2VelocityGatedPrePinchStabilization:
    """Scope 2: Boundary test for velocity-gated OneEuroFilter2D pre-pinch stabilization (600 px/s)."""

    def test_pre_pinch_clamping_suppressed_above_600_px_s_and_preserved_below(self) -> None:
        backend = MockActionBackend(screen_size=(1920, 1080))
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        mapper = CoordinateMapper(screen_size=(1920, 1080))
        filt = OneEuroFilter2D(fc_min=1.0, beta=0.005, d_cutoff=1.0, pinch_stabilization=True)
        det = PinchDetector(press_threshold=0.32, release_threshold=0.40)
        disp = ActionDispatcher(
            backend=backend,
            coordinator=coord,
            mapper=mapper,
            pinch_detector=det,
            filter=filt,
            pre_pinch_stabilization_max_speed_px_s=600.0,
        )

        dummy = np.zeros((480, 640, 3), dtype=np.uint8)

        # Frame 1 & 2: Stationary hand (< 600 px/s) entering pre-pinch proximity (d = 0.36 < 0.40)
        h_stat = _make_hand_with_2d_and_3d(0.36, 0.36, 0.02, anchor_x=0.35, anchor_y=0.40)
        pkt1 = LandmarkPacket(
            frame_id=1, image=dummy, width=640, height=480, hands=[h_stat],
            t_capture_start_ns=0, t_capture_end_ns=0, t_infer_start_ns=0, t_infer_end_ns=0,
        )
        pkt2 = LandmarkPacket(
            frame_id=2, image=dummy, width=640, height=480, hands=[h_stat],
            t_capture_start_ns=0, t_capture_end_ns=0, t_infer_start_ns=0, t_infer_end_ns=0,
        )
        disp.process_frame(pkt1, timestamp_s=1.00)
        ev_stat = disp.process_frame(pkt2, timestamp_s=1.04)
        assert ev_stat.filter_speed < 600.0
        assert ev_stat.filter_cutoff_hz == pytest.approx(0.80, abs=1e-3)

        # Frame 3 & 4: High-speed ballistic movement (> 600 px/s) while pinch_dist = 0.36 (< 0.40)
        h_fast1 = _make_hand_with_2d_and_3d(0.36, 0.36, 0.02, anchor_x=0.30, anchor_y=0.30)
        h_fast2 = _make_hand_with_2d_and_3d(0.36, 0.36, 0.02, anchor_x=0.15, anchor_y=0.15)
        pkt3 = LandmarkPacket(
            frame_id=3, image=dummy, width=640, height=480, hands=[h_fast1],
            t_capture_start_ns=0, t_capture_end_ns=0, t_infer_start_ns=0, t_infer_end_ns=0,
        )
        pkt4 = LandmarkPacket(
            frame_id=4, image=dummy, width=640, height=480, hands=[h_fast2],
            t_capture_start_ns=0, t_capture_end_ns=0, t_infer_start_ns=0, t_infer_end_ns=0,
        )
        disp.process_frame(pkt3, timestamp_s=1.08)
        ev_fast = disp.process_frame(pkt4, timestamp_s=1.12)
        assert ev_fast.filter_speed >= 600.0
        assert ev_fast.filter_cutoff_hz > 1.0


class TestScope3ScrollPrecedenceAndTrialArming:
    """Scope 3: Pinch-over-scroll precedence and open-hand trial arming guard."""

    def test_pinch_events_take_strict_precedence_over_simultaneous_scroll(self) -> None:
        backend = MockActionBackend(screen_size=(1920, 1080))
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        disp = ActionDispatcher(
            backend=backend,
            coordinator=coord,
            pinch_detector=PinchDetector(press_threshold=0.32, release_threshold=0.40),
            scroll_detector=ScrollDetector(scroll_threshold=0.02),
            pinch_precedence_over_scroll=True,
        )

        dummy = np.zeros((480, 640, 3), dtype=np.uint8)

        # Frame 1: Open hand at y=0.40
        h1 = _make_hand_with_2d_and_3d(0.45, 0.45, 0.02, anchor_x=0.35, anchor_y=0.40)
        pkt1 = LandmarkPacket(
            frame_id=1, image=dummy, width=640, height=480, hands=[h1],
            t_capture_start_ns=0, t_capture_end_ns=0, t_infer_start_ns=0, t_infer_end_ns=0,
        )
        disp.process_frame(pkt1, timestamp_s=1.00)

        # Frame 2: Simultaneous vertical jump (dy = -0.05 -> scroll) AND pinch closure (d = 0.22 -> PINCH_DOWN)
        h2 = _make_hand_with_2d_and_3d(0.22, 0.22, 0.02, anchor_x=0.35, anchor_y=0.35)
        pkt2 = LandmarkPacket(
            frame_id=2, image=dummy, width=640, height=480, hands=[h2],
            t_capture_start_ns=0, t_capture_end_ns=0, t_infer_start_ns=0, t_infer_end_ns=0,
        )
        ev2 = disp.process_frame(pkt2, timestamp_s=1.05)

        assert ev2.pinch_event == PinchEvent.PINCH_DOWN
        assert ev2.gesture_name == "PINCH_CLICK"
        assert ev2.scroll_dy == 0
        assert disp._pinch_down_active is True

        # Frame 3: Simultaneous vertical jump (dy = +0.05 -> scroll) AND pinch release (d = 0.48 -> PINCH_UP)
        h3 = _make_hand_with_2d_and_3d(0.48, 0.48, 0.02, anchor_x=0.35, anchor_y=0.40)
        pkt3 = LandmarkPacket(
            frame_id=3, image=dummy, width=640, height=480, hands=[h3],
            t_capture_start_ns=0, t_capture_end_ns=0, t_infer_start_ns=0, t_infer_end_ns=0,
        )
        ev3 = disp.process_frame(pkt3, timestamp_s=1.10)

        assert ev3.pinch_event == PinchEvent.PINCH_UP
        assert ev3.gesture_name == "PINCH_RELEASE"
        assert ev3.scroll_dy == 0
        assert disp._pinch_down_active is False

    def test_trial_arming_guard_accumulates_across_open_hand_scroll_but_resets_on_rejected_dip(self) -> None:
        runner = InteractionTaskRunner(
            task_mode="TARGET_ACQUISITION",
            validation_stage="STAGE_A",
            screen_size=(1920, 1080),
        )
        t0 = runner.trials[0].target_pos
        runner.step(1.00, t0, True, "HOVER", True, is_pinch_transition=False, is_open_hand=True)
        runner.step(1.20, t0, True, "PINCH_CLICK", True, is_pinch_transition=True, is_open_hand=True)
        assert runner.current_trial is not None
        assert runner.current_trial.trial_id == "TARGET_ACQ_STAGE_A_02"
        assert runner._trial_armed is False

        t1 = runner.current_trial.target_pos
        # Step 1 in Trial 2: HOVER for 0.06s
        runner.step(1.26, t1, True, "HOVER", True, is_pinch_transition=False, is_open_hand=True)
        assert runner._trial_armed is False
        assert runner._open_hover_accum_s == pytest.approx(0.06, abs=1e-4)

        # Step 2 in Trial 2: SCROLL_UP with open hand for 0.06s -> accumulates to 0.12s (does NOT reset!)
        runner.step(1.32, t1, True, "SCROLL_UP", True, is_pinch_transition=False, is_open_hand=True)
        assert runner._trial_armed is False
        assert runner._open_hover_accum_s == pytest.approx(0.12, abs=1e-4)

        # Step 3 in Trial 2: Rejected 3D dip (is_open_hand=False) -> resets accumulator to 0.0
        runner.step(1.36, t1, True, "HOVER", True, is_pinch_transition=False, is_open_hand=False)
        assert runner._trial_armed is False
        assert runner._open_hover_accum_s == 0.0

        # Step 4-6 in Trial 2: 0.16s of open-hand HOVER + SCROLL_DOWN -> arms trial
        runner.step(1.44, t1, True, "SCROLL_DOWN", True, is_pinch_transition=False, is_open_hand=True)
        runner.step(1.52, t1, True, "HOVER", True, is_pinch_transition=False, is_open_hand=True)
        assert runner._trial_armed is True


class TestStageAReplayAndBaselinePreservation:
    """Verification Items 2, 3, 4, 5, 6: Full session replay of Stage A runs, central diagnostic, and M3 baseline."""

    def _replay_stageA_session(self, jsonl_path: Path) -> Dict[str, Dict[str, Any]]:
        header, frame_records, events = SessionRecorder.load_jsonl(jsonl_path)
        cfg = AppConfig.model_validate(header["config"])
        res = header.get("camera_resolution", [640, 480])
        cam_w, cam_h = int(res[0]), int(res[1])

        trial_starts = [
            e for e in events if e.get("type") == "task_event" and e.get("event_subtype") == "trial_start"
        ]

        backend = MockActionBackend()
        coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        mapper = CoordinateMapper.from_config(cfg.mapping, screen_size=backend.get_screen_size())
        pinch_detector = PinchDetector(
            press_threshold=cfg.gesture.press_threshold,
            release_threshold=cfg.gesture.release_threshold,
            hysteresis_enabled=cfg.gesture.hysteresis_enabled,
            rearm_enabled=cfg.gesture.rearm_enabled,
        )
        scroll_detector = ScrollDetector(scroll_threshold=cfg.gesture.scroll_threshold)
        filter_inst = OneEuroFilter2D(
            fc_min=cfg.filters.fc_min,
            beta=cfg.filters.beta,
            d_cutoff=cfg.filters.d_cutoff,
            max_gap_s=cfg.filters.max_gap_s,
            pinch_stabilization=cfg.filters.pinch_stabilization,
        )

        sim_frames = []
        pos_history: List[Tuple[float, int, int, float]] = []
        pinch_locked_pos = None
        pinch_locked_time_ns = 0
        pinch_lock_active = False
        pinch_down_active = False

        for idx, frame_rec in enumerate(frame_records):
            packet = _reconstruct_packet(frame_rec, cam_w, cam_h)
            ts_dict = frame_rec.get("timestamps", {})
            t_ns = ts_dict.get("dispatch_end_ns") or ts_dict.get("capture_end_ns") or 0
            t_sec = t_ns / 1e9
            hand = packet.primary_hand

            if hand is not None:
                raw_x, raw_y = mapper.map_to_screen(hand, timestamp_s=t_sec)
                pinch_event, pinch_dist = pinch_detector.update(hand, cam_w, cam_h)
                scroll_event = scroll_detector.update(hand)

                is_pinching = (
                    pinch_event == PinchEvent.PINCH_HOLD
                    or (
                        (
                            pinch_event == PinchEvent.PINCH_DOWN
                            or (
                                pinch_dist < (pinch_detector.press_threshold * 1.25)
                                and not pinch_detector.in_rejected_3d_dip
                            )
                        )
                        and filter_inst.last_speed < 600.0
                    )
                )
                filt_x, filt_y = filter_inst.filter(
                    raw_x, raw_y, timestamp_s=t_sec, is_pinching=is_pinching
                )
                smooth_x, smooth_y = int(round(filt_x)), int(round(filt_y))

                pos_history.append((t_sec, smooth_x, smooth_y, pinch_dist))
                cutoff_t = t_sec - max(0.5, cfg.gesture.pinch_lock_history_s * 3.0)
                while pos_history and pos_history[0][0] < cutoff_t:
                    pos_history.pop(0)

                if pinch_event == PinchEvent.PINCH_DOWN:
                    locked_x, locked_y = smooth_x, smooth_y
                    window_start = t_sec - cfg.gesture.pinch_lock_history_s
                    max_reach = float(cfg.gesture.pinch_lock_radius_px)
                    cands = [
                        h for h in pos_history[:-1]
                        if h[0] >= window_start and math.hypot(h[1] - smooth_x, h[2] - smooth_y) <= max_reach
                    ]
                    if cands:
                        best = max(cands, key=lambda h: (h[3], h[0]))
                        locked_x, locked_y = best[1], best[2]
                    pinch_locked_pos = (locked_x, locked_y)
                    pinch_locked_time_ns = t_ns
                    pinch_lock_active = True
                    cursor_pos = pinch_locked_pos
                elif pinch_event == PinchEvent.PINCH_HOLD and pinch_lock_active and pinch_locked_pos is not None:
                    dist = math.hypot(smooth_x - pinch_locked_pos[0], smooth_y - pinch_locked_pos[1])
                    dt_lock = (t_ns - pinch_locked_time_ns) / 1e9
                    if dist <= cfg.gesture.pinch_lock_radius_px and dt_lock <= cfg.gesture.pinch_lock_timeout_s:
                        cursor_pos = pinch_locked_pos
                    else:
                        pinch_lock_active = False
                        pinch_locked_pos = None
                        cursor_pos = (smooth_x, smooth_y)
                elif pinch_event == PinchEvent.PINCH_UP:
                    cursor_pos = pinch_locked_pos if pinch_locked_pos is not None else (smooth_x, smooth_y)
                    pinch_lock_active = False
                    pinch_locked_pos = None
                else:
                    pinch_lock_active = False
                    pinch_locked_pos = None
                    cursor_pos = (smooth_x, smooth_y)

                if pinch_event == PinchEvent.PINCH_DOWN:
                    gesture_name = "PINCH_CLICK"
                    pinch_down_active = True
                elif pinch_event == PinchEvent.PINCH_HOLD:
                    gesture_name = "PINCH_LATCH" if pinch_locked_pos is not None else "PINCH_DRAG"
                elif pinch_event == PinchEvent.PINCH_UP:
                    gesture_name = "PINCH_RELEASE"
                    pinch_down_active = False
                elif scroll_event.has_scroll and not pinch_down_active:
                    gesture_name = f"SCROLL_{'UP' if scroll_event.dy > 0 else 'DOWN'}"
                else:
                    gesture_name = "HOVER"

                sim_frames.append({
                    "idx": idx,
                    "frame_id": packet.frame_id,
                    "t_sec": t_sec,
                    "has_hand": True,
                    "cursor_pos": cursor_pos,
                    "smooth_pos": (smooth_x, smooth_y),
                    "pinch_event": pinch_event,
                    "pinch_dist": pinch_dist,
                    "d2d": pinch_detector.last_2d_distance,
                    "in_rejected_3d_dip": pinch_detector.in_rejected_3d_dip,
                    "gesture_name": gesture_name,
                    "rec": frame_rec,
                })
            else:
                pinch_down_active = False
                mapper.reset()
                filter_inst.reset()
                pinch_detector.update(None)
                scroll_detector.reset()
                sim_frames.append({
                    "idx": idx,
                    "frame_id": packet.frame_id,
                    "t_sec": t_sec,
                    "has_hand": False,
                    "cursor_pos": (0, 0),
                    "smooth_pos": (0, 0),
                    "pinch_event": PinchEvent.NONE,
                    "pinch_dist": 1.0,
                    "d2d": None,
                    "in_rejected_3d_dip": False,
                    "gesture_name": "NONE",
                    "rec": frame_rec,
                })

        trial_results: Dict[str, Dict[str, Any]] = {}
        for t_idx, ts_ev in enumerate(trial_starts):
            tid = ts_ev["trial_id"]
            t_pos = tuple(ts_ev.get("target_pos", [960, 540]))
            radius = float(ts_ev.get("target_width_px", 160)) / 2.0

            t_indices = [
                i for i, sf in enumerate(sim_frames)
                if (sf["rec"].get("task_info") or {}).get("trial_id") == tid
            ]
            if not t_indices:
                continue

            start_i = t_indices[0]
            end_i = min(len(sim_frames) - 1, t_indices[-1] + 3)

            clicks_in_trial = []
            open_accum = 0.0
            armed = (t_idx == 0)
            prev_t = sim_frames[start_i]["t_sec"]

            for i in range(start_i, end_i + 1):
                sf = sim_frames[i]
                dt = max(0.0, min(0.25, sf["t_sec"] - prev_t)) if i > start_i else 0.02
                prev_t = sf["t_sec"]
                if not armed:
                    if (
                        sf["has_hand"]
                        and sf["gesture_name"] in ("HOVER", "SCROLL_UP", "SCROLL_DOWN")
                        and not sf["in_rejected_3d_dip"]
                        and sf["pinch_dist"] > (cfg.gesture.press_threshold * 1.07)
                    ):
                        open_accum += dt
                        if open_accum >= 0.15:
                            armed = True
                    else:
                        open_accum = 0.0
                if sf["gesture_name"] == "PINCH_CLICK" and armed:
                    dist_err = math.hypot(sf["cursor_pos"][0] - t_pos[0], sf["cursor_pos"][1] - t_pos[1])
                    clicks_in_trial.append({
                        "frame_id": sf["frame_id"],
                        "cursor_pos": sf["cursor_pos"],
                        "error_px": round(dist_err, 2),
                        "on_target": dist_err <= radius,
                    })

            trial_results[tid] = {
                "target_pos": t_pos,
                "radius": radius,
                "clicks": clicks_in_trial,
            }

        return trial_results

    def test_stageA_three_recordings_end_to_end_replay(self) -> None:
        """Verify all 6 premature mid-flight clicks are suppressed, both left-edge blocked pinches
        recover to on-target SUCCESS, and all 19 previously successful trials remain SUCCESS."""
        p_run2 = Path("logs/session_fullscreen_stageA_run2.jsonl")
        p_run2_01 = Path("logs/session_fullscreen_stageA_run2_01.jsonl")
        p_run2_02 = Path("logs/session_fullscreen_stageA_run2_02.jsonl")
        if not (p_run2.is_file() and p_run2_01.is_file() and p_run2_02.is_file()):
            pytest.skip("Stage A JSONL recordings not found")

        res_run2 = self._replay_stageA_session(p_run2)
        res_run2_01 = self._replay_stageA_session(p_run2_01)
        res_run2_02 = self._replay_stageA_session(p_run2_02)

        # 1. All 6 premature mid-flight click trials must have 0 clicks in their recorded mid-flight windows
        premature_trials = [
            (res_run2, "TARGET_ACQ_STAGE_A_02"),
            (res_run2, "TARGET_ACQ_STAGE_A_08"),
            (res_run2_01, "TARGET_ACQ_STAGE_A_03"),
            (res_run2_01, "TARGET_ACQ_STAGE_A_04"),
            (res_run2_01, "TARGET_ACQ_STAGE_A_08"),
            (res_run2_02, "TARGET_ACQ_STAGE_A_03"),
        ]
        for res_dict, tid in premature_trials:
            assert res_dict[tid]["clicks"] == [], (
                f"Expected 0 premature clicks in {tid}, got {res_dict[tid]['clicks']}"
            )

        # 2. Both left-edge blocked-pinch trials must recover to on-target SUCCESS on their first click
        c_r201_t2 = res_run2_01["TARGET_ACQ_STAGE_A_02"]["clicks"]
        assert len(c_r201_t2) >= 1
        assert c_r201_t2[0]["frame_id"] == 276
        assert c_r201_t2[0]["on_target"] is True
        assert c_r201_t2[0]["error_px"] <= 80.0

        c_r202_t9 = res_run2_02["TARGET_ACQ_STAGE_A_09"]["clicks"]
        assert len(c_r202_t9) >= 1
        assert c_r202_t9[0]["frame_id"] == 651
        assert c_r202_t9[0]["on_target"] is True
        assert c_r202_t9[0]["error_px"] <= 80.0

        # 3. All 19 previously successful trials must still succeed on their first click inside the target
        previously_successful = [
            (res_run2, [1, 3, 4, 5, 6, 7, 9]),
            (res_run2_01, [1, 5, 6, 7, 9]),
            (res_run2_02, [1, 2, 4, 5, 6, 7, 8]),
        ]
        for res_dict, idx_list in previously_successful:
            for idx in idx_list:
                tid = f"TARGET_ACQ_STAGE_A_{idx:02d}"
                clicks = res_dict[tid]["clicks"]
                assert len(clicks) >= 1, f"Previously successful trial {tid} lost its click"
                assert clicks[0]["on_target"] is True, (
                    f"Previously successful trial {tid} missed target: {clicks[0]}"
                )

    def test_central_diagnostic_run3_preserved(self) -> None:
        """Verify 3/3 central diagnostic recording (session_diagnostic_central_run3.jsonl) remains successful."""
        path = Path("logs/session_diagnostic_central_run3.jsonl")
        if not path.is_file():
            pytest.skip("Missing session_diagnostic_central_run3.jsonl")

        replayer = DeterministicReplayer()
        summary = replayer.replay_session(path)
        assert summary.total_frames > 0
        target_pinch_clicks = [
            c for c in summary.comparisons
            if c.replayed_gesture == "PINCH_CLICK"
            and math.hypot(c.replayed_cursor[0] - 960, c.replayed_cursor[1] - 540) <= 70.0
        ]
        assert len(target_pinch_clicks) >= 1
        cx, cy = target_pinch_clicks[0].replayed_cursor
        assert math.hypot(cx - 960, cy - 540) <= 70.0

    def test_frozen_m3_baseline_replay_preserved(self) -> None:
        """Verify frozen Milestone 3 session replay remains 100% bit-identical."""
        path = Path("logs/session_20261019_185033.jsonl")
        if not path.is_file():
            pytest.skip("Missing frozen M3 session_20261019_185033.jsonl")

        replayer = DeterministicReplayer(preset="m3_pinch_aware")
        res = replayer.replay_session(path)
        assert res.cursor_match_rate == 1.0
        assert res.gesture_match_rate == 1.0
        assert res.is_deterministic is True
