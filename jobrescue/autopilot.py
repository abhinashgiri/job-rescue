"""Autopilot: after each search, start applications for the best matches.

It only does what the user could do by hand (search, choose, press Apply) and goes through
the same checks. The questions, consents, human checks and the review before the final
submit are the apply agent's and stay as they are. It never changes a setting.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from . import config, db, repo, tracker
from .models import ACTIVE_STATUSES, WAITING_STATUSES, Settings

log = logging.getLogger(__name__)

DEFAULT_INTERVAL_MINUTES = 180
State = Literal["off", "idle", "searching", "applying", "waiting_for_you", "blocked"]


class AutopilotStatus(BaseModel):
    enabled: bool
    state: State
    reason: str = ""  # what stops it, or what the user should know about how it runs now
    next_search_at: str = ""
    interval_minutes: int = 0
    started_today: int = 0
    max_per_day: int = 0
    parked: int = 0
    queued: int = 0
    last_result: str = ""  # what came of the last search


class CannotRun(ValueError):
    """Autopilot cannot run now. The message is for the user."""


_last_result = ""


def interval_minutes(settings: Settings) -> int:
    """Minutes between scheduled searches; 0 = none."""
    if settings.search_interval_minutes > 0:
        return settings.search_interval_minutes
    return DEFAULT_INTERVAL_MINUTES if settings.autopilot_enabled else 0


def started_today() -> int:
    midnight = datetime.combine(datetime.now().date(), time()).astimezone(timezone.utc)
    with db.session() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM applications WHERE origin = 'autopilot' AND started_at >= ?",
            (midnight.strftime("%Y-%m-%dT%H:%M:%SZ"),),
        ).fetchone()[0]


# --- what stops it --------------------------------------------------------------


def _roles_with_resume() -> set[int]:
    return {t.id for t in repo.list_tracks() if t.has_resume and Path(t.resume_path).is_file()}


def _setup_problem(settings: Settings) -> str:
    """Something only the user can change."""
    if not config.get_profile().is_minimal():
        return "Your profile needs at least your first name and email."
    if not _roles_with_resume():
        return "No role has a resume yet."
    if not config.has_api_key():
        return "There is no Claude credential."
    if not settings.score_with_claude or settings.max_scores_per_search <= 0:
        return "Scoring is switched off, and autopilot chooses jobs by their score."
    return ""


def _limit_reached(settings: Settings) -> str:
    """Something that passes by itself."""
    if started_today() >= settings.autopilot_max_per_day:
        return f"The daily limit is reached: {settings.autopilot_max_per_day} started today. It goes on tomorrow."
    return tracker.budget_refusal()


def status() -> AutopilotStatus:
    from . import services

    settings = config.get_settings()
    counts = _active_counts()
    parked = sum(counts.get(s, 0) for s in WAITING_STATUSES)
    result = AutopilotStatus(
        enabled=settings.autopilot_enabled, state="off", next_search_at=services.next_search_at,
        interval_minutes=interval_minutes(settings), started_today=started_today(),
        max_per_day=settings.autopilot_max_per_day, parked=parked, queued=counts.get("queued", 0),
        last_result=_last_result,
    )  # fmt: skip
    if not settings.autopilot_enabled:
        result.last_result = ""
        return result
    limit = _limit_reached(settings)
    if problem := _setup_problem(settings):
        result.state, result.reason = "blocked", problem
        return result
    if parked >= settings.max_parked:
        result.state = "waiting_for_you"
        result.reason = f"{parked} applications wait for you, so no new one starts until you reply to one."
    elif services.search_running():
        result.state = "searching"
    elif counts.get("running", 0) + counts.get("submitting", 0) + result.queued:
        result.state = "applying"
    elif parked:
        result.state = "waiting_for_you"
    elif limit:
        result.state = "blocked"
    else:
        result.state = "idle"
    if not result.reason:
        result.reason = limit
    if not result.reason and settings.dry_run:
        result.reason = "Dry run is on, so autopilot only rehearses: it fills forms and never sends an application."
    return result


def _active_counts() -> dict[str, int]:
    marks = ",".join("?" * len(ACTIVE_STATUSES))
    with db.session() as conn:
        rows = conn.execute(
            f"SELECT status, COUNT(*) AS n FROM applications WHERE status IN ({marks}) GROUP BY status", ACTIVE_STATUSES
        ).fetchall()
    return {r["status"]: r["n"] for r in rows}


# --- choosing and starting ---------------------------------------------------------


def candidates(settings: Settings) -> list[int]:
    """Open, unhidden matches that score high enough and were not tried yet, best first.

    A job counts as tried after any application, whoever started it and however it ended:
    a failed form or a "don't submit" is for the user to look at, not to repeat. Two kinds
    do not count: a rehearsal once dry run is off, and one that the app itself cut short
    (closed, or out of budget) before anything was sent.
    """
    roles = _roles_with_resume()
    with db.session() as conn:
        rows = conn.execute(
            """
            SELECT j.id, j.track_id, j.ats FROM jobs j
            WHERE j.passed_filters = 1 AND j.closed_at = '' AND j.user_state != 'hidden'
              AND j.fit_track_id = j.track_id AND json_extract(j.fit, '$.score') >= ?
              AND NOT EXISTS (
                SELECT 1 FROM applications a WHERE a.job_id = j.id
                  AND NOT (a.dry_run = 1 AND ? = 0 AND a.finished_at != '')
                  AND NOT EXISTS (
                    SELECT 1 FROM application_events e WHERE e.application_id = a.id AND json_extract(e.data, '$.retry') = 1
                  )
              )
            ORDER BY json_extract(j.fit, '$.score') DESC, j.first_seen_at DESC, j.id DESC
            """,
            (settings.autopilot_min_fit, int(settings.dry_run)),
        ).fetchall()
        real_jobs = conn.execute("SELECT EXISTS (SELECT 1 FROM jobs WHERE ats != 'demo')").fetchone()[0]
    # The practice board is for trying things out: once there are real jobs, it gets none
    # of the day's applications.
    return [r["id"] for r in rows if r["track_id"] in roles and not (real_jobs and r["ats"] == "demo")]


async def after_search() -> list[int]:
    """Called after every search, scheduled or not. Returns the applications it queued."""
    global _last_result
    settings = config.get_settings()
    if not settings.autopilot_enabled:
        return []
    started: list[int] = []
    try:
        problem = _setup_problem(settings) or _limit_reached(settings)
        if not problem:
            started, problem = await _start_best(settings)
        _last_result = f"{len(started)} application{'' if len(started) == 1 else 's'} started." if started else problem
        log.info("autopilot: %d queued%s", len(started), "" if started else f" ({problem})")
    except Exception as exc:  # noqa: BLE001 - the search itself went well
        log.error("autopilot stopped: %s", type(exc).__name__)
        _last_result = "Autopilot ran into a problem. The app's log has the details."
    return started


async def _start_best(settings: Settings) -> tuple[list[int], str]:
    from fastapi import HTTPException

    from .api.jobs import ApplyIn, start_application

    chosen = candidates(settings)
    if not chosen:
        return [], f"No new match scored {settings.autopilot_min_fit} or more."
    left = settings.autopilot_max_per_day - started_today()
    started: list[int] = []
    skipped = ""
    for job_id in chosen:
        if len(started) >= left:
            break
        try:
            started.append(await start_application(job_id, ApplyIn(), origin="autopilot"))
        except HTTPException as exc:  # a duplicate, or something changed meanwhile
            skipped = str(exc.detail)
    return started, skipped


async def run_now() -> AutopilotStatus:
    """Search now, and start applications as after any search. Raises CannotRun."""
    from . import services

    settings = config.get_settings()
    if not settings.autopilot_enabled:
        raise CannotRun("Autopilot is off. Turn it on first.")
    if problem := _setup_problem(settings) or _limit_reached(settings):
        raise CannotRun(problem)
    if await services.start_search() is None:
        raise CannotRun("A search is already running. Autopilot chooses jobs when it is done.")
    return status()


# --- before you start: the facts that forms ask for most ----------------------------


@dataclass(frozen=True)
class _Fact:
    key: str
    label: str
    hint: str
    fields: tuple[str, ...] = ()  # profile fields; without any, the answer goes to the answer bank
    question: str = ""  # wording for the answer bank
    known_by: str = ""  # an answer saved for everywhere whose question matches this will do
    options: tuple[str, ...] = ()


DECLINE = "Prefer not to say"

FACTS = (
    _Fact("work_authorization", "Where you may work, and whether you need sponsorship",
          "For example: Indian citizen; no sponsorship needed in India.", ("work_authorization",),
          known_by=r"authori[sz]ed to work|work authori[sz]ation|right to work"),
    _Fact("notice_period", "Notice period", "For example: 60 days.", ("notice_period",), known_by=r"notice period"),
    _Fact("current_pay", "Current pay", "For example: INR 28 LPA. Write “Prefer not to say” to keep it private.",
          ("current_ctc",), known_by=r"current (ctc|salary|pay|compensation)"),
    _Fact("expected_pay", "Expected pay", "For example: INR 38 LPA, or “Open to discussion”.", ("expected_ctc",),
          known_by=r"(expected|desired) (ctc|salary|pay|compensation)|salary expectation"),
    _Fact("relocation", "Whether you would relocate", "For example: Yes, within India.", ("willing_to_relocate",),
          known_by=r"relocat"),
    _Fact("start_date", "Earliest start date", "Say it so that it stays true, for example: 60 days after an offer.",
          question="Earliest start date", known_by=r"start date|(when|how soon) can you (start|join)|availab"),
    _Fact("self_identification", "Gender, ethnicity, disability and veteran questions",
          "Employers may ask these and you never have to answer. This fills the ones you left empty in your profile. "
          "For other answers, edit the profile.",
          ("gender", "ethnicity", "disability_status", "veteran_status"), options=(DECLINE,)),
)  # fmt: skip

_SKIPPED = "preflight_skipped"  # kv: keys the user wants to be asked about each time


class PreflightItem(BaseModel):
    key: str
    label: str
    hint: str
    options: list[str] = Field(default_factory=list)
    answered: bool
    skipped: bool = False  # the user prefers to be asked each time


def preflight() -> list[PreflightItem]:
    profile = config.get_profile()
    skipped = db.kv_get(_SKIPPED, []) or []
    saved = [a.question for a in repo.list_answers() if a.scope == "global"]

    def answered(fact: _Fact) -> bool:
        if fact.fields and all(getattr(profile, name).strip() for name in fact.fields):
            return True
        return bool(fact.known_by) and any(re.search(fact.known_by, q, re.I) for q in saved)

    return [
        PreflightItem(
            key=f.key, label=f.label, hint=f.hint, options=list(f.options), answered=answered(f), skipped=f.key in skipped
        )
        for f in FACTS
    ]


def answer_preflight(key: str, value: Optional[str]) -> list[PreflightItem]:
    """Save one fact; None = ask each time. Raises ValueError."""
    fact = next((f for f in FACTS if f.key == key), None)
    if fact is None:
        raise ValueError("That is not one of the questions.")
    if value is None:
        db.kv_set(_SKIPPED, sorted({*(db.kv_get(_SKIPPED, []) or []), key}))
        return preflight()
    text = " ".join(value.split())
    if not text:
        raise ValueError("The answer is empty.")
    if fact.options and text not in fact.options:
        raise ValueError("Choose one of the options, or edit your profile.")
    if fact.fields:
        profile = config.get_profile()
        changes: dict[str, Any] = {n: text for n in fact.fields if len(fact.fields) == 1 or not getattr(profile, n).strip()}
        config.save_profile(profile.model_copy(update=changes))
    else:
        repo.add_answer(fact.question, text)
    db.kv_set(_SKIPPED, [k for k in db.kv_get(_SKIPPED, []) or [] if k != key])
    return preflight()
