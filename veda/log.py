"""Logging setup: rotating file log with full detail, brief console output."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

LOGGER_NAME = "veda"
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def setup_logging(cfg: dict[str, Any]) -> Path:
    """Configure the `veda` logger and return the log file path. Safe to call more than once."""
    log_dir = Path(cfg["paths"]["log_dir"])
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "veda.log"
    opts = cfg.get("logging", {})

    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        if getattr(handler, "_veda", False):
            logger.removeHandler(handler)
            handler.close()
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=int(opts.get("max_bytes", 1_000_000)),
        backupCount=int(opts.get("backups", 3)),
        encoding="utf-8",
    )
    file_handler.setLevel(level_from_name(opts.get("level", "INFO")))
    file_handler.setFormatter(logging.Formatter(_FORMAT))

    console = logging.StreamHandler()
    console.setLevel(level_from_name(opts.get("console_level", "WARNING")))
    console.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))

    for handler in (file_handler, console):
        handler._veda = True  # marker: a second call replaces these instead of duplicating
        logger.addHandler(handler)
    return log_file


def level_from_name(name: str) -> int:
    """Convert a level name like 'info' to a logging constant (INFO if unknown)."""
    value = logging.getLevelName(str(name).upper())
    return value if isinstance(value, int) else logging.INFO
