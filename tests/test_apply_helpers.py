"""Shared builders for the apply-agent tests (no browser, no API)."""

import asyncio

from jobrescue import config, db, repo
from jobrescue.apply.fake import FakeBrowser, FakePage, ScriptedModel
from jobrescue.apply.manager import ApplyManager
from jobrescue.apply.snapshot import Element
from jobrescue.models import Profile

URL = "https://boards.greenhouse.io/acme/jobs/1"
DONE = "https://boards.greenhouse.io/acme/jobs/1/confirmation"


def E(ref, kind="text", label="", **kw):
    return Element(ref=ref, kind=kind, label=label, **kw)


def form_page(*extra, url=URL):
    return FakePage(
        url=url,
        title="Backend Engineer at Acme",
        headings=["Apply for this job"],
        elements=[
            E("e1", label="First name", required=True),
            E("e2", label="Email", type="email", required=True),
            E("e3", "file", label="Attach", group="Resume/CV", required=True, accept=".pdf"),
            *extra,
            E("e9", "button", label="Submit application", submits=True),
        ],
    )


def fill_calls():
    return [
        ("fill", {"ref": "e1", "text": "Asha", "source": "profile"}),
        ("fill", {"ref": "e2", "text": "asha.rao@example.com", "source": "profile"}),
        ("upload_file", {"ref": "e3", "kind": "resume"}),
    ]


READY = ("ready_to_submit", {"ref": "e9", "summary": "Everything is filled in."})
FINISH = ("finish", {"outcome": "submitted", "summary": "Acme confirmed the application."})


def click(ref, intent="other", source=None):
    return ("click", {"ref": ref, "intent": intent, "source": source})


def ask(question, label="", options=(), sensitive=False, hint=None):
    return ("ask_user", {
        "question": question, "options": list(options), "field_label": label,
        "sensitive": sensitive, "remember_hint": hint,
    })


def seed(url=URL, ats="greenhouse", dry_run=False, mode="review", **settings):
    """Profile, track with a resume, one job; returns the job id."""
    config.save_profile(Profile(first_name="Asha", last_name="Rao", email="asha.rao@example.com", notice_period="60 days"))
    resume = config.resumes_dir() / "stored-1.pdf"
    resume.write_bytes(b"%PDF-1.4 fake")
    current = config.get_settings()
    config.save_settings(current.model_copy(update={"dry_run": dry_run, "apply_mode": mode, **settings}))
    ts = db.now()
    with db.session() as conn:
        track = conn.execute(
            "INSERT INTO tracks (name, resume_filename, resume_path, resume_text, created_at) VALUES (?,?,?,?,?)",
            ("Backend", "Asha_Rao.pdf", str(resume), "Asha Rao. Built payment services in Go.", ts),
        ).lastrowid
        return conn.execute(
            "INSERT INTO jobs (ats, company, company_token, external_id, title, url, first_seen_at, last_seen_at, track_id) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (ats, "Acme", "acme", url[-20:], "Backend Engineer", url, ts, ts, track),
        ).lastrowid


def make(pages, turns, on_click=None, repeat_last=False):
    browser = FakeBrowser(pages, on_click if on_click is not None else {"e9": DONE})
    browser.pages.setdefault(DONE, FakePage(url=DONE, title="Thanks", text="Thank you for applying."))
    model = ScriptedModel(turns, repeat_last=repeat_last)
    return ApplyManager(browser_factory=lambda: browser, model_factory=lambda: model), browser, model


async def until(app_id, *statuses, timeout=5.0):
    """Wait for one of the statuses; returns the application with its events."""
    async with asyncio.timeout(timeout):
        while True:
            app = repo.get_application(app_id, with_events=True)
            if app.status in statuses:
                return app
            assert app.status not in ("failed", "cancelled", "submitted", "filled_not_submitted"), (
                app.status, app.error, app.summary
            )
            await asyncio.sleep(0.005)


async def ended(manager, app_id):
    async with asyncio.timeout(5):
        await manager.wait(app_id)
    return repo.get_application(app_id, with_events=True)


def result_texts(model):
    out = []
    for r in model.results():
        c = r["content"]
        out.append(c if isinstance(c, str) else " ".join(b.get("text", "") for b in c))
    return out
