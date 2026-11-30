"""Streaming JSONL session recording infrastructure with asynchronous non-blocking disk I/O."""

from __future__ import annotations

import json
from pathlib import Path
import platform
import queue
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import uuid


from aircontrol.control.coordinator import StateTransitionEvent
from aircontrol.control.dispatcher import ActionEvent
from aircontrol.core.config import AppConfig
from aircontrol.core.logger import get_logger
from aircontrol.core.types import LandmarkPacket

logger = get_logger("recording.session")


def get_installed_versions() -> Dict[str, str]:
    """Retrieve exact installed library versions for session metadata."""
    versions = {
        "python": sys.version.split()[0],
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
    }
    for mod_name in ("numpy", "opencv", "mediapipe", "PySide6", "pydantic"):
        try:
            if mod_name == "opencv":
                import cv2
                versions["opencv"] = getattr(cv2, "__version__", "unknown")
            else:
                mod = __import__(mod_name)
                versions[mod_name] = getattr(mod, "__version__", "unknown")
        except Exception:
            versions[mod_name] = "unavailable"
    return versions


def generate_unique_session_path(logs_dir: Path, tag: Optional[str] = None) -> Path:
    """Generate a collision-safe session file path: logs/session_[tag_]YYYYmmdd_HHMMSS[_NN].jsonl."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    if tag:
        clean_tag = "".join(c if (c.isalnum() or c in ("-", "_")) else "_" for c in tag).strip("_")
        base_name = f"session_{clean_tag}_{timestamp}" if clean_tag else f"session_{timestamp}"
    else:
        base_name = f"session_{timestamp}"
    target = logs_dir / f"{base_name}.jsonl"

    if not target.exists():
        return target

    # Collision resolution
    counter = 1
    while True:
        candidate = logs_dir / f"{base_name}_{counter:02d}.jsonl"
        if not candidate.exists():
            return candidate
        counter += 1


class SessionRecorder:
    """Asynchronous streaming recorder saving timestamped session header, frames, and events to JSONL."""

    def __init__(
        self,
        config: Optional[AppConfig] = None,
        logs_dir: Optional[Path] = None,
        file_path: Optional[Path] = None,
        source: str = "camera",
        camera_resolution: Tuple[int, int] = (640, 480),
        requested_fps: int = 30,
        actual_fps: Optional[float] = None,
        actual_fourcc: str = "MJPG",
        max_queue_size: int = 3000,
        session_tag: Optional[str] = None,
        task_mode: Optional[str] = None,
        task_seed: Optional[int] = None,
    ) -> None:
        self.config = config or AppConfig()
        self.logs_dir = logs_dir or Path("logs")
        self.source = source
        self.camera_resolution = camera_resolution
        self.requested_fps = requested_fps
        self.actual_fps = actual_fps or float(requested_fps)
        self.actual_fourcc = actual_fourcc
        self.session_id = str(uuid.uuid4())
        self.task_mode = task_mode
        self.task_seed = task_seed
        if session_tag is not None:
            self.session_tag: Optional[str] = session_tag
        elif task_mode is not None:
            self.session_tag = "session_A" if task_seed == 42 else ("session_B" if task_seed == 43 else None)
        else:
            self.session_tag = None

        if (self.session_tag and "B" in self.session_tag.upper()) or (self.task_mode and self.task_seed == 43):
            self.holdout_role: Optional[str] = "held_out_evaluation"
        elif self.task_mode or self.session_tag:
            self.holdout_role = "tuning_development"
        else:
            self.holdout_role = None

        if file_path is not None:
            target_path = Path(file_path)
            target_path.parent.mkdir(parents=True, exist_ok=True)
            if target_path.exists():
                stem = target_path.stem
                suffix = target_path.suffix
                counter = 1
                while True:
                    candidate = target_path.parent / f"{stem}_{counter:02d}{suffix}"
                    if not candidate.exists():
                        target_path = candidate
                        break
                    counter += 1
                logger.warning(
                    f"Session output path {file_path} already exists. Preserving existing physical session and redirecting to unique path: {target_path}"
                )
            self.session_file_path = target_path
        else:
            self.session_file_path = generate_unique_session_path(self.logs_dir, tag=self.session_tag)
        self.records: List[Dict[str, Any]] = []
        self._is_recording: bool = True
        self._dropped_write_records: int = 0
        self._frames_since_flush: int = 0

        # Asynchronous bounded writer queue and thread
        self._write_queue: queue.Queue[Optional[Tuple[Dict[str, Any], bool]]] = queue.Queue(maxsize=max_queue_size)
        self._writer_thread = threading.Thread(
            target=self._async_writer_loop,
            name="SessionJsonlWriterThread",
            daemon=True,
        )
        self._writer_thread.start()

        # Write session header immediately
        self._write_header()

    def _write_header(self) -> None:
        """Enqueue versioned session header record."""
        header = {
            "type": "session_header",
            "schema_version": "3.0",
            "session_id": self.session_id,
            "session_tag": self.session_tag,
            "holdout_role": self.holdout_role,
            "task_mode": self.task_mode,
            "task_seed": self.task_seed,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "source": self.source,
            "camera_resolution": list(self.camera_resolution),
            "requested_fps": self.requested_fps,
            "actual_fps": self.actual_fps,
            "actual_fourcc": self.actual_fourcc,
            "platform": {
                "os": platform.platform(),
                "python": sys.version.split()[0],
            },
            "versions": get_installed_versions(),
            "preset": self.config.preset,
            "config": self.config.model_dump(),
        }
        self._enqueue_record(header, immediate_flush=True)

    def _enqueue_record(self, record: Dict[str, Any], immediate_flush: bool = False) -> None:
        """Enqueue a record for asynchronous background writing."""
        if not self._is_recording:
            return

        # Keep a local copy in records for inspection and tests
        self.records.append(record)

        try:
            self._write_queue.put_nowait((record, immediate_flush))
        except queue.Full:
            self._dropped_write_records += 1
            if self._dropped_write_records == 1 or self._dropped_write_records % 100 == 0:
                logger.warning(
                    f"Session write queue full! Dropped {self._dropped_write_records} telemetry records."
                )

    def _async_writer_loop(self) -> None:
        """Background thread consuming records from queue and writing to JSONL."""
        try:
            with open(self.session_file_path, "w", encoding="utf-8") as f:
                while True:
                    item = self._write_queue.get()
                    if item is None:
                        # Sentinel for shutdown
                        f.flush()
                        self._write_queue.task_done()
                        break

                    record, immediate_flush = item
                    line = json.dumps(record, default=str)
                    f.write(line + "\n")
                    self._frames_since_flush += 1

                    if immediate_flush or self._frames_since_flush >= 10 or self._write_queue.empty():
                        f.flush()
                        self._frames_since_flush = 0

                    self._write_queue.task_done()
        except Exception as e:
            logger.error(f"Error in asynchronous session writer thread: {e}")

    def record_frame(
        self,
        packet: LandmarkPacket,
        action_event: ActionEvent,
        loop_ms: Optional[float] = None,
        task_info: Optional[Dict[str, Any]] = None,
        shadow_intent: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Append a structured frame record containing landmarks, gestures, filter state, latencies, and actions."""
        hand = packet.primary_hand
        landmarks_2d = None
        landmarks_world = None
        handedness = None
        confidence = None

        if hand is not None:
            handedness = hand.handedness
            confidence = round(float(hand.score), 4)
            # 21 image landmarks: [x, y, z, visibility, presence] with full float precision
            landmarks_2d = [
                [
                    float(lm.x),
                    float(lm.y),
                    float(lm.z),
                    round(float(lm.visibility), 4) if lm.visibility is not None else None,
                    round(float(lm.presence), 4) if lm.presence is not None else None,
                ]
                for lm in hand.landmarks
            ]

            # 21 world landmarks (if available)
            if hand.world_landmarks is not None and len(hand.world_landmarks) == 21:
                landmarks_world = [
                    [
                        float(w.x),
                        float(w.y),
                        float(w.z),
                    ]
                    for w in hand.world_landmarks
                ]

        capture_ms = round((packet.t_capture_end_ns - packet.t_capture_start_ns) / 1_000_000.0, 3)
        queue_wait_ms = round((packet.t_infer_start_ns - packet.t_capture_end_ns) / 1_000_000.0, 3)
        infer_ms = round((packet.t_infer_end_ns - packet.t_infer_start_ns) / 1_000_000.0, 3)
        dispatch_ms = (
            round((action_event.timestamp_ns - packet.t_infer_end_ns) / 1_000_000.0, 3)
            if action_event.timestamp_ns >= packet.t_infer_end_ns
            else 0.0
        )
        pipeline_ms = (
            round((action_event.timestamp_ns - packet.t_capture_end_ns) / 1_000_000.0, 3)
            if action_event.timestamp_ns >= packet.t_capture_end_ns
            else round(packet.software_pipeline_latency_ms, 3)
        )
        effective_loop_ms = round(float(loop_ms), 3) if loop_ms is not None else pipeline_ms

        record: Dict[str, Any] = {
            "type": "frame",
            "frame_id": packet.frame_id,
            "timestamps": {
                "capture_start_ns": packet.t_capture_start_ns,
                "capture_end_ns": packet.t_capture_end_ns,
                "infer_start_ns": packet.t_infer_start_ns,
                "infer_end_ns": packet.t_infer_end_ns,
                "dispatch_end_ns": action_event.timestamp_ns,
            },
            "latency_ms": {
                "capture_ms": capture_ms,
                "queue_wait_ms": queue_wait_ms,
                "queue_ms": queue_wait_ms,
                "infer_ms": infer_ms,
                "dispatch_ms": dispatch_ms,
                "pipeline_ms": pipeline_ms,
                "loop_ms": effective_loop_ms,
            },
            "has_tracking": packet.has_hand,
            "handedness": handedness,
            "confidence": confidence,
            "landmarks_2d": landmarks_2d,
            "landmarks_world": landmarks_world,
            "pinch": {
                "distance": round(action_event.pinch_distance, 4),
                "coordinate_representation": action_event.coordinate_representation,
                "event": action_event.pinch_event.value,
            },
            "gesture": action_event.gesture_name,
            "cursor_screen": list(action_event.cursor_pos),
            "raw_screen": list(action_event.raw_screen_pos),
            "filtered_screen": list(action_event.filtered_screen_pos),
            "filter": {
                "type": self.config.filters.filter_type,
                "fc_min": self.config.filters.fc_min,
                "beta": self.config.filters.beta,
                "d_cutoff": self.config.filters.d_cutoff,
                "cutoff_hz": round(action_event.filter_cutoff_hz, 2),
                "speed_px_s": round(action_event.filter_speed, 1),
            },
            "intent": {
                "state": getattr(action_event, "intent_state", None),
                "transition_reason": getattr(action_event, "intent_transition_reason", ""),
                "decision_info": getattr(action_event, "intent_decision_info", None),
            },
            "dwell_progress": round(float(getattr(action_event, "dwell_progress", 0.0) or 0.0), 3),
            "action_dispatched": action_event.action_dispatched,
            "control_state": action_event.control_state.value,
            "frame_dropped": False,
        }
        if task_info is not None:
            record["task_info"] = task_info
            record["task_ground_truth"] = task_info
        if shadow_intent is not None:
            record["shadow_intent"] = shadow_intent
        intent_arbiter = getattr(action_event, "intent_arbiter", None)
        if intent_arbiter is not None:
            record["intent_arbiter"] = intent_arbiter

        self._enqueue_record(record, immediate_flush=False)

    def record_task_event(self, event_dict: Dict[str, Any]) -> None:
        """Append a labelled ground-truth task/trial event and flush immediately."""
        record = {
            "type": "task_event",
            "timestamp_ns": event_dict.get("timestamp_ns", time.perf_counter_ns()),
            **event_dict,
        }
        self._enqueue_record(record, immediate_flush=True)

    def update_camera_metadata(
        self,
        actual_fps: Optional[float] = None,
        actual_fourcc: Optional[str] = None,
        camera_resolution: Optional[Tuple[int, int]] = None,
    ) -> None:
        """Update negotiated camera hardware properties and record a metadata event."""
        if actual_fps is not None and actual_fps > 0:
            self.actual_fps = float(actual_fps)
        if actual_fourcc:
            self.actual_fourcc = str(actual_fourcc)
        if camera_resolution is not None:
            self.camera_resolution = (int(camera_resolution[0]), int(camera_resolution[1]))
        record = {
            "type": "camera_metadata",
            "timestamp_ns": time.perf_counter_ns(),
            "actual_fps": self.actual_fps,
            "actual_fourcc": self.actual_fourcc,
            "camera_resolution": list(self.camera_resolution),
        }
        self._enqueue_record(record, immediate_flush=True)

    def record_state_transition(self, event: StateTransitionEvent) -> None:
        """Append a safety state transition event and flush immediately."""
        record = {
            "type": "state_transition",
            "timestamp_ns": event.timestamp_ns,
            "old_state": event.old_state.value,
            "new_state": event.new_state.value,
            "trigger": event.trigger,
            "reason": event.reason,
        }
        self._enqueue_record(record, immediate_flush=True)

    def record_camera_event(self, status: str, detail: str = "") -> None:
        """Append a camera reconnection or failure event and flush immediately."""
        record = {
            "type": "camera_reconnect",
            "timestamp_ns": time.perf_counter_ns(),
            "status": status,
            "detail": detail,
        }
        self._enqueue_record(record, immediate_flush=True)

    def record_error(self, source: str, message: str) -> None:
        """Append an unhandled pipeline error event and flush immediately."""
        record = {
            "type": "error",
            "timestamp_ns": time.perf_counter_ns(),
            "source": source,
            "message": message,
        }
        self._enqueue_record(record, immediate_flush=True)

    def save_json(self, path: Path) -> None:
        """Export in-memory records to a standard JSON file (backward compatibility)."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(self.records, f, indent=2, default=str)

    @classmethod
    def load_json(cls, path: Path) -> List[Dict[str, Any]]:
        """Load records from a standard JSON file (backward compatibility)."""
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def close(self) -> None:
        """Flush all pending records and terminate the asynchronous writer thread."""
        if not self._is_recording:
            return

        end_record = {
            "type": "session_end",
            "timestamp_ns": time.perf_counter_ns(),
            "total_records": len(self.records),
            "dropped_records": self._dropped_write_records,
        }
        self._enqueue_record(end_record, immediate_flush=True)
        self._is_recording = False

        # Signal writer thread to finish
        self._write_queue.put(None)
        if self._writer_thread.is_alive():
            self._writer_thread.join(timeout=2.0)

        logger.info(
            f"Session recording closed. Saved {len(self.records)} records to {self.session_file_path}"
        )

    @classmethod
    def load_jsonl(cls, file_path: Path) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Parse a JSONL session file into header, frame records, and event records.

        Safely handles truncated or interrupted files.
        """
        header: Dict[str, Any] = {}
        frames: List[Dict[str, Any]] = []
        events: List[Dict[str, Any]] = []

        if not file_path.is_file():
            return (header, frames, events)

        with open(file_path, "r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, start=1):
                clean_line = line.strip()
                if not clean_line:
                    continue
                try:
                    record = json.loads(clean_line)
                except Exception as e:
                    logger.warning(f"Skipping malformed/truncated JSONL line {line_no} in {file_path.name}: {e}")
                    continue

                rec_type = record.get("type")
                if rec_type == "session_header":
                    header = record
                elif rec_type == "frame":
                    frames.append(record)
                else:
                    events.append(record)
        return (header, frames, events)


def load_jsonl(file_path: Path) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Module-level convenience wrapper for SessionRecorder.load_jsonl."""
    return SessionRecorder.load_jsonl(file_path)

