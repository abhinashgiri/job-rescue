"""The real app on a real port, a stand-in browser and a stand-in model, driven over HTTP."""

from __future__ import annotations

import json
import socket
import threading
import time
from typing import Any, Callable, Optional

import httpx
import uvicorn

from jobrescue import config, services
from jobrescue.apply.manager import ApplyManager
from jobrescue.apply.rulemodel import RuleModel
from jobrescue.demo import router as board

from jsdom_browser import JsdomBrowser

TIMEOUT = 60  # generous: only a hang ever reaches it
OVER = {"submitted", "filled_not_submitted", "failed", "cancelled"}

RESUME_NAME = "asha-rao-backend.txt"
RESUME = "Asha Rao\nBackend engineer. Python, Go, PostgreSQL, Kafka.\nExample Systems, 2021 to now.\n"

PROFILE = {
    "first_name": "Asha", "last_name": "Rao", "email": "asha.rao@example.com", "phone": "+91 90000 00000",
    "city": "Bengaluru", "country": "India", "linkedin_url": "https://www.linkedin.com/in/asha-rao-example",
    "github_url": "https://github.com/asha-rao-example", "current_company": "Example Systems",
    "current_title": "Backend Engineer", "years_experience": 5, "notice_period": "60 days",
    "current_ctc": "INR 28 LPA", "expected_ctc": "INR 38 LPA",
}

# What the person says when asked. Matched on the start of the form's label.
ANSWERS = {
    "Are you legally authorized to work in": "Yes",
    "Have you worked at this company before?": "No",
    "Are you willing to relocate?": "No",
    "How did you hear about us?": "Job search tool",
    "Gender": "Prefer not to say",
    "Disability status": "Decline to self-identify",
    "Veteran status": "Decline to self-identify",
    "I agree to the Candidate Privacy Notice": "Yes, I agree",
    "I agree to the Terms of Use": "Yes, I agree",
    "I certify that the information provided is true": "Yes, I agree",
}


class RecordingModel(RuleModel):
    """Keeps a copy of everything the model was sent."""

    def __init__(self) -> None:
        super().__init__(config.get_profile())
        self.seen = ""

    async def create(self, *, system: Any, tools: Any, messages: Any) -> Any:
        self.seen = json.dumps([system, tools, messages], default=vars, ensure_ascii=False)
        return await super().create(system=system, tools=tools, messages=messages)


class Rig:
    def __init__(self, monkeypatch: Any) -> None:
        self.browsers: list[JsdomBrowser] = []
        self.models: list[RecordingModel] = []
        self.responses: list[str] = []  # the body of every API response
        self.asked: list[dict[str, Any]] = []  # every question put to the person
        self.jobs: dict[str, dict[str, Any]] = {}
        # With the protocol named, asyncio turns Nagle off; without it every reply waits 40 ms.
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
        self._listener.bind(("127.0.0.1", 0))
        self.base = f"http://127.0.0.1:{self._listener.getsockname()[1]}"
        monkeypatch.setenv("JOBRESCUE_BASE_URL", self.base)
        # The practice board keeps accounts and visitors in memory; a fresh app has none.
        board._accounts.clear()
        board._visitors.clear()

        from jobrescue.app import create_app

        services.set_search_runner(None)
        services.set_apply_manager(ApplyManager(browser_factory=self._browser, model_factory=self._model))
        self._server = uvicorn.Server(uvicorn.Config(create_app(), log_level="warning", access_log=False, timeout_graceful_shutdown=2))
        self._thread = threading.Thread(target=self._server.run, kwargs={"sockets": [self._listener]}, daemon=True)
        self.http = httpx.Client(base_url=self.base, headers={"X-JobRescue": "1"}, timeout=TIMEOUT, trust_env=False)

    def _browser(self) -> JsdomBrowser:
        self.browsers.append(JsdomBrowser())
        return self.browsers[-1]

    def _model(self) -> RecordingModel:
        self.models.append(RecordingModel())
        return self.models[-1]

    @property
    def browser(self) -> JsdomBrowser:
        return self.browsers[-1]

    def start(self) -> None:
        self._thread.start()
        self.until(lambda: self._server.started or not self._thread.is_alive(), "the server to start")
        assert self._server.started

    def stop(self) -> None:
        self.http.close()
        self._server.should_exit = True
        self._thread.join(30)
        services.set_search_runner(None)
        services.set_apply_manager(None)
        assert not self._thread.is_alive()

    # --- HTTP ----------------------------------------------------------------------

    @staticmethod
    def until(check: Callable[[], Any], what: str, timeout: float = TIMEOUT) -> Any:
        end = time.monotonic() + timeout
        while True:
            if result := check():
                return result
            assert time.monotonic() < end, f"timed out waiting for {what}"
            time.sleep(0.01)  # the pause between two looks, not a wait for a result

    def call(self, method: str, path: str, status: int = 200, **kwargs: Any) -> Any:
        response = self.http.request(method, path, **kwargs)
        self.responses.append(response.text)
        assert response.status_code == status, (method, path, response.status_code, response.text)
        return response.json()

    def get(self, path: str) -> Any:
        return self.call("GET", path)

    def set_up(self, **settings: Any) -> None:
        """What a new user does first: key, settings, profile, role, resume, filters, search."""
        self.call("PUT", "/api/settings/api-key", json={"api_key": "sk-test-not-a-real-key"})
        self.call("PUT", "/api/settings", json={"score_with_claude": False, **settings})
        self.call("PUT", "/api/profile", json=PROFILE)
        track = self.call("POST", "/api/tracks", json={
            "name": "Backend", "title_keywords": ["backend", "platform", "site reliability", "devops"],
        })
        self.call("POST", f"/api/tracks/{track['id']}/resume", files={"file": (RESUME_NAME, RESUME.encode(), "text/plain")})
        self.call("PUT", "/api/filters", json={"locations": ["India"], "title_exclude": ["intern", "manager"], "max_years_required": 6})
        for company in self.get("/api/companies"):
            self.call("PUT", f"/api/companies/{company['id']}", json={"enabled": company["ats"] == "demo"})
        self.call("POST", "/api/search/run")
        status = self.until(lambda: (s := self.get("/api/search/status")) and not s["running"] and s["finished_at"] and s, "the search")
        assert status["errors"] == [] and status["companies_total"] == 1
        self.jobs = {job["url"].rsplit("/", 1)[-1]: job for job in self.get("/api/jobs?view=matches")["items"]}

    # --- applying, as the person at the screen ----------------------------------------

    def apply(self, slug: str, **body: Any) -> int:
        return self.call("POST", f"/api/jobs/{self.jobs[slug]['id']}/apply", json=body)["id"]

    def application(self, app_id: int) -> dict[str, Any]:
        return self.get(f"/api/applications/{app_id}")

    def next_stop(self, app_id: int) -> dict[str, Any]:
        """Wait until the application needs the person, or is over."""
        return self.until(
            lambda: (a := self.application(app_id)) and (a["status"] in OVER or a["pending"]) and a, f"application {app_id}"
        )

    def answer(self, app: dict[str, Any], answers: Optional[dict[str, str]] = None, remember: bool = False) -> None:
        pending = app["pending"]
        label = pending["field_label"]
        known = {**ANSWERS, **(answers or {})}
        reply = next((text for start, text in known.items() if label.startswith(start)), None)
        assert reply is not None, f"unexpected question: {pending}"
        assert not pending["options"] or reply in pending["options"], pending
        self.asked.append(pending)
        self.call("POST", f"/api/applications/{app['id']}/answer", json={"answer": reply, "remember": remember})

    def run(
        self, app_id: int, *, on_action: Optional[Callable[[dict[str, Any]], None]] = None,
        on_answer: Optional[Callable[[dict[str, Any]], None]] = None, answers: Optional[dict[str, str]] = None,
        remember: bool = False, until: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Answer questions and do browser steps until the run is over or reaches a status in `until`."""
        while True:
            app = self.next_stop(app_id)
            if app["status"] in OVER or app["status"] in until:
                return app
            if app["status"] == "needs_answer":
                if on_answer:
                    on_answer(app)
                self.answer(app, answers, remember)
            elif app["status"] == "needs_action":
                assert on_action, f"unexpected request: {app['pending']}"
                on_action(app["pending"])
                self.call("POST", f"/api/applications/{app_id}/resume")
            else:
                raise AssertionError(f"unexpected stop: {app['status']}")

    def waiting_in_inbox(self, count: int) -> list[dict[str, Any]]:
        """The inbox, once `count` applications wait there and nothing else is going on."""
        def settled() -> Any:
            active = [a for a in self.get("/api/applications") if a["status"] not in OVER]
            inbox = self.get("/api/inbox")
            return inbox if len(inbox) == len(active) == count else None
        return self.until(settled, f"{count} applications in the inbox")

    def submissions(self) -> list[dict[str, Any]]:
        return self.get("/api/demo/submissions")


def filled(app: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """label (without its mark) -> (value, source)"""
    return {f["label"].removesuffix(" *").removesuffix(" (optional)"): (f["value"], f["source"]) for f in app["filled"]}
