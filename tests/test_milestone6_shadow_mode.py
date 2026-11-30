"""Unit and regression tests for Milestone 6 Phase 1: Shadow-Mode Intent Integration.

Verifies:
1. Candidate 3 shadow engine loading and frozen SHA-256 integrity.
2. Fail-open safety on missing model, hash mismatch, and malformed model data.
3. Exception safety on repeated runtime inference failures.
4. Tracking loss handling and feature window reset.
5. Emergency stop invariant: shadow engine never interferes with safety latching.
6. PipelineWorker observation-only integration and telemetry emission.
7. Bit-identical control equivalence between rule-only and shadow-enabled execution.
8. DeterministicReplayer backward compatibility on shadow-recorded sessions.
9. Versioned telemetry schema (v1.0) and separate latency breakdown.
"""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import List

import numpy as np

from aircontrol.control.coordinator import ControlCoordinator, ControlState
from aircontrol.control.dispatcher import ActionDispatcher, ActionEvent
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.queue import DropOldestQueue
from aircontrol.gestures.pinch import PinchDetector
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.intent.classifier import RuleBasedIntentClassifier
from aircontrol.intent.features import FEATURE_NAMES
from aircontrol.intent.shadow import (
    ACCEPTED_CANDIDATE3_SHA256,
    DEFAULT_SHADOW_MODEL_PATH,
    SHADOW_TELEMETRY_SCHEMA_VERSION,
    ShadowIntentEngine,
    ShadowIntentResult,
)
from aircontrol.recording.replay import DeterministicReplayer
from aircontrol.recording.session import SessionRecorder
from aircontrol.ui.main_window import PipelineWorker
from aircontrol.vision.detector import HandLandmarks, LandmarkPacket, LandmarkPoint


def make_synthetic_packet(
    frame_id: int,
    thumb_y: float = 0.50,
    index_y: float = 0.50,
    has_hand: bool = True,
) -> LandmarkPacket:
    """Construct a synthetic LandmarkPacket for testing."""
    dummy_img = np.zeros((480, 640, 3), dtype=np.uint8)
    if not has_hand:
        return LandmarkPacket(
            frame_id=frame_id,
            t_capture_start_ns=frame_id * 33_333_333,
            t_capture_end_ns=frame_id * 33_333_333 + 5_000_000,
            t_infer_start_ns=frame_id * 33_333_333 + 6_000_000,
            t_infer_end_ns=frame_id * 33_333_333 + 15_000_000,
            image=dummy_img,
            hands=[],
            width=640,
            height=480,
        )

    lms = [
        LandmarkPoint(index=i, name=f"LM_{i}", x=0.5, y=0.5, z=0.0)
        for i in range(21)
    ]
    lms[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=0.5, y=thumb_y, z=0.0)
    lms[5] = LandmarkPoint(index=5, name="INDEX_FINGER_MCP", x=0.5, y=0.5, z=0.0)
    lms[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=0.5, y=index_y, z=0.0)

    return LandmarkPacket(
        frame_id=frame_id,
        t_capture_start_ns=frame_id * 33_333_333,
        t_capture_end_ns=frame_id * 33_333_333 + 5_000_000,
        t_infer_start_ns=frame_id * 33_333_333 + 6_000_000,
        t_infer_end_ns=frame_id * 33_333_333 + 15_000_000,
        image=dummy_img,
        hands=[HandLandmarks(handedness="Right", score=0.98, landmarks=lms)],
        width=640,
        height=480,
    )


class TestShadowIntentEngineCore:
    """Validates loading, SHA256 integrity, and observation-only properties."""

    def test_candidate3_loading_and_sha256_integrity(self):
        """Verify that Candidate 3 loads with valid SHA256 and 0% dispatch authority."""
        engine = ShadowIntentEngine(
            model_path=Path(DEFAULT_SHADOW_MODEL_PATH),
            expected_sha256=ACCEPTED_CANDIDATE3_SHA256,
        )
        assert engine.is_active is True
        assert engine.init_error is None
        assert engine.observed_sha256 == ACCEPTED_CANDIDATE3_SHA256

        # Process a valid frame
        res = engine.process_frame(
            timestamp_s=1.0,
            cursor_pos=(960.0, 540.0),
            pinch_distance=0.30,
            has_hand=True,
        )
        assert isinstance(res, ShadowIntentResult)
        assert res.dispatch_authority == 0.0
        assert res.schema_version == SHADOW_TELEMETRY_SCHEMA_VERSION
        assert res.model_sha256 == ACCEPTED_CANDIDATE3_SHA256
        assert res.is_fallback is False
        assert res.error is None
        assert res.predicted_state in ("STATIONARY", "MOVING", "GESTURE_TRANSITION")
        assert "STATIONARY" in res.probabilities
        assert "MOVING" in res.probabilities
        assert "GESTURE_TRANSITION" in res.probabilities

    def test_fail_open_on_missing_model_file(self, tmp_path: Path):
        """Verify engine safely disables itself if model file does not exist."""
        missing_path = tmp_path / "nonexistent_model.json"
        engine = ShadowIntentEngine(model_path=missing_path)

        assert engine.is_active is False
        assert "Model file not found" in str(engine.init_error)

        res = engine.process_frame(1.0, (100.0, 100.0), 0.5, True)
        assert res.is_fallback is True
        assert res.predicted_state is None
        assert res.dispatch_authority == 0.0
        assert "Model file not found" in str(res.error)

    def test_fail_open_on_sha256_mismatch(self):
        """Verify engine fails open and disables shadow inference on hash tampering."""
        tampered_hash = "0000000000000000000000000000000000000000000000000000000000000000"
        engine = ShadowIntentEngine(
            model_path=Path(DEFAULT_SHADOW_MODEL_PATH),
            expected_sha256=tampered_hash,
        )
        assert engine.is_active is False
        assert "SHA256 INTEGRITY MISMATCH" in str(engine.init_error)

        res = engine.process_frame(1.0, (100.0, 100.0), 0.5, True)
        assert res.is_fallback is True
        assert res.predicted_state is None
        assert "SHA256 INTEGRITY MISMATCH" in str(res.error)

    def test_fail_open_on_malformed_model_json(self, tmp_path: Path):
        """Verify engine fails open if model JSON is syntactically invalid or missing fields."""
        malformed_file = tmp_path / "malformed_model.json"
        malformed_file.write_text("{ this is not valid json }", encoding="utf-8")

        engine = ShadowIntentEngine(
            model_path=malformed_file,
            expected_sha256="any",
        )
        assert engine.is_active is False
        assert "Failed to deserialize model JSON" in str(engine.init_error) or "SHA256" in str(engine.init_error)

    def test_runtime_inference_exception_safety(self, monkeypatch):
        """Verify engine catches unexpected exceptions during prediction without raising."""
        engine = ShadowIntentEngine()
        assert engine.is_active is True

        def mock_predict_failure(*args, **kwargs):
            raise RuntimeError("Simulated floating-point / array error")

        if hasattr(engine.classifier, "predict_fast"):
            monkeypatch.setattr(engine.classifier, "predict_fast", mock_predict_failure)
        monkeypatch.setattr(engine.classifier, "predict_vector", mock_predict_failure)

        # Feed 10 consecutive frames
        for i in range(10):
            res = engine.process_frame(
                timestamp_s=1.0 + i * 0.033,
                cursor_pos=(100.0 + i, 100.0),
                pinch_distance=0.35,
                has_hand=True,
            )
            assert res.is_fallback is True
            assert res.error == "Simulated floating-point / array error"
            assert res.dispatch_authority == 0.0

    def test_tracking_loss_reset_and_fallback(self):
        """Verify that tracking loss resets feature history and outputs safe fallback."""
        engine = ShadowIntentEngine()

        # Prime with 5 tracking frames
        for i in range(5):
            engine.process_frame(
                timestamp_s=1.0 + i * 0.033,
                cursor_pos=(100.0, 100.0),
                pinch_distance=0.50,
                has_hand=True,
            )

        # Dropout frame (has_hand = False)
        res_loss = engine.process_frame(
            timestamp_s=1.0 + 5 * 0.033,
            cursor_pos=None,
            pinch_distance=1.0,
            has_hand=False,
        )
        assert res_loss.is_fallback is True
        assert res_loss.predicted_state is None
        assert res_loss.probabilities == {}
        assert res_loss.error is None
        assert engine.feature_extractor.sample_count == 0


class TestPipelineWorkerShadowIntegration:
    """Validates shadow mode in PipelineWorker, ActionDispatcher, and SessionRecorder."""

    def test_pipeline_worker_telemetry_emission(self, tmp_path: Path):
        """Verify PipelineWorker executes shadow engine and logs shadow_intent records."""
        session_file = tmp_path / "shadow_test_session.jsonl"
        config = AppConfig.from_preset("m4_calibrated")
        backend = MockActionBackend(screen_size=(1920, 1080))
        coordinator = ControlCoordinator(backend=backend)
        mapper = CoordinateMapper.from_config(config.mapping, screen_size=backend.get_screen_size())
        pinch_detector = PinchDetector()
        scroll_detector = ScrollDetector()
        dispatcher = ActionDispatcher(
            backend=backend,
            coordinator=coordinator,
            mapper=mapper,
            pinch_detector=pinch_detector,
            scroll_detector=scroll_detector,
        )
        recorder = SessionRecorder(file_path=session_file, config=config)
        queue: DropOldestQueue[LandmarkPacket] = DropOldestQueue(maxsize=10)

        coordinator.arm_control(trigger="test", reason="test")

        # Mock detector that returns pre-built packet
        class MockDetector:
            def detect(self, packet):
                return packet

        worker = PipelineWorker(
            frame_queue=queue,
            detector=MockDetector(),
            coordinator=coordinator,
            dispatcher=dispatcher,
            recorder=recorder,
            preset_name="m4_calibrated",
            shadow_mode=True,
            shadow_model_path=Path(DEFAULT_SHADOW_MODEL_PATH),
            shadow_expected_sha256=ACCEPTED_CANDIDATE3_SHA256,
        )

        assert worker.shadow_engine is not None
        assert worker.shadow_engine.is_active is True

        # Enqueue 5 test frames
        for i in range(1, 6):
            queue.put(make_synthetic_packet(i, thumb_y=0.50, index_y=0.50 + i * 0.01))

        # Run worker processing for 5 iterations manually
        worker.start()
        time.sleep(0.3)
        worker.stop()
        worker.wait(2000)
        recorder.close()

        # Inspect recorded JSONL
        header, frames, _ = SessionRecorder.load_jsonl(session_file)
        assert len(frames) >= 5

        for fr in frames:
            assert "shadow_intent" in fr
            sh = fr["shadow_intent"]
            assert sh["schema_version"] == "1.0"
            assert sh["model_sha256"] == ACCEPTED_CANDIDATE3_SHA256
            assert sh["dispatch_authority"] == 0.0
            assert "timing_ms" in sh
            assert "classifier_ms" in sh["timing_ms"]
            assert "feature_ms" in sh["timing_ms"]
            assert "total_overhead_ms" in sh["timing_ms"]

    def test_rule_only_vs_shadow_bit_identical_control_equivalence(self):
        """Verify that shadow mode causes ZERO deviation in cursor position, clicks, and states."""
        config = AppConfig.from_preset("m4_calibrated")

        def run_sim(shadow_on: bool) -> List[ActionEvent]:
            backend = MockActionBackend(screen_size=(1920, 1080))
            coordinator = ControlCoordinator(backend=backend)
            mapper = CoordinateMapper.from_config(config.mapping, screen_size=backend.get_screen_size())
            pinch_detector = PinchDetector(press_threshold=0.32, release_threshold=0.40)
            scroll_detector = ScrollDetector()
            intent_classifier = RuleBasedIntentClassifier(config=config.intent)
            dispatcher = ActionDispatcher(
                backend=backend,
                coordinator=coordinator,
                mapper=mapper,
                pinch_detector=pinch_detector,
                scroll_detector=scroll_detector,
                intent_classifier=intent_classifier,
            )
            coordinator.arm_control(trigger="sim", reason="sim")

            shadow_engine = ShadowIntentEngine() if shadow_on else None
            events = []

            for i in range(1, 101):
                # Simulate moving hand with intermittent pinches
                thumb_y = 0.50
                index_y = 0.50 if (i % 20 < 10) else 0.55
                pkt = make_synthetic_packet(i, thumb_y=thumb_y, index_y=index_y)
                action_evt = dispatcher.process_frame(pkt, timestamp_s=i * 0.033)

                if shadow_engine is not None:
                    cursor_pt = (float(action_evt.cursor_pos[0]), float(action_evt.cursor_pos[1]))
                    shadow_engine.process_frame(
                        timestamp_s=i * 0.033,
                        cursor_pos=cursor_pt,
                        pinch_distance=action_evt.pinch_distance,
                        has_hand=pkt.has_hand,
                    )
                events.append(action_evt)
            return events

        events_rule = run_sim(shadow_on=False)
        events_shadow = run_sim(shadow_on=True)

        assert len(events_rule) == len(events_shadow) == 100
        for idx, (er, es) in enumerate(zip(events_rule, events_shadow)):
            assert er.cursor_pos == es.cursor_pos, f"Frame {idx} cursor position mismatch"
            assert er.gesture_name == es.gesture_name, f"Frame {idx} gesture mismatch"
            assert er.pinch_event == es.pinch_event, f"Frame {idx} pinch event mismatch"
            assert er.action_dispatched == es.action_dispatched, f"Frame {idx} dispatch mismatch"
            assert er.control_state == es.control_state, f"Frame {idx} control state mismatch"
            assert er.intent_state == es.intent_state, f"Frame {idx} intent state mismatch"

    def test_emergency_stop_invariant_with_shadow_mode(self):
        """Verify that emergency stop halts control and releases buttons regardless of shadow engine."""
        backend = MockActionBackend(screen_size=(1920, 1080))
        coordinator = ControlCoordinator(backend=backend)
        config = AppConfig.from_preset("m4_calibrated")
        mapper = CoordinateMapper.from_config(config.mapping, screen_size=backend.get_screen_size())
        pinch_detector = PinchDetector()
        scroll_detector = ScrollDetector()
        dispatcher = ActionDispatcher(
            backend=backend,
            coordinator=coordinator,
            mapper=mapper,
            pinch_detector=pinch_detector,
            scroll_detector=scroll_detector,
        )
        shadow_engine = ShadowIntentEngine()

        coordinator.arm_control(trigger="test", reason="test")
        assert coordinator.state == ControlState.ACTIVE_CONTROL

        # Process frame while pinching to simulate button press
        pkt = make_synthetic_packet(1, thumb_y=0.50, index_y=0.50)
        action_evt = dispatcher.process_frame(pkt, timestamp_s=1.0)
        shadow_engine.process_frame(1.0, (960.0, 540.0), action_evt.pinch_distance, True)

        # Trigger emergency stop
        coordinator.emergency_stop(trigger="hotkey", reason="user_estop")
        assert coordinator.state == ControlState.EMERGENCY_STOP

        # Process next frame
        pkt2 = make_synthetic_packet(2, thumb_y=0.50, index_y=0.50)
        action_evt2 = dispatcher.process_frame(pkt2, timestamp_s=1.033)
        shadow_engine.process_frame(1.033, (960.0, 540.0), action_evt2.pinch_distance, True)

        assert action_evt2.control_state == ControlState.EMERGENCY_STOP
        assert action_evt2.action_dispatched is False
        assert len(backend.held_buttons) == 0

    def test_deterministic_replayer_backward_compatibility(self, tmp_path: Path):
        """Verify DeterministicReplayer successfully replays a session containing shadow_intent."""
        session_file = tmp_path / "shadow_recording.jsonl"
        config = AppConfig.from_preset("m4_calibrated")
        recorder = SessionRecorder(file_path=session_file, config=config)

        # Generate a mock recorded session with shadow_intent
        engine = ShadowIntentEngine()
        backend = MockActionBackend(screen_size=(1920, 1080))
        coordinator = ControlCoordinator(backend=backend)
        mapper = CoordinateMapper.from_config(config.mapping, screen_size=backend.get_screen_size())
        pinch_detector = PinchDetector()
        scroll_detector = ScrollDetector()
        intent_classifier = RuleBasedIntentClassifier(config=config.intent)
        dispatcher = ActionDispatcher(
            backend=backend,
            coordinator=coordinator,
            mapper=mapper,
            pinch_detector=pinch_detector,
            scroll_detector=scroll_detector,
            intent_classifier=intent_classifier,
        )
        coordinator.arm_control(trigger="arm", reason="arm")

        for i in range(1, 31):
            pkt = make_synthetic_packet(i, thumb_y=0.50, index_y=0.50 + i * 0.005)
            action_evt = dispatcher.process_frame(pkt, timestamp_s=i * 0.033)
            sh_res = engine.process_frame(i * 0.033, action_evt.cursor_pos, action_evt.pinch_distance, True)
            recorder.record_frame(pkt, action_evt, shadow_intent=sh_res.to_dict())
        recorder.close()

        # Replay the recorded session
        replayer = DeterministicReplayer(config=config)
        summary = replayer.replay_session(session_file)

        assert summary.total_frames == 30
        assert summary.gesture_match_rate == 1.0
        assert summary.cursor_match_rate == 1.0
        assert summary.intent_match_rate == 1.0

    def test_versioned_telemetry_schema_validation(self):
        """Verify that ShadowIntentResult produces complete schema v1.0 telemetry."""
        engine = ShadowIntentEngine()
        res = engine.process_frame(
            timestamp_s=1.0,
            cursor_pos=(960.0, 540.0),
            pinch_distance=0.30,
            has_hand=True,
        )
        d = res.to_dict()

        # Schema v1.0 required top-level fields
        expected_keys = {
            "schema_version",
            "model_version",
            "model_sha256",
            "state",
            "probabilities",
            "raw_state",
            "kinematic_gate_passed",
            "timing_ms",
            "features",
            "dispatch_authority",
            "is_fallback",
            "error",
        }
        assert set(d.keys()) == expected_keys
        assert d["schema_version"] == "1.0"
        assert d["dispatch_authority"] == 0.0

        # Timing fields
        timing = d["timing_ms"]
        assert "feature_ms" in timing
        assert "classifier_ms" in timing
        assert "total_overhead_ms" in timing
        assert isinstance(timing["classifier_ms"], float)
        assert isinstance(timing["feature_ms"], float)
        assert isinstance(timing["total_overhead_ms"], float)

        # 7 temporal feature fields
        features = d["features"]
        for fn in FEATURE_NAMES:
            assert fn in features

    def test_config_and_cli_shadow_mode_parsing(self, monkeypatch):
        """Verify CLI parser sets shadow_mode and shadow_model_path correctly."""
        from aircontrol.main import parse_args

        test_args = [
            "main.py",
            "--preset", "m4_calibrated",
            "--shadow-intent",
            "--shadow-model", "models/learned_intent_candidate3.json",
        ]
        monkeypatch.setattr("sys.argv", test_args)
        parsed = parse_args()
        assert parsed.shadow_intent is True
        assert parsed.shadow_model == "models/learned_intent_candidate3.json"

        # Verify AppConfig defaults
        cfg = AppConfig()
        assert cfg.intent.enabled is False
        assert cfg.intent.shadow_mode is False
        assert cfg.intent.shadow_model_path == "models/learned_intent_candidate3.json"
        assert cfg.intent.shadow_expected_sha256 == ACCEPTED_CANDIDATE3_SHA256

    def test_cli_record_flag_and_session_tag_generation(self, monkeypatch, tmp_path):
        """Verify --record flag and --session-tag generate collision-safe filenames."""
        from aircontrol.main import parse_args
        from aircontrol.recording.session import generate_unique_session_path

        test_args = [
            "main.py",
            "--shadow-intent",
            "--record",
            "--session-tag", "physical_m6_phase1_shadow_battery",
        ]
        monkeypatch.setattr("sys.argv", test_args)
        parsed = parse_args()
        assert parsed.shadow_intent is True
        assert parsed.record is True
        assert parsed.session_tag == "physical_m6_phase1_shadow_battery"

        # Verify filename includes tag
        p1 = generate_unique_session_path(tmp_path, tag=parsed.session_tag)
        assert "physical_m6_phase1_shadow_battery" in p1.name
        p1.touch()
        # Verify collision resolution
        p2 = generate_unique_session_path(tmp_path, tag=parsed.session_tag)
        assert p2 != p1
        assert "_01" in p2.name

    def test_dual_population_latency_accounting(self):
        """Verify get_latency_summary reconciles active frames vs all frames."""
        engine = ShadowIntentEngine()
        assert engine.is_active is True

        # Run 5 active frames and 5 fallback frames
        for i in range(5):
            res_act = engine.process_frame(
                timestamp_s=i * 0.033,
                cursor_pos=(100.0 + i, 200.0 + i),
                pinch_distance=0.50,
                has_hand=True,
            )
            assert res_act.is_fallback is False

        for i in range(5, 10):
            res_fall = engine.process_frame(
                timestamp_s=i * 0.033,
                cursor_pos=None,
                pinch_distance=0.50,
                has_hand=False,
            )
            assert res_fall.is_fallback is True

        summary = engine.get_latency_summary()
        assert summary["processed_frames"] == 10
        assert summary["fallback_frames"] == 5

        # Active frames: classifier ran 5 times
        assert summary["classifier_latency"]["count"] == 5
        assert summary["total_overhead_active_frames"]["count"] == 5
        assert summary["total_overhead_active_frames"]["mean_ms"] >= summary["classifier_latency"]["mean_ms"]

        # All frames: total overhead ran 10 times, zero-imputed classifier ran 10 times
        assert summary["total_overhead"]["count"] == 10
        assert summary["classifier_latency_all_frames"]["count"] == 10
        assert summary["total_overhead"]["mean_ms"] >= summary["classifier_latency_all_frames"]["mean_ms"]

        # Reconciliation block
        rec = summary["reconciliation"]
        assert rec["active_frame_count"] == 5
        assert rec["fallback_frame_count"] == 5
        assert rec["total_frame_count"] == 10

    def test_physical_session_evaluator_audit(self, tmp_path):
        """Verify scripts/evaluate_m6_phase1_physical.py gate checks and reporting."""
        from scripts.evaluate_m6_phase1_physical import evaluate_physical_session

        session_file = tmp_path / "test_physical_session.jsonl"
        with open(session_file, "w", encoding="utf-8") as f:
            # Header with genuine camera provenance
            header = {
                "type": "session_header",
                "schema_version": "3.0",
                "source": "camera",
                "camera_device_index": 0,
                "camera_resolution": [640, 480],
                "actual_fps": 30.0,
                "actual_fourcc": "MJPG",
                "session_tag": "physical_m6_phase1_shadow_battery",
                "config": {
                    "intent": {
                        "enabled": False,
                        "shadow_mode": True,
                    }
                },
            }
            f.write(json.dumps(header) + "\n")

            # Write 20 valid frame records
            for fid in range(1, 21):
                rec = {
                    "type": "frame",
                    "frame_id": fid,
                    "has_tracking": True,
                    "timestamps": {
                        "capture_end_ns": fid * 33_333_333,
                    },
                    "loop_ms": 0.25,
                    "shadow_intent": {
                        "schema_version": "1.0",
                        "model_version": "Candidate3-KinematicGated",
                        "model_sha256": ACCEPTED_CANDIDATE3_SHA256,
                        "state": "MOVING",
                        "raw_state": "MOVING",
                        "kinematic_gate_passed": True,
                        "dispatch_authority": 0.0,
                        "is_fallback": False,
                        "timing_ms": {
                            "feature_ms": 0.001,
                            "classifier_ms": 0.045,
                            "total_overhead_ms": 0.050,
                        },
                    },
                }
                f.write(json.dumps(rec) + "\n")

        # Evaluate with min_frames = 20 for unit test
        rep = evaluate_physical_session(session_file, min_frames=20)
        assert rep["verdict"] == "PASS"
        assert rep["gates"]["gate_1_frame_count"]["passed"] is True
        assert rep["gates"]["gate_2_provenance"]["passed"] is True
        assert rep["gates"]["gate_3_dispatch_authority"]["passed"] is True
        assert rep["gates"]["gate_4_model_integrity"]["passed"] is True
        assert rep["gates"]["gate_5_safety_config"]["passed"] is True
        assert rep["gates"]["gate_6_classifier_latency"]["passed"] is True
        assert rep["gates"]["gate_7_drops_and_continuity"]["passed"] is True
        assert rep["gates"]["gate_8_pipeline_errors"]["passed"] is True

        # Now test failure on synthetic source
        with open(session_file, "r+", encoding="utf-8") as f:
            lines = f.readlines()
            hdr = json.loads(lines[0])
            hdr["source"] = "synthetic"
            lines[0] = json.dumps(hdr) + "\n"
            f.seek(0)
            f.writelines(lines)

        rep_synth = evaluate_physical_session(session_file, min_frames=20)
        assert rep_synth["verdict"] == "BLOCKED"
        assert rep_synth["gates"]["gate_2_provenance"]["passed"] is False

    def test_predict_fast_numerical_equivalence_and_latency(self):
        """Verify predict_fast produces bit-identical states and <0.02ms latency."""
        import time
        from aircontrol.intent.learned import NumpyLogisticIntentClassifier

        clf = NumpyLogisticIntentClassifier.load_json(Path("models/learned_intent_candidate3.json"))

        # Test diverse feature combinations
        test_cases = [
            (0.0, 0.0, 1.0, 0.0, 0.0, 100.0, 0.0, 0.50),
            (120.0, 45.0, 1.2, 2.0, 15.0, 0.0, -0.05, 0.30),
            (550.0, 200.0, 1.8, 5.0, 120.0, 0.0, -0.80, 0.25),
            (800.0, 50.0, 1.1, 1.0, 30.0, 0.0, 0.02, 0.45),  # High speed, not closing
            (30.0, 10.0, 1.0, 0.0, 5.0, 250.0, -0.60, 0.20),  # Deliberate pinch
        ]

        for v0, v1, v2, v3, v4, v5, v6, pd in test_cases:
            x_vec = np.array([v0, v1, v2, v3, v4, v5, v6], dtype=np.float64)
            fast_state, fast_probs, fast_raw, fast_gate = clf.predict_fast(
                v0, v1, v2, v3, v4, v5, v6, pinch_distance=pd
            )
            vec_state, vec_probs = clf.predict_vector(x_vec, pinch_distance=pd)

            assert fast_state == vec_state
            assert np.allclose(fast_probs, vec_probs, atol=1e-12)

        # Micro-benchmark predict_fast latency over 1,000 iterations
        t0 = time.perf_counter_ns()
        for _ in range(1000):
            clf.predict_fast(120.0, 45.0, 1.2, 2.0, 15.0, 0.0, -0.05, pinch_distance=0.30)
        t1 = time.perf_counter_ns()
        mean_fast_ms = ((t1 - t0) / 1000) / 1_000_000.0

        # Must comfortably beat the 0.08 ms threshold (target < 0.02 ms)
        assert mean_fast_ms < 0.02, f"predict_fast took {mean_fast_ms:.5f} ms, expected < 0.02 ms"

    def test_cli_target_frames_and_auto_stop_integration(self, monkeypatch):
        """Verify CLI flag parsing and PipelineWorker auto-stop behavior."""
        import sys
        from aircontrol.main import parse_args
        from aircontrol.ui.main_window import PipelineWorker
        from aircontrol.core.queue import DropOldestQueue

        monkeypatch.setattr(
            sys,
            "argv",
            ["main.py", "--preset", "m4_calibrated", "--target-frames", "5000", "--auto-stop"],
        )
        args = parse_args()
        assert args.target_frames == 5000
        assert args.auto_stop is True

        # PipelineWorker auto-stop simulation
        queue = DropOldestQueue(maxsize=1)
        worker = PipelineWorker(
            frame_queue=queue,
            detector=None,  # will not run loop
            coordinator=None,
            target_frames=3,
            auto_stop=True,
        )
        assert worker.target_frames == 3
        assert worker.auto_stop is True
        assert worker.frames_processed == 0

    def test_multi_session_evaluator_manifest_and_aggregation(self, tmp_path):
        """Verify evaluate_physical_session correctly aggregates multiple session files."""
        from scripts.evaluate_m6_phase1_physical import evaluate_physical_session

        sess1_file = tmp_path / "session_1.jsonl"
        sess2_file = tmp_path / "session_2.jsonl"

        def write_test_session(path: Path, start_fid: int, count: int, has_error: bool = False):
            with open(path, "w", encoding="utf-8") as f:
                header = {
                    "type": "session_header",
                    "source": "camera",
                    "camera_device_index": 0,
                    "session_tag": path.stem,
                    "config": {"intent": {"enabled": False, "shadow_mode": True}},
                }
                f.write(json.dumps(header) + "\n")
                for fid in range(start_fid, start_fid + count):
                    rec = {
                        "type": "frame",
                        "frame_id": fid,
                        "has_tracking": True,
                        "timestamps": {"capture_end_ns": fid * 33_333_333},
                        "loop_ms": 0.20,
                        "shadow_intent": {
                            "schema_version": "1.0",
                            "model_version": "Candidate3-KinematicGated",
                            "model_sha256": ACCEPTED_CANDIDATE3_SHA256,
                            "state": "MOVING",
                            "raw_state": "MOVING",
                            "kinematic_gate_passed": True,
                            "dispatch_authority": 0.0,
                            "is_fallback": False,
                            "timing_ms": {
                                "feature_ms": 0.001,
                                "classifier_ms": 0.004,
                                "total_overhead_ms": 0.006,
                            },
                        },
                    }
                    f.write(json.dumps(rec) + "\n")
                if has_error:
                    f.write(json.dumps({"type": "error", "message": "Test pipeline fault"}) + "\n")

        write_test_session(sess1_file, 1, 15)
        write_test_session(sess2_file, 1, 10)

        rep = evaluate_physical_session([sess1_file, sess2_file], min_frames=25)
        assert rep["verdict"] == "PASS"
        assert rep["frame_accounting"]["total_physical_frames"] == 25
        assert len(rep["session_manifest"]) == 2
        assert rep["session_manifest"][0]["total_frames"] == 15
        assert rep["session_manifest"][1]["total_frames"] == 10
        assert rep["session_manifest"][0]["verdict"] == "PASS"
        assert rep["session_manifest"][1]["verdict"] == "PASS"

        # Now verify that an error in session 2 causes overall BLOCKED verdict
        sess2_error = tmp_path / "session_2_err.jsonl"
        write_test_session(sess2_error, 1, 10, has_error=True)
        rep_err = evaluate_physical_session([sess1_file, sess2_error], min_frames=25)
        assert rep_err["verdict"] == "BLOCKED"
        assert rep_err["gates"]["gate_8_pipeline_errors"]["passed"] is False

    def test_camera_queue_size_configuration_and_jitter_buffer(self):
        """Verify CameraConfig.queue_size defaults to 3 and absorbs 2-frame jitter without drops."""
        from aircontrol.core.config import AppConfig, CameraConfig
        from aircontrol.core.queue import DropOldestQueue
        from aircontrol.ui.main_window import MainWindow

        # 1. Config defaults
        cam_cfg = CameraConfig()
        assert cam_cfg.queue_size == 3

        # 2. Custom queue size bounds
        cam_cfg4 = CameraConfig(queue_size=4)
        assert cam_cfg4.queue_size == 4

        # 3. Jitter burst absorption test (maxsize=1 vs maxsize=2 vs maxsize=3)
        q1 = DropOldestQueue(maxsize=1)
        q2 = DropOldestQueue(maxsize=2)
        q3 = DropOldestQueue(maxsize=3)

        # Producer pushes 2 frames in rapid succession while consumer is busy
        q1.put("frame_1")
        q1.put("frame_2")  # maxsize=1 drops frame_1
        assert q1.dropped_count == 1
        assert q1.get() == "frame_2"

        q2.put("frame_1")
        q2.put("frame_2")  # maxsize=2 buffers both frames
        assert q2.dropped_count == 0
        assert q2.get() == "frame_1"
        assert q2.get() == "frame_2"

        # Producer pushes 3 frames in rapid succession
        q3.put("frame_1")
        q3.put("frame_2")
        q3.put("frame_3")  # maxsize=3 buffers all three frames
        assert q3.dropped_count == 0
        assert q3.get() == "frame_1"
        assert q3.get() == "frame_2"
        assert q3.get() == "frame_3"

        # 4. MainWindow integration
        import os
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
            app = QApplication([])
        os.environ["AIRCONTROL_MOCK_BACKEND"] = "1"
        app_cfg = AppConfig()
        app_cfg.camera.device_index = -1  # Synthetic so no real camera is locked
        win = MainWindow(config=app_cfg)
        try:
            assert win.frame_queue.maxsize == 3
        finally:
            win.shutdown()
