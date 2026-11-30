"""Milestone 4.4.3.2 Physical Pilot Audit and Calibration Completion Regression Tests.

Verifies:
1. Incomplete calibration distinction (schema validity vs completion vs full reachability).
2. Never labeling a 7/9 calibration as fully reachable.
3. Target confirmation mechanisms (continuous dwell accumulation/decay, manual Space confirmation, pinch confirmation).
4. Marginal (min_dist <= 1.5*R) vs Unreachable (min_dist > 1.5*R, e.g. 660.6 px) timeout classifications.
5. Calibration parameter application to both CoordinateMapper and AppConfig before SessionRecorder startup.
6. Bit-level preservation and immutable SHA-256 hashing of physical recordings and calibration artifacts.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import pytest


from aircontrol.core.config import AppConfig
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.evaluation.calibration import (
    CALIBRATION_SCHEMA_VERSION,
    ReachabilityCalibrator,
    apply_calibration_to_mapper,
)
from aircontrol.recording.session import SessionRecorder


class TestIncompleteCalibrationDistinction:
    """Task 4: Distinguish schema validity, completion, and full reachability."""

    @pytest.mark.skipif(
        not Path("configs/reachability_calibration_m4_calibrated.json").is_file(),
        reason="Untracked local M4 7/9 pilot calibration artifact not present in clean checkout",
    )
    def test_distinguish_schema_validity_completion_and_full_reachability(self):
        calib_path = Path("configs/reachability_calibration_m4_calibrated.json")
        assert calib_path.is_file(), "Calibration file must exist"
        data = json.loads(calib_path.read_text(encoding="utf-8"))

        # 1. Schema Validity: conforms to schema version 1.0.0 and required fields
        assert data.get("calibration_version") == CALIBRATION_SCHEMA_VERSION
        assert data.get("points_total") == 9
        assert isinstance(data.get("point_results"), list)
        assert len(data["point_results"]) == 9

        # 2. Calibration Completion: all 9 points have terminal status
        terminal_statuses = {"REACHABLE", "MARGINAL", "UNREACHABLE", "SKIPPED"}
        for p in data["point_results"]:
            assert p["status"] in terminal_statuses

        # 3. Full Reachability: 7/9 reachable is NOT fully reachable
        reachable = data["points_reachable"]
        assert reachable == 7
        assert data["points_unreachable"] == 2
        assert abs(data["reachability_ratio"] - (7.0 / 9.0)) < 1e-3

        # NEVER label a 7/9 calibration as fully reachable
        is_fully_reachable = (reachable == data["points_total"])
        assert is_fully_reachable is False

    def test_reachability_calibrator_flags_incomplete_calibration(self):
        calib = ReachabilityCalibrator(
            screen_size=(1920, 1080),
            preset_name="m4_calibrated",
            dwell_confirm_s=0.2,
            timeout_per_point_s=0.5,
        )

        # Reach only points 0 to 6 (7 points), timeout points 7 and 8
        t = 1.0
        for idx in range(7):
            pt = calib.current_point
            assert pt is not None
            tx, ty = pt.screen_pos
            calib.step(
                timestamp_s=t,
                cursor_pos=(tx, ty),
                has_hand=True,
                manual_confirm=True,
            )
            t += 0.1

        # Point 7: let it time out with closest distance 1.0 px without dwelling (MARGINAL)
        pt7 = calib.current_point
        assert pt7 is not None
        tx7, ty7 = pt7.screen_pos
        calib.step(timestamp_s=t, cursor_pos=(tx7 + 1, ty7), has_hand=True)
        # Move outside target immediately (no dwell accumulation)
        t += 0.05
        calib.step(timestamp_s=t, cursor_pos=(tx7 + 200, ty7), has_hand=True)
        t += 0.6  # exceeds timeout_per_point_s (0.5s)
        calib.step(timestamp_s=t, cursor_pos=(tx7 + 200, ty7), has_hand=True)

        # Point 8: let it time out far away (UNREACHABLE)
        pt8 = calib.current_point
        assert pt8 is not None
        calib.step(timestamp_s=t, cursor_pos=(0, 0), has_hand=True)
        t += 0.6
        calib.step(timestamp_s=t, cursor_pos=(0, 0), has_hand=True)

        res = calib.compute_results()
        assert res.points_total == 9
        assert res.points_reachable == 7
        assert res.points_unreachable == 2
        assert res.calibration_completed is True
        assert res.fully_reachable is False


class TestTargetConfirmationMechanisms:
    """Tasks 5 & 8: Target confirmation and dwell accumulation/decay."""

    def test_dwell_accumulation_and_decay(self):
        calib = ReachabilityCalibrator(
            screen_size=(1920, 1080),
            preset_name="m4_calibrated",
            dwell_confirm_s=1.0,
            timeout_per_point_s=10.0,
        )
        pt = calib.current_point
        assert pt is not None
        tx, ty = pt.screen_pos

        # Step 1: inside for 0.4s
        calib.step(timestamp_s=1.0, cursor_pos=(tx, ty), has_hand=True)
        calib.step(timestamp_s=1.4, cursor_pos=(tx, ty), has_hand=True)
        assert abs(pt.dwell_accum_s - 0.4) < 1e-3
        assert pt.status == "PENDING"

        # Step 2: move outside target for 0.2s -> dwell decays by dt * 1.5 = 0.3s
        calib.step(timestamp_s=1.6, cursor_pos=(tx + 100, ty + 100), has_hand=True)
        assert abs(pt.dwell_accum_s - 0.1) < 1e-3
        assert pt.status == "PENDING"

        # Step 3: move back inside and dwell until 1.0s reached
        calib.step(timestamp_s=1.7, cursor_pos=(tx, ty), has_hand=True)
        calib.step(timestamp_s=2.7, cursor_pos=(tx, ty), has_hand=True)
        assert pt.status == "REACHABLE"
        assert pt.confirmation_method == "DWELL"

    def test_manual_space_confirmation_requires_cursor_inside(self):
        calib = ReachabilityCalibrator(screen_size=(1920, 1080), preset_name="m4_calibrated")
        pt = calib.current_point
        assert pt is not None
        tx, ty = pt.screen_pos

        # Space pressed while outside target circle (error = 80 px > 32 px radius)
        calib.step(timestamp_s=1.0, cursor_pos=(tx + 80, ty), has_hand=True, manual_confirm=True)
        assert pt.status == "PENDING"
        assert pt.confirmation_method is None

        # Space pressed while inside target circle (error = 10 px <= 32 px radius)
        calib.step(timestamp_s=1.1, cursor_pos=(tx + 10, ty), has_hand=True, manual_confirm=True)
        assert pt.status == "REACHABLE"
        assert pt.confirmation_method == "MANUAL"

    def test_pinch_confirmation_requires_cursor_inside(self):
        calib = ReachabilityCalibrator(screen_size=(1920, 1080), preset_name="m4_calibrated")
        pt = calib.current_point
        assert pt is not None
        tx, ty = pt.screen_pos

        # Pinch while outside
        calib.step(timestamp_s=1.0, cursor_pos=(tx + 150, ty), has_hand=True, is_pinch_confirmed=True)
        assert pt.status == "PENDING"

        # Pinch while inside
        calib.step(timestamp_s=1.1, cursor_pos=(tx + 5, ty), has_hand=True, is_pinch_confirmed=True)
        assert pt.status == "REACHABLE"
        assert pt.confirmation_method == "PINCH"


class TestMarginalAndUnreachableClassifications:
    """Tasks 3 & 5: Timeout classifications based on closest approach distance."""

    def test_marginal_point_with_1px_approach_but_no_confirmation(self):
        """Simulates BOTTOM_LEFT where cursor entered to 1.0 px but didn't dwell or confirm."""
        calib = ReachabilityCalibrator(
            screen_size=(1920, 1080),
            target_width_px=64.0,  # radius = 32.0 px, 1.5 * radius = 48.0 px
            timeout_per_point_s=2.0,
        )
        pt = calib.current_point
        tx, ty = pt.screen_pos

        # Rapid transient passing through target center (min_dist = 1.0 px) without dwelling
        calib.step(timestamp_s=1.0, cursor_pos=(tx + 1, ty), has_hand=True)
        # Drifts away immediately
        calib.step(timestamp_s=1.1, cursor_pos=(tx + 200, ty), has_hand=True)
        # Timeout expires at 3.1s
        calib.step(timestamp_s=3.1, cursor_pos=(tx + 200, ty), has_hand=True)

        assert pt.min_dist_px == 1.0
        assert pt.status == "MARGINAL"
        assert pt.confirmation_method is None

    def test_unreachable_point_exceeding_1_5x_radius(self):
        """Simulates BOTTOM_RIGHT where cursor could not get closer than 660.6 px."""
        calib = ReachabilityCalibrator(
            screen_size=(1920, 1080),
            target_width_px=64.0,
            timeout_per_point_s=2.0,
        )
        pt = calib.current_point
        tx, ty = pt.screen_pos

        # Closest approach is 660.6 px
        calib.step(timestamp_s=1.0, cursor_pos=(tx - 660, ty), has_hand=True)
        calib.step(timestamp_s=3.1, cursor_pos=(tx - 660, ty), has_hand=True)

        assert abs(pt.min_dist_px - 660.0) < 1.0
        assert pt.status == "UNREACHABLE"
        assert pt.confirmation_method is None


class TestCalibrationApplicationAndConfigSynchronization:
    """Tasks 6 & 8: Calibration parameter application to mapper, config, and recorder."""

    def test_apply_calibration_updates_both_mapper_and_app_config(self):
        app_cfg = AppConfig().apply_preset("m4_calibrated")
        mapper = CoordinateMapper.from_config(app_cfg.mapping, screen_size=(1920, 1080))

        calib_dict = {
            "calibration_version": "1.0.0",
            "screen_size": [1920, 1080],
            "camera_resolution": [640, 480],
            "recommended_scale_x": 1.0596,
            "recommended_scale_y": 1.0779,
            "recommended_offset_x": 0.0047,
            "recommended_offset_y": 0.0389,
            "recommended_active_margin_x": 0.1697,
            "recommended_active_margin_y": 0.1753,
            "is_valid": True,
        }

        applied = apply_calibration_to_mapper(mapper, calib_dict, app_config=app_cfg)
        assert applied is True

        # Verify mapper values
        assert abs(mapper.calibration_scale_x - 1.0596) < 1e-4
        assert abs(mapper.calibration_scale_y - 1.0779) < 1e-4
        assert abs(mapper.calibration_offset_x - 0.0047) < 1e-4
        assert abs(mapper.calibration_offset_y - 0.0389) < 1e-4
        assert abs(mapper.active_margin_x - 0.1697) < 1e-4
        assert abs(mapper.active_margin_y - 0.1753) < 1e-4
        assert mapper.calibration_valid is True

        # Verify config synchronization
        assert abs(app_cfg.mapping.calibration_scale_x - 1.0596) < 1e-4
        assert abs(app_cfg.mapping.calibration_scale_y - 1.0779) < 1e-4
        assert abs(app_cfg.mapping.calibration_offset_x - 0.0047) < 1e-4
        assert abs(app_cfg.mapping.calibration_offset_y - 0.0389) < 1e-4
        assert abs(app_cfg.mapping.active_margin_x - 0.1697) < 1e-4
        assert abs(app_cfg.mapping.active_margin_y - 0.1753) < 1e-4
        assert app_cfg.mapping.calibration_valid is True

    def test_session_recorder_serializes_calibrated_config_in_header(self, tmp_path: Path):
        app_cfg = AppConfig().apply_preset("m4_calibrated")
        mapper = CoordinateMapper.from_config(app_cfg.mapping, screen_size=(1920, 1080))

        calib_dict = {
            "calibration_version": "1.0.0",
            "screen_size": [1920, 1080],
            "camera_resolution": [640, 480],
            "recommended_scale_x": 1.15,
            "recommended_scale_y": 1.20,
            "recommended_offset_x": 0.05,
            "recommended_offset_y": 0.08,
            "recommended_active_margin_x": 0.18,
            "recommended_active_margin_y": 0.18,
            "is_valid": True,
        }

        apply_calibration_to_mapper(mapper, calib_dict, app_config=app_cfg)
        app_cfg.mapping.calibration_file = "configs/test_calib.json"

        out_jsonl = tmp_path / "test_calibrated_session.jsonl"
        recorder = SessionRecorder(config=app_cfg, file_path=out_jsonl, session_tag="test_calib")
        recorder.close()

        assert out_jsonl.is_file()
        header, _, _ = SessionRecorder.load_jsonl(out_jsonl)
        rec_mapping = header["config"]["mapping"]

        assert abs(rec_mapping["calibration_scale_x"] - 1.15) < 1e-4
        assert abs(rec_mapping["calibration_scale_y"] - 1.20) < 1e-4
        assert abs(rec_mapping["calibration_offset_x"] - 0.05) < 1e-4
        assert abs(rec_mapping["calibration_offset_y"] - 0.08) < 1e-4
        assert abs(rec_mapping["active_margin_x"] - 0.18) < 1e-4
        assert abs(rec_mapping["active_margin_y"] - 0.18) < 1e-4
        assert rec_mapping["calibration_valid"] is True
        assert rec_mapping["calibration_file"] == "configs/test_calib.json"


class TestPhysicalArtifactPreservation:
    """Task 1 & 8: Bit-level SHA-256 preservation of physical evidence."""

    EXPECTED_PHYSICAL_PILOT_SHA256 = "740b40afe2ce1eef30e2f693c6c1be1c040d915664b0a89d4f757feeae41b502"
    EXPECTED_CALIBRATION_SHA256 = "c593566c13413348e198971ec77cd411321d9e04aa75d756e737d1bf54648ede"

    @pytest.mark.skipif(
        not Path("logs/session_physical_m4_calibrated_A.jsonl").is_file(),
        reason="Git-ignored local physical pilot log not present in clean checkout",
    )
    def test_physical_pilot_session_sha256(self):
        pilot_path = Path("logs/session_physical_m4_calibrated_A.jsonl")
        assert pilot_path.is_file(), f"Physical pilot recording must exist at {pilot_path}"
        content = pilot_path.read_bytes()
        actual_hash = hashlib.sha256(content).hexdigest()
        assert actual_hash == self.EXPECTED_PHYSICAL_PILOT_SHA256, (
            f"Physical pilot hash mismatch! Expected {self.EXPECTED_PHYSICAL_PILOT_SHA256}, got {actual_hash}"
        )

    @pytest.mark.skipif(
        not Path("configs/reachability_calibration_m4_calibrated.json").is_file(),
        reason="Untracked local M4 7/9 pilot calibration artifact not present in clean checkout",
    )
    def test_calibration_artifact_sha256(self):
        calib_path = Path("configs/reachability_calibration_m4_calibrated.json")
        assert calib_path.is_file(), f"Calibration file must exist at {calib_path}"
        content = calib_path.read_bytes()
        actual_hash = hashlib.sha256(content).hexdigest()
        assert actual_hash == self.EXPECTED_CALIBRATION_SHA256, (
            f"Calibration hash mismatch! Expected {self.EXPECTED_CALIBRATION_SHA256}, got {actual_hash}"
        )
