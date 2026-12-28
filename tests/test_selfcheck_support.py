"""Stand-ins for the system check's tests (holds no tests of its own)."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import httpx

from jobrescue import config, db, repo
from jobrescue.apply.browser import BrowserError
from jobrescue.apply.fake import FakeBrowser, FakePage
from jobrescue.apply.snapshot import Element
from jobrescue.demo import forms
from jobrescue.demo.data import get_job
from jobrescue.models import Profile
from jobrescue.practicerun import SLUG
from jobrescue.sources.html import html_to_text

PRIVATE = {
    "first_name": "Zenobia", "last_name": "Quillfeather", "email": "zq.private@example.org", "phone": "+91 90000 11111",
    "address_line": "17 Hidden Lane",
}  # fmt: skip


class BoardBrowser(FakeBrowser):
    """Shows the practice form as elements and really posts it to the practice board."""

    fail_start = ""
    hide = ""

    def __init__(self) -> None:
        super().__init__([])
        self.files: dict[str, tuple[str, bytes]] = {}

    async def start(self) -> None:
        if self.fail_start:
            raise BrowserError(self.fail_start)
        await super().start()

    async def goto(self, url: str) -> None:
        self.actions.append(("goto", url))
        async with httpx.AsyncClient(trust_env=False) as http:
            response = await http.get(url)
        self._show(url, response.text)

    def _show(self, url: str, html: str) -> None:
        page = FakePage(url=url, title="Practice board", text=html_to_text(html) if "/received/" in url else "")
        assert "Page not found" not in html
        if url.endswith("/apply"):
            for i, f in enumerate(forms.simple_fields(get_job(SLUG)), 1):
                assert f'name="{f.name}"' in html
                if self.hide and self.hide in f.label:
                    continue
                if f.kind == "radio":
                    page.elements += [
                        Element(ref=f"e{i}{n}", kind="radio", label=o, group=f.label, required=f.required)
                        for n, o in enumerate(f.options)
                    ]
                else:
                    known = {"textarea", "select", "checkbox", "file"}
                    page.elements.append(Element(
                        ref=f"e{i}", kind=f.kind if f.kind in known else "text", type="" if f.kind in known else f.kind,
                        label=f.label, options=list(f.options), options_total=len(f.options), required=f.required,
                    ))  # fmt: skip
            page.elements.append(Element(ref="e999", kind="button", label="Submit application", submits=True))
        elif "/received/" not in url:
            page.elements.append(Element(ref="e1", kind="link", label="Apply for this job"))
        self.pages[url] = page
        self.open(url)

    async def upload(self, ref: str, path: Path, filename: str = "") -> None:
        await super().upload(ref, path, filename)
        self.files[self.element(ref).label] = (filename or path.name, path.read_bytes())

    async def click(self, ref: str) -> None:
        await super().click(ref)
        url = self.current_url()
        label = self.element(ref).label
        if label == "Apply for this job":
            await self.goto(url + "/apply")
        elif label == "Submit application":
            data, files = {}, {}
            for f in forms.simple_fields(get_job(SLUG)):
                if f.kind == "file":
                    if f.label in self.files:
                        files[f.name] = self.files[f.label]
                    continue
                mine = [e for e in self.page.elements if f.label in (e.label, e.group)]
                on = [e for e in mine if e.checked]
                value = (on[0].label if on else "") if f.kind == "radio" else ("on" if on else "") if f.kind == "checkbox" else mine[0].value
                if value:
                    data[f.name] = value
            async with httpx.AsyncClient(trust_env=False, follow_redirects=True) as http:
                response = await http.post(url, data=data, files=files)
            assert response.status_code == 200, response.text
            self._show(str(response.url), response.text)


def fake_child(**fakes: str) -> list[str]:
    """The practice child process with a fake browser, everything else real."""
    args = ", ".join(f"{name}={value}" for name, value in {"browser_factory": "BoardBrowser", **fakes}.items())
    here = str(Path(__file__).parent)
    code = (
        f"import sys; sys.path.insert(0, {here!r})\n"
        "from test_selfcheck_support import *\nfrom jobrescue import practicerun\n"
        f"practicerun.main({args})"
    )
    return [sys.executable, "-c", code]


def child_printing(code: str) -> list[str]:
    return [sys.executable, "-c", code]


class Sleeper:
    """A model that never answers."""

    async def create(self, **_):
        await asyncio.sleep(3600)

    async def close(self) -> None: ...


def fill_user_data() -> None:
    config.save_profile(Profile(**PRIVATE))
    resume = config.resumes_dir() / "mine.txt"
    resume.write_text("My own resume", "utf-8")
    ts = db.now()
    with db.session() as conn:
        conn.execute(
            "INSERT INTO tracks (name, resume_filename, resume_path, resume_text, created_at) VALUES ('Mine','mine.txt',?,'My own resume',?)",
            (str(resume), ts),
        )
        conn.execute(
            "INSERT INTO jobs (ats, company, company_token, external_id, title, url, first_seen_at, last_seen_at) "
            "VALUES ('demo','Nimbus','practice',?,'Backend','http://127.0.0.1:1/x',?,?)",
            (SLUG, ts, ts),
        )
        conn.execute("INSERT INTO demo_submissions (job_slug, fields, created_at) VALUES ('x','{}',?)", (ts,))
    repo.add_answer("Notice period", "Ninety days")
    app = repo.create_application(1, 1, "review", True)
    repo.update_application(app.id, status="cancelled")


def dump_user_data() -> dict:
    """Every table and file of the data folder, except the check's own report."""
    with db.session() as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        rows = {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in tables}
    rows["kv"] = [r for r in rows["kv"] if r[0] != "system_check"]
    files = {
        str(p.relative_to(config.data_dir())): p.read_bytes()
        for p in sorted(config.data_dir().rglob("*")) if p.is_file() and not p.name.startswith("jobrescue.db")
    }  # fmt: skip
    return {"rows": rows, "files": files}


def leftovers(root: Path) -> list[str]:
    return [name for name in os.listdir(root) if name.startswith("jobrescue-check-")]
