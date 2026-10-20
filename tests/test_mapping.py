"""Unit tests for camera-to-screen coordinate mapping and active region scaling."""

import pytest
import numpy as np
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.core.types import HandLandmarks, LandmarkPoint, LANDMARK_NAMES


def create_mock_hand(
    anchor_x: float = 0.5,
    anchor_y: float = 0.5,
    wrist_x: float = 0.5,
    wrist_y: float = 0.8,
    index_tip_x: float = 0.5,
    index_tip_y: float = 0.3,
) -> HandLandmarks:
    """Helper creating a 21-landmark mock hand with customizable key points."""
    landmarks = [
        LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=anchor_x, y=anchor_y, z=0.0)
        for i in range(21)
    ]
    # Set specific points
    landmarks[0] = LandmarkPoint(index=0, name="WRIST", x=wrist_x, y=wrist_y, z=0.0)
    landmarks[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=0.45, y=0.35, z=0.0)
    landmarks[5] = LandmarkPoint(index=5, name="INDEX_FINGER_MCP", x=anchor_x, y=anchor_y, z=0.0)
    landmarks[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=index_tip_x, y=index_tip_y, z=0.0)
    landmarks[9] = LandmarkPoint(index=9, name="MIDDLE_FINGER_MCP", x=anchor_x, y=anchor_y + 0.05, z=0.0)
    landmarks[17] = LandmarkPoint(index=17, name="PINKY_MCP", x=0.6, y=anchor_y + 0.1, z=0.0)

    return HandLandmarks(
        handedness="Right",
        score=0.95,
        landmarks=landmarks,
    )


def test_default_coordinate_mapping():
    mapper = CoordinateMapper(
        screen_size=(1920, 1080),
        anchor="INDEX_MCP",
        active_margin_x=0.15,
        active_margin_y=0.15,
        mirror_x=True,
        mirror_y=False,
    )

    # Center hand: (0.5, 0.5)
    hand_center = create_mock_hand(anchor_x=0.5, anchor_y=0.5)
    sx, sy = mapper.map_to_screen(hand_center)

    # In center of active region, should map to center of screen
    expected_x = round(0.5 * 1919)
    expected_y = round(0.5 * 1079)
    assert abs(sx - expected_x) <= 1
    assert abs(sy - expected_y) <= 1


def test_coordinate_mirroring():
    mapper = CoordinateMapper(
        screen_size=(1920, 1080),
        anchor="INDEX_MCP",
        active_margin_x=0.15,
        active_margin_y=0.15,
        mirror_x=True,
        mirror_y=False,
    )

    # Hand at camera x = 0.15 (left side of camera image).
    # Since mirror_x is True, 1.0 - 0.15 = 0.85 -> maps to rightmost screen edge (1919)
    hand_left = create_mock_hand(anchor_x=0.15, anchor_y=0.5)
    sx_left, _ = mapper.map_to_screen(hand_left)
    assert sx_left == 1919

    # Hand at camera x = 0.85 (right side of camera image).
    # Since mirror_x is True, 1.0 - 0.85 = 0.15 -> maps to leftmost screen edge (0)
    hand_right = create_mock_hand(anchor_x=0.85, anchor_y=0.5)
    sx_right, _ = mapper.map_to_screen(hand_right)
    assert sx_right == 0


def test_active_region_boundary_clamping():
    mapper = CoordinateMapper(
        screen_size=(1920, 1080),
        anchor="INDEX_MCP",
        active_margin_x=0.15,
        active_margin_y=0.15,
        mirror_x=True,
        mirror_y=False,
    )

    # Way outside active margin (camera x=0.01, y=0.01)
    hand_extreme_top_left = create_mock_hand(anchor_x=0.01, anchor_y=0.01)
    sx, sy = mapper.map_to_screen(hand_extreme_top_left)
    assert sx == 1919  # clamped max
    assert sy == 0     # clamped min

    # Way outside active margin at bottom right (camera x=0.99, y=0.99)
    hand_extreme_bottom_right = create_mock_hand(anchor_x=0.99, anchor_y=0.99)
    sx, sy = mapper.map_to_screen(hand_extreme_bottom_right)
    assert sx == 0     # clamped min
    assert sy == 1079  # clamped max


def test_anchor_point_selection():
    hand = create_mock_hand(
        anchor_x=0.5,
        anchor_y=0.5,
        wrist_x=0.2,
        wrist_y=0.8,
        index_tip_x=0.4,
        index_tip_y=0.2,
    )

    mapper_mcp = CoordinateMapper(anchor="INDEX_MCP")
    pt_mcp = mapper_mcp.get_anchor_point(hand)
    assert pt_mcp.x == 0.5
    assert pt_mcp.y == 0.5

    mapper_tip = CoordinateMapper(anchor="INDEX_TIP")
    pt_tip = mapper_tip.get_anchor_point(hand)
    assert pt_tip.x == 0.4
    assert pt_tip.y == 0.2

    mapper_wrist = CoordinateMapper(anchor="WRIST")
    pt_wrist = mapper_wrist.get_anchor_point(hand)
    assert pt_wrist.x == 0.2
    assert pt_wrist.y == 0.8

    mapper_palm = CoordinateMapper(anchor="PALM_CENTROID")
    pt_palm = mapper_palm.get_anchor_point(hand)
    assert 0.0 < pt_palm.x < 1.0
    assert 0.0 < pt_palm.y < 1.0


def test_update_screen_size():
    mapper = CoordinateMapper(screen_size=(1920, 1080), active_margin_x=0.15, active_margin_y=0.15)
    mapper.update_screen_size(2560, 1440)
    assert mapper.screen_width == 2560
    assert mapper.screen_height == 1440

    hand_center = create_mock_hand(anchor_x=0.5, anchor_y=0.5)
    sx, sy = mapper.map_to_screen(hand_center)
    assert abs(sx - round(0.5 * 2559)) <= 1
    assert abs(sy - round(0.5 * 1439)) <= 1
