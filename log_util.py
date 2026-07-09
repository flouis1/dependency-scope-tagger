"""Simple stderr logging without leaking exception details."""

from __future__ import annotations

import logging
import sys

_LOGGER_NAME = "npm_priority_check"


def configure_logging() -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


def log_info(message: str) -> None:
    logging.getLogger(_LOGGER_NAME).info(message)


def log_warning(message: str) -> None:
    logging.getLogger(_LOGGER_NAME).warning(message)
