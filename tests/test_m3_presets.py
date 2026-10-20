"""Tests for Milestone 3 presets (m3_fixed, m3_one_euro, m3_pinch_aware), parameter isolation, and dispatcher safety."""

from __future__ import annotations

import pytest

from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.filter import FixedLowPassFilter2D, OneEuroFilter2D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.types import ControlState, HandLandmarks, LandmarkPacket, LandmarkPoint


def _make_dummy_packet(frame_id: int, x: float = 0.5, y: float = 0.5, ts_ns: int = 1_000_000_000) -> LandmarkPacket:
    """Create a synthetic LandmarkPacket with a single hand at the given normalized coordinates."""
    lms = [
        LandmarkPoint(index=i, name=f"LM_{i}", x=x, y=y, z=0.0, visibility=1.0, presence=1.0)
        for i in range(21)
    ]
    # Keep thumb tip (4) and index tip (8) separated to avoid pinch
    lms[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=x - 0.1, y=y, z=0.0, visibility=1.0, presence=1.0)
    lms[8] = LandmarkPoint(index=8, name="INDEX_TIP", x=x + 0.1, y=y, z=0.0, visibility=1.0, presence=1.0)
    hand = HandLandmarks(handedness="Right", score=0.99, landmarks=lms)
    import numpy as np
    dummy_img = np.zeros((480, 640, 3), dtype=np.uint8)
    return LandmarkPacket(
        frame_id=frame_id,
        t_capture_start_ns=ts_ns - 1000,
        t_capture_end_ns=ts_ns,
        t_infer_start_ns=ts_ns,
        t_infer_end_ns=ts_ns + 1000,
        image=dummy_img,
        hands=[hand],
        width=640,
        height=480,
    )


class TestPresetConfigurations:
    """Verification of preset parameter isolation and controlled comparison baselines."""

    def test_all_five_presets_exist_and_validate(self):
        presets = ["baseline_raw", "m2_default", "m3_fixed", "m3_one_euro", "m3_pinch_aware"]
        for p in presets:
            cfg = AppConfig.from_preset(p)
            assert cfg.preset == p

    def test_baseline_and_m2_presets_preserved_unchanged(self):
        m2 = AppConfig.from_preset("m2_default")
        assert m2.mapping.anchor == "INDEX_MCP"
        assert m2.gesture.latch_enabled is True
        assert m2.filters.filter_type == "none"

        raw = AppConfig.from_preset("baseline_raw")
        assert raw.mapping.anchor == "INDEX_TIP"
        assert raw.gesture.latch_enabled is False
        assert raw.filters.filter_type == "none"

    def test_m3_presets_parameter_matching(self):
        """M3 presets must maintain strictly matched non-filter parameters for controlled ablation."""
        m3_f = AppConfig.from_preset("m3_fixed")
        m3_oe = AppConfig.from_preset("m3_one_euro")
        m3_pa = AppConfig.from_preset("m3_pinch_aware")

        # Controlled non-filter parameters
        for cfg in (m3_f, m3_oe, m3_pa):
            assert cfg.mapping.anchor == "INDEX_MCP"
            assert cfg.gesture.press_threshold == 0.28
            assert cfg.gesture.release_threshold == 0.38
            assert cfg.gesture.hysteresis_enabled is True
            assert cfg.gesture.rearm_enabled is True
            assert cfg.safety.tracking_loss_grace_ms == 150.0
            assert cfg.safety.reacquisition_open_ms == 300.0

        # Filter parameter differentiation
        assert m3_f.filters.filter_type == "fixed"
        assert m3_f.filters.beta == 0.0
        assert m3_f.gesture.latch_enabled is False

        assert m3_oe.filters.filter_type == "one_euro"
        assert m3_oe.filters.beta == 0.005
        assert m3_oe.filters.pinch_stabilization is False
        assert m3_oe.gesture.latch_enabled is False

        assert m3_pa.filters.filter_type == "one_euro"
        assert m3_pa.filters.beta == 0.005
        assert m3_pa.filters.pinch_stabilization is True
        assert m3_pa.gesture.latch_enabled is True


class TestDispatcherFilterSafetyIntegration:
    """Verifies that ActionDispatcher correctly integrates filtering with safety resets."""

    def test_filter_smooths_cursor_in_dispatcher(self):
        backend = MockActionBackend(screen_size=(1920, 1080))
        coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        mapper = CoordinateMapper(screen_size=(1920, 1080))
        filt = OneEuroFilter2D(fc_min=1.0, beta=0.005)

        dispatcher = ActionDispatcher(
            backend=backend,
            coordinator=coordinator,
            mapper=mapper,
            filter=filt,
            latch_enabled=False,
        )

        p1 = _make_dummy_packet(1, x=0.5, y=0.5, ts_ns=1_000_000_000)
        e1 = dispatcher.process_frame(p1, timestamp_s=1.0)
        assert e1.filtered_screen_pos == e1.raw_screen_pos

        # Step jump at next frame (33ms later)
        p2 = _make_dummy_packet(2, x=0.6, y=0.5, ts_ns=1_033_000_000)
        e2 = dispatcher.process_frame(p2, timestamp_s=1.033)

        # In mirrored coordinate space, x=0.6 maps to a smaller screen x than x=0.5
        assert e2.raw_screen_pos[0] < e1.raw_screen_pos[0]
        # Filtered coordinate must be smoothed between previous and raw target
        assert e2.raw_screen_pos[0] < e2.filtered_screen_pos[0] < e1.filtered_screen_pos[0]
        assert e2.cursor_pos == e2.filtered_screen_pos

    def test_coordinator_suspension_resets_filter_to_prevent_jumps(self):
        backend = MockActionBackend(screen_size=(1920, 1080))
        coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
        mapper = CoordinateMapper(screen_size=(1920, 1080))
        filt = OneEuroFilter2D(fc_min=1.0, beta=0.005)

        dispatcher = ActionDispatcher(
            backend=backend,
            coordinator=coordinator,
            mapper=mapper,
            filter=filt,
        )

        # Process a frame
        p1 = _make_dummy_packet(1, x=0.2, y=0.2, ts_ns=1_000_000_000)
        dispatcher.process_frame(p1, timestamp_s=1.0)
        assert filt.is_initialized

        # Suspend control
        coordinator.handle_tracking_loss()
        assert coordinator.state == ControlState.SUSPENDED
        # Coordinator callback must have reset filter
        assert not filt.is_initialized

        # Next sample on distant point should initialize directly without dragging from old position
        p2 = _make_dummy_packet(2, x=0.8, y=0.8, ts_ns=2_000_000_000)
        e2 = dispatcher.process_frame(p2, timestamp_s=2.0)
        assert e2.filtered_screen_pos == e2.raw_screen_pos

        # Verify emergency stop resets filter and blocks all stale cursor movements and mouse actions
        coordinator.arm_control()
        p3 = _make_dummy_packet(3, x=0.4, y=0.4, ts_ns=3_000_000_000)
        e3 = dispatcher.process_frame(p3, timestamp_s=3.0)
        assert e3.action_dispatched is True

        coordinator.emergency_stop()
        assert coordinator.state == ControlState.EMERGENCY_STOP
        assert not filt.is_initialized
        # Emergency stop invokes release_all() once; record event count after E-stop
        events_after_estop = len(backend.events)

        p4 = _make_dummy_packet(4, x=0.7, y=0.7, ts_ns=3_050_000_000)
        e4 = dispatcher.process_frame(p4, timestamp_s=3.05)
        assert e4.action_dispatched is False
        assert e4.filtered_screen_pos == e4.raw_screen_pos
        assert len(backend.events) == events_after_estop
        assert len(backend.held_buttons) == 0
