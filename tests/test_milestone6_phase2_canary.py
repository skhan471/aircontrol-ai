"""Unit, safety, and deterministic replay tests for Milestone 6 Phase 2 Gated Canary Arbiter.

Covers all Phase 2 gates & safety invariants:
- G2-1: Default config/preset isolation (`intent.enabled=False`, `mode='rule'`), CLI opt-in & rollback,
  and frozen Candidate 3 SHA-256 verification.
- G2-2: Fail-closed fallback on missing/tampered model, non-finite inputs, runtime exceptions,
  latency anomalies, tracking loss, and non-ACTIVE_CONTROL states (DISABLED/SUSPENDED/EMERGENCY_STOP);
  drag immunity and clean release_all on tracking loss and emergency stop.
- G2-3: Safety-Veto preserves intentional stationary/moderate clicks while vetoing high-confidence
  ballistic MOVING clicks, with 0.0000% HOVER false-click synthesis.
- G2-4: Active-Closing Guard neutralizes unbounded `stationary_duration_ms` hover saturation so
  DwellDetector (`require_stationary_intent=True`) completes without spurious aborts.
- G2-6: Full per-frame telemetry recording (`intent_arbiter`) and 100.0% deterministic replay parity.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import List
from unittest.mock import patch

import numpy as np

from aircontrol.control.backend import MouseButton
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.filter import OneEuroFilter2D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig, IntentConfig
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
    Point3D,
)
from aircontrol.gestures.dwell import DwellDetector, DwellEvent
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.intent.arbiter import (
    ARBITER_TELEMETRY_SCHEMA_VERSION,
    LearnedIntentArbiter,
)
from aircontrol.intent.features import TemporalIntentFeatures
from aircontrol.intent.shadow import ACCEPTED_CANDIDATE3_SHA256, DEFAULT_SHADOW_MODEL_PATH
from aircontrol.recording.replay import DeterministicReplayer
from aircontrol.recording.session import SessionRecorder


MODEL_PATH = Path(DEFAULT_SHADOW_MODEL_PATH)


def _make_hand_packet(
    frame_id: int,
    anchor_x: float = 0.5,
    anchor_y: float = 0.5,
    pinch_norm_dist: float = 0.60,
    has_hand: bool = True,
    t_ns: int = 1_000_000_000,
) -> LandmarkPacket:
    """Create a synthetic LandmarkPacket with deterministic 2D & 3D world landmarks."""
    hands: List[HandLandmarks] = []
    if has_hand:
        # Palm scale = 0.10 m in world space (wrist at 0,0,0; middle MCP at 0,-0.10,0)
        palm_m = 0.10
        tip_sep_m = pinch_norm_dist * palm_m
        lms: List[LandmarkPoint] = []
        world_lms: List[Point3D] = []
        for i in range(21):
            lx = anchor_x
            ly = anchor_y
            wx, wy, wz = 0.0, -0.05, 0.0
            if i == 0:
                ly = min(0.95, anchor_y + 0.15)
                wx, wy = 0.0, 0.0
            elif i == 5:
                lx, ly = anchor_x, anchor_y
                wx, wy = -0.03, -0.09
            elif i == 9:
                lx, ly = anchor_x, anchor_y
                wx, wy = 0.0, -palm_m
            elif i == 4:
                # Thumb tip
                lx = max(0.01, anchor_x - 0.05 * pinch_norm_dist)
                ly = max(0.01, anchor_y - 0.05)
                wx, wy = -tip_sep_m * 0.5, -0.14
            elif i == 8:
                # Index tip
                lx = min(0.99, anchor_x + 0.05 * pinch_norm_dist)
                ly = max(0.01, anchor_y - 0.05)
                wx, wy = tip_sep_m * 0.5, -0.14
            lms.append(
                LandmarkPoint(
                    index=i,
                    name=LANDMARK_NAMES[i],
                    x=lx,
                    y=ly,
                    z=0.0,
                    visibility=1.0,
                    presence=1.0,
                )
            )
            world_lms.append(Point3D(wx, wy, wz))
        hands.append(
            HandLandmarks(
                handedness="Right",
                score=0.99,
                landmarks=lms,
                world_landmarks=world_lms,
            )
        )
    return LandmarkPacket(
        frame_id=frame_id,
        image=np.zeros((4, 4, 3), dtype=np.uint8),
        width=640,
        height=480,
        hands=hands,
        t_capture_start_ns=t_ns - 1_000_000,
        t_capture_end_ns=t_ns,
        t_infer_start_ns=t_ns,
        t_infer_end_ns=t_ns + 500_000,
    )


class TestPhase2ConfigAndOptInIsolation:
    """Verify default runtime safety, opt-in CLI isolation, and frozen M3 parity."""

    def test_defaults_keep_learned_intent_disabled_and_mode_rule(self):
        cfg = AppConfig()
        assert cfg.intent.enabled is False
        assert cfg.intent.shadow_mode is False
        assert cfg.intent.mode == "rule"

        m3_cfg = AppConfig.from_preset("m3_pinch_aware")
        assert m3_cfg.intent.enabled is False
        assert m3_cfg.intent.shadow_mode is False
        assert m3_cfg.intent.mode == "rule"

        m4_cfg = AppConfig.from_preset("m4_calibrated")
        assert m4_cfg.intent.enabled is True
        assert m4_cfg.intent.mode == "rule"

    def test_cli_parses_intent_mode_opt_in_and_rollback(self):
        from aircontrol.main import parse_args

        with patch.object(sys, "argv", ["aircontrol"]):
            args_default = parse_args()
            assert args_default.intent_mode is None
            assert args_default.shadow_intent is False

        with patch.object(sys, "argv", ["aircontrol", "--preset", "m4_calibrated", "--intent-mode", "learned_canary"]):
            args_canary = parse_args()
            assert args_canary.intent_mode == "learned_canary"
            assert args_canary.preset == "m4_calibrated"

        with patch.object(sys, "argv", ["aircontrol", "--intent-mode", "rule"]):
            args_rule = parse_args()
            assert args_rule.intent_mode == "rule"

        with patch.object(sys, "argv", ["aircontrol", "--intent-mode", "shadow"]):
            args_shadow = parse_args()
            assert args_shadow.intent_mode == "shadow"

    def test_main_window_isolates_canary_behind_opt_in_and_aligns_m3_depth_parity(self):
        from PySide6.QtWidgets import QApplication
        from aircontrol.ui.main_window import MainWindow

        os.environ["AIRCONTROL_MOCK_BACKEND"] = "1"
        _app = QApplication.instance() or QApplication([])

        # 1. Default frozen m3_pinch_aware: no arbiter, depth_consistency_enabled=False (parity with replay.py)
        cfg_m3 = AppConfig.from_preset("m3_pinch_aware")
        cfg_m3.camera.device_index = -1
        win_m3 = MainWindow(config=cfg_m3)
        try:
            assert win_m3.learned_arbiter is None
            assert win_m3.dispatcher.learned_arbiter is None
            assert win_m3.pinch_detector.depth_consistency_enabled is False
        finally:
            win_m3.shutdown()

        # 2. Shadow-only mode leaves learned_arbiter completely None
        cfg_shadow = AppConfig.from_preset("m3_pinch_aware")
        cfg_shadow.camera.device_index = -1
        cfg_shadow.intent.shadow_mode = True
        win_shadow = MainWindow(config=cfg_shadow)
        try:
            assert win_shadow.learned_arbiter is None
            assert win_shadow.dispatcher.learned_arbiter is None
            assert win_shadow.worker.shadow_engine is not None
        finally:
            win_shadow.shutdown()

        # 3. Opt-in learned_canary instantiates SHA-verified arbiter
        cfg_canary = AppConfig.from_preset("m4_calibrated")
        cfg_canary.camera.device_index = -1
        cfg_canary.intent.mode = "learned_canary"
        win_canary = MainWindow(config=cfg_canary)
        try:
            assert win_canary.learned_arbiter is not None
            assert win_canary.learned_arbiter.is_active is True
            assert win_canary.learned_arbiter.observed_sha256 == ACCEPTED_CANDIDATE3_SHA256
            assert win_canary.dispatcher.learned_arbiter is win_canary.learned_arbiter
            assert win_canary.pinch_detector.depth_consistency_enabled is True
        finally:
            win_canary.shutdown()


class TestPhase2FailClosedSafety:
    """Verify fail-closed zero-authority fallback across every fault & safety mode."""

    def test_missing_or_tampered_model_fails_closed(self, tmp_path: Path):
        # 1. Missing model path
        arb_missing = LearnedIntentArbiter(model_path=tmp_path / "does_not_exist.json")
        assert arb_missing.is_active is False
        res = arb_missing.arbitrate(
            timestamp_s=1.0,
            cursor_pos=(960.0, 540.0),
            pinch_distance=0.20,
            pinch_event=PinchEvent.PINCH_DOWN,
            control_state=ControlState.ACTIVE_CONTROL,
            has_hand=True,
        )
        assert res.is_fallback is True
        assert res.fallback_reason == "model_inactive_or_integrity_mismatch"
        assert res.veto_click is False
        assert res.dispatch_authority == 0.0
        assert res.arbitration_decision == "FALLBACK_ZERO_AUTHORITY"

        # 2. Tampered model file (SHA-256 mismatch)
        tampered = tmp_path / "tampered_candidate3.json"
        data = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
        data["bias"][0] += 0.001
        tampered.write_text(json.dumps(data), encoding="utf-8")

        arb_tampered = LearnedIntentArbiter(model_path=tampered)
        assert arb_tampered.is_active is False
        assert "INTEGRITY MISMATCH" in (arb_tampered.init_error or "")
        res2 = arb_tampered.arbitrate(
            timestamp_s=1.0,
            cursor_pos=(960.0, 540.0),
            pinch_distance=0.20,
            pinch_event=PinchEvent.PINCH_DOWN,
            control_state=ControlState.ACTIVE_CONTROL,
            has_hand=True,
        )
        assert res2.is_fallback is True
        assert res2.veto_click is False
        assert res2.dispatch_authority == 0.0

    def test_non_active_control_states_and_tracking_loss_lock_out(self):
        arb = LearnedIntentArbiter(model_path=MODEL_PATH, enforce_latency_guard=False)
        assert arb.is_active is True

        # Tracking loss
        res_lost = arb.arbitrate(
            timestamp_s=1.0,
            cursor_pos=None,
            pinch_distance=0.20,
            pinch_event=PinchEvent.PINCH_DOWN,
            control_state=ControlState.ACTIVE_CONTROL,
            has_hand=False,
        )
        assert res_lost.is_fallback is True
        assert res_lost.fallback_reason == "tracking_lost"
        assert res_lost.dispatch_authority == 0.0
        assert res_lost.veto_click is False
        assert res_lost.effective_intent_state is None
        assert res_lost.classifier_latency_ms == 0.0

        # Non-ACTIVE_CONTROL states even with tracked hand & pinch
        for state in (ControlState.DISABLED, ControlState.SUSPENDED, ControlState.EMERGENCY_STOP):
            res_st = arb.arbitrate(
                timestamp_s=1.1,
                cursor_pos=(500.0, 500.0),
                pinch_distance=0.18,
                pinch_event=PinchEvent.PINCH_DOWN,
                control_state=state,
                has_hand=True,
            )
            assert res_st.is_fallback is True
            assert res_st.arbitration_decision == "SAFETY_LOCKOUT"
            assert res_st.fallback_reason == f"control_state_{state.value.lower()}"
            assert res_st.dispatch_authority == 0.0
            assert res_st.veto_click is False
            assert res_st.effective_intent_state is None

    def test_non_finite_features_and_classifier_exception_fail_closed(self):
        arb = LearnedIntentArbiter(model_path=MODEL_PATH, enforce_latency_guard=False)

        bad_feats = TemporalIntentFeatures(
            timestamp_s=1.0,
            cursor_velocity_px_s=float("nan"),
            is_valid=True,
        )
        res_nan = arb.arbitrate(
            timestamp_s=1.0,
            cursor_pos=(500.0, 500.0),
            pinch_distance=0.20,
            pinch_event=PinchEvent.PINCH_DOWN,
            control_state=ControlState.ACTIVE_CONTROL,
            has_hand=True,
            existing_features=bad_feats,
        )
        assert res_nan.is_fallback is True
        assert res_nan.fallback_reason == "non_finite_features"
        assert res_nan.veto_click is False
        assert res_nan.dispatch_authority == 0.0

        # Classifier exception fail-closed
        good_feats = TemporalIntentFeatures(timestamp_s=1.0, is_valid=True)
        with patch.object(arb.classifier, "predict_fast", side_effect=RuntimeError("injected_fault")):
            res_exc = arb.arbitrate(
                timestamp_s=1.0,
                cursor_pos=(500.0, 500.0),
                pinch_distance=0.20,
                pinch_event=PinchEvent.PINCH_DOWN,
                control_state=ControlState.ACTIVE_CONTROL,
                has_hand=True,
                existing_features=good_feats,
            )
        assert res_exc.is_fallback is True
        assert res_exc.fallback_reason == "classifier_exception"
        assert res_exc.veto_click is False
        assert res_exc.dispatch_authority == 0.0

    def test_latency_anomaly_guard_fails_closed(self):
        cfg = IntentConfig(canary_max_latency_ms=0.50, canary_max_rolling_mean_latency_ms=0.10)
        arb = LearnedIntentArbiter(config=cfg, model_path=MODEL_PATH, enforce_latency_guard=True)
        feats = TemporalIntentFeatures(timestamp_s=1.0, is_valid=True)

        # Simulate a 2.0 ms single-frame classifier latency spike via perf_counter_ns
        # Call order inside arbitrate: t_start, t_feat_start, t_feat_end, t_clf_start, t_clf_end, t_fallback_end
        ns_seq = iter([0, 10_000, 20_000, 30_000, 2_030_000, 2_040_000])
        with patch("aircontrol.intent.arbiter.time.perf_counter_ns", side_effect=lambda: next(ns_seq)):
            res = arb.arbitrate(
                timestamp_s=1.0,
                cursor_pos=(500.0, 500.0),
                pinch_distance=0.20,
                pinch_event=PinchEvent.PINCH_DOWN,
                control_state=ControlState.ACTIVE_CONTROL,
                has_hand=True,
                existing_features=feats,
            )
        assert res.is_fallback is True
        assert res.fallback_reason == "latency_anomaly_single_frame"
        assert res.veto_click is False
        assert res.dispatch_authority == 0.0


class TestPhase2ArbitrationLogicAndDwell:
    """Verify Safety-Veto + Active-Closing behavioral resolutions from the Phase 1 audit."""

    def test_active_closing_guard_resolves_stationary_duration_hover_saturation_and_preserves_dwell(self):
        cfg = AppConfig.from_preset("m4_full")
        cfg.intent.mode = "learned_canary"
        arb = LearnedIntentArbiter(config=cfg.intent, model_path=MODEL_PATH, enforce_latency_guard=False)
        dwell = DwellDetector(config=cfg.dwell)  # require_stationary_intent=True, dwell_duration_ms=800.0

        saturated_raw_count = 0
        remapped_count = 0
        dwell_clicks = 0

        t = 10.0
        for _ in range(150):  # 5,000 ms stationary hold at relaxed pinch_dist=0.31, rate=0.0
            t += 1.0 / 30.0
            res = arb.arbitrate(
                timestamp_s=t,
                cursor_pos=(960.0, 540.0),
                pinch_distance=0.31,
                pinch_event=PinchEvent.NONE,
                pinch_down_active=False,
                control_state=ControlState.ACTIVE_CONTROL,
                has_hand=True,
            )
            assert res.is_fallback is False
            assert res.arbitration_decision == "OBSERVE_HOVER"
            assert res.veto_click is False
            assert res.effective_intent_state != "GESTURE_TRANSITION"
            if res.model_gated_state == "GESTURE_TRANSITION":
                saturated_raw_count += 1
                assert res.static_hover_remapped is True
                assert res.active_closing_passed is False
                assert res.effective_intent_state == "STATIONARY"
                remapped_count += 1

            dres = dwell.update(
                timestamp_s=t,
                cursor_pos=(960, 540),
                has_hand=True,
                control_active=True,
                pinch_event=PinchEvent.NONE,
                pinch_pressed=False,
                has_scroll=False,
                intent_state=res.effective_intent_state,
            )
            if dres.event == DwellEvent.DWELL_CLICK:
                dwell_clicks += 1

        assert saturated_raw_count > 100, "Expected Candidate 3 to saturate on prolonged stationary hover"
        assert remapped_count == saturated_raw_count
        assert dwell_clicks >= 1, "Dwell click must complete without spurious aborts"

        # Active closing (rate <= -0.10) DOES pass active_closing guard, yet still never synthesizes hover clicks
        closing_feats = TemporalIntentFeatures(
            timestamp_s=t + 0.033,
            cursor_velocity_px_s=5.0,
            stationary_duration_ms=1200.0,
            pinch_distance_rate_per_s=-0.85,
            is_valid=True,
        )
        res_close = arb.arbitrate(
            timestamp_s=t + 0.033,
            cursor_pos=(960.0, 540.0),
            pinch_distance=0.31,
            pinch_event=PinchEvent.NONE,
            pinch_down_active=False,
            control_state=ControlState.ACTIVE_CONTROL,
            has_hand=True,
            existing_features=closing_feats,
        )
        assert res_close.active_closing_passed is True
        assert res_close.static_hover_remapped is False
        assert res_close.effective_intent_state == "GESTURE_TRANSITION"
        assert res_close.arbitration_decision == "OBSERVE_HOVER"
        assert res_close.veto_click is False

    def test_open_hand_saturation_flip_restores_stationary_and_prevents_dwell_abort(self):
        """Regression test for live G2-4 defect: open-hand stationary_duration_ms saturation.

        When pinch_distance > 0.36 and stationary_duration_ms saturates raw softmax to
        GESTURE_TRANSITION, predict_fast proximity-gates GT into STATIONARY or MOVING via
        the suppressed tail tiebreak (p0 >= p1). When p1 barely exceeds p0 at stationary
        velocity (v <= 65 px/s), arbiter must restore STATIONARY so DwellDetector does
        not abort mid-ramp.
        """
        cfg = AppConfig.from_preset("m4_full")
        cfg.intent.mode = "learned_canary"
        arb = LearnedIntentArbiter(config=cfg.intent, model_path=MODEL_PATH, enforce_latency_guard=False)
        dwell = DwellDetector(config=cfg.dwell)

        # 1. Exact reproduction of Nov 24 Ramp #3 (fid=343) and Ramp #5 (fid=367, pr=-0.1067)
        for vel, p_dist, p_rate, stat_ms in [
            (13.61, 0.6546, 0.0778, 578.92),
            (13.80, 0.7361, -0.1067, 605.09),
            (4.81, 0.5797, 0.0159, 601.60),
            (19.30, 0.6180, -0.0174, 409.40),
            (21.03, 0.6143, -0.0321, 709.82),
        ]:
            feats = TemporalIntentFeatures(
                timestamp_s=20.0,
                cursor_velocity_px_s=vel,
                cursor_acceleration_px_s2=10.0,
                path_length_over_displacement=1.2,
                direction_change_count=1,
                speed_variance=20.0,
                stationary_duration_ms=stat_ms,
                pinch_distance_rate_per_s=p_rate,
                sample_count=6,
                window_span_ms=300.0,
                is_valid=True,
            )
            # Force exact predict_fast open-hand flip signature (raw=GT, gated=MOVING)
            with patch.object(
                arb.classifier,
                "predict_fast",
                return_value=("MOVING", (0.1575, 0.1674, 0.6751), "GESTURE_TRANSITION", False),
            ):
                res = arb.arbitrate(
                    timestamp_s=20.0,
                    cursor_pos=(960.0, 540.0),
                    pinch_distance=p_dist,
                    pinch_event=PinchEvent.NONE,
                    pinch_down_active=False,
                    control_state=ControlState.ACTIVE_CONTROL,
                    has_hand=True,
                    existing_features=feats,
                )
            assert res.model_raw_state == "GESTURE_TRANSITION"
            assert res.model_gated_state == "MOVING"
            assert res.effective_intent_state == "STATIONARY"
            assert res.static_hover_remapped is True
            assert res.veto_click is False

        # 2. Moving cursor (v > 65 px/s) must NOT be forced to STATIONARY
        fast_feats = TemporalIntentFeatures(
            timestamp_s=21.0,
            cursor_velocity_px_s=120.0,
            stationary_duration_ms=500.0,
            pinch_distance_rate_per_s=0.0,
            is_valid=True,
        )
        with patch.object(
            arb.classifier,
            "predict_fast",
            return_value=("MOVING", (0.15, 0.20, 0.65), "GESTURE_TRANSITION", False),
        ):
            res_fast = arb.arbitrate(
                timestamp_s=21.0,
                cursor_pos=(960.0, 540.0),
                pinch_distance=0.65,
                pinch_event=PinchEvent.NONE,
                pinch_down_active=False,
                control_state=ControlState.ACTIVE_CONTROL,
                has_hand=True,
                existing_features=fast_feats,
            )
        assert res_fast.effective_intent_state == "MOVING"
        assert res_fast.static_hover_remapped is False

        # 3. End-to-end open-hand dwell ramp (5,000 ms with realistic slow drift) completes with 0 resets
        t = 30.0
        dwell_clicks = 0
        prev_progress = 0.0
        unexpected_resets = 0
        raw_gt_frames = 0
        for step in range(150):  # 5.0 s at 30 Hz
            t += 1.0 / 30.0
            cx = 960 + ((step // 15) % 2)
            cy = 540
            res = arb.arbitrate(
                timestamp_s=t,
                cursor_pos=(float(cx), float(cy)),
                pinch_distance=0.65,
                pinch_event=PinchEvent.NONE,
                pinch_down_active=False,
                control_state=ControlState.ACTIVE_CONTROL,
                has_hand=True,
            )
            if res.model_raw_state == "GESTURE_TRANSITION":
                raw_gt_frames += 1
                assert res.effective_intent_state == "STATIONARY"
            dres = dwell.update(
                timestamp_s=t,
                cursor_pos=(cx, cy),
                has_hand=True,
                control_active=True,
                pinch_event=PinchEvent.NONE,
                pinch_pressed=False,
                has_scroll=False,
                intent_state=res.effective_intent_state,
            )
            if dres.event == DwellEvent.DWELL_CLICK:
                dwell_clicks += 1
                prev_progress = 0.0
            else:
                if prev_progress > 0.0 and dres.progress == 0.0 and dwell_clicks == 0:
                    unexpected_resets += 1
                prev_progress = dres.progress

        assert raw_gt_frames > 100, "Expected prolonged open-hand hold to saturate raw softmax to GT"
        assert dwell_clicks >= 1
        assert unexpected_resets == 0

    def test_safety_veto_allows_stationary_and_moderate_clicks_but_vetoes_ballistic_moving_clicks(self):
        arb = LearnedIntentArbiter(model_path=MODEL_PATH, enforce_latency_guard=False)

        # 1. Slow stationary click (vel = 20 px/s) -> ALLOW_CLICK
        slow_feats = TemporalIntentFeatures(
            timestamp_s=1.0,
            cursor_velocity_px_s=20.0,
            stationary_duration_ms=50.0,
            pinch_distance_rate_per_s=-0.8,
            is_valid=True,
        )
        res_slow = arb.arbitrate(
            timestamp_s=1.0,
            cursor_pos=(960.0, 540.0),
            pinch_distance=0.20,
            pinch_event=PinchEvent.PINCH_DOWN,
            pinch_down_active=False,
            control_state=ControlState.ACTIVE_CONTROL,
            has_hand=True,
            existing_features=slow_feats,
        )
        assert res_slow.arbitration_decision == "ALLOW_CLICK"
        assert res_slow.veto_click is False
        assert res_slow.dispatch_authority == 0.0

        # 2. Moderate approach click (vel = 150 px/s, where naive positive gate drops clicks!) -> ALLOW_CLICK
        mod_feats = TemporalIntentFeatures(
            timestamp_s=1.1,
            cursor_velocity_px_s=150.0,
            stationary_duration_ms=0.0,
            pinch_distance_rate_per_s=-0.6,
            is_valid=True,
        )
        res_mod = arb.arbitrate(
            timestamp_s=1.1,
            cursor_pos=(975.0, 540.0),
            pinch_distance=0.22,
            pinch_event=PinchEvent.PINCH_DOWN,
            pinch_down_active=False,
            control_state=ControlState.ACTIVE_CONTROL,
            has_hand=True,
            existing_features=mod_feats,
        )
        assert res_mod.arbitration_decision == "ALLOW_CLICK"
        assert res_mod.veto_click is False

        # 3. High-speed ballistic swipe brush (vel = 650 px/s, rate = +0.08, high P(MOVING)) -> VETO_CLICK
        ballistic_feats = TemporalIntentFeatures(
            timestamp_s=1.2,
            cursor_velocity_px_s=650.0,
            cursor_acceleration_px_s2=1500.0,
            path_length_over_displacement=1.05,
            direction_change_count=0,
            speed_variance=12000.0,
            stationary_duration_ms=0.0,
            pinch_distance_rate_per_s=0.08,
            is_valid=True,
        )
        res_veto = arb.arbitrate(
            timestamp_s=1.2,
            cursor_pos=(1200.0, 540.0),
            pinch_distance=0.24,
            pinch_event=PinchEvent.PINCH_DOWN,
            pinch_down_active=False,
            control_state=ControlState.ACTIVE_CONTROL,
            has_hand=True,
            existing_features=ballistic_feats,
        )
        assert res_veto.effective_intent_state == "MOVING"
        assert res_veto.moving_probability >= 0.48
        assert res_veto.arbitration_decision == "VETO_CLICK"
        assert res_veto.veto_click is True
        assert res_veto.veto_reason == "moving_transit_veto"
        assert res_veto.dispatch_authority == 1.0

    def test_dispatcher_drag_immunity_ballistic_veto_and_estop_release(self):
        cfg = AppConfig.from_preset("m3_pinch_aware")
        cfg.intent.mode = "learned_canary"
        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        arb = LearnedIntentArbiter(config=cfg.intent, model_path=MODEL_PATH, enforce_latency_guard=False)
        disp = ActionDispatcher(
            backend=backend,
            coordinator=coord,
            mapper=CoordinateMapper(screen_size=(1920, 1080)),
            pinch_detector=PinchDetector(depth_consistency_enabled=False),
            filter=OneEuroFilter2D(fc_min=1.0, beta=0.005, pinch_stabilization=True),
            pre_pinch_stabilization_max_speed_px_s=None,
            pinch_precedence_over_scroll=False,
            learned_arbiter=arb,
        )

        # Warm up stationary at center, then pinch down -> must ALLOW_CLICK and hold mouse_down
        t = 10.0
        for fid in range(1, 6):
            t += 0.033
            ae = disp.process_frame(_make_hand_packet(fid, 0.50, 0.50, 0.65, t_ns=int(t * 1e9)), timestamp_s=t)
            assert ae.intent_arbiter is not None
            assert ae.intent_arbiter["schema_version"] == ARBITER_TELEMETRY_SCHEMA_VERSION

        t += 0.033
        ae_down = disp.process_frame(_make_hand_packet(6, 0.50, 0.50, 0.18, t_ns=int(t * 1e9)), timestamp_s=t)
        assert ae_down.gesture_name == "PINCH_CLICK"
        assert ae_down.intent_arbiter["arbitration_decision"] == "ALLOW_CLICK"
        assert disp._pinch_down_active is True
        assert MouseButton.LEFT in backend.held_buttons

        # Rapid drag across screen while holding pinch -> MUST preserve drag, never veto or duplicate mouse_down
        down_count_before = sum(1 for e in backend.events if e[0] == "mouse_down")
        for step in range(1, 8):
            t += 0.033
            ae_drag = disp.process_frame(
                _make_hand_packet(6 + step, 0.50 + step * 0.04, 0.50, 0.18, t_ns=int(t * 1e9)),
                timestamp_s=t,
            )
            assert ae_drag.intent_arbiter["arbitration_decision"] == "PRESERVE_DRAG"
            assert ae_drag.intent_arbiter["veto_click"] is False
            assert disp._pinch_down_active is True
            assert MouseButton.LEFT in backend.held_buttons
        down_count_after = sum(1 for e in backend.events if e[0] == "mouse_down")
        assert down_count_after == down_count_before

        # Emergency stop during active drag -> immediate release_all and arbiter reset + SAFETY_LOCKOUT
        coord.emergency_stop(trigger="test_estop", reason="phase2_safety_test")
        assert MouseButton.LEFT not in backend.held_buttons
        assert disp._pinch_down_active is False
        assert arb._last_reset_reason == "safety_suspension_reset"

        t += 0.033
        ae_estop = disp.process_frame(_make_hand_packet(20, 0.50, 0.50, 0.18, t_ns=int(t * 1e9)), timestamp_s=t)
        assert ae_estop.intent_arbiter["is_fallback"] is True
        assert ae_estop.intent_arbiter["arbitration_decision"] == "SAFETY_LOCKOUT"
        assert ae_estop.intent_arbiter["dispatch_authority"] == 0.0

    def test_canary_session_records_full_telemetry_and_replays_100_percent_deterministically(self, tmp_path: Path):
        cfg = AppConfig.from_preset("m4_calibrated")
        cfg.intent.mode = "learned_canary"
        out_path = tmp_path / "phase2_canary_test.jsonl"

        backend = MockActionBackend()
        coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        arb = LearnedIntentArbiter(config=cfg.intent, model_path=MODEL_PATH, enforce_latency_guard=False)
        disp = ActionDispatcher(
            backend=backend,
            coordinator=coord,
            mapper=CoordinateMapper.from_config(cfg.mapping, screen_size=(1920, 1080)),
            pinch_detector=PinchDetector(
                press_threshold=cfg.gesture.press_threshold,
                release_threshold=cfg.gesture.release_threshold,
                depth_consistency_enabled=True,
            ),
            filter=OneEuroFilter2D(fc_min=cfg.filters.fc_min, beta=cfg.filters.beta, pinch_stabilization=True),
            learned_arbiter=arb,
        )
        rec = SessionRecorder(config=cfg, file_path=out_path, session_tag="phase2_unit_roundtrip")
        coord.register_state_callback(rec.record_state_transition)

        try:
            t = 100.0
            # Hover -> stationary -> pinch click -> hold -> release -> tracking loss -> recover
            seq = [
                (0.50, 0.50, 0.65, True),
                (0.50, 0.50, 0.65, True),
                (0.50, 0.50, 0.65, True),
                (0.50, 0.50, 0.20, True),  # PINCH_DOWN
                (0.50, 0.50, 0.20, True),  # PINCH_HOLD
                (0.50, 0.50, 0.65, True),  # PINCH_UP
                (0.50, 0.50, 0.65, False),  # tracking loss
                (0.50, 0.50, 0.65, True),
            ]
            for idx, (ax, ay, pd, tracked) in enumerate(seq, start=1):
                t += 0.033
                pkt = _make_hand_packet(idx, ax, ay, pd, has_hand=tracked, t_ns=int(t * 1e9))
                ae = disp.process_frame(pkt, timestamp_s=t)
                rec.record_frame(pkt, ae)
        finally:
            rec.close()

        # Verify JSONL telemetry payload completeness on every frame
        _, frames, _ = SessionRecorder.load_jsonl(out_path)
        assert len(frames) == len(seq)
        for fr in frames:
            ia = fr.get("intent_arbiter")
            assert ia is not None
            for key in ("arbitration_decision", "veto_click", "veto_reason", "active_closing", "confidence", "timing_ms", "is_fallback", "dispatch_authority"):
                assert key in ia

        # Replay via DeterministicReplayer and confirm 100% determinism
        replayer = DeterministicReplayer()
        summary = replayer.replay_session(out_path)
        assert summary.is_deterministic is True
        assert summary.gesture_match_rate == 1.0
        assert summary.cursor_match_rate == 1.0
        assert summary.intent_match_rate == 1.0
