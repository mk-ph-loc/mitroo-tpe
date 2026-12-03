"""Τεστ ρύθμισης logging (M1-T02)."""

import logging
from pathlib import Path

from app.config import LoggingSection
from app.log import logging_dict, setup_logging


def test_stderr_only_by_default() -> None:
    cfg = LoggingSection()
    assert set(logging_dict(cfg)["handlers"]) == {"stderr"}


def test_file_handler_writes_log(tmp_path: Path) -> None:
    log_file = tmp_path / "log" / "app.log"
    setup_logging(LoggingSection(level="INFO", file=log_file))
    logging.getLogger("app.test").info("δοκιμή ελληνικών")
    logging.getLogger("app.test").debug("δεν γράφεται")
    for h in logging.getLogger("app").handlers:
        h.flush()
    text = log_file.read_text(encoding="utf-8")
    assert "δοκιμή ελληνικών" in text
    assert "δεν γράφεται" not in text
    setup_logging(LoggingSection())  # κλείσιμο/επαναφορά handlers


def test_uvicorn_handlers_untouched() -> None:
    """Η ρύθμιση δεν αφαιρεί τους handlers του uvicorn (logs εκκίνησης/πρόσβασης)."""
    uv = logging.getLogger("uvicorn.test-sentinel")
    sentinel = logging.NullHandler()
    uv.addHandler(sentinel)
    try:
        setup_logging(LoggingSection())
        assert sentinel in uv.handlers
    finally:
        uv.removeHandler(sentinel)
