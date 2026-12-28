"""Routes of the practice job board. The app mounts `router` under /demo.

Visitor state and accounts live in memory and vanish on restart. Submitted answers go to
`demo_submissions`; file contents and passwords are never stored.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass, field
from typing import Any, Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from .. import db
from . import forms, pages
from .data import DEMO_JOBS, get_job

router = APIRouter(include_in_schema=False)

COOKIE = "jobrescue_demo"
MAX_VISITORS = 200


@dataclass
class Visitor:
    sid: str
    human_token: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    signed_in: str = ""  # email of the verified account
    verifying: str = ""  # email waiting for its code
    code: str = ""
    emails: list[dict[str, str]] = field(default_factory=list)  # newest first
    steps: dict[str, dict[int, forms.Values]] = field(default_factory=dict)  # slug -> step -> values
    uploads: dict[str, forms.Values] = field(default_factory=dict)  # slug -> field -> name and size


@dataclass
class Account:
    salt: bytes
    password_hash: bytes
    verified: bool = False


_visitors: dict[str, Visitor] = {}
_accounts: dict[str, Account] = {}


# --- helpers -----------------------------------------------------------------


def _visitor(request: Request) -> Visitor:
    found = _visitors.get(request.cookies.get(COOKIE, ""))
    if found:
        return found
    while len(_visitors) >= MAX_VISITORS:
        _visitors.pop(next(iter(_visitors)))
    visitor = Visitor(sid=secrets.token_urlsafe(24))
    _visitors[visitor.sid] = visitor
    return visitor


def _with_cookie(response: Response, visitor: Visitor) -> Response:
    response.set_cookie(COOKIE, visitor.sid, path="/demo", httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    return response


def _html(visitor: Visitor, html: str, errors: Any = None) -> Response:
    return _with_cookie(HTMLResponse(html, status_code=422 if errors else 200), visitor)


def _go(visitor: Visitor, url: str) -> Response:
    return _with_cookie(RedirectResponse(url, status_code=303), visitor)


def _not_found() -> Response:
    return HTMLResponse(pages.message("Page not found", "The practice board has no page at this address."), status_code=404)


def _url(slug: str, tail: str = "") -> str:
    return f"/demo/jobs/{slug}{tail}"


def _closed(job: dict[str, Any]) -> Response:
    return HTMLResponse(pages.job_page(job), status_code=410)


def _account_job(slug: str) -> Optional[dict[str, Any]]:
    job = get_job(slug)
    return job if job and job["flow"] == "account" else None


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8", "replace"), salt, 100_000)


def _send_code(visitor: Visitor, job: dict[str, Any], email: str) -> None:
    visitor.verifying = email
    visitor.code = f"{secrets.randbelow(1_000_000):06d}"
    visitor.emails.insert(0, {
        "to": email,
        "from": job["company"],
        "subject": "Verify your email",
        "code": visitor.code,
        "at": db.now(),
    })
    del visitor.emails[20:]


def _reference(submission_id: int) -> str:
    return f"PB-{submission_id:05d}"


def _store(slug: str, values: forms.Values) -> int:
    files = [{"field": name, **value} for name, value in values.items() if isinstance(value, dict)]
    fields = {name: value for name, value in values.items() if isinstance(value, str)}
    with db.session() as conn:
        cursor = conn.execute(
            "INSERT INTO demo_submissions (job_slug, fields, files, created_at) VALUES (?, ?, ?, ?)",
            (slug, db.dumps(fields), db.dumps(files), db.now()),
        )
        return int(cursor.lastrowid or 0)


# --- board -------------------------------------------------------------------


@router.get("/")
async def board(request: Request) -> Response:
    return _html(_visitor(request), pages.board(DEMO_JOBS))


@router.get("/jobs/{slug}")
async def job_page(slug: str, request: Request) -> Response:
    job = get_job(slug)
    return _html(_visitor(request), pages.job_page(job)) if job else _not_found()


@router.get("/inbox")
async def inbox(request: Request) -> Response:
    visitor = _visitor(request)
    return _html(visitor, pages.inbox(visitor.emails))


@router.get("/submissions")
async def submissions(request: Request) -> Response:
    with db.session() as conn:
        rows = conn.execute("SELECT * FROM demo_submissions ORDER BY id DESC").fetchall()
    items = []
    for row in rows:
        job = get_job(row["job_slug"])
        items.append({
            "title": f"{job['title']} at {job['company']}" if job else row["job_slug"],
            "reference": _reference(row["id"]),
            "created_at": row["created_at"],
            "fields": db.loads(row["fields"], {}),
            "files": db.loads(row["files"], []),
        })
    return _html(_visitor(request), pages.submissions(items))


@router.post("/submissions/clear")
async def clear_submissions(request: Request) -> Response:
    with db.session() as conn:
        conn.execute("DELETE FROM demo_submissions")
    return _go(_visitor(request), "/demo/submissions")


# --- applying: entry point and the one-page form -----------------------------


@router.get("/jobs/{slug}/apply")
async def apply(slug: str, request: Request) -> Response:
    job = get_job(slug)
    if not job:
        return _not_found()
    if job["flow"] == "closed":
        return _closed(job)
    visitor = _visitor(request)
    if job["flow"] == "account":
        return _go(visitor, _url(slug, "/apply/1" if visitor.signed_in else "/signin"))
    token = visitor.human_token if job["flow"] == "humancheck" else None
    return _html(visitor, pages.simple_form(job, forms.simple_fields(job), {}, {}, token))


@router.post("/jobs/{slug}/apply")
async def submit_simple(slug: str, request: Request) -> Response:
    job = get_job(slug)
    if not job or job["flow"] == "account":
        return _not_found()
    if job["flow"] == "closed":
        return _closed(job)
    visitor = _visitor(request)
    fields = forms.simple_fields(job)
    token = visitor.human_token if job["flow"] == "humancheck" else None
    async with request.form() as form:
        values, errors = forms.validate(fields, form)
        if token is not None and form.get("human_token") != token:
            errors["human_check"] = "Tick the box to show you are human."
    if errors:
        # The browser cannot refill file inputs, so they are shown empty again.
        shown = {name: value for name, value in values.items() if not isinstance(value, dict)}
        return _html(visitor, pages.simple_form(job, fields, shown, errors, token), errors)
    return _go(visitor, _url(slug, f"/received/{_store(slug, values)}"))


@router.get("/jobs/{slug}/received/{submission_id}")
async def received(slug: str, submission_id: int, request: Request) -> Response:
    job = get_job(slug)
    with db.session() as conn:
        # The bound keeps an absurd id in the address from overflowing SQLite's integer.
        row = conn.execute(
            "SELECT id FROM demo_submissions WHERE id = ? AND job_slug = ?", (min(submission_id, 2**62), slug)
        ).fetchone()
    if not job or not row:
        return _not_found()
    return _html(_visitor(request), pages.received(job, _reference(row["id"])))


# --- accounts ----------------------------------------------------------------


@router.get("/jobs/{slug}/signin")
async def sign_in_page(slug: str, request: Request) -> Response:
    job = _account_job(slug)
    return _html(_visitor(request), pages.sign_in(job, {}, {})) if job else _not_found()


@router.post("/jobs/{slug}/signin")
async def sign_in(slug: str, request: Request) -> Response:
    job = _account_job(slug)
    if not job:
        return _not_found()
    visitor = _visitor(request)
    async with request.form() as form:
        values, errors = forms.validate(forms.SIGN_IN_FIELDS, form)
    email = values["email"].lower()
    account = _accounts.get(email)
    if not errors and not (
        account and hmac.compare_digest(account.password_hash, _hash(values["password"], account.salt))
    ):
        errors["signin"] = "No account matches this email and password. Check them, or create an account."
    if errors:
        return _html(visitor, pages.sign_in(job, values, errors), errors)
    assert account is not None
    if not account.verified:
        _send_code(visitor, job, email)
        return _go(visitor, _url(slug, "/verify"))
    visitor.signed_in = email
    return _go(visitor, _url(slug, "/apply/1"))


@router.get("/jobs/{slug}/third-party")
async def third_party(slug: str, request: Request) -> Response:
    if not _account_job(slug):
        return _not_found()
    return _html(_visitor(request), pages.message(
        "Not available here",
        "Third-party sign-in is not available on the practice board. Create an account with an email and password instead.",
        _url(slug, "/signin"),
        "Back to sign in",
    ))


@router.get("/jobs/{slug}/create-account")
async def create_account_page(slug: str, request: Request) -> Response:
    job = _account_job(slug)
    return _html(_visitor(request), pages.create_account(job, {}, {})) if job else _not_found()


@router.post("/jobs/{slug}/create-account")
async def create_account(slug: str, request: Request) -> Response:
    job = _account_job(slug)
    if not job:
        return _not_found()
    visitor = _visitor(request)
    async with request.form() as form:
        values, errors = forms.validate(forms.CREATE_ACCOUNT_FIELDS, form)
    email, password = values["email"].lower(), values["password"]
    if "password" not in errors and not (
        len(password) >= 8 and re.search(r"[^\W\d_]", password) and re.search(r"\d", password)
    ):
        errors["password"] = "Use at least 8 characters, with a letter and a digit."
    if "confirm_password" not in errors and values["confirm_password"] != password:
        errors["confirm_password"] = "The passwords do not match."
    if "email" not in errors and email in _accounts:
        errors["email"] = "An account with this email already exists. Sign in instead."
    if errors:
        return _html(visitor, pages.create_account(job, values, errors), errors)
    salt = secrets.token_bytes(16)
    _accounts[email] = Account(salt=salt, password_hash=_hash(password, salt))
    visitor.signed_in = ""
    _send_code(visitor, job, email)
    return _go(visitor, _url(slug, "/verify"))


@router.get("/jobs/{slug}/verify")
async def verify_page(slug: str, request: Request) -> Response:
    job = _account_job(slug)
    if not job:
        return _not_found()
    visitor = _visitor(request)
    if not visitor.verifying:
        return _go(visitor, _url(slug, "/apply"))
    return _html(visitor, pages.verify(job, visitor.verifying, {}))


@router.post("/jobs/{slug}/verify")
async def verify(slug: str, request: Request) -> Response:
    job = _account_job(slug)
    if not job:
        return _not_found()
    visitor = _visitor(request)
    if not visitor.verifying:
        return _go(visitor, _url(slug, "/apply"))
    async with request.form() as form:
        values, errors = forms.validate([forms.CODE_FIELD], form)
    if not errors and values["code"].replace(" ", "") != visitor.code:
        errors["code"] = "That code is not right. Check the newest email and try again."
    if errors:
        return _html(visitor, pages.verify(job, visitor.verifying, errors), errors)
    _accounts[visitor.verifying].verified = True
    visitor.signed_in, visitor.verifying, visitor.code = visitor.verifying, "", ""
    return _go(visitor, _url(slug, "/apply/1"))


@router.post("/jobs/{slug}/verify/resend")
async def resend_code(slug: str, request: Request) -> Response:
    job = _account_job(slug)
    if not job:
        return _not_found()
    visitor = _visitor(request)
    if visitor.verifying:
        _send_code(visitor, job, visitor.verifying)
    return _go(visitor, _url(slug, "/verify"))


# --- the four-step form ------------------------------------------------------


def _step_redirect(visitor: Visitor, slug: str, number: int) -> Optional[Response]:
    """Where to send a visitor who is not signed in or has skipped a step."""
    if not visitor.signed_in:
        return _go(visitor, _url(slug, "/signin"))
    done = visitor.steps.setdefault(slug, {})
    for earlier in range(1, number):
        if earlier not in done:
            return _go(visitor, _url(slug, f"/apply/{earlier}"))
    return None


@router.get("/jobs/{slug}/apply/{number}")
async def step_page(slug: str, number: int, request: Request) -> Response:
    job = _account_job(slug)
    if not job or not 1 <= number <= 4:
        return _not_found()
    visitor = _visitor(request)
    if redirect := _step_redirect(visitor, slug, number):
        return redirect
    steps = visitor.steps[slug]
    if number == 4:
        return _html(visitor, pages.review(job, steps, {}))
    default = {"email": visitor.signed_in} if number == 1 else {}
    return _html(visitor, pages.step_form(job, number, steps.get(number, default), {}))


@router.post("/jobs/{slug}/apply/{number}")
async def save_step(slug: str, number: int, request: Request) -> Response:
    job = _account_job(slug)
    if not job or not 1 <= number <= 4:
        return _not_found()
    visitor = _visitor(request)
    if redirect := _step_redirect(visitor, slug, number):
        return redirect
    steps = visitor.steps[slug]
    fields = forms.STEPS[number - 1][1] if number < 4 else [forms.CERTIFY_FIELD]
    async with request.form() as form:
        # An accepted upload survives a rejected step (name and size only).
        uploads = visitor.uploads.setdefault(slug, {})
        values, errors = forms.validate(fields, form, kept_files=uploads)
        uploads.update({name: value for name, value in values.items() if isinstance(value, dict)})
    if number < 4:
        if errors:
            return _html(visitor, pages.step_form(job, number, values, errors), errors)
        steps[number] = values
        return _go(visitor, _url(slug, f"/apply/{number + 1}"))
    if errors:
        return _html(visitor, pages.review(job, steps, errors), errors)
    combined = {name: value for step in (1, 2, 3) for name, value in steps[step].items()} | values
    del visitor.steps[slug], visitor.uploads[slug]
    return _go(visitor, _url(slug, f"/received/{_store(slug, combined)}"))
