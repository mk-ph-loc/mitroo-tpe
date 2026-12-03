"""Ρύθμιση logging: stderr (→ journald στο LXC) και προαιρετικά αρχείο με εναλλαγή."""

from __future__ import annotations

import logging.config
from typing import Any

from app.config import LoggingSection

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def logging_dict(cfg: LoggingSection) -> dict[str, Any]:
    """Παράγει το dict για `logging.config.dictConfig`."""
    handlers: dict[str, dict[str, Any]] = {
        "stderr": {"class": "logging.StreamHandler", "formatter": "default"},
    }
    if cfg.file is not None:
        handlers["file"] = {
            "class": "logging.handlers.RotatingFileHandler",
            "formatter": "default",
            "filename": str(cfg.file),
            "maxBytes": cfg.max_kb * 1024,
            "backupCount": cfg.backups,
            "encoding": "utf-8",
        }
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"default": {"format": LOG_FORMAT}},
        "handlers": handlers,
        "loggers": {
            # Μόνο ο logger «app»: τα logs του uvicorn μένουν όπως τα ρυθμίζει ο ίδιος
            # (αλλιώς το dictConfig θα αφαιρούσε τους handlers του).
            "app": {"level": cfg.level, "handlers": list(handlers), "propagate": False},
        },
    }


def setup_logging(cfg: LoggingSection) -> None:
    """Εφαρμόζει τη ρύθμιση logging (δημιουργεί τον φάκελο του αρχείου αν χρειάζεται)."""
    if cfg.file is not None:
        cfg.file.parent.mkdir(parents=True, exist_ok=True)
    logging.config.dictConfig(logging_dict(cfg))
