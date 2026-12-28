"""The practice board's account wall: registration, emailed code, four steps."""

import re
import threading

import httpx

from jobrescue import config
from jobrescue.apply.secrets_tool import secret_name
from jobrescue.demo import router as board
from rig import PROFILE, RESUME_NAME, filled

ACCOUNT = "kestrel-platform-engineer"
THIRD_PARTY = ("Google", "LinkedIn")


def enter_code(rig, press=True):
    """The person reads the code in the practice inbox (same browser) and types it in."""
    def act(pending):
        assert "code" in pending["prompt"].lower()
        inbox = rig.browser.user_reads("/demo/inbox")
        code = re.search(r"\b(\d{6})\b", inbox)[1]
        rig.browser.user_fill("#code", code)
        if press:
            rig.browser.user_click("main form button[type=submit]")
            assert rig.browser.url.endswith("/apply/1")
    return act


class EventStream:
    """Everything the UI's event stream says while a test runs."""

    def __init__(self, rig):
        self.text = ""
        self._client = httpx.Client(base_url=rig.base, timeout=None, trust_env=False)
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()
        assert self._ready.wait(10)

    def _read(self):
        try:
            with self._client.stream("GET", "/api/events") as response:
                self._ready.set()
                for chunk in response.iter_text():
                    self.text += chunk
        except httpx.TransportError:
            pass  # the server stopped at the end of the test


def check_received(submission):
    assert submission["job_slug"] == ACCOUNT
    assert submission["fields"] == {
        "first_name": "Asha", "last_name": "Rao", "email": PROFILE["email"], "phone": PROFILE["phone"],
        "city": "Bengaluru", "country": "India", "years_experience": "5", "current_company": "Example Systems",
        "current_title": "Backend Engineer", "work_authorization": "Yes", "expected_ctc": PROFILE["expected_ctc"],
        "notice_period": "60 days", "willing_to_relocate": "No", "heard_about_us": "Job search tool", "certify": "Yes",
    }
    assert [(f["field"], f["filename"]) for f in submission["files"]] == [("resume", RESUME_NAME)]


def test_account_flow_from_registration_to_receipt_and_again(rig):
    rig.set_up(dry_run=False)
    stream = EventStream(rig)
    app = rig.run(rig.apply(ACCOUNT), on_action=enter_code(rig), until=("ready_to_submit",))
    assert app["status"] == "ready_to_submit", app["error"]
    terms = [q for q in rig.asked if "Terms of Use" in q["field_label"]]
    assert len(terms) == 1 and terms[0]["sensitive"]
    certify = [q for q in rig.asked if "I certify" in q["field_label"]]
    assert len(certify) == 1 and certify[0]["sensitive"]

    got = filled(app)
    assert got["Password"] == ("•••", "secret") and got["Confirm password"] == ("•••", "secret")
    assert got["How did you hear about us?"] == ("Job search tool", "user")
    assert got["Country"] == ("India", "profile") and got["Years of experience"] == ("5", "profile")

    rig.call("POST", f"/api/applications/{app['id']}/submit")
    app = rig.run(app["id"])
    assert (app["status"], app["error"]) == ("submitted", "")
    check_received(rig.submissions()[0])

    accounts = rig.get("/api/accounts")
    assert [(a["host"], a["email"]) for a in accounts] == [("127.0.0.1", PROFILE["email"])]

    # The same site again, in a browser that is signed out: the stored password opens it.
    app = rig.run(rig.apply(ACCOUNT, again=True), until=("ready_to_submit",))
    assert app["status"] == "ready_to_submit", app["error"]
    assert "Sign in" in rig.browser.did("click")
    assert "newly generated: no" in rig.models[-1].seen
    rig.call("POST", f"/api/applications/{app['id']}/submit")
    assert rig.run(app["id"])["status"] == "submitted"
    assert len(rig.submissions()) == 2 and len(rig.get("/api/accounts")) == 1
    check_received(rig.submissions()[0])

    clicked = [label for b in rig.browsers for label in b.did("click")]
    assert not [label for label in clicked if any(name in label for name in THIRD_PARTY)]

    # The password was typed for real, and is in none of the places a person or the model can read.
    password = config.get_secret(secret_name("127.0.0.1"))
    account = board._accounts[PROFILE["email"]]
    assert password and board._hash(password, account.salt) == account.password_hash
    rig.get("/api/applications")
    rig.until(lambda: stream.text.count("submitted") >= 2, "the event stream")
    log = (config.data_dir() / "logs" / "jobrescue.log").read_text("utf-8")
    for place in ("\n".join(rig.responses), stream.text, log, *(m.seen for m in rig.models)):
        assert place and password not in place


def test_person_types_the_code_and_the_agent_continues(rig):
    rig.set_up()
    app = rig.run(rig.apply(ACCOUNT), on_action=enter_code(rig, press=False))
    assert app["status"] == "filled_not_submitted", app["error"]
    assert "An account was created on 127.0.0.1." in app["summary"]
    assert "Verify" in rig.browser.did("click") and rig.submissions() == []


def test_code_never_entered(rig):
    rig.set_up()
    app = rig.run(rig.apply(ACCOUNT), on_action=lambda pending: None)
    assert app["status"] == "failed" and "code" in app["error"]


def test_account_the_site_has_forgotten_is_made_again(rig):
    """The practice board forgets its accounts on a restart while the app keeps the password."""
    rig.set_up()
    assert rig.run(rig.apply(ACCOUNT), on_action=enter_code(rig))["status"] == "filled_not_submitted"
    board._accounts.clear()
    board._visitors.clear()
    app = rig.run(rig.apply(ACCOUNT), on_action=enter_code(rig))
    assert app["status"] == "filled_not_submitted", app["error"]
    assert len(rig.get("/api/accounts")) == 1
