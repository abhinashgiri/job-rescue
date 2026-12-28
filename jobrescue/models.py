"""Shared data models. FOUNDATION file: see ARCHITECTURE.md before changing."""

from __future__ import annotations

import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

# ----------------------------------------------------------------------------
# Settings, profile, answer bank
# ----------------------------------------------------------------------------

ApplyMode = Literal["review", "auto"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]


class Settings(BaseModel):
    model: str = "claude-opus-5-6"
    effort: Effort = "medium"
    apply_mode: ApplyMode = "review"
    # Dry run fills forms but never submits, whatever apply_mode says. On by default.
    dry_run: bool = True
    # Ask Claude for a fit score on roles that pass the hard filters.
    score_with_claude: bool = True
    max_scores_per_search: int = 40
    max_agent_steps: int = 80
    search_interval_minutes: int = 0  # 0 = only when the user presses Search
    include_demo_board: bool = True  # show the built-in practice board in search
    # Model for fit scores and for reading a profile from a resume; "" = same as `model`.
    scoring_model: str = ""
    # New applications are refused once today's have used this many tokens; 0 = no limit.
    daily_token_budget: int = Field(default=0, ge=0)
    notify_new_matches: bool = False  # push an alert when a search finds new matches
    # Autopilot (autopilot.py): after each search, start applications for the best matches.
    autopilot_enabled: bool = False
    autopilot_min_fit: int = Field(default=75, ge=0, le=100)
    autopilot_max_per_day: int = Field(default=5, ge=1, le=50)
    # Applications that may wait for the user at once, each in its own browser tab.
    max_parked: int = Field(default=6, ge=1, le=20)
    park_timeout_hours: int = Field(default=48, ge=1, le=720)  # then a waiting one is ended
    notify_needs_you: bool = False  # push an alert when applications start waiting for the user
    # Where a remembered yes to a consent counts: only on the site it was given on, or on any
    # site that uses exactly the same words.
    consent_reuse: Literal["site", "same_wording"] = "site"
    # Read a site's emailed code from the mailbox set up in Settings. Takes effect only with
    # values that passed the test: ask apply.emailcodes.enabled(), not this field.
    email_codes_enabled: bool = False
    # Read-only, filled by the API layer; never stored.
    api_key_set: bool = False
    credential_source: str = ""  # "saved" | "environment" | "profile" | ""


class Education(BaseModel):
    school: str = ""
    degree: str = ""
    field: str = ""
    start_year: Optional[int] = None
    end_year: Optional[int] = None
    grade: str = ""


class Experience(BaseModel):
    company: str = ""
    title: str = ""
    location: str = ""
    start: str = ""  # "2023-07" or free text
    end: str = ""  # "" = present
    summary: str = ""


class Profile(BaseModel):
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    phone: str = ""
    city: str = ""
    state: str = ""
    country: str = ""
    postal_code: str = ""
    address_line: str = ""
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    current_company: str = ""
    current_title: str = ""
    years_experience: Optional[float] = None
    notice_period: str = ""  # e.g. "60 days"
    current_ctc: str = ""  # free text, e.g. "INR 28 LPA"
    expected_ctc: str = ""
    work_authorization: str = ""  # e.g. "Indian citizen; no sponsorship needed in India"
    willing_to_relocate: str = ""
    education: list[Education] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    # Voluntary self-identification answers; empty = ask the user (or decline).
    gender: str = ""
    disability_status: str = ""
    veteran_status: str = ""
    ethnicity: str = ""
    # Free-form facts the agent may use verbatim ("I have a valid passport", ...).
    extra_facts: list[str] = Field(default_factory=list)
    # A default cover letter / "why us" paragraph the agent may adapt lightly.
    cover_letter: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    def is_minimal(self) -> bool:
        return bool(self.first_name and self.email)


class Answer(BaseModel):
    id: Optional[int] = None
    question: str
    answer: str
    # "global", a host name like "boards.greenhouse.io" (consents), or "company:<name>" for
    # questions about one employer (apply/answerscope.py).
    scope: str = "global"
    created_at: str = ""


# ----------------------------------------------------------------------------
# Tracks (one resume per role), filters, companies
# ----------------------------------------------------------------------------


class TrackIn(BaseModel):
    name: str
    # A job belongs to the track when its title contains any of these (case-insensitive).
    title_keywords: list[str] = Field(default_factory=list)
    # ...and none of these.
    exclude_keywords: list[str] = Field(default_factory=list)
    notes: str = ""  # anything the fit scorer and the agent should know for this role


class Track(TrackIn):
    id: int
    resume_filename: str = ""
    resume_path: str = ""  # absolute path on disk; "" until a resume is uploaded
    resume_text: str = ""
    created_at: str = ""

    @property
    def has_resume(self) -> bool:
        return bool(self.resume_path)


class Filters(BaseModel):
    # Company name filters (case-insensitive substring match on company name).
    companies_include: list[str] = Field(default_factory=list)  # empty = any
    companies_exclude: list[str] = Field(default_factory=list)
    # Location: a job passes when its location contains any of these, or it is remote
    # and allow_remote is true. Empty = anywhere.
    locations: list[str] = Field(default_factory=list)
    allow_remote: bool = True
    # Base pay floor, annual, in pay_currency. 0 = no floor.
    min_base_pay: float = 0
    pay_currency: str = "INR"
    include_unknown_pay: bool = True
    # Words that must not appear in the title (e.g. "intern", "manager").
    title_exclude: list[str] = Field(default_factory=list)
    # Levels, read from the title. A word that one of the role's own title keywords contains
    # ("staff engineer", "engineering manager") is always allowed for that role.
    allow_unlevelled: bool = True  # titles that name no level ("Software Engineer, Payments")
    allow_staff: bool = False  # staff, principal, distinguished, fellow, architect
    allow_junior: bool = False  # junior, associate, level 1, intern, graduate
    allow_managers: bool = False  # manager, director, head of, vice president
    # Software titles of another kind (frontend, mobile, QA, data, embedded, sales...).
    allow_other_disciplines: bool = False
    # Only titles that name backend / platform / infrastructure / SRE / DevOps / cloud work.
    require_role_word: bool = False
    # Patterns (regular expressions, any case) on the title. An include match skips the
    # title rules above; the job still needs a role.
    title_include_patterns: list[str] = Field(default_factory=list)
    title_exclude_patterns: list[str] = Field(default_factory=list)
    # Drop roles that ask for more than this many years (None = no limit).
    max_years_required: Optional[int] = None
    # Only roles first posted/updated within this many days (0 = no limit).
    posted_within_days: int = 0
    # Minimum Claude fit score to show under Matches (0 = show all).
    min_fit_score: int = 0

    @field_validator("title_include_patterns", "title_exclude_patterns")
    @classmethod
    def _valid_patterns(cls, patterns: list[str]) -> list[str]:
        kept = [p.strip() for p in patterns if p.strip()]
        for pattern in kept:
            try:
                re.compile(pattern)
            except (re.error, OverflowError, RecursionError) as exc:
                raise ValueError(f'"{pattern}" is not a valid pattern') from exc
        return kept


Ats = Literal[
    "greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee", "workday", "eightfold", "oracle",
    "amazon", "atlassian", "gem", "demo", "other",
    "auto",  # board not known yet; a search looks for it (sources/discover.py)
    "manual",  # no public feed: never fetched, `careers_url` is a link to check by hand
]


class BoardRef(BaseModel):
    ats: Ats
    token: str
    name: str = ""
    config: dict[str, Any] = Field(default_factory=dict)  # see Company.config


class JobRef(BaseModel):
    ats: Ats
    token: str
    external_id: str


class Company(BaseModel):
    id: Optional[int] = None
    name: str
    ats: Ats
    token: str  # board token / company slug for the ATS API
    careers_url: str = ""
    # What an adapter needs besides the token (Workday url, Eightfold domain, search
    # `queries`...), plus `group`, `note` and what discovery found. See ARCHITECTURE.md.
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    source: Literal["seed", "user", "demo"] = "user"
    last_ok_at: str = ""
    last_error: str = ""
    last_job_count: int = 0


# ----------------------------------------------------------------------------
# Jobs and matching
# ----------------------------------------------------------------------------


class PayRange(BaseModel):
    min: Optional[float] = None
    max: Optional[float] = None
    currency: str = ""
    period: Literal["year", "month", "hour", ""] = ""

    def annual_min(self) -> Optional[float]:
        if self.min is None:
            return None
        return {"year": 1, "month": 12, "hour": 2080}.get(self.period or "year", 1) * self.min


class JobPosting(BaseModel):
    """What a source adapter returns for one open role."""

    ats: Ats
    company: str  # display name
    company_token: str
    external_id: str
    title: str
    location: str = ""
    remote: Optional[bool] = None
    url: str  # human page for the posting
    apply_url: str = ""  # direct application form if different from url
    description_text: str = ""  # plain text, HTML stripped
    department: str = ""
    posted_at: str = ""  # ISO-8601 if the source gives one
    updated_at: str = ""
    pay: Optional[PayRange] = None
    raw: dict[str, Any] = Field(default_factory=dict)


class FilterResult(BaseModel):
    passed: bool
    reasons: list[str] = Field(default_factory=list)  # why it failed (empty when passed)
    notes: list[str] = Field(default_factory=list)  # soft notes, e.g. "pay not listed"


class FitScore(BaseModel):
    score: int = Field(ge=0, le=100)
    verdict: Literal["strong", "good", "stretch", "poor"]
    summary: str  # one or two sentences
    strengths: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    years_required_min: Optional[int] = None
    pay_mentioned: str = ""  # verbatim pay text from the posting, "" if none


UserState = Literal["new", "saved", "hidden"]


class Job(BaseModel):
    """A stored job row (see db.jobs)."""

    id: int
    ats: Ats
    company: str
    company_token: str
    external_id: str
    title: str
    location: str = ""
    remote: Optional[bool] = None
    url: str
    apply_url: str = ""
    description_text: str = ""
    department: str = ""
    posted_at: str = ""
    updated_at: str = ""
    pay: Optional[PayRange] = None
    first_seen_at: str = ""
    last_seen_at: str = ""
    closed_at: str = ""
    # matching
    track_id: Optional[int] = None
    track_name: str = ""
    passed_filters: bool = False
    filter_reasons: list[str] = Field(default_factory=list)
    filter_notes: list[str] = Field(default_factory=list)
    fit: Optional[FitScore] = None
    user_state: UserState = "new"
    # latest application for this job, if any
    application_id: Optional[int] = None
    application_status: str = ""
    # Set on single-job responses only: why applying again may be a mistake, "" if it is not.
    duplicate_warning: str = ""


class SearchStatus(BaseModel):
    running: bool = False
    started_at: str = ""
    finished_at: str = ""
    phase: str = ""  # "fetching" | "matching" | "scoring" | "done" | "error"
    companies_total: int = 0
    companies_done: int = 0
    jobs_seen: int = 0
    jobs_new: int = 0
    jobs_matched: int = 0  # every open match, counted once all boards are read
    matched_so_far: int = 0  # open matches at the companies this search has read; ends as jobs_matched
    jobs_scored: int = 0
    errors: list[str] = Field(default_factory=list)  # short, per company


# ----------------------------------------------------------------------------
# Applications
# ----------------------------------------------------------------------------

ApplicationStatus = Literal[
    "queued",
    "running",
    "needs_answer",  # agent asked a question (ask_user)
    "needs_action",  # user must do something in the browser
    "ready_to_submit",  # review mode: everything filled, waiting for approval
    "submitting",
    "submitted",
    "filled_not_submitted",  # dry run ended, or the user chose not to submit
    "failed",
    "cancelled",
]

ACTIVE_STATUSES = ("queued", "running", "needs_answer", "needs_action", "ready_to_submit", "submitting")
WAITING_STATUSES = ("needs_answer", "needs_action", "ready_to_submit")  # it is the user's turn
Origin = Literal["user", "autopilot", "batch"]  # who started an application


# What happened after an application went out; "" = not submitted yet.
Stage = Literal["", "applied", "heard_back", "interview", "offer", "rejected", "withdrawn"]


class PendingRequest(BaseModel):
    """What the application is waiting on from the user."""

    kind: Literal["answer", "action", "submit"]
    prompt: str  # the question, the action to take, or the pre-submit summary
    options: list[str] = Field(default_factory=list)  # suggested answers for kind=answer
    field_label: str = ""  # form label the question came from
    sensitive: bool = False  # consent / attestation / legal: UI shows it prominently
    screenshot: str = ""  # file name under /files/screenshots
    # Where a remembered answer is saved (see Answer.scope); "" = it cannot be remembered.
    remember_scope: str = "global"


class FilledField(BaseModel):
    label: str
    value: str  # what was entered ("•••" for secrets, file name for uploads)
    source: Literal["profile", "resume", "answer_bank", "user", "generated", "secret", "file"] = "profile"


class ApplicationEvent(BaseModel):
    id: Optional[int] = None
    application_id: int
    ts: str = ""
    kind: str  # "status" | "tool" | "note" | "question" | "answer" | "error" | "screenshot"
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    screenshot: str = ""


class JobSummary(BaseModel):
    id: int
    title: str
    company: str
    location: str = ""
    url: str = ""


class Application(BaseModel):
    id: int
    job_id: int
    track_id: Optional[int] = None
    status: ApplicationStatus = "queued"
    mode: ApplyMode = "review"
    dry_run: bool = True
    origin: Origin = "user"
    started_at: str = ""
    updated_at: str = ""
    finished_at: str = ""
    summary: str = ""  # agent's closing summary
    error: str = ""
    pending: Optional[PendingRequest] = None
    filled: list[FilledField] = Field(default_factory=list)
    steps: int = 0
    input_tokens: int = 0  # without cache reads
    cache_read_tokens: int = 0
    output_tokens: int = 0
    model: str = ""  # Claude model it was started with; "" for ones recorded by hand
    estimated_cost: Optional[float] = None  # USD, worked out on read; None = no known price
    # the user's own tracking
    stage: Stage = ""
    stage_updated_at: str = ""
    notes: str = ""
    next_step: str = ""
    follow_up_on: str = ""  # YYYY-MM-DD
    job: Optional[JobSummary] = None
    events: list[ApplicationEvent] = Field(default_factory=list)


# ----------------------------------------------------------------------------
# System check (see selfcheck.py)
# ----------------------------------------------------------------------------

CheckStatus = Literal["ok", "warn", "fail", "skipped"]


class SystemCheckOptions(BaseModel):
    include_sources: bool = True
    include_browser: bool = True
    include_claude: bool = False  # costs tokens, so only on request


class CheckResult(BaseModel):
    id: str
    title: str
    status: CheckStatus
    detail: str = ""  # one plain line; never a secret, profile data or page text
    seconds: float = 0


class SystemCheckReport(BaseModel):
    status: Literal["ok", "warn", "fail", ""] = ""  # the worst result so far; "" = nothing yet
    running: bool = False
    interrupted: bool = False  # the app stopped before this check finished
    started_at: str = ""  # "" = never run
    finished_at: str = ""
    current: str = ""  # title of the check that is running now
    options: SystemCheckOptions = Field(default_factory=SystemCheckOptions)
    checks: list[CheckResult] = Field(default_factory=list)
