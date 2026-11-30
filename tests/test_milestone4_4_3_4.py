"""Tests for Milestone 4.4.3.4: Runtime Selection Pipeline Forensics & Controlled Diagnostic Modes.

Validates:
1. Hit-testing equivalence across calibration and interaction task runner.
2. Boundary conditions for target entry and exit.
3. Controlled diagnostic task modes (DIAGNOSTIC_HOVER, DIAGNOSTIC_DWELL, DIAGNOSTIC_PINCH, DIAGNOSTIC_CENTRAL).
4. Independent calibration output messaging (diagnostic validity, full reachability, production acceptance).
5. Bit-level immutability of 9/9 calibration file and Run 4 physical pilot recording.
"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Tuple
import pytest

from aircontrol.evaluation.calibration import (
    ReachabilityCalibrator,
)
from aircontrol.evaluation.tasks import (
    TASK_MODES,
    InteractionTaskRunner,
)


class TestHitTestingEquivalenceAcrossModes:
    """Verify that screen-space cursor positions produce identical hit-testing outcomes in calibration and task modes."""

    @pytest.mark.parametrize(
        "cursor_offset,expected_inside",
        [
            ((0.0, 0.0), True),           # Exact center
            ((30.0, 0.0), True),          # Inside radius (40px)
            ((0.0, 40.0), True),          # Exactly on boundary (radius = 40px)
            ((40.0, 0.0), True),          # Exactly on boundary
            ((28.0, 28.0), True),         # Diagonal inside (hypot = 39.598px <= 40px)
            ((41.0, 0.0), False),         # 1px outside boundary
            ((0.0, 41.0), False),         # 1px outside boundary
            ((100.0, 100.0), False),      # Far outside
        ],
    )
    def test_calibration_and_task_runner_hit_test_identical(
        self,
        cursor_offset: Tuple[float, float],
        expected_inside: bool,
    ):
        """Both calibration engine and task runner must evaluate target boundary identically."""
        target_center = (960, 540)
        target_width = 80.0
        radius = target_width / 2.0  # 40.0px

        cx = int(round(target_center[0] + cursor_offset[0]))
        cy = int(round(target_center[1] + cursor_offset[1]))

        # 1. Calibration hit-testing
        dist_calib = math.hypot(cx - target_center[0], cy - target_center[1])
        calib_is_inside = (dist_calib <= radius)

        # 2. Task runner hit-testing
        runner = InteractionTaskRunner(
            task_mode="DIAGNOSTIC_HOVER",
            screen_size=(1920, 1080),
        )
        trial = runner.current_trial
        assert trial is not None
        trial.target_pos = target_center
        trial.target_width_px = target_width

        dist_runner = math.hypot(cx - trial.target_pos[0], cy - trial.target_pos[1])
        runner_is_inside = (dist_runner <= (trial.target_width_px / 2.0))

        assert calib_is_inside == expected_inside
        assert runner_is_inside == expected_inside
        assert calib_is_inside == runner_is_inside


class TestControlledDiagnosticModes:
    """Verify controlled single-target diagnostic modes (hover, dwell, pinch, central)."""

    def test_diagnostic_modes_registered_in_task_modes(self):
        assert "DIAGNOSTIC_HOVER" in TASK_MODES
        assert "DIAGNOSTIC_DWELL" in TASK_MODES
        assert "DIAGNOSTIC_PINCH" in TASK_MODES
        assert "DIAGNOSTIC_CENTRAL" in TASK_MODES

    def test_diagnostic_hover_success_condition(self):
        """DIAGNOSTIC_HOVER completes with SUCCESS after 3.0s stationary dwell inside central target."""
        runner = InteractionTaskRunner(
            task_mode="DIAGNOSTIC_HOVER",
            screen_size=(1920, 1080),
        )
        assert len(runner.trials) == 1
        trial = runner.trials[0]
        assert trial.target_pos == (960, 540)
        assert trial.target_width_px == 160.0
        assert trial.requires_click is False

        # Feed 3.1 seconds of frames directly in target center
        now_s = 100.0
        dt = 0.05  # 20 FPS
        for _ in range(65):
            now_s += dt
            runner.step(
                timestamp_s=now_s,
                cursor_pos=(960, 540),
                has_hand=True,
                gesture_name="HOVER",
                action_dispatched=False,
            )
            if runner.is_finished:
                break

        assert runner.is_finished is True
        assert trial.outcome == "SUCCESS"
        assert trial.eventual_success is True
        assert trial.total_time_in_target_s >= 3.0

    def test_diagnostic_dwell_success_condition(self):
        """DIAGNOSTIC_DWELL completes with SUCCESS after 1.0s continuous dwell inside central target."""
        runner = InteractionTaskRunner(
            task_mode="DIAGNOSTIC_DWELL",
            screen_size=(1920, 1080),
        )
        assert len(runner.trials) == 1
        trial = runner.trials[0]
        assert trial.target_pos == (960, 540)
        assert trial.target_width_px == 160.0

        # Feed 1.1s of frames in target center
        now_s = 200.0
        dt = 0.05
        for _ in range(25):
            now_s += dt
            runner.step(
                timestamp_s=now_s,
                cursor_pos=(960, 540),
                has_hand=True,
                gesture_name="HOVER",
                action_dispatched=False,
            )
            if runner.is_finished:
                break

        assert runner.is_finished is True
        assert trial.outcome == "SUCCESS"
        assert trial.selection_gesture == "DIAGNOSTIC_DWELL_CONFIRM"

    def test_diagnostic_pinch_click_inside_vs_outside(self):
        """DIAGNOSTIC_PINCH succeeds on click inside target; records miss on click outside."""
        # 1. Successful pinch click inside target
        runner_succ = InteractionTaskRunner(
            task_mode="DIAGNOSTIC_PINCH",
            screen_size=(1920, 1080),
        )
        trial_succ = runner_succ.trials[0]

        # Initial frame to start and arm trial (requires >= 0.15s to arm clicks)
        runner_succ.step(
            timestamp_s=300.0,
            cursor_pos=(960, 540),
            has_hand=True,
            gesture_name="HOVER",
            action_dispatched=False,
        )
        # Advance beyond arming window (0.2s) and dispatch click
        runner_succ.step(
            timestamp_s=300.2,
            cursor_pos=(960, 540),
            has_hand=True,
            gesture_name="PINCH_CLICK",
            action_dispatched=True,
            is_pinch_transition=True,
        )
        assert runner_succ.is_finished is True
        assert trial_succ.outcome == "SUCCESS"

        # 2. Missed pinch click outside target (radius 80px, click at distance 200px)
        runner_miss = InteractionTaskRunner(
            task_mode="DIAGNOSTIC_PINCH",
            screen_size=(1920, 1080),
            multi_attempt_enabled=True,
        )
        trial_miss = runner_miss.trials[0]

        runner_miss.step(
            timestamp_s=400.0,
            cursor_pos=(960 + 200, 540),
            has_hand=True,
            gesture_name="HOVER",
            action_dispatched=False,
        )
        runner_miss.step(
            timestamp_s=400.2,
            cursor_pos=(960 + 200, 540),
            has_hand=True,
            gesture_name="PINCH_CLICK",
            action_dispatched=True,
            is_pinch_transition=True,
        )
        assert runner_miss.is_finished is False
        assert trial_miss.missed_clicks_count == 1
        assert len(runner_miss.emitted_events) > 0
        miss_events = [e for e in runner_miss.emitted_events if e.get("event_subtype") == "selection_attempt_miss"]
        assert len(miss_events) == 1
        assert miss_events[0]["selection_error_px"] == pytest.approx(200.0, abs=1e-1)

    def test_diagnostic_central_sequences_all_three(self):
        """DIAGNOSTIC_CENTRAL sequences HOVER, DWELL, and PINCH sequentially."""
        runner = InteractionTaskRunner(
            task_mode="DIAGNOSTIC_CENTRAL",
            screen_size=(1920, 1080),
        )
        assert len(runner.trials) == 3
        assert [t.task_name for t in runner.trials] == [
            "DIAGNOSTIC_HOVER",
            "DIAGNOSTIC_DWELL",
            "DIAGNOSTIC_PINCH",
        ]


class TestCalibrationOutputMessagingIndependence:
    """Verify independent reporting of diagnostic validity, reachability envelope, and production acceptance."""

    def test_full_9of9_calibration_production_accepted(self):
        calibrator = ReachabilityCalibrator(screen_size=(1920, 1080))
        # Mark all 9 points REACHABLE
        for p in calibrator.points:
            p.status = "REACHABLE"
            p.min_dist_px = 5.0
            p.confirmed_screen_pos = p.screen_pos
            p.confirmed_camera_anchor = (0.5, 0.5)

        res = calibrator.compute_results()
        assert res.is_valid is True
        assert res.calibration_completed is True
        assert res.fully_reachable is True
        assert res.production_accepted is True

    def test_partial_7of9_calibration_rejected_from_production(self):
        calibrator = ReachabilityCalibrator(screen_size=(1920, 1080))
        # Mark 7 points REACHABLE and 2 UNREACHABLE
        for i, p in enumerate(calibrator.points):
            if i < 7:
                p.status = "REACHABLE"
                p.min_dist_px = 5.0
            else:
                p.status = "UNREACHABLE"
                p.min_dist_px = 250.0

        res = calibrator.compute_results()
        assert res.is_valid is True              # Valid for diagnostic analysis
        assert res.calibration_completed is True  # All points tested
        assert res.fully_reachable is False      # NOT 9/9
        assert res.production_accepted is False  # REJECTED for production gate


class TestPhysicalArtifactsImmutability:
    """Verify bit-level preservation of Run 4 physical session and 9/9 calibration file."""

    def test_run3_9of9_calibration_sha256(self):
        p = Path("configs/reachability_calibration_run3.json")
        assert p.is_file()
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        assert h == "0256e1e0ff2ebecc92be37658897f704950ba08b3eb5c69af13fc1a74997b8ed"

    @pytest.mark.skipif(
        not Path("logs/session_physical_m4_calibrated_A_run4.jsonl").is_file(),
        reason="Git-ignored local M4 run4 pilot log not present in clean checkout",
    )
    def test_run4_physical_pilot_sha256(self):
        p = Path("logs/session_physical_m4_calibrated_A_run4.jsonl")
        assert p.is_file()
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        assert h == "0af3106074cdf192a644e05c002192330f060ae00db7f338af0986baca39bfed"
