"""Unit and functional tests for ablation presets: baseline_raw and m2_default."""

from __future__ import annotations

import pytest

from aircontrol.control.backend import MouseButton
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.types import (
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
)
from aircontrol.gestures.pinch import PinchDetector, PinchEvent


def create_hand_with_distance(
    anchor_mcp: tuple[float, float] = (0.5, 0.5),
    thumb_tip: tuple[float, float] = (0.5, 0.5),
    index_tip: tuple[float, float] = (0.5, 0.5),
) -> HandLandmarks:
    """Helper creating hand landmarks with distinct MCP vs TIP anchors and pinch positions."""
    lms = [LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.5, y=0.5, z=0.0) for i in range(21)]
    lms[0] = LandmarkPoint(index=0, name="WRIST", x=0.5, y=0.8, z=0.0)
    lms[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=thumb_tip[0], y=thumb_tip[1], z=0.0)
    lms[5] = LandmarkPoint(index=5, name="INDEX_FINGER_MCP", x=anchor_mcp[0], y=anchor_mcp[1], z=0.0)
    lms[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=index_tip[0], y=index_tip[1], z=0.0)
    lms[9] = LandmarkPoint(index=9, name="MIDDLE_FINGER_MCP", x=0.5, y=0.5, z=0.0)
    return HandLandmarks(handedness="Right", score=0.99, landmarks=lms)


class TestPresetConfiguration:
    """Validates preset parameter configurations and isolation."""

    def test_preset_baseline_raw_configuration(self):
        cfg = AppConfig().apply_preset("baseline_raw")
        assert cfg.preset == "baseline_raw"
        assert cfg.mapping.anchor == "INDEX_TIP"
        assert not cfg.gesture.latch_enabled
        assert not cfg.gesture.hysteresis_enabled
        assert not cfg.gesture.rearm_enabled
        assert cfg.gesture.press_threshold == 0.28
        assert cfg.gesture.release_threshold == 0.28
        assert cfg.filters.beta == 0.0

    def test_preset_m2_default_configuration(self):
        cfg = AppConfig().apply_preset("m2_default")
        assert cfg.preset == "m2_default"
        assert cfg.mapping.anchor == "INDEX_MCP"
        assert cfg.gesture.latch_enabled
        assert cfg.gesture.hysteresis_enabled
        assert cfg.gesture.rearm_enabled
        assert cfg.gesture.press_threshold == 0.28
        assert cfg.gesture.release_threshold == 0.38


class TestPresetBehavioralAblation:
    """Validates runtime behavior differences between baseline_raw and m2_default."""

    def test_baseline_raw_immediate_release_without_hysteresis(self):
        """In baseline_raw (single threshold 0.28), dist=0.33 immediately triggers PINCH_UP without reaching 0.38."""
        detector = PinchDetector(
            press_threshold=0.28,
            release_threshold=0.28,
            hysteresis_enabled=False,
            rearm_enabled=False,
        )

        # 1. Closed pinch (dy = 0.02 -> norm_dist ~ 0.067 < 0.28) -> PINCH_DOWN
        hand_closed = create_hand_with_distance(thumb_tip=(0.50, 0.50), index_tip=(0.50, 0.52))
        evt, dist = detector.update(hand_closed)
        assert evt == PinchEvent.PINCH_DOWN

        # 2. Slight opening to dy = 0.10 (norm_dist ~ 0.333 > 0.28 single threshold) -> Immediate PINCH_UP!
        hand_slight_open = create_hand_with_distance(thumb_tip=(0.50, 0.50), index_tip=(0.50, 0.60))
        evt, dist = detector.update(hand_slight_open)
        assert dist > 0.28
        assert evt == PinchEvent.PINCH_UP

    def test_m2_default_preserves_hold_in_hysteresis_band(self):
        """In m2_default (press 0.28, release 0.38), dist=0.33 stays PINCH_HOLD."""
        detector = PinchDetector(
            press_threshold=0.28,
            release_threshold=0.38,
            hysteresis_enabled=True,
            rearm_enabled=True,
        )

        # 1. Closed pinch -> PINCH_DOWN
        hand_closed = create_hand_with_distance(thumb_tip=(0.50, 0.50), index_tip=(0.50, 0.52))
        evt, dist = detector.update(hand_closed)
        assert evt == PinchEvent.PINCH_DOWN

        # 2. In hysteresis band (dy = 0.10 -> norm_dist ~ 0.333) -> Stays PINCH_HOLD
        hand_mid = create_hand_with_distance(thumb_tip=(0.50, 0.50), index_tip=(0.50, 0.60))
        evt, dist = detector.update(hand_mid)
        assert 0.28 < dist < 0.38
        assert evt == PinchEvent.PINCH_HOLD

    def test_baseline_raw_no_rearm_allows_immediate_repress(self):
        """In baseline_raw with rearm_enabled=False, pressing again immediately generates PINCH_DOWN."""
        detector = PinchDetector(
            press_threshold=0.28,
            release_threshold=0.28,
            hysteresis_enabled=False,
            rearm_enabled=False,
        )
        hand_closed = create_hand_with_distance(thumb_tip=(0.50, 0.50), index_tip=(0.50, 0.52))
        hand_open = create_hand_with_distance(thumb_tip=(0.50, 0.50), index_tip=(0.50, 0.65))

        # Down
        evt, _ = detector.update(hand_closed)
        assert evt == PinchEvent.PINCH_DOWN
        # Up
        evt, _ = detector.update(hand_open)
        assert evt == PinchEvent.PINCH_UP
        # Down again without reaching full rearm threshold
        evt, _ = detector.update(hand_closed)
        assert evt == PinchEvent.PINCH_DOWN

    def test_baseline_raw_anchor_uses_index_tip(self):
        """In baseline_raw, CoordinateMapper maps from INDEX_TIP instead of INDEX_MCP."""
        mapper_raw = CoordinateMapper(anchor="INDEX_TIP", active_margin_x=0.0, active_margin_y=0.0)
        mapper_m2 = CoordinateMapper(anchor="INDEX_MCP", active_margin_x=0.0, active_margin_y=0.0)

        # MCP is at (0.5, 0.5), TIP is at (0.8, 0.2)
        hand = create_hand_with_distance(anchor_mcp=(0.5, 0.5), index_tip=(0.8, 0.2))

        pt_raw = mapper_raw.get_anchor_point(hand)
        pt_m2 = mapper_m2.get_anchor_point(hand)

        assert (pt_raw.x, pt_raw.y) == (0.8, 0.2)
        assert (pt_m2.x, pt_m2.y) == (0.5, 0.5)
