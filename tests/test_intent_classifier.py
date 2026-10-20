"""Step 2 unit and replay tests for deterministic rule-based intent recognition (m4_rule_intent)."""

from __future__ import annotations

from pathlib import Path
import numpy as np
import pytest

from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.filter import OneEuroFilter2D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig, IntentConfig
from aircontrol.core.types import ControlState, HandLandmarks, LANDMARK_NAMES, LandmarkPacket, LandmarkPoint
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.intent.classifier import IntentState, RuleBasedIntentClassifier
from aircontrol.recording.replay import DeterministicReplayer
from aircontrol.recording.session import SessionRecorder


def _make_packet(frame_id: int, x: float = 0.5, y: float = 0.5, pinch_dist: float = 0.45, ts_ns: int = 1_000_000_000) -> LandmarkPacket:
    palm_scale = 0.20
    lms = []
    for i in range(21):
        lx, ly = x, y
        if i == 0:
            ly = y + palm_scale
        elif i == 4:
            lx = x - (pinch_dist * palm_scale * 0.5)
        elif i == 8:
            lx = x + (pinch_dist * palm_scale * 0.5)
        lms.append(LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=lx, y=ly, z=0.0, visibility=1.0, presence=1.0))
    hand = HandLandmarks(handedness="Right", score=0.99, landmarks=lms)
    return LandmarkPacket(
        frame_id=frame_id,
        image=np.zeros((480, 640, 3), dtype=np.uint8),
        width=640,
        height=480,
        hands=[hand],
        t_capture_start_ns=ts_ns - 2_000_000,
        t_capture_end_ns=ts_ns - 1_000_000,
        t_infer_start_ns=ts_ns - 500_000,
        t_infer_end_ns=ts_ns,
    )


class TestRuleBasedIntentClassifier:
    """Verify deterministic state transitions, hysteresis, gesture priority, and resets."""

    def test_hysteresis_config_validation(self):
        with pytest.raises(ValueError):
            RuleBasedIntentClassifier(
                config=IntentConfig(stationary_enter_speed_px_s=70.0, moving_enter_speed_px_s=65.0)
            )

    def test_stationary_to_moving_and_hysteresis_deadband(self):
        """Verify speed inside deadband [40, 65) px/s preserves current state without oscillation."""
        cfg = IntentConfig(
            enabled=True,
            window_ms=300.0,
            stationary_speed_threshold_px_s=45.0,
            stationary_enter_speed_px_s=40.0,
            moving_enter_speed_px_s=65.0,
            stationary_min_duration_ms=80.0,
            min_state_duration_ms=60.0,
        )
        clf = RuleBasedIntentClassifier(config=cfg)

        # 1. Start stationary at (500, 500) for 150ms
        for i in range(4):
            dec = clf.update(timestamp_s=1.0 + i * 0.050, cursor_pos=(500.0, 500.0), pinch_distance=0.45)
        assert dec.state == IntentState.STATIONARY

        # 2. Move at 50 px/s (inside deadband [40, 65) px/s) -> must stay STATIONARY due to hysteresis
        x = 500.0
        for i in range(1, 7):
            t = 1.150 + i * 0.050
            x += 50.0 * 0.050  # 2.5 px per 50ms = 50 px/s
            dec = clf.update(timestamp_s=t, cursor_pos=(x, 500.0), pinch_distance=0.45)
            assert dec.state == IntentState.STATIONARY
            assert dec.decision_info["hysteresis_band_active"] is True

        # 3. Accelerate above 65 px/s (e.g. 200 px/s) -> transitions to MOVING
        for i in range(1, 5):
            t = 1.450 + i * 0.050
            x += 200.0 * 0.050
            dec = clf.update(timestamp_s=t, cursor_pos=(x, 500.0), pinch_distance=0.45)
        assert dec.state == IntentState.MOVING

        # 4. Decelerate to 50 px/s (inside deadband [40, 65) px/s) -> must stay MOVING due to hysteresis
        for i in range(1, 8):
            t = 1.650 + i * 0.050
            x += 50.0 * 0.050
            dec = clf.update(timestamp_s=t, cursor_pos=(x, 500.0), pinch_distance=0.45)
        assert dec.state == IntentState.MOVING
        assert dec.decision_info["hysteresis_band_active"] is True

        # 5. Hold completely still at x for >= 350ms so 300ms window speed drops <= 40 px/s and stationary_duration >= 80ms
        for i in range(1, 9):
            t = 2.000 + i * 0.050
            dec = clf.update(timestamp_s=t, cursor_pos=(x, 500.0), pinch_distance=0.45)
        assert dec.state == IntentState.STATIONARY
        assert dec.transition_reason in ("stationary_duration_and_low_speed_met", "stationary_speed_maintained")

    def test_gesture_onset_priority_and_preemption(self):
        """Priority 1 GESTURE_TRANSITION must immediately preempt STATIONARY or MOVING."""
        cfg = IntentConfig(
            enabled=True,
            window_ms=200.0,
            gesture_pinch_rate_threshold_per_s=0.55,
            gesture_pinch_proximity_threshold=0.36,
            min_state_duration_ms=100.0,
        )
        clf = RuleBasedIntentClassifier(config=cfg)

        clf.update(timestamp_s=1.00, cursor_pos=(500.0, 500.0), pinch_distance=0.42)
        clf.update(timestamp_s=1.03, cursor_pos=(520.0, 500.0), pinch_distance=0.40)

        # Rapid pinch closure down to 0.30 in 60ms (rate = (0.30 - 0.42)/0.06 = -2.0 /s)
        dec_pinch = clf.update(timestamp_s=1.06, cursor_pos=(520.0, 500.0), pinch_distance=0.30)
        assert dec_pinch.state == IntentState.GESTURE_TRANSITION
        assert dec_pinch.transition_reason == "gesture_pinch_rate_exceeded"
        assert dec_pinch.decision_info["rule_priority"] == 1

        # Explicit discrete PINCH_DOWN also triggers GESTURE_TRANSITION
        clf.reset()
        clf.update(timestamp_s=2.00, cursor_pos=(500.0, 500.0), pinch_distance=0.40)
        dec_discrete = clf.update(
            timestamp_s=2.02,
            cursor_pos=(500.0, 500.0),
            pinch_distance=0.25,
            pinch_event=PinchEvent.PINCH_DOWN,
        )
        assert dec_discrete.state == IntentState.GESTURE_TRANSITION
        assert dec_discrete.transition_reason == "gesture_discrete_event_active"

    def test_tracking_loss_and_safety_suspension_resets(self):
        """Classifier resets to STATIONARY immediately on tracking loss or coordinator suspension."""
        cfg = AppConfig.from_preset("m4_rule_intent")
        backend = MockActionBackend(screen_size=(1920, 1080))
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        mapper = CoordinateMapper(screen_size=(1920, 1080), anchor=cfg.mapping.anchor)
        filt = OneEuroFilter2D(
            fc_min=cfg.filters.fc_min,
            beta=cfg.filters.beta,
            d_cutoff=cfg.filters.d_cutoff,
            pinch_stabilization=cfg.filters.pinch_stabilization,
        )
        clf = RuleBasedIntentClassifier(config=cfg.intent)
        disp = ActionDispatcher(
            backend=backend,
            coordinator=coord,
            mapper=mapper,
            filter=filt,
            intent_classifier=clf,
        )

        # Move rapidly across frames to enter MOVING state
        for i in range(6):
            pkt = _make_packet(i + 1, x=0.30 + i * 0.05, y=0.50, ts_ns=(i + 1) * 50_000_000)
            ae = disp.process_frame(pkt, timestamp_s=(i + 1) * 0.050)
        assert ae.intent_state == "MOVING"

        # Suspend coordinator -> callback must reset intent classifier to STATIONARY
        coord.handle_tracking_loss()
        assert clf.state == IntentState.STATIONARY
        assert clf.last_decision.transition_reason == "safety_suspension_reset"

    def test_m4_rule_intent_observational_equivalence_and_same_preset_replay(self, tmp_path: Path):
        """m4_rule_intent must preserve 100% identical cursor/gesture/dispatch behavior as m3_pinch_aware
        and achieve 100% deterministic same-preset replay including recorded intent states."""
        cfg_m3 = AppConfig.from_preset("m3_pinch_aware")
        cfg_m4 = AppConfig.from_preset("m4_rule_intent")
        assert cfg_m4.intent.enabled is True
        assert cfg_m3.intent.enabled is False

        session_file = tmp_path / "m4_rule_intent_session.jsonl"
        rec = SessionRecorder(config=cfg_m4, file_path=session_file)

        def _build(cfg: AppConfig):
            b = MockActionBackend(screen_size=(1920, 1080))
            c = ControlCoordinator(backend=b, initial_state=ControlState.ACTIVE_CONTROL)
            m = CoordinateMapper(
                screen_size=(1920, 1080),
                anchor=cfg.mapping.anchor,
                active_margin_x=cfg.mapping.active_margin_x,
                active_margin_y=cfg.mapping.active_margin_y,
                mirror_x=cfg.mapping.mirror_x,
                mirror_y=cfg.mapping.mirror_y,
            )
            p = PinchDetector(
                press_threshold=cfg.gesture.press_threshold,
                release_threshold=cfg.gesture.release_threshold,
                hysteresis_enabled=cfg.gesture.hysteresis_enabled,
                rearm_enabled=cfg.gesture.rearm_enabled,
            )
            s = ScrollDetector(scroll_threshold=cfg.gesture.scroll_threshold)
            f = OneEuroFilter2D(
                fc_min=cfg.filters.fc_min,
                beta=cfg.filters.beta,
                d_cutoff=cfg.filters.d_cutoff,
                max_gap_s=cfg.filters.max_gap_s,
                pinch_stabilization=cfg.filters.pinch_stabilization,
            )
            ic = RuleBasedIntentClassifier(config=cfg.intent) if cfg.intent.enabled else None
            d = ActionDispatcher(
                backend=b,
                coordinator=c,
                mapper=m,
                pinch_detector=p,
                scroll_detector=s,
                filter=f,
                latch_enabled=cfg.gesture.latch_enabled,
                latch_radius_px=cfg.gesture.latch_radius_px,
                latch_timeout_s=cfg.gesture.latch_timeout_s,
                intent_classifier=ic,
            )
            return d, b

        disp_m3, back_m3 = _build(cfg_m3)
        disp_m4, back_m4 = _build(cfg_m4)

        # Run 30 frames covering stationary, movement, and pinch click
        observed_intents = set()
        for i in range(30):
            t_s = 1.0 + i * 0.033
            t_ns = int(t_s * 1e9)
            if i < 10:
                x, p_dist = 0.50, 0.45
            elif i < 20:
                x, p_dist = 0.50 + (i - 10) * 0.02, 0.45
            else:
                x, p_dist = 0.70, 0.18 if i < 25 else 0.45

            pkt = _make_packet(i + 1, x=x, y=0.50, pinch_dist=p_dist, ts_ns=t_ns)
            ae3 = disp_m3.process_frame(pkt, timestamp_s=t_s)
            ae4 = disp_m4.process_frame(pkt, timestamp_s=t_s)
            rec.record_frame(pkt, ae4)

            # Observational requirement: identical cursor, gesture, and dispatch
            assert ae4.cursor_pos == ae3.cursor_pos
            assert ae4.gesture_name == ae3.gesture_name
            assert ae4.action_dispatched == ae3.action_dispatched
            assert ae4.intent_state in ("STATIONARY", "MOVING", "GESTURE_TRANSITION")
            observed_intents.add(ae4.intent_state)

        rec.close()
        assert observed_intents == {"STATIONARY", "MOVING", "GESTURE_TRANSITION"}
        assert len(back_m4.events) == len(back_m3.events)

        # Replay recorded m4_rule_intent session and verify 100% deterministic match (gesture, cursor, and intent)
        replayer = DeterministicReplayer()
        summary = replayer.replay_session(session_file)
        assert summary.recorded_preset == "m4_rule_intent"
        assert summary.preset_used == "m4_rule_intent"
        assert summary.is_deterministic is True
        assert summary.gesture_match_rate == 1.0
        assert summary.cursor_match_rate == 1.0
        assert summary.intent_match_rate == 1.0

    def test_strict_replay_all_compatible_schema_3_0_sessions(self):
        """Step 2 verification: Run strict same-preset replay against all compatible Schema 3.0 sessions."""
        sessions_and_expected = [
            ("logs/session_20261019_185033.jsonl", "m3_pinch_aware", True),
            ("logs/session_20261019_185305.jsonl", "m3_one_euro", True),
            ("logs/session_20261019_185550.jsonl", "m3_fixed", True),
            ("logs/session_20261019_190111.jsonl", "baseline_raw", True),
            ("logs/session_20261020_144134.jsonl", "m3_pinch_aware", True),
        ]
        for rel_path, exp_preset, exp_det in sessions_and_expected:
            p = Path(rel_path)
            if not p.is_file():
                continue
            summary = DeterministicReplayer().replay_session(p)
            assert summary.recorded_preset == exp_preset
            assert summary.preset_used == exp_preset
            assert summary.is_cross_preset_ablation is False
            assert summary.is_deterministic is exp_det
