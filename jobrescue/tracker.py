"""Bookkeeping around applications: duplicates, the daily token budget, manual records, CSV."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import date, datetime, time, timezone
from typing import Optional

from . import config, db, repo
from .models import ACTIVE_STATUSES, Application, Job

# --- dates ----------------------------------------------------------------------
#
# Timestamps are stored in UTC; "today" and calendar dates are the server's local ones
# (its time zone, or the one in the variable TZ).


def _utc(local: datetime) -> str:
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def start_of_today(now: Optional[datetime] = None) -> str:
    """The last local midnight as a stored timestamp. Every daily limit counts from here."""
    today = (now or datetime.now(timezone.utc)).astimezone().date()
    return _utc(datetime.combine(today, time()))


def local_date(timestamp: str) -> str:
    """The local calendar date of a stored timestamp, "" when there is none."""
    try:
        return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone().date().isoformat()
    except ValueError:
        return ""


def parse_date(text: str) -> date:
    """A strict YYYY-MM-DD date. Raises ValueError."""
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", text, re.ASCII):
        raise ValueError("not a YYYY-MM-DD date")
    return date.fromisoformat(text)


# --- duplicates -----------------------------------------------------------------


def _words(text: str) -> str:
    # "+", "#" stay: C, C++ and C# are different jobs.
    return " ".join(re.sub(r"[^\w+#]+", " ", unicodedata.normalize("NFKC", text).casefold()).split())


def normalise_title(title: str) -> str:
    """Titles that differ only in case, punctuation or "Sr."/"Senior" compare equal."""
    short = {"sr": "senior", "jr": "junior"}
    return " ".join(short.get(word, word) for word in _words(title).split())


def _same_company(job: Job, name: str, ats: str, token: str) -> bool:
    # "other" jobs come from a pasted link, so their token does not identify an employer.
    if job.ats != "other" and (ats, token) == (job.ats, job.company_token):
        return True
    return bool(_words(name)) and _words(name) == _words(job.company)


def find_duplicate(job: Job, *, include_active: bool = False) -> Optional[Application]:
    """The latest submitted application for this job, or for the same title at the same
    company. `include_active` also counts ones that are queued or running."""
    statuses = ("submitted", *(ACTIVE_STATUSES if include_active else ()))
    with db.session() as conn:
        rows = conn.execute(
            "SELECT a.id, a.job_id, j.company, j.ats, j.company_token, j.title "
            "FROM applications a JOIN jobs j ON j.id = a.job_id "
            f"WHERE a.status IN ({','.join('?' * len(statuses))}) ORDER BY a.job_id = ? DESC, a.id DESC",
            (*statuses, job.id),
        ).fetchall()
    title = normalise_title(job.title)
    for row in rows:
        if row["job_id"] == job.id or (
            title
            and normalise_title(row["title"]) == title
            and _same_company(job, row["company"], row["ats"], row["company_token"])
        ):
            return repo.get_application(row["id"])
    return None


def duplicate_message(job: Job, found: Application) -> str:
    if found.status != "submitted":
        return "Another application for the same title at this company is already in progress."
    when = local_date(found.finished_at or found.updated_at)
    on = f" on {when}" if when else ""
    if found.job_id == job.id:
        return f"You already applied for this job{on}."
    where = f" ({found.job.location})" if found.job and found.job.location else ""
    return f"You already applied for the same title at {job.company}{where}{on}."


# --- daily token budget ---------------------------------------------------------


def tokens_today() -> int:
    """Tokens used by applications started today, cached ones included."""
    with db.session() as conn:
        return conn.execute(
            "SELECT COALESCE(SUM(input_tokens + cache_read_tokens + output_tokens), 0) "
            "FROM applications WHERE started_at >= ?",
            (start_of_today(),),
        ).fetchone()[0]


def budget_refusal() -> str:
    """Why no new application may start now, or "" when one may."""
    budget = config.get_settings().daily_token_budget
    if budget <= 0:
        return ""
    used = tokens_today()
    if used < budget:
        return ""
    return (
        f"Today's token budget is used up: {used:,} of {budget:,} tokens. "
        "Raise it under Settings, or apply again tomorrow."
    )


# --- applications made by hand --------------------------------------------------


def record_manual(job: Job, applied_on: Optional[date], notes: str) -> Application:
    # Noon, so the date stays the same in most time zones.
    past = applied_on is not None and applied_on < datetime.now().date()
    when = _utc(datetime.combine(applied_on, time(12))) if past else db.now()
    app = repo.create_application(job.id, job.track_id, "review", False, model="", status="submitted")
    with db.session() as conn:
        conn.execute(
            "UPDATE applications SET started_at = ?, finished_at = ?, stage_updated_at = ?, notes = ?, summary = ? "
            "WHERE id = ?",
            (when, when, when, notes, "You applied yourself and recorded it here.", app.id),
        )
    repo.add_event(app.id, "note", "Recorded by hand: you applied outside Job Rescue.", data={"manual": True})
    done = repo.get_application(app.id, with_events=True)
    assert done is not None
    return done


# --- CSV ------------------------------------------------------------------------

CSV_COLUMNS = (
    "Job title", "Company", "Location", "Job URL", "Status", "Stage", "Applied date", "Role",
    "Notes", "Next step", "Follow-up date", "Tokens",
)  # fmt: skip


def _cell(value: object) -> str:
    """Job boards supply some of this text, and a spreadsheet would run it as a formula."""
    text = str(value)
    return "'" + text if text.lstrip()[:1] in ("=", "+", "-", "@") else text


def export_csv() -> str:
    roles = {track.id: track.name for track in repo.list_tracks()}
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    for app in repo.list_applications():
        job = app.job
        applied = local_date(app.finished_at or app.updated_at) if app.status == "submitted" else ""
        writer.writerow([_cell(value) for value in (
            job.title if job else "", job.company if job else "", job.location if job else "", job.url if job else "",
            app.status, app.stage, applied, roles.get(app.track_id, ""), app.notes, app.next_step, app.follow_up_on,
            app.input_tokens + app.cache_read_tokens + app.output_tokens,
        )])  # fmt: skip
    return out.getvalue()
