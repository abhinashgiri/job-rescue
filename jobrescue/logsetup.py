"""Log lines for a hosted app: everything worth knowing goes to stdout, for the host's viewer.

Only server mode uses this. The local app keeps its quiet terminal and the log file that
apply/runlog.py writes. Lines hold names, counts and states; never arguments or page text.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sys
from typing import Any, Optional

from . import events, repo
from .apply import runlog
from .models import Company

log = logging.getLogger("jobrescue.search.summary")

_run_log = logging.getLogger("jobrescue.apply.run")  # does not propagate, so it needs the handler too
_handler: Optional[logging.Handler] = None
_FRAME = re.compile(r'  File "[^"]+", line \d+, in \S+')
_TYPE_LINE = re.compile(r"[A-Za-z_][\w.]*(?=:|$)")


class _StdoutFormatter(runlog._Formatter):
    """The file's redaction (API keys masked, tracebacks without exception text), and one
    step more: the run log's tracebacks lose the exceptions' own words, which may quote a page."""

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        if "\nTraceback (most recent call last)" not in text:
            return text
        first, *rest = text.splitlines()
        kept = [first]
        for line in rest:
            if _FRAME.fullmatch(line):
                kept.append(line)
            elif line and not line[0].isspace() and (name := _TYPE_LINE.match(line)):
                kept.append(name.group())
        return "\n".join(kept)


def attach_stdout() -> None:
    """Send the app's own loggers to stdout at INFO. Calling it again changes nothing."""
    global _handler
    if _handler is not None:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_StdoutFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    app = logging.getLogger("jobrescue")
    app.setLevel(logging.INFO)
    app.propagate = False  # the root handler would print each line again, without the redaction
    app.addHandler(handler)
    _run_log.addHandler(handler)
    _handler = handler


def detach_stdout() -> None:
    global _handler
    if _handler is None:
        return
    app = logging.getLogger("jobrescue")
    app.removeHandler(_handler)
    _run_log.removeHandler(_handler)
    app.setLevel(logging.NOTSET)
    app.propagate = True
    _handler = None


# --- search sweeps ----------------------------------------------------------------


def _company_line(company: Company, started_at: str) -> str:
    if company.last_error:
        error = " ".join(company.last_error.splitlines()[:1])[:200]
        result = f"error: {error}" + ("" if company.enabled else " (switched off)")
    elif company.last_ok_at and company.last_ok_at >= started_at:
        result = f"{company.last_job_count} jobs"
    else:
        result = "not read"
    return f"search: {company.ats}/{company.token}: {result}"


def log_sweep(status: dict[str, Any], asked: set[Optional[int]]) -> None:
    started_at = str(status.get("started_at", ""))
    for company in repo.list_companies():
        if company.id in asked:
            log.info("%s", _company_line(company, started_at))
    log.info(
        "search: %s, %s companies, %s jobs seen, %s new, %s matched, %s scored",
        *(status.get(k, "?") for k in ("phase", "companies_total", "jobs_seen", "jobs_new", "jobs_matched", "jobs_scored")),
    )


async def follow_searches() -> None:
    """Log a summary after each sweep. Listens to the search's own events, so it needs no
    hook inside the search."""
    asked: Optional[set[Optional[int]]] = None
    with events.Subscription(maxsize=5000) as subscription:
        async for topic, payload in subscription.stream(3600):
            if topic != "search" or not isinstance(payload, dict):
                continue
            try:
                if payload.get("running"):
                    if asked is None:  # before a wrong board can be switched off by this sweep
                        asked = {c.id for c in repo.list_companies(enabled_only=True) if c.ats != "manual"}
                elif asked is not None:
                    done, asked = asked, None
                    await asyncio.to_thread(log_sweep, payload, done)
            except Exception:
                log.exception("could not log the search summary")
