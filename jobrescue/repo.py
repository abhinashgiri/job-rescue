"""Row <-> model helpers shared by the API, the search and the apply agent.

FOUNDATION file: see ARCHITECTURE.md before changing. Every function opens its own
short-lived connection, so they are safe to call from any task.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any, Iterable, Optional

from . import config, db, events, pricing
from .models import (
    Answer,
    Application,
    ApplicationEvent,
    Company,
    FilledField,
    FitScore,
    Job,
    JobSummary,
    PayRange,
    PendingRequest,
    Track,
    WAITING_STATUSES,
)

# --- tracks -------------------------------------------------------------------


def row_to_track(row: sqlite3.Row) -> Track:
    return Track(
        id=row["id"],
        name=row["name"],
        title_keywords=db.loads(row["title_keywords"], []),
        exclude_keywords=db.loads(row["exclude_keywords"], []),
        notes=row["notes"],
        resume_filename=row["resume_filename"],
        resume_path=row["resume_path"],
        resume_text=row["resume_text"],
        created_at=row["created_at"],
    )


def list_tracks() -> list[Track]:
    with db.session() as conn:
        rows = conn.execute("SELECT * FROM tracks ORDER BY id").fetchall()
    return [row_to_track(r) for r in rows]


def get_track(track_id: Optional[int]) -> Optional[Track]:
    if track_id is None:
        return None
    with db.session() as conn:
        row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
    return row_to_track(row) if row else None


# --- companies ----------------------------------------------------------------


def row_to_company(row: sqlite3.Row) -> Company:
    return Company(
        id=row["id"],
        name=row["name"],
        ats=row["ats"],
        token=row["token"],
        careers_url=row["careers_url"],
        config=db.loads(row["config"], {}) or {},
        enabled=bool(row["enabled"]),
        source=row["source"],
        last_ok_at=row["last_ok_at"],
        last_error=row["last_error"],
        last_job_count=row["last_job_count"],
    )


def list_companies(enabled_only: bool = False) -> list[Company]:
    sql = "SELECT * FROM companies" + (" WHERE enabled = 1" if enabled_only else "") + " ORDER BY name COLLATE NOCASE"
    with db.session() as conn:
        rows = conn.execute(sql).fetchall()
    return [row_to_company(r) for r in rows]


def upsert_company(company: Company) -> Company:
    """Insert, or return the existing row with the same (ats, token). An existing row
    keeps its values, except that an empty config takes the new one."""
    with db.session() as conn:
        conn.execute(
            "INSERT INTO companies (name, ats, token, careers_url, enabled, source, config) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(ats, token) DO UPDATE SET config = excluded.config WHERE companies.config = '{}'",
            (company.name, company.ats, company.token, company.careers_url, int(company.enabled), company.source,
             db.dumps(company.config)),
        )
        row = conn.execute("SELECT * FROM companies WHERE ats = ? AND token = ?", (company.ats, company.token)).fetchone()
    return row_to_company(row)


# --- jobs ---------------------------------------------------------------------

JOB_SELECT = """
SELECT j.*, t.name AS track_name,
       (SELECT a.id FROM applications a WHERE a.job_id = j.id ORDER BY a.id DESC LIMIT 1) AS application_id,
       (SELECT a.status FROM applications a WHERE a.job_id = j.id ORDER BY a.id DESC LIMIT 1) AS application_status
FROM jobs j LEFT JOIN tracks t ON t.id = j.track_id
"""


def row_to_job(row: sqlite3.Row, *, with_description: bool = True) -> Job:
    keys = row.keys()
    pay = db.loads(row["pay"])
    fit = db.loads(row["fit"])
    remote = row["remote"]
    return Job(
        id=row["id"],
        ats=row["ats"],
        company=row["company"],
        company_token=row["company_token"],
        external_id=row["external_id"],
        title=row["title"],
        location=row["location"],
        remote=None if remote is None else bool(remote),
        url=row["url"],
        apply_url=row["apply_url"],
        description_text=row["description_text"] if with_description else "",
        department=row["department"],
        posted_at=row["posted_at"],
        updated_at=row["updated_at"],
        pay=PayRange.model_validate(pay) if pay else None,
        first_seen_at=row["first_seen_at"],
        last_seen_at=row["last_seen_at"],
        closed_at=row["closed_at"],
        track_id=row["track_id"],
        track_name=(row["track_name"] or "") if "track_name" in keys else "",
        passed_filters=bool(row["passed_filters"]),
        filter_reasons=db.loads(row["filter_reasons"], []),
        filter_notes=db.loads(row["filter_notes"], []),
        fit=FitScore.model_validate(fit) if fit else None,
        user_state=row["user_state"],
        application_id=row["application_id"] if "application_id" in keys else None,
        application_status=(row["application_status"] or "") if "application_status" in keys else "",
    )


def get_job(job_id: int) -> Optional[Job]:
    with db.session() as conn:
        row = conn.execute(JOB_SELECT + " WHERE j.id = ?", (job_id,)).fetchone()
    return row_to_job(row) if row else None


# --- answer bank --------------------------------------------------------------


def list_answers() -> list[Answer]:
    with db.session() as conn:
        rows = conn.execute("SELECT * FROM answers ORDER BY id DESC").fetchall()
    return [Answer(**dict(r)) for r in rows]


def add_answer(question: str, answer: str, scope: str = "global") -> Answer:
    """Save an answer; a later answer to the same question in the same scope replaces it."""
    question = " ".join(question.split())
    with db.session() as conn:
        conn.execute(
            "DELETE FROM answers WHERE lower(question) = lower(?) AND scope = ?", (question, scope)
        )
        cur = conn.execute(
            "INSERT INTO answers (question, answer, scope, created_at) VALUES (?,?,?,?)",
            (question, answer, scope, db.now()),
        )
        row = conn.execute("SELECT * FROM answers WHERE id = ?", (cur.lastrowid,)).fetchone()
    return Answer(**dict(row))


# --- applications -------------------------------------------------------------


def row_to_application(row: sqlite3.Row) -> Application:
    pending = db.loads(row["pending"])
    keys = row.keys()
    job = None
    if "job_title" in keys and row["job_title"] is not None:
        job = JobSummary(
            id=row["job_id"],
            title=row["job_title"],
            company=row["job_company"],
            location=row["job_location"] or "",
            url=row["job_url"] or "",
        )
    return Application(
        id=row["id"],
        job_id=row["job_id"],
        track_id=row["track_id"],
        status=row["status"],
        mode=row["mode"],
        dry_run=bool(row["dry_run"]),
        origin=row["origin"],
        started_at=row["started_at"],
        updated_at=row["updated_at"],
        finished_at=row["finished_at"],
        summary=row["summary"],
        error=row["error"],
        pending=PendingRequest.model_validate(pending) if pending else None,
        filled=[FilledField.model_validate(f) for f in db.loads(row["filled"], [])],
        steps=row["steps"],
        input_tokens=row["input_tokens"],
        cache_read_tokens=row["cache_read_tokens"],
        output_tokens=row["output_tokens"],
        model=row["model"],
        estimated_cost=pricing.estimate(
            row["model"], row["input_tokens"], row["cache_read_tokens"], row["output_tokens"]
        ),
        # Ones submitted before stages existed have none stored.
        stage=row["stage"] or ("applied" if row["status"] == "submitted" else ""),
        stage_updated_at=row["stage_updated_at"],
        notes=row["notes"],
        next_step=row["next_step"],
        follow_up_on=row["follow_up_on"],
        job=job,
    )


APPLICATION_SELECT = """
SELECT a.*, j.title AS job_title, j.company AS job_company, j.location AS job_location, j.url AS job_url
FROM applications a LEFT JOIN jobs j ON j.id = a.job_id
"""


_STAGE_SQL = "CASE WHEN a.stage = '' AND a.status = 'submitted' THEN 'applied' ELSE a.stage END"


def list_applications(*, stage: str = "", status: str = "", q: str = "") -> list[Application]:
    where, params = ["1 = 1"], []  # type: list[str], list[Any]
    if stage:
        where.append(f"{_STAGE_SQL} = ?")
        params.append(stage)
    if status:
        where.append("a.status = ?")
        params.append(status)
    if q.strip():
        pattern = "%" + re.sub(r"([\\%_])", r"\\\1", q.strip()) + "%"
        columns = ("j.title", "j.company", "j.location", "a.notes", "a.next_step")
        where.append("(" + " OR ".join(rf"{c} LIKE ? ESCAPE '\'" for c in columns) + ")")
        params += [pattern] * len(columns)
    with db.session() as conn:
        rows = conn.execute(
            APPLICATION_SELECT + f" WHERE {' AND '.join(where)} ORDER BY a.id DESC", params
        ).fetchall()
    return [row_to_application(r) for r in rows]


def list_waiting() -> list[Application]:
    """Applications that wait for the user, the one that has waited longest first."""
    marks = ",".join("?" * len(WAITING_STATUSES))
    with db.session() as conn:
        rows = conn.execute(
            APPLICATION_SELECT + f" WHERE a.status IN ({marks}) AND a.pending IS NOT NULL ORDER BY a.updated_at, a.id",
            WAITING_STATUSES,
        ).fetchall()
    return [row_to_application(r) for r in rows]


def get_application(application_id: int, *, with_events: bool = False) -> Optional[Application]:
    with db.session() as conn:
        row = conn.execute(APPLICATION_SELECT + " WHERE a.id = ?", (application_id,)).fetchone()
        if not row:
            return None
        app = row_to_application(row)
        if with_events:
            ev_rows = conn.execute(
                "SELECT * FROM application_events WHERE application_id = ? ORDER BY id", (application_id,)
            ).fetchall()
            app.events = [
                ApplicationEvent(
                    id=r["id"],
                    application_id=r["application_id"],
                    ts=r["ts"],
                    kind=r["kind"],
                    message=r["message"],
                    data=db.loads(r["data"], {}),
                    screenshot=r["screenshot"],
                )
                for r in ev_rows
            ]
    return app


def create_application(
    job_id: int,
    track_id: Optional[int],
    mode: str,
    dry_run: bool,
    *,
    model: Optional[str] = None,
    status: str = "queued",
    origin: str = "user",
) -> Application:
    """`model` defaults to the one in Settings."""
    ts = db.now()
    model = config.get_settings().model if model is None else model
    stage, stage_ts = ("applied", ts) if status == "submitted" else ("", "")
    with db.session() as conn:
        cur = conn.execute(
            "INSERT INTO applications (job_id, track_id, status, mode, dry_run, started_at, updated_at, model, "
            "stage, stage_updated_at, origin) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, track_id, status, mode, int(dry_run), ts, ts, model, stage, stage_ts, origin),
        )
        application_id = cur.lastrowid
    app = get_application(application_id)
    assert app is not None
    events.publish("application", {"id": app.id, "status": app.status, "job_id": job_id})
    return app


_APPLICATION_COLUMNS = {
    "status", "summary", "error", "pending", "filled", "steps", "input_tokens", "output_tokens", "finished_at",
    "cache_read_tokens", "model", "stage", "stage_updated_at", "notes", "next_step", "follow_up_on",
}


def update_application(application_id: int, **fields: Any) -> Optional[Application]:
    """Update columns and tell the UI. `pending` takes a PendingRequest or None;
    `filled` takes a list[FilledField]."""
    unknown = set(fields) - _APPLICATION_COLUMNS
    if unknown:
        raise ValueError(f"unknown application columns: {sorted(unknown)}")
    if "pending" in fields:
        pending = fields["pending"]
        fields["pending"] = db.dumps(pending.model_dump()) if pending is not None else None
    if "filled" in fields:
        filled: Iterable[FilledField] = fields["filled"]
        fields["filled"] = db.dumps([f.model_dump() for f in filled])
    fields["updated_at"] = db.now()
    assignments = ", ".join(f"{name} = ?" for name in fields)
    with db.session() as conn:
        conn.execute(f"UPDATE applications SET {assignments} WHERE id = ?", (*fields.values(), application_id))
        if fields.get("status") == "submitted":
            conn.execute(
                "UPDATE applications SET stage = 'applied', stage_updated_at = ? WHERE id = ? AND stage = ''",
                (fields["updated_at"], application_id),
            )
    app = get_application(application_id)
    if app is not None:
        events.publish("application", {"id": app.id, "status": app.status, "job_id": app.job_id})
    return app


def add_event(
    application_id: int,
    kind: str,
    message: str = "",
    *,
    data: Optional[dict[str, Any]] = None,
    screenshot: str = "",
) -> ApplicationEvent:
    ts = db.now()
    with db.session() as conn:
        cur = conn.execute(
            "INSERT INTO application_events (application_id, ts, kind, message, data, screenshot) VALUES (?,?,?,?,?,?)",
            (application_id, ts, kind, message, db.dumps(data or {}), screenshot),
        )
        event_id = cur.lastrowid
    event = ApplicationEvent(
        id=event_id, application_id=application_id, ts=ts, kind=kind, message=message, data=data or {}, screenshot=screenshot
    )
    events.publish("application", {"id": application_id, "event": event.model_dump()})
    return event
