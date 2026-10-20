"""Evaluation and standardized interaction task runner package for AirControl AI."""

from aircontrol.evaluation.tasks import (
    InteractionTaskRunner,
    TASK_MODES,
    TaskTrialSpec,
    compute_shannon_fitts_id,
)

__all__ = [
    "InteractionTaskRunner",
    "TASK_MODES",
    "TaskTrialSpec",
    "compute_shannon_fitts_id",
]
