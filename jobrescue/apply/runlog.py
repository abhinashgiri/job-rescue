"""A small local log of apply runs, so a failed run can be understood afterwards.

It holds one line per model turn and per tool call (names and counts, never arguments)
and the traceback of an unexpected error. Everything written about a run goes through
the run's Redactor first, so a typed password cannot end up here.
"""

from __future__ import annotations

import logging
import re
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, Optional

from .. import config

MAX_BYTES = 1_000_000
BACKUPS = 3

_app = logging.getLogger("jobrescue")
_run = logging.getLogger("jobrescue.apply.run")
_run.setLevel(logging.INFO)
_run.propagate = False  # file only: these lines would clutter the terminal

_API_KEY = re.compile(r"sk-ant-[\w-]+")

_handler: Optional[RotatingFileHandler] = None


def log_path() -> Path:
    return config.data_dir() / "logs" / "jobrescue.log"


def _bare_traceback(exc: BaseException) -> str:
    """Traceback with type names only: an exception's text may repeat something secret."""
    parts: list[str] = []
    seen: set[int] = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        parts.append("".join(traceback.format_tb(current.__traceback__)) + type(current).__name__)
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return "\n\nwhich followed from:\n\n".join(parts)


class _Formatter(logging.Formatter):
    """Log calls elsewhere in the app have no redactor, so their exceptions lose their text."""

    def formatException(self, ei) -> str:  # noqa: N802 - logging's name
        return _bare_traceback(ei[1]) if ei[1] is not None else ""

    def format(self, record: logging.LogRecord) -> str:
        # Another handler may have cached the full text of the exception on the record.
        cached, record.exc_text = record.exc_text, None
        try:
            return _API_KEY.sub("•••", super().format(record))
        finally:
            record.exc_text = cached


def attach() -> bool:
    """Open the log file on first use. False when it cannot be written; a run never fails over that."""
    global _handler
    try:
        path = log_path()
        if _handler is not None:
            if Path(_handler.baseFilename) == path.absolute():
                return True
            detach()
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
    except OSError:
        return False
    handler.setFormatter(_Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    _app.addHandler(handler)
    _run.addHandler(handler)
    _handler = handler
    return True


def detach() -> None:
    global _handler
    if _handler is not None:
        _app.removeHandler(_handler)
        _run.removeHandler(_handler)
        _handler.close()
        _handler = None


def info(application_id: int, message: str) -> None:
    if attach():
        _run.info("application %s: %s", application_id, message)


def unexpected(application_id: int, exc: BaseException, redact: Optional[Callable[[str], str]] = None) -> str:
    """Log the traceback; returns the sentence that points the user to it ("" if there is no log)."""
    if not attach():
        return ""
    if redact is not None:
        text = redact("".join(traceback.format_exception(exc)).rstrip())
    else:
        text = _bare_traceback(exc)
    _run.error("application %s: stopped by an unexpected error\n%s", application_id, text)
    return see_log()


def see_log() -> str:
    return f"Details are in {log_path()}."
