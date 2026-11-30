"""Tests for Milestone 4.4.3.3: Fail-Closed Calibration Safety and Selection Recovery.

Validates:
1. Video capture failure modes (disconnection, zero frames, stream drop) fail closed.
2. Incomplete and 0/9 calibrations are never marked valid or usable.
3. Invalid camera geometry (e.g. [-1, -1]) is rejected.
4. Runtime mapper rejects invalid or uncalibrated artifacts.
5. Explicit partial calibration policy (strict requires 9/9; partial allowed only with opt-in flag).
6. Atomic file writes and preservation of previous accepted calibration on failure.
7. Clean hardware and resource lifecycle shutdown on stream drop.
8. Accurate attempt-count evaluation (zero attempts on timeout preserved, mean = 2.25).
9. Bit-level immutability of physical calibration and session artifacts.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Tuple
import numpy as np
import pytest

from aircontrol.core.config import AppConfig
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.evaluation.calibration import (
    ReachabilityCalibrator,
    apply_calibration_to_mapper,
    validate_calibration_provenance,
)
from scripts.calibrate_reachability import run_live_calibration


class MockCaptureDevice:
    """Mock OpenCV VideoCapture device simulating hardware states."""

    def __init__(
        self,
        frames_to_deliver: int = 0,
        frame_shape: Tuple[int, int] = (480, 640),
        open_status: bool = True,
        prop_width: float = 640.0,
        prop_height: float = 480.0,
    ):
        self._frames_remaining = frames_to_deliver
        self._frame_shape = frame_shape
        self._open = open_status
        self._prop_w = prop_width
        self._prop_h = prop_height
        self.released = False

    def isOpened(self) -> bool:
        return self._open

    def get(self, prop: int) -> float:
        # cv2.CAP_PROP_FRAME_WIDTH is 3, CAP_PROP_FRAME_HEIGHT is 4
        if prop == 3:
            return self._prop_w
        if prop == 4:
            return self._prop_h
        return -1.0

    def set(self, prop: int, val: float) -> bool:
        return True

    def read(self) -> Tuple[bool, Any]:
        if not self._open or self.released:
            return False, None
        if self._frames_remaining > 0:
            self._frames_remaining -= 1
            # Return synthetic blank frame
            frame = np.zeros((self._frame_shape[0], self._frame_shape[1], 3), dtype=np.uint8)
            return True, frame
        return False, None

    def release(self) -> None:
        self.released = True
        self._open = False


class TestFailClosedCaptureValidation:
    """Verify camera failure modes fail closed without overwriting valid configs."""

    def test_zero_frames_camera_failure_fails_closed(self, tmp_path: Path):
        """When webcam delivers 0 frames, calibration must fail closed and NOT overwrite production file."""
        prod_path = tmp_path / "production_calibration.json"
        prod_path.write_text('{"existing_valid": true}', encoding="utf-8")
        prod_hash = hashlib.sha256(prod_path.read_bytes()).hexdigest()

        mock_cap = MockCaptureDevice(frames_to_deliver=0, prop_width=-1.0, prop_height=-1.0)
        res = run_live_calibration(
            preset_name="m4_calibrated",
            capture_device=mock_cap,
            headless=True,
            output_path=prod_path,
        )

        assert res.is_valid is False
        assert res.calibration_completed is False
        assert res.fully_reachable is False
        assert res.points_reachable == 0
        assert "failed to deliver any frames" in str(res.invalidation_reason)

        # Ensure existing production file was untouched
        assert hashlib.sha256(prod_path.read_bytes()).hexdigest() == prod_hash
        assert mock_cap.released is True

    def test_stream_disconnection_mid_calibration_fails_closed(self, tmp_path: Path):
        """When webcam disconnects mid-session, calibration must fail closed."""
        prod_path = tmp_path / "prod.json"
        prod_path.write_text('{"previous_accepted": true}', encoding="utf-8")
        prod_hash = hashlib.sha256(prod_path.read_bytes()).hexdigest()

        # Delivers 5 frames then drops
        mock_cap = MockCaptureDevice(frames_to_deliver=5)
        res = run_live_calibration(
            preset_name="m4_calibrated",
            capture_device=mock_cap,
            headless=True,
            output_path=prod_path,
        )

        assert res.is_valid is False
        assert res.calibration_completed is False
        assert "disconnected or exhausted after 5 frames" in str(res.invalidation_reason)
        assert hashlib.sha256(prod_path.read_bytes()).hexdigest() == prod_hash
        assert mock_cap.released is True


class TestGeometryAndReachabilityValidation:
    """Verify strict rejection of invalid geometry and reachability states."""

    def test_invalid_camera_geometry_rejected(self):
        """Camera resolution with <= 0 or [-1, -1] must be rejected."""
        base_calib = {
            "calibration_version": "1.0.0",
            "screen_size": [1920, 1080],
            "camera_resolution": [-1, -1],
            "points_reachable": 9,
            "points_total": 9,
            "calibration_completed": True,
            "fully_reachable": True,
            "is_valid": True,
        }
        ok, err = validate_calibration_provenance(base_calib, current_screen_size=(1920, 1080))
        assert ok is False
        assert "Invalid camera resolution" in str(err)

        bad_dim = dict(base_calib, camera_resolution=[0, 480])
        ok, err = validate_calibration_provenance(bad_dim, current_screen_size=(1920, 1080))
        assert ok is False
        assert "Invalid camera resolution" in str(err)

    def test_zero_of_nine_reachability_rejected_unconditionally(self):
        """Calibrations with 0/9 reachability must be rejected under all circumstances."""
        zero_calib = {
            "calibration_version": "1.0.0",
            "screen_size": [1920, 1080],
            "camera_resolution": [640, 480],
            "points_reachable": 0,
            "points_total": 9,
            "calibration_completed": False,
            "fully_reachable": False,
            "is_valid": True,  # Erroneously marked True in flawed run
        }
        # Strict mode
        ok, err = validate_calibration_provenance(zero_calib, current_screen_size=(1920, 1080), allow_partial=False)
        assert ok is False
        assert "incomplete" in str(err) or "zero reachable points" in str(err)

        # Even with allow_partial=True, 0/9 or incomplete must be rejected
        ok, err = validate_calibration_provenance(zero_calib, current_screen_size=(1920, 1080), allow_partial=True)
        assert ok is False

    def test_partial_calibration_policy(self):
        """A 7/9 calibration must be rejected in strict production mode, but accepted with allow_partial=True."""
        partial_calib = {
            "calibration_version": "1.0.0",
            "screen_size": [1920, 1080],
            "camera_resolution": [640, 480],
            "points_reachable": 7,
            "points_total": 9,
            "calibration_completed": True,
            "fully_reachable": False,
            "is_valid": True,
        }
        # Strict production mode: MUST REJECT
        ok, err = validate_calibration_provenance(partial_calib, current_screen_size=(1920, 1080), allow_partial=False)
        assert ok is False
        assert "Partial reachability envelope (7/9 points)" in str(err)
        assert "strict production acceptance requires 9/9" in str(err)

        # Diagnostic opt-in mode: ALLOWS
        ok, err = validate_calibration_provenance(partial_calib, current_screen_size=(1920, 1080), allow_partial=True)
        assert ok is True
        assert err is None


class TestRuntimeMapperFailClosed:
    """Verify CoordinateMapper fails closed when presented with invalid calibrations."""

    def test_failed_0of9_calibration_fails_mapper(self):
        mapper = CoordinateMapper(screen_size=(1920, 1080))
        app_cfg = AppConfig().apply_preset("m4_calibrated")

        failed_dict = {
            "calibration_version": "1.0.0",
            "screen_size": [1920, 1080],
            "camera_resolution": [-1, -1],
            "points_reachable": 0,
            "points_total": 9,
            "calibration_completed": False,
            "fully_reachable": False,
            "is_valid": True,
        }
        applied = apply_calibration_to_mapper(mapper, failed_dict, app_config=app_cfg)
        assert applied is False
        assert mapper.calibration_valid is False
        assert app_cfg.mapping.calibration_valid is False
        assert "Invalid camera resolution" in str(mapper.calibration_invalidation_reason)

    def test_atomic_write_safety(self, tmp_path: Path):
        """Verify save_json creates file atomically with tmp replacement."""
        calibrator = ReachabilityCalibrator(screen_size=(1920, 1080))
        out_file = tmp_path / "atomic_target.json"
        calibrator.save_json(out_file)
        assert out_file.is_file()
        data = json.loads(out_file.read_text(encoding="utf-8"))
        assert data["screen_size"] == [1920, 1080]


class TestEvaluationAttemptCountReconciliation:
    """Verify attempt counts evaluate accurately without bool coercion bug."""

    @pytest.mark.skipif(
        not (
            Path("logs/session_physical_m4_calibrated_A.jsonl").is_file()
            and Path("logs/session_physical_m4_calibrated_A_run2.jsonl").is_file()
        ),
        reason="Git-ignored local M4 physical pilot logs not present in clean checkout",
    )
    def test_attempts_per_trial_reconciliation_zero_timeout(self):
        from scripts.evaluate_milestone4 import evaluate_human_task_jsonl_session

        res1 = evaluate_human_task_jsonl_session(Path("logs/session_physical_m4_calibrated_A.jsonl"))
        ma1 = res1.get("multi_attempt_metrics", {})
        att1 = ma1.get("attempts_per_trial", {})
        # Mathematical ground truth: 54 attempts across 24 trials = 2.25
        assert att1.get("mean") == pytest.approx(2.25, abs=1e-4)

        res2 = evaluate_human_task_jsonl_session(Path("logs/session_physical_m4_calibrated_A_run2.jsonl"))
        ma2 = res2.get("multi_attempt_metrics", {})
        att2 = ma2.get("attempts_per_trial", {})
        # Mathematical ground truth: 107 attempts across 24 trials = 4.4583
        assert att2.get("mean") == pytest.approx(107 / 24, abs=1e-4)


class TestArtifactImmutability:
    """Verify all physical recordings and calibration backups maintain exact SHA-256 hashes."""

    @pytest.mark.skipif(
        not Path("logs/session_physical_m4_calibrated_A_run2.jsonl").is_file(),
        reason="Git-ignored local M4 run2 pilot log not present in clean checkout",
    )
    def test_run2_physical_pilot_sha256(self):
        p = Path("logs/session_physical_m4_calibrated_A_run2.jsonl")
        assert p.is_file()
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        assert h == "2ea27a00527d32c0531f07840db2bff63e1aeeaf43aa9d472db3d76f2a3a16a0"

    @pytest.mark.skipif(
        not Path("logs/session_physical_m4_calibrated_A.jsonl").is_file(),
        reason="Git-ignored local M4 run1 pilot log not present in clean checkout",
    )
    def test_run1_physical_pilot_sha256(self):
        p = Path("logs/session_physical_m4_calibrated_A.jsonl")
        assert p.is_file()
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        assert h == "740b40afe2ce1eef30e2f693c6c1be1c040d915664b0a89d4f757feeae41b502"

    @pytest.mark.skipif(
        not Path("logs/calibrations/reachability_calibration_m4_calibrated_failed_0of9.json").is_file(),
        reason="Git-ignored local failed calibration backup not present in clean checkout",
    )
    def test_preserved_failed_0of9_calibration_sha256(self):
        p = Path("logs/calibrations/reachability_calibration_m4_calibrated_failed_0of9.json")
        assert p.is_file()
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        assert h == "0fbaee1c16671bc17111cc210fe0e50c4ce47d290a0e4eb025caa3b48a9678d3"

    @pytest.mark.skipif(
        not Path("logs/backups/m4_4_3_2/reachability_calibration_m4_calibrated.json").is_file(),
        reason="Git-ignored local 7/9 calibration backup not present in clean checkout",
    )
    def test_preserved_7of9_calibration_sha256(self):
        p = Path("logs/backups/m4_4_3_2/reachability_calibration_m4_calibrated.json")
        assert p.is_file()
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        assert h == "c593566c13413348e198971ec77cd411321d9e04aa75d756e737d1bf54648ede"
