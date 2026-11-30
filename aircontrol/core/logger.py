"""Structured logging utility with stage markers and timing precision."""

from __future__ import annotations

import logging
import sys
from typing import Optional, TextIO

_LOG_FORMAT = "[%(asctime)s.%(msecs)03d] [%(levelname)s] [%(name)s:%(funcName)s]: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def configure_logging(level: int = logging.INFO, stream: Optional[TextIO] = None) -> None:
    """Configure root logger with unified timestamps and format."""
    target_stream = stream or sys.stdout
    handler = logging.StreamHandler(target_stream)
    formatter = logging.Formatter(fmt=_LOG_FORMAT, datefmt=_DATE_FORMAT)
    handler.setFormatter(formatter)

    root = logging.getLogger("aircontrol")
    root.setLevel(level)
    # Avoid duplicate handlers on re-configuration
    if not root.handlers:
        root.addHandler(handler)
    else:
        root.handlers[0] = handler


def get_logger(name: str) -> logging.Logger:
    """Obtain a logger prefixed with the aircontrol namespace."""
    if not name.startswith("aircontrol"):
        name = f"aircontrol.{name}"
    return logging.getLogger(name)
