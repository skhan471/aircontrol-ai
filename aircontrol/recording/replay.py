"""Deterministic session replay engine for reproducible ablation and validation studies."""

from __future__ import annotations

import collections
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, cast

import numpy as np

from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher, ActionEvent
from aircontrol.control.filter import FixedLowPassFilter2D, OneEuroFilter2D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig, PresetName
from aircontrol.core.logger import get_logger
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
    Point3D,
)
from aircontrol.gestures.dwell import DwellDetector
from aircontrol.gestures.pinch import PinchDetector
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.intent.arbiter import LearnedIntentArbiter
from aircontrol.intent.classifier import RuleBasedIntentClassifier
from aircontrol.recording.session import SessionRecorder

logger = get_logger("recording.replay")


@dataclass
class ReplayComparison:
    """Detailed frame-by-frame comparison between recorded decisions and replayed decisions."""
    frame_id: int
    recorded_gesture: str
    replayed_gesture: str
    recorded_cursor: Tuple[int, int]
    replayed_cursor: Tuple[int, int]
    gesture_matched: bool
    cursor_matched: bool
    action_event: ActionEvent
    recorded_intent: Optional[str] = None
    replayed_intent: Optional[str] = None
    intent_matched: bool = True


@dataclass
class ReplaySummary:
    """Aggregate statistics summarizing session replay fidelity."""
    session_id: str
    total_frames: int
    frames_with_tracking: int
    preset_used: str
    gesture_match_count: int
    gesture_match_rate: float
    cursor_match_count: int
    cursor_match_rate: float
    is_deterministic: bool
    comparisons: List[ReplayComparison]
    recorded_preset: str = "m2_default"
    is_cross_preset_ablation: bool = False
    intent_match_count: int = 0
    intent_match_rate: float = 1.0
    os_event_counts: Dict[str, int] = field(default_factory=dict)
    held_buttons_at_end: List[str] = field(default_factory=list)
    unauthorized_mouse_down: int = 0


class DeterministicReplayer:
    """Engine replaying recorded landmark streams through gesture detectors and action dispatchers.

    Operates entirely offline without camera hardware and without real OS input injection.
    Allows comparing different presets (e.g. baseline_raw vs m2_default vs m3_one_euro) against the same
    ground-truth landmark stream with timestamp-aligned simulation.
    """

    def __init__(
        self,
        config: Optional[AppConfig] = None,
        preset: Optional[str] = None,
    ) -> None:
        self._explicit_config = config
        self._explicit_preset = preset
        self.config = config or AppConfig()
        if preset is not None:
            self.config = self.config.apply_preset(cast(PresetName, preset))

    def _reconstruct_packet_from_record(
        self,
        frame_rec: Dict[str, Any],
        width: int,
        height: int,
    ) -> LandmarkPacket:
        """Reconstruct a typed LandmarkPacket from a JSONL frame record."""
        frame_id = frame_rec.get("frame_id", 0)
        ts = frame_rec.get("timestamps", {})
        has_tracking = frame_rec.get("has_tracking", False)

        hands: List[HandLandmarks] = []
        if has_tracking and frame_rec.get("landmarks_2d"):
            raw_2d = frame_rec["landmarks_2d"]
            raw_world = frame_rec.get("landmarks_world")

            landmarks: List[LandmarkPoint] = []
            for i, p in enumerate(raw_2d):
                name = LANDMARK_NAMES[i] if i < len(LANDMARK_NAMES) else f"LANDMARK_{i}"
                x, y, z = p[0], p[1], p[2]
                vis = p[3] if len(p) > 3 else None
                pres = p[4] if len(p) > 4 else None
                landmarks.append(
                    LandmarkPoint(
                        index=i,
                        name=name,
                        x=x,
                        y=y,
                        z=z,
                        visibility=vis,
                        presence=pres,
                    )
                )

            world_landmarks: Optional[List[Point3D]] = None
            if raw_world and len(raw_world) == 21:
                world_landmarks = [Point3D(w[0], w[1], w[2]) for w in raw_world]

            hands.append(
                HandLandmarks(
                    handedness=frame_rec.get("handedness", "Right") or "Right",
                    score=frame_rec.get("confidence", 1.0) or 1.0,
                    landmarks=landmarks,
                    world_landmarks=world_landmarks,
                )
            )

        # Minimal black canvas for packet signature
        dummy_img = np.zeros((height, width, 3), dtype=np.uint8)

        return LandmarkPacket(
            frame_id=frame_id,
            t_capture_start_ns=ts.get("capture_start_ns", 0),
            t_capture_end_ns=ts.get("capture_end_ns", 0),
            t_infer_start_ns=ts.get("infer_start_ns", 0),
            t_infer_end_ns=ts.get("infer_end_ns", 0),
            image=dummy_img,
            hands=hands,
            width=width,
            height=height,
        )

    def replay_session(
        self,
        session_file_path: Path,
        arm_on_start: Optional[bool] = None,
    ) -> ReplaySummary:
        """Execute deterministic offline replay of a recorded JSONL session file."""
        header, frame_records, events = SessionRecorder.load_jsonl(session_file_path)

        session_id = header.get("session_id", session_file_path.stem)
        recorded_preset = header.get("preset", "m2_default")
        header_cfg = header.get("config")
        if self._explicit_config is None:
            if (
                isinstance(header_cfg, dict)
                and header_cfg
                and (self._explicit_preset is None or self._explicit_preset == recorded_preset)
            ):
                try:
                    self.config = AppConfig.model_validate(header_cfg)
                except Exception:
                    if recorded_preset:
                        try:
                            self.config = AppConfig.from_preset(recorded_preset)
                        except Exception:
                            pass
            elif self._explicit_preset is None and recorded_preset:
                try:
                    self.config = AppConfig.from_preset(recorded_preset)
                except Exception:
                    pass
        is_cross_preset = (self.config.preset != recorded_preset)
        res = header.get("camera_resolution", [640, 480])
        cam_w, cam_h = int(res[0]), int(res[1])

        # Filter and sort recorded state transition events
        state_events = sorted(
            [e for e in events if e.get("type") == "state_transition"],
            key=lambda x: x.get("timestamp_ns", 0),
        )
        event_idx = 0

        # Reset all stateful components for deterministic execution
        backend = MockActionBackend()
        if arm_on_start is not None:
            initial_state = ControlState.ACTIVE_CONTROL if arm_on_start else ControlState.DISABLED
        elif frame_records and "control_state" in frame_records[0]:
            try:
                initial_state = ControlState(frame_records[0]["control_state"])
            except ValueError:
                initial_state = ControlState.ACTIVE_CONTROL
        else:
            initial_state = ControlState.ACTIVE_CONTROL
        coordinator = ControlCoordinator(backend=backend, initial_state=initial_state)

        is_frozen_m3_preset = self.config.preset in (
            "baseline_raw",
            "m2_default",
            "m3_fixed",
            "m3_one_euro",
            "m3_pinch_aware",
        )

        mapper = CoordinateMapper.from_config(
            self.config.mapping,
            screen_size=backend.get_screen_size(),
        )
        pinch_detector = PinchDetector(
            press_threshold=self.config.gesture.press_threshold,
            release_threshold=self.config.gesture.release_threshold,
            hysteresis_enabled=self.config.gesture.hysteresis_enabled,
            rearm_enabled=self.config.gesture.rearm_enabled,
            depth_consistency_enabled=not is_frozen_m3_preset,
        )
        scroll_detector = ScrollDetector(scroll_threshold=self.config.gesture.scroll_threshold)

        # Instantiate filter matching active preset configuration
        filter_inst: Optional[OneEuroFilter2D] = None
        if self.config.filters.filter_type == "one_euro":
            filter_inst = OneEuroFilter2D(
                fc_min=self.config.filters.fc_min,
                beta=self.config.filters.beta,
                d_cutoff=self.config.filters.d_cutoff,
                max_gap_s=self.config.filters.max_gap_s,
                pinch_stabilization=self.config.filters.pinch_stabilization,
            )
        elif self.config.filters.filter_type == "fixed":
            filter_inst = FixedLowPassFilter2D(
                cutoff_hz=self.config.filters.fc_min,
                max_gap_s=self.config.filters.max_gap_s,
            )

        intent_inst: Optional[RuleBasedIntentClassifier] = None
        if self.config.intent.enabled:
            intent_inst = RuleBasedIntentClassifier(config=self.config.intent)

        arbiter_inst: Optional[LearnedIntentArbiter] = None
        if getattr(self.config.intent, "mode", "rule") == "learned_canary":
            arbiter_inst = LearnedIntentArbiter(
                config=self.config.intent,
                enforce_latency_guard=False,
            )

        dwell_inst: Optional[DwellDetector] = None
        if self.config.dwell.enabled:
            dwell_inst = DwellDetector(config=self.config.dwell)

        dispatcher = ActionDispatcher(
            backend=backend,
            coordinator=coordinator,
            mapper=mapper,
            pinch_detector=pinch_detector,
            scroll_detector=scroll_detector,
            filter=filter_inst,
            latch_enabled=self.config.gesture.latch_enabled,
            latch_radius_px=self.config.gesture.latch_radius_px,
            latch_timeout_s=self.config.gesture.latch_timeout_s,
            intent_classifier=intent_inst,
            dwell_detector=dwell_inst,
            pinch_lock_enabled=self.config.gesture.pinch_lock_enabled,
            pinch_lock_history_s=self.config.gesture.pinch_lock_history_s,
            pinch_lock_radius_px=self.config.gesture.pinch_lock_radius_px,
            pinch_lock_timeout_s=self.config.gesture.pinch_lock_timeout_s,
            pre_pinch_stabilization_max_speed_px_s=None if is_frozen_m3_preset else 700.0,
            pinch_precedence_over_scroll=not is_frozen_m3_preset,
            learned_arbiter=arbiter_inst,
        )

        comparisons: List[ReplayComparison] = []
        gesture_matches = 0
        cursor_matches = 0
        intent_matches = 0
        tracking_frames = 0
        unauthorized_mouse_down = 0

        for frame_rec in frame_records:
            packet = self._reconstruct_packet_from_record(frame_rec, cam_w, cam_h)
            if packet.has_hand:
                tracking_frames += 1

            # Extract monotonic timestamp from recorded frame
            ts_dict = frame_rec.get("timestamps", {})
            frame_ts_ns = ts_dict.get("dispatch_end_ns") or ts_dict.get("capture_end_ns") or 0
            frame_ts_s = (frame_ts_ns / 1e9) if frame_ts_ns > 0 else None

            # Replay any recorded state transition events that occurred at or before this frame
            while (
                event_idx < len(state_events)
                and frame_ts_ns > 0
                and state_events[event_idx].get("timestamp_ns", 0) <= frame_ts_ns
            ):
                ev = state_events[event_idx]
                trig = ev.get("trigger", "")
                reason = ev.get("reason", "")
                new_st = ev.get("new_state", "")
                if trig in ("ui_arm_button", "arm_control") or new_st == "ACTIVE_CONTROL":
                    coordinator.arm_control(trigger=trig, reason=reason)
                elif trig in ("ui_estop_button", "emergency_stop") or new_st == "EMERGENCY_STOP":
                    coordinator.emergency_stop(trigger=trig, reason=reason)
                elif trig in ("user_reset", "reset_requested"):
                    coordinator.reset_emergency_stop(trigger=trig, reason=reason)
                elif trig in ("ui_disarm_button", "disarm_control", "shutdown") or new_st == "DISABLED":
                    coordinator.disarm_control(trigger=trig, reason=reason)
                event_idx += 1

            ev_before = len(backend.events)
            action_evt = dispatcher.process_frame(packet, timestamp_s=frame_ts_s)
            new_evts = [e[0] for e in backend.events[ev_before:] if e[0] != "move"]
            for ename in new_evts:
                if ename == "mouse_down":
                    is_auth_dwell = (action_evt.gesture_name == "DWELL_CLICK" and "click" in new_evts)
                    if action_evt.control_state != ControlState.ACTIVE_CONTROL or (
                        action_evt.pinch_event.name != "PINCH_DOWN" and not is_auth_dwell
                    ):
                        unauthorized_mouse_down += 1

            rec_gesture = frame_rec.get("gesture", "NONE")
            rec_cursor = tuple(frame_rec.get("cursor_screen", [0, 0]))
            rec_intent = (frame_rec.get("intent") or {}).get("state")
            rep_gesture = action_evt.gesture_name
            rep_cursor = action_evt.cursor_pos
            rep_intent = action_evt.intent_state

            g_match = (rec_gesture == rep_gesture)
            c_match = (rec_cursor == rep_cursor)
            rec_arb = frame_rec.get("intent_arbiter")
            rep_arb = action_evt.intent_arbiter
            arb_match = True
            if (
                rec_arb is not None
                and rep_arb is not None
                and not is_cross_preset
                and not str(rec_arb.get("fallback_reason") or "").startswith("latency_anomaly")
            ):
                arb_match = (
                    rec_arb.get("arbitration_decision") == rep_arb.get("arbitration_decision")
                    and bool(rec_arb.get("veto_click", False)) == bool(rep_arb.get("veto_click", False))
                )
            i_match = ((rec_intent == rep_intent) if rec_intent is not None else True) and arb_match

            if g_match:
                gesture_matches += 1
            if c_match:
                cursor_matches += 1
            if i_match:
                intent_matches += 1

            comparisons.append(
                ReplayComparison(
                    frame_id=packet.frame_id,
                    recorded_gesture=rec_gesture,
                    replayed_gesture=rep_gesture,
                    recorded_cursor=rec_cursor,
                    replayed_cursor=rep_cursor,
                    gesture_matched=g_match,
                    cursor_matched=c_match,
                    action_event=action_evt,
                    recorded_intent=rec_intent,
                    replayed_intent=rep_intent,
                    intent_matched=i_match,
                )
            )

        total = len(frame_records)
        g_rate = (gesture_matches / total) if total > 0 else 0.0
        c_rate = (cursor_matches / total) if total > 0 else 0.0
        i_rate = (intent_matches / total) if total > 0 else 1.0

        # Deterministic match requires 100% agreement when running identical configuration
        is_deterministic = (g_rate == 1.0 and c_rate == 1.0 and i_rate == 1.0)

        os_event_counts = {str(k): int(v) for k, v in collections.Counter(e[0] for e in backend.events).items()}
        held_buttons = sorted(
            b.value if hasattr(b, "value") else str(b)
            for b in backend.held_buttons
        )

        return ReplaySummary(
            session_id=session_id,
            total_frames=total,
            frames_with_tracking=tracking_frames,
            preset_used=self.config.preset,
            gesture_match_count=gesture_matches,
            gesture_match_rate=g_rate,
            cursor_match_count=cursor_matches,
            cursor_match_rate=c_rate,
            is_deterministic=is_deterministic,
            comparisons=comparisons,
            recorded_preset=recorded_preset,
            is_cross_preset_ablation=is_cross_preset,
            intent_match_count=intent_matches,
            intent_match_rate=i_rate,
            os_event_counts=os_event_counts,
            held_buttons_at_end=held_buttons,
            unauthorized_mouse_down=unauthorized_mouse_down,
        )
