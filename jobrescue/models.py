"""Shared data models. FOUNDATION file: see ARCHITECTURE.md before changing."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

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
    scope: str = "global"  # "global" or a host name like "boards.greenhouse.io"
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
    # Drop roles that ask for more than this many years (None = no limit).
    max_years_required: Optional[int] = None
    # Only roles first posted/updated within this many days (0 = no limit).
    posted_within_days: int = 0
    # Minimum Claude fit score to show under Matches (0 = show all).
    min_fit_score: int = 0


Ats = Literal["greenhouse", "lever", "ashby", "smartrecruiters", "demo", "other"]


class BoardRef(BaseModel):
    ats: Ats
    token: str
    name: str = ""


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


class SearchStatus(BaseModel):
    running: bool = False
    started_at: str = ""
    finished_at: str = ""
    phase: str = ""  # "fetching" | "matching" | "scoring" | "done" | "error"
    companies_total: int = 0
    companies_done: int = 0
    jobs_seen: int = 0
    jobs_new: int = 0
    jobs_matched: int = 0
    jobs_scored: int = 0
    errors: list[str] = Field(default_factory=list)  # short, per company


# ----------------------------------------------------------------------------
# Applications
# ----------------------------------------------------------------------------

ApplicationStatus = Literal[
    "queued",
    "running",
    "needs_answer",  # agent asked a question (ask_user)
    "needs_action",  # user must do something in the browser window
    "ready_to_submit",  # review mode: everything filled, waiting for approval
    "submitting",
    "submitted",
    "filled_not_submitted",  # dry run ended, or the user chose not to submit
    "failed",
    "cancelled",
]

ACTIVE_STATUSES = ("queued", "running", "needs_answer", "needs_action", "ready_to_submit", "submitting")


class PendingRequest(BaseModel):
    """What the application is waiting on from the user."""

    kind: Literal["answer", "action", "submit"]
    prompt: str  # the question, the action to take, or the pre-submit summary
    options: list[str] = Field(default_factory=list)  # suggested answers for kind=answer
    field_label: str = ""  # form label the question came from
    sensitive: bool = False  # consent / attestation / legal: UI shows it prominently
    screenshot: str = ""  # file name under /files/screenshots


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
    started_at: str = ""
    updated_at: str = ""
    finished_at: str = ""
    summary: str = ""  # agent's closing summary
    error: str = ""
    pending: Optional[PendingRequest] = None
    filled: list[FilledField] = Field(default_factory=list)
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    job: Optional[JobSummary] = None
    events: list[ApplicationEvent] = Field(default_factory=list)
