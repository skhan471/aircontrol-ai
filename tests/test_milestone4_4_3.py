"""Milestone 4.4.3: Regression tests for reachability calibration, pinch de-duplication, and multi-attempt recovery."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Tuple
import numpy as np
import pytest

from aircontrol.control.backend import MouseButton
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher, ActionEvent
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPoint,
    LandmarkPacket,
    Point3D,
)
from aircontrol.evaluation.calibration import (
    CALIBRATION_SCHEMA_VERSION,
    NINE_POINT_GRID,
    CalibrationResult,
    ReachabilityCalibrator,
    apply_calibration_to_mapper,
    validate_calibration_provenance,
    validate_calibration_transforms,
)
from aircontrol.evaluation.tasks import (
    InteractionTaskRunner,
    TaskTrialSpec,
)
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from scripts.evaluate_ablation import create_pipeline_for_preset, make_synthetic_packet
from scripts.evaluate_milestone4 import M4_PRESETS


def _make_hand_at_norm_xy(
    nx: float,
    ny: float,
    pinch_dist: float = 0.50,
) -> HandLandmarks:
    """Create a HandLandmarks object with INDEX_MCP at (nx, ny) and specified pinch distance."""
    lms = [
        LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=float(nx), y=float(ny), z=0.0)
        for i in range(21)
    ]
    lms[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=float(nx - pinch_dist * 0.1), y=float(ny), z=0.0)
    lms[8] = LandmarkPoint(index=8, name="INDEX_TIP", x=float(nx + pinch_dist * 0.1), y=float(ny), z=0.0)
    lms[0] = LandmarkPoint(index=0, name="WRIST", x=float(nx), y=float(ny + 0.2), z=0.0)
    lms[9] = LandmarkPoint(index=9, name="MIDDLE_MCP", x=float(nx), y=float(ny), z=0.0)

    world_lms = [
        Point3D(x=float(p.x * 0.2), y=float(p.y * 0.2), z=0.0)
        for p in lms
    ]
    world_lms[0] = Point3D(x=0.0, y=0.04, z=0.0)
    world_lms[9] = Point3D(x=0.0, y=0.0, z=0.0)
    world_lms[4] = Point3D(x=-float(pinch_dist * 0.02), y=0.0, z=0.0)
    world_lms[8] = Point3D(x=float(pinch_dist * 0.02), y=0.0, z=0.0)

    return HandLandmarks(
        handedness="Right",
        score=0.98,
        landmarks=lms,
        world_landmarks=world_lms,
    )


class TestMilestone443CalibratedPreset:
    """Verify configuration parameters of m4_calibrated preset."""

    def test_m4_calibrated_preset_defaults(self):
        config = AppConfig().apply_preset("m4_calibrated")

        # Pinch-lock parameters in gesture config
        assert config.gesture.pinch_lock_enabled is True
        assert config.gesture.pinch_lock_timeout_s == 0.45
        assert config.gesture.pinch_lock_radius_px == 30.0

        # Pinch detector thresholds
        assert config.gesture.press_threshold == 0.32
        assert config.gesture.release_threshold == 0.40
        assert config.gesture.hysteresis_enabled is True

        # Dwell and intent parameters
        assert config.dwell.enabled is False
        assert config.intent.enabled is True
        assert config.mapping.precision_gain_enabled is True
        assert config.filters.filter_type == "one_euro"

        # Calibration provenance fields initialized
        assert config.mapping.calibration_valid is False
        assert config.mapping.calibration_version == CALIBRATION_SCHEMA_VERSION

    def test_m4_calibrated_registered_in_presets_list(self):
        assert "m4_calibrated" in M4_PRESETS


class TestPinchClickDeduplication:
    """Verify that a single continuous pinch cannot fire duplicate clicks or multiple down events."""

    def test_single_mouse_down_during_continuous_pinch_hold(self):
        disp, coord, backend = create_pipeline_for_preset("m4_calibrated", screen_size=(1920, 1080), arm_control=True)

        fid = 1
        t_now = 1.0
        dt = 0.033

        # 1. Hover frame (open hand)
        pkt_hover = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.50, has_hand=True, timestamp_ns=int(t_now * 1e9))
        disp.process_frame(pkt_hover, timestamp_s=t_now)
        assert disp._pinch_down_active is False
        fid += 1
        t_now += dt

        # 2. PINCH_DOWN frame (first frame of pinch) -> must dispatch mouse_down exactly once
        pkt_down1 = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
        ev1 = disp.process_frame(pkt_down1, timestamp_s=t_now)
        assert ev1.gesture_name == "PINCH_CLICK"
        assert ev1.action_dispatched is True
        assert disp._pinch_down_active is True

        down_events = [e for e in backend.events if e[0] == "mouse_down"]
        assert len(down_events) == 1

        # 3. Subsequent PINCH_HOLD frames (pinch remains closed across 5 consecutive frames)
        for _ in range(5):
            fid += 1
            t_now += dt
            pkt_hold = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
            ev_hold = disp.process_frame(pkt_hold, timestamp_s=t_now)
            assert disp._pinch_down_active is True
            # No duplicate click or second mouse_down allowed
            down_events = [e for e in backend.events if e[0] == "mouse_down"]
            assert len(down_events) == 1

        # 4. PINCH_UP frame (fingers separate) -> dispatches mouse_up and resets _pinch_down_active latch
        fid += 1
        t_now += dt
        pkt_up = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.50, has_hand=True, timestamp_ns=int(t_now * 1e9))
        ev_up = disp.process_frame(pkt_up, timestamp_s=t_now)
        assert disp._pinch_down_active is False

        up_events = [e for e in backend.events if e[0] == "mouse_up"]
        assert len(up_events) == 1

    def test_pinch_down_latch_resets_on_tracking_loss(self):
        disp, coord, backend = create_pipeline_for_preset("m4_calibrated", screen_size=(1920, 1080), arm_control=True)

        fid = 1
        t_now = 1.0
        dt = 0.033

        # PINCH_DOWN
        pkt_down = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
        disp.process_frame(pkt_down, timestamp_s=t_now)
        assert disp._pinch_down_active is True

        # Safety transition: disarm or emergency stop immediately releases latch
        coord.emergency_stop()
        assert disp._pinch_down_active is False

        # Reset for camera reconnect also safely clears latch
        disp._pinch_down_active = True
        disp.reset_for_camera_reconnect()
        assert disp._pinch_down_active is False


class TestCalibrationTransformsAndProvenance:
    """Verify monotonic calibration transforms and provenance checks."""

    def test_validate_calibration_transforms(self):
        # Valid transform
        ok, errs = validate_calibration_transforms(offset_x=0.05, offset_y=0.05, scale_x=1.1, scale_y=1.1)
        assert ok is True
        assert len(errs) == 0

        # Non-monotonic (scale <= 0)
        ok, errs = validate_calibration_transforms(offset_x=0.05, offset_y=0.05, scale_x=-1.0, scale_y=1.1)
        assert ok is False
        assert any("strictly positive" in e for e in errs)

        # Out-of-bounds offset
        ok, errs = validate_calibration_transforms(offset_x=0.95, offset_y=0.05, scale_x=1.1, scale_y=1.1)
        assert ok is False
        assert any("offset_x must be in [0.0, 0.8]" in e for e in errs)

        # Inaccessible right edge
        ok, errs = validate_calibration_transforms(offset_x=0.75, offset_y=0.05, scale_x=1.0, scale_y=1.0)
        assert ok is False
        assert any("Right edge not accessible" in e for e in errs)

    def test_validate_calibration_provenance(self):
        calib = {
            "calibration_version": "1.0.0",
            "screen_size": [1920, 1080],
            "camera_resolution": [640, 480],
            "recommended_offset_x": 0.05,
            "recommended_offset_y": 0.05,
            "recommended_scale_x": 1.1,
            "recommended_scale_y": 1.1,
            "is_valid": True,
        }

        # Compatible provenance
        ok, err = validate_calibration_provenance(calib, current_screen_size=(1920, 1080), current_camera_res=(640, 480))
        assert ok is True
        assert err is None

        # Schema version mismatch
        bad_ver = dict(calib, calibration_version="0.9.0")
        ok, err = validate_calibration_provenance(bad_ver, current_screen_size=(1920, 1080))
        assert ok is False
        assert "Incompatible calibration schema version" in err

        # Screen size mismatch
        ok, err = validate_calibration_provenance(calib, current_screen_size=(2560, 1440))
        assert ok is False
        assert "Screen geometry mismatch" in err

        # Explicit invalidation
        invalidated = dict(calib, is_valid=False, invalidation_reason="Camera moved")
        ok, err = validate_calibration_provenance(invalidated, current_screen_size=(1920, 1080))
        assert ok is False
        assert "Calibration explicitly invalidated" in err

    def test_mapper_invalidates_calibration_on_resolution_change(self):
        mapper = CoordinateMapper(screen_size=(1920, 1080))

        calib = {
            "calibration_version": "1.0.0",
            "screen_size": [1920, 1080],
            "recommended_offset_x": 0.05,
            "recommended_offset_y": 0.05,
            "recommended_scale_x": 1.1,
            "recommended_scale_y": 1.1,
            "is_valid": True,
        }

        # Apply calibration
        applied = apply_calibration_to_mapper(mapper, calib)
        assert applied is True
        assert mapper.calibration_valid is True

        # Change screen size -> must automatically invalidate
        mapper.update_screen_size(1280, 720)
        assert mapper.calibration_valid is False
        assert "Screen resolution changed" in str(mapper.calibration_invalidation_reason)


class TestReachabilityCalibratorEngine:
    """Verify interactive nine-point calibrator steps and results."""

    def test_reachability_calibrator_synthetic_full_cycle(self):
        calibrator = ReachabilityCalibrator(
            screen_size=(1920, 1080),
            preset_name="m4_calibrated",
            target_width_px=64.0,
            dwell_confirm_s=0.2,
            timeout_per_point_s=2.0,
        )

        assert len(calibrator.points) == 9
        assert calibrator.current_idx == 0
        assert calibrator.is_finished is False

        t_now = 100.0
        while not calibrator.is_finished:
            pt = calibrator.current_point
            if pt is None:
                break
            tx, ty = pt.screen_pos
            for _ in range(6):
                t_now += 0.05
                calibrator.step(
                    timestamp_s=t_now,
                    cursor_pos=(tx, ty),
                    has_hand=True,
                    camera_anchor_norm=(pt.norm_pos[0], pt.norm_pos[1]),
                    is_pinch_confirmed=False,
                )
                if calibrator.current_point != pt:
                    break

        assert calibrator.is_finished is True
        res = calibrator.compute_results()
        assert res.points_total == 9
        assert res.points_reachable == 9
        assert res.reachability_ratio == 1.0
        assert res.calibration_version == CALIBRATION_SCHEMA_VERSION
        assert res.recommended_scale_x > 0
        assert res.recommended_scale_y > 0


class TestMultiAttemptAcquisitionProtocol:
    """Verify that multi-attempt acquisition mode decouples misses from immediate trial termination."""

    def test_one_shot_mode_terminates_on_first_miss(self):
        # Default mode: multi_attempt_enabled=False
        runner = InteractionTaskRunner(
            task_mode="TARGET_ACQUISITION",
            screen_size=(1920, 1080),
            random_seed=42,
            multi_attempt_enabled=False,
        )

        # Initialize trial and debounce arming
        runner.step(timestamp_s=1.0, cursor_pos=(960, 540), has_hand=True, gesture_name="NONE", action_dispatched=False)
        assert runner.current_trial is not None
        trial_id = runner.current_trial.trial_id
        tx, ty = runner.current_trial.target_pos

        # Step past 0.15s arming debounce
        runner.step(timestamp_s=1.20, cursor_pos=(960, 540), has_hand=True, gesture_name="NONE", action_dispatched=False)

        # Off-target click (e.g. 200px away)
        off_x, off_y = tx + 200, ty + 200
        runner.step(
            timestamp_s=1.25,
            cursor_pos=(off_x, off_y),
            has_hand=True,
            gesture_name="PINCH_CLICK",
            action_dispatched=True,
        )

        # In one-shot mode, trial must terminate immediately on miss
        assert (runner.current_trial is None) or (runner.current_trial.trial_id != trial_id)
        spec = runner.trials[0]
        assert spec.outcome == "MISS"
        assert spec.attempts_count == 1
        assert spec.eventual_success is False

    def test_multi_attempt_mode_retains_trial_until_success_or_timeout(self):
        # Multi-attempt recovery mode: multi_attempt_enabled=True
        runner = InteractionTaskRunner(
            task_mode="TARGET_ACQUISITION",
            screen_size=(1920, 1080),
            random_seed=42,
            multi_attempt_enabled=True,
        )

        # Initialize trial and debounce arming
        runner.step(timestamp_s=1.0, cursor_pos=(960, 540), has_hand=True, gesture_name="NONE", action_dispatched=False)
        assert runner.current_trial is not None
        trial_id = runner.current_trial.trial_id
        tx, ty = runner.current_trial.target_pos

        # Step past 0.15s arming debounce
        runner.step(timestamp_s=1.20, cursor_pos=(960, 540), has_hand=True, gesture_name="NONE", action_dispatched=False)

        # Attempt 1: Off-target click (miss)
        runner.step(
            timestamp_s=1.25,
            cursor_pos=(tx + 150, ty + 150),
            has_hand=True,
            gesture_name="PINCH_CLICK",
            action_dispatched=True,
        )

        # Trial must STILL BE ACTIVE!
        assert runner.current_trial is not None
        assert runner.current_trial.trial_id == trial_id
        assert runner.current_trial.attempts_count == 1
        assert runner.current_trial.first_attempt_outcome == "MISS"

        # Transit to target -> entry recorded
        runner.step(
            timestamp_s=1.50,
            cursor_pos=(tx, ty),
            has_hand=True,
            gesture_name="NONE",
            action_dispatched=False,
        )
        assert runner.current_trial.target_entries_count >= 1

        # Attempt 2: On-target click (success)
        runner.step(
            timestamp_s=1.80,
            cursor_pos=(tx, ty),
            has_hand=True,
            gesture_name="PINCH_CLICK",
            action_dispatched=True,
        )

        # Trial should now successfully terminate
        assert (runner.current_trial is None) or (runner.current_trial.trial_id != trial_id)
        spec = runner.trials[0]
        assert spec.outcome == "SUCCESS"
        assert spec.attempts_count == 2
        assert spec.first_attempt_outcome == "MISS"
        assert spec.eventual_success is True
        assert spec.target_entries_count >= 1
