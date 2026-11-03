import json
import math
from pathlib import Path
import pytest

from aircontrol.core.config import AppConfig
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.recording.replay import DeterministicReplayer
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.control.filter import OneEuroFilter2D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.core.types import LandmarkPacket, ControlState
from tests.test_stageA_reliability_fixes import _reconstruct_packet


def test_trial6_lookback_pullback_elimination():
    """Verify that in lifecycle_run1 Trial 6, lookback history of 0.20s eliminates the 0.25px undershoot pullback.

    Under 0.35s lookback, the dispatcher reaches back to F497 (+2.01s, 318ms earlier) when the hand was
    approaching at [1676, 848], producing a click error of 32.25px (missing R=32 by exactly 0.25px).
    Under 0.20s lookback, the search window stays within the settling phase, selecting F501 [1681, 862]
    with an error of 18.03px, converting the trial into a verified SUCCESS.
    """
    session_path = Path("logs/session_fullscreen_stageC_lifecycle_run1.jsonl")
    if not session_path.is_file():
        pytest.skip(f"Session log {session_path} not found")

    with open(session_path, "r", encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]

    frame_records = [r for r in records if r.get("type") == "frame" and 485 <= r.get("frame_id", 0) <= 503]
    target_pos = (1680, 880)
    target_radius = 32.0

    from aircontrol.evaluation.calibration import apply_calibration_to_mapper
    from scripts.evaluate_ablation import create_pipeline_for_preset

    # Replay with 0.35s lookback (original buggy setting)
    disp_35, coord_35, backend_35 = create_pipeline_for_preset("m4_calibrated", screen_size=(1920, 1080), arm_control=True)
    disp_35.pinch_lock_history_s = 0.35
    calib_path = Path("configs/reachability_calibration_run3.json")
    if calib_path.is_file():
        calib_dict = json.loads(calib_path.read_text(encoding="utf-8"))
        apply_calibration_to_mapper(disp_35.mapper, calib_dict, allow_partial=True)

    click_pos_35 = None
    for r in frame_records:
        t = r["timestamps"]["infer_end_ns"] / 1e9
        pkt = _reconstruct_packet(r)
        ae = disp_35.process_frame(pkt, timestamp_s=t)
        if ae.gesture_name == "PINCH_CLICK":
            click_pos_35 = ae.cursor_pos
            break

    assert click_pos_35 is not None, "Click was not dispatched under 0.35s lookback"
    err_35 = math.hypot(click_pos_35[0] - target_pos[0], click_pos_35[1] - target_pos[1])
    assert err_35 > target_radius, f"Expected 0.35s to miss, but err={err_35:.2f} <= {target_radius}"
    assert abs(err_35 - 32.25) < 0.5, f"Expected err ~32.25px, got {err_35:.2f}px"

    # Replay with 0.20s lookback (corrected setting)
    disp_20, coord_20, backend_20 = create_pipeline_for_preset("m4_calibrated", screen_size=(1920, 1080), arm_control=True)
    disp_20.pinch_lock_history_s = 0.20
    if calib_path.is_file():
        apply_calibration_to_mapper(disp_20.mapper, calib_dict, allow_partial=True)

    click_pos_20 = None
    for r in frame_records:
        t = r["timestamps"]["infer_end_ns"] / 1e9
        pkt = _reconstruct_packet(r)
        ae = disp_20.process_frame(pkt, timestamp_s=t)
        if ae.gesture_name == "PINCH_CLICK":
            click_pos_20 = ae.cursor_pos
            break

    assert click_pos_20 is not None, "Click was not dispatched under 0.20s lookback"
    err_20 = math.hypot(click_pos_20[0] - target_pos[0], click_pos_20[1] - target_pos[1])
    assert err_20 <= target_radius, f"Expected 0.20s to hit target, but err={err_20:.2f} > {target_radius}"
    assert abs(err_20 - 18.03) < 0.5, f"Expected err ~18.03px, got {err_20:.2f}px"


def test_bottom_row_reachability_and_calibration():
    """Verify that calibration mapper maps bottom-row camera coordinates accurately to desktop targets."""
    calib_path = Path("configs/reachability_calibration_run3.json")
    if not calib_path.is_file():
        pytest.skip(f"Calibration file {calib_path} not found")

    from aircontrol.evaluation.calibration import apply_calibration_to_mapper
    mapper = CoordinateMapper(screen_size=(1920, 1080))
    calib_dict = json.loads(calib_path.read_text(encoding="utf-8"))
    apply_calibration_to_mapper(mapper, calib_dict, allow_partial=True)

    # In lifecycle_run1, C06 was acquired at raw camera anchor:
    # F502: raw screen = [1682, 882] (dist to [1680, 880] = 2.83px)
    # Verify that mapping produces coordinates within 10px of target
    session_path = Path("logs/session_fullscreen_stageC_lifecycle_run1.jsonl")
    with open(session_path, "r", encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]

    f502 = next(r for r in records if r.get("frame_id") == 502)
    pkt502 = _reconstruct_packet(f502)
    mapped_x, mapped_y = mapper.map_to_screen(pkt502.primary_hand)
    err_f502 = math.hypot(mapped_x - 1680, mapped_y - 880)
    assert err_f502 <= 10.0, f"Mapped error {err_f502:.2f}px exceeds 10px tolerance"


def test_calibrated_preset_pinch_lock_configuration():
    """Verify that m4_calibrated preset configures 0.20s lookback history window."""
    config = AppConfig.from_preset("m4_calibrated")
    assert config.gesture.pinch_lock_enabled is True
    assert config.gesture.pinch_lock_history_s == 0.20
    assert config.gesture.pinch_lock_radius_px == 30.0
    assert config.gesture.pinch_lock_timeout_s == 0.45


def test_bottom_row_perspective_foreshortening_audit():
    """Verify empirical perspective foreshortening: bottom row hover pdist has lower baseline."""
    session_path = Path("logs/session_fullscreen_stageC_lifecycle_run1.jsonl")
    if not session_path.is_file():
        pytest.skip(f"Session log {session_path} not found")

    with open(session_path, "r", encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]

    bot_pdists = []
    mid_pdists = []
    for r in records:
        if r.get("type") == "frame" and r.get("gesture") == "HOVER":
            pdist = r.get("pinch", {}).get("distance")
            cur = r.get("cursor_screen", [0, 0])
            if pdist is not None:
                if cur[1] >= 700:
                    bot_pdists.append(pdist)
                elif 350 <= cur[1] < 700:
                    mid_pdists.append(pdist)

    assert len(bot_pdists) > 50, f"Expected >50 bottom frames, got {len(bot_pdists)}"
    mean_bot = sum(bot_pdists) / len(bot_pdists)
    mean_mid = sum(mid_pdists) / len(mid_pdists)
    # Bottom row mean pdist is depressed due to monocular downward tilt perspective
    assert mean_bot < mean_mid - 0.10, f"Expected bot ({mean_bot:.3f}) < mid ({mean_mid:.3f}) - 0.10"


def test_frozen_m3_baseline_replay_bit_identical():
    """Verify bit-identical deterministic replay for frozen M3 baseline on physical recording."""
    session_path = Path("logs/session_20261019_185033.jsonl")
    if not session_path.is_file():
        pytest.skip(f"M3 physical session log {session_path} not found")

    replayer = DeterministicReplayer(preset="m3_pinch_aware")
    result = replayer.replay_session(session_path)

    assert result.is_deterministic, f"M3 replay failed determinism: {result.divergence_reasons}"
    assert result.cursor_match_rate == 1.0, f"Cursor match rate: {result.cursor_match_rate}"
    assert result.gesture_match_rate == 1.0, f"Gesture match rate: {result.gesture_match_rate}"
