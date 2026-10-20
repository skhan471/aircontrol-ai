"""Unit tests for PinchDetector hysteresis and ScrollDetector gesture tracking."""

import pytest
import numpy as np
from aircontrol.core.types import HandLandmarks, LandmarkPoint, LANDMARK_NAMES
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.gestures.scroll import ScrollDetector, ScrollDirection, ScrollEvent


def create_hand_for_pinch(
    thumb_tip: tuple[float, float],
    index_tip: tuple[float, float],
    wrist: tuple[float, float] = (0.5, 0.8),
    middle_mcp: tuple[float, float] = (0.5, 0.5),  # Palm scale = 0.3
) -> HandLandmarks:
    """Helper creating hand with precise thumb and index tip coordinates."""
    landmarks = [LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.5, y=0.5, z=0.0) for i in range(21)]
    landmarks[0] = LandmarkPoint(index=0, name="WRIST", x=wrist[0], y=wrist[1], z=0.0)
    landmarks[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=thumb_tip[0], y=thumb_tip[1], z=0.0)
    landmarks[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=index_tip[0], y=index_tip[1], z=0.0)
    landmarks[9] = LandmarkPoint(index=9, name="MIDDLE_FINGER_MCP", x=middle_mcp[0], y=middle_mcp[1], z=0.0)

    return HandLandmarks(
        handedness="Right",
        score=0.98,
        landmarks=landmarks,
    )


def create_hand_for_scroll(
    index_tip_y: float = 0.3,
    middle_tip_y: float = 0.3,
    index_pip_y: float = 0.45,
    middle_pip_y: float = 0.45,
    finger_spread: float = 0.04,
) -> HandLandmarks:
    """Helper creating hand with two fingers extended for scrolling."""
    landmarks = [LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.5, y=0.5, z=0.0) for i in range(21)]
    # Wrist and middle MCP to give palm scale ~0.3
    landmarks[0] = LandmarkPoint(index=0, name="WRIST", x=0.5, y=0.8, z=0.0)
    landmarks[9] = LandmarkPoint(index=9, name="MIDDLE_FINGER_MCP", x=0.5, y=0.5, z=0.0)

    # Index finger
    landmarks[6] = LandmarkPoint(index=6, name="INDEX_FINGER_PIP", x=0.48, y=index_pip_y, z=0.0)
    landmarks[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=0.48, y=index_tip_y, z=0.0)

    # Middle finger
    landmarks[10] = LandmarkPoint(index=10, name="MIDDLE_FINGER_PIP", x=0.48 + finger_spread, y=middle_pip_y, z=0.0)
    landmarks[12] = LandmarkPoint(index=12, name="MIDDLE_FINGER_TIP", x=0.48 + finger_spread, y=middle_tip_y, z=0.0)

    return HandLandmarks(
        handedness="Right",
        score=0.98,
        landmarks=landmarks,
    )


# --- PinchDetector Tests ---

def test_pinch_detector_threshold_validation():
    with pytest.raises(ValueError):
        PinchDetector(press_threshold=0.35, release_threshold=0.30)


def test_pinch_lifecycle_and_hysteresis():
    # Palm scale = 0.3.
    # press_threshold = 0.28 (raw dist = 0.28 * 0.3 = 0.084)
    # release_threshold = 0.38 (raw dist = 0.38 * 0.3 = 0.114)
    detector = PinchDetector(press_threshold=0.28, release_threshold=0.38)
    assert detector.is_rearmed is True
    assert detector.is_pressed is False

    # 1. Open hand: raw dist = 0.15 -> norm_dist = 0.50 (> 0.38)
    hand_open = create_hand_for_pinch(thumb_tip=(0.40, 0.40), index_tip=(0.55, 0.40))
    evt, d = detector.update(hand_open)
    assert evt == PinchEvent.NONE
    assert detector.is_pressed is False
    assert detector.is_rearmed is True
    assert d > 0.40

    # 2. Pinch down: raw dist = 0.05 -> norm_dist = 0.167 (<= 0.28)
    hand_pinched = create_hand_for_pinch(thumb_tip=(0.48, 0.40), index_tip=(0.53, 0.40))
    evt, d = detector.update(hand_pinched)
    assert evt == PinchEvent.PINCH_DOWN
    assert detector.is_pressed is True
    assert detector.is_rearmed is False

    # 3. Pinch hold: fingers still close
    evt, d = detector.update(hand_pinched)
    assert evt == PinchEvent.PINCH_HOLD
    assert detector.is_pressed is True

    # 4. Partial opening into hysteresis deadband: norm_dist ~ 0.311 (between 0.28 and 0.38)
    hand_deadband = create_hand_for_pinch(thumb_tip=(0.465, 0.40), index_tip=(0.535, 0.40))
    evt, d = detector.update(hand_deadband)
    # Still held because release_threshold is 0.38!
    assert evt == PinchEvent.PINCH_HOLD
    assert detector.is_pressed is True

    # 5. Full release: raw dist = 0.15 -> norm_dist = 0.50 (> 0.38)
    evt, d = detector.update(hand_open)
    assert evt == PinchEvent.PINCH_UP
    assert detector.is_pressed is False
    assert detector.is_rearmed is True

    # 6. Neutral open state after release
    evt, d = detector.update(hand_open)
    assert evt == PinchEvent.NONE


def test_pinch_rearming_prevents_chattering():
    detector = PinchDetector(press_threshold=0.28, release_threshold=0.38)

    # Trigger pinch
    hand_pinch = create_hand_for_pinch(thumb_tip=(0.48, 0.40), index_tip=(0.53, 0.40))
    detector.update(hand_pinch)
    assert detector.is_pressed is True

    # Release by barely crossing release threshold (0.39)
    # raw_dist = 0.39 * 0.3 = 0.117
    hand_just_released = create_hand_for_pinch(thumb_tip=(0.44, 0.40), index_tip=(0.56, 0.40))
    evt, _ = detector.update(hand_just_released)
    assert evt == PinchEvent.PINCH_UP
    assert detector.is_rearmed is True

    # Immediately move into deadband: norm_dist = 0.32
    hand_deadband = create_hand_for_pinch(thumb_tip=(0.45, 0.40), index_tip=(0.55, 0.40))
    evt, _ = detector.update(hand_deadband)
    # Must NOT re-trigger click in deadband
    assert evt == PinchEvent.NONE
    assert detector.is_pressed is False


def test_pinch_tracking_loss_triggers_up():
    detector = PinchDetector(press_threshold=0.28, release_threshold=0.38)
    hand_pinch = create_hand_for_pinch(thumb_tip=(0.48, 0.40), index_tip=(0.53, 0.40))
    detector.update(hand_pinch)
    assert detector.is_pressed is True

    # Tracking lost (hand is None)
    evt, _ = detector.update(None)
    assert evt == PinchEvent.PINCH_UP
    assert detector.is_pressed is False


# --- ScrollDetector Tests ---

def test_scroll_pose_detection():
    detector = ScrollDetector(scroll_threshold=0.02, max_finger_spread=0.35)

    # Valid 2-finger extended pose
    hand_scroll = create_hand_for_scroll(index_tip_y=0.3, middle_tip_y=0.3, index_pip_y=0.45, middle_pip_y=0.45)
    assert detector.is_scroll_pose(hand_scroll) is True

    # Invalid pose: curled index finger (tip below PIP)
    hand_curled = create_hand_for_scroll(index_tip_y=0.5, middle_tip_y=0.3, index_pip_y=0.45, middle_pip_y=0.45)
    assert detector.is_scroll_pose(hand_curled) is False

    # Invalid pose: fingers spread too far apart
    hand_spread = create_hand_for_scroll(finger_spread=0.25)
    assert detector.is_scroll_pose(hand_spread) is False


def test_scroll_motion_up_and_down():
    detector = ScrollDetector(scroll_threshold=0.02)

    # Initial frame sets baseline (tips at 0.35, pips at 0.55)
    hand_frame1 = create_hand_for_scroll(index_tip_y=0.35, middle_tip_y=0.35, index_pip_y=0.55, middle_pip_y=0.55)
    evt1 = detector.update(hand_frame1)
    assert evt1.has_scroll is False

    # Moving hand UP (Y coordinate decreases in image space: 0.35 -> 0.28, pips move to 0.48)
    hand_frame2 = create_hand_for_scroll(index_tip_y=0.28, middle_tip_y=0.28, index_pip_y=0.48, middle_pip_y=0.48)
    evt2 = detector.update(hand_frame2)
    assert evt2.has_scroll is True
    assert evt2.direction == ScrollDirection.UP
    assert evt2.dy > 0

    # Moving hand DOWN (Y coordinate increases: 0.28 -> 0.36, pips move to 0.56)
    hand_frame3 = create_hand_for_scroll(index_tip_y=0.36, middle_tip_y=0.36, index_pip_y=0.56, middle_pip_y=0.56)
    evt3 = detector.update(hand_frame3)
    assert evt3.has_scroll is True
    assert evt3.direction == ScrollDirection.DOWN
    assert evt3.dy < 0

    # Tracking lost clears state
    evt_none = detector.update(None)
    assert evt_none.has_scroll is False
