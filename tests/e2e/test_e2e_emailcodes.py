"""The account flow with "Email codes" on: nobody has to fetch the code.

The practice board's pretend inbox is served by a pretend mail server (tests/emailcodes_fake.py)."""

import re
from datetime import datetime

import pytest

from emailcodes_fake import PASSWORD, VALUES, FakeImap, mail
from jobrescue import config
from jobrescue.apply import emailcodes
from jobrescue.demo import router as board
from test_e2e_account import ACCOUNT, EventStream


@pytest.fixture
def imap(monkeypatch):
    fake = FakeImap().install(monkeypatch)

    def sync():
        """Deliver what the practice board "sent"; its senders have no address, so it gets one here."""
        sent = [m for visitor in list(board._visitors.values()) for m in reversed(visitor.emails)]
        for m in sent[len(fake.inbox):]:
            raw = mail(
                f"{m['from']} <no-reply@127.0.0.1>", m["subject"], f"Your verification code is\n\n{m['code']}\n",
                auth="mx.example.com; spf=pass smtp.mailfrom=no-reply@127.0.0.1; dmarc=pass header.from=127.0.0.1",
            )
            fake.inbox.append((100 + len(fake.inbox), datetime.fromisoformat(m["at"].replace("Z", "+00:00")), raw))

    fake.on_look = sync
    yield fake
    fake.stop()


def switch_on(rig):
    rig.call("PUT", "/api/email-access", json=VALUES)
    assert rig.call("POST", "/api/email-access/test")["ok"]
    assert rig.call("PUT", "/api/email-access", json={"enabled": True})["enabled"]


def test_account_flow_needs_no_one_for_the_code(rig, imap):
    rig.set_up(dry_run=False)
    switch_on(rig)
    stream = EventStream(rig)
    app = rig.run(rig.apply(ACCOUNT), until=("ready_to_submit",))  # any browser step for the person fails the test
    assert app["status"] == "ready_to_submit", app["error"]
    rig.call("POST", f"/api/applications/{app['id']}/submit")
    app = rig.run(app["id"])
    assert (app["status"], app["error"]) == ("submitted", "")
    assert len(rig.submissions()) == 1

    messages = [e["message"] for e in app["events"]]
    assert "Read the verification email from 127.0.0.1" in messages
    assert [f for f in app["filled"] if "code" in f["label"].lower()][0]["value"] == "•••"
    imap.assert_only_read()

    code = re.search(rb"\b\d{6}\b", imap.inbox[0][2].split(b"\n\n", 1)[1])[0].decode()
    rig.until(lambda: "submitted" in stream.text, "the event stream")
    log = (config.data_dir() / "logs" / "jobrescue.log").read_text("utf-8")
    for place in ("\n".join(rig.responses), stream.text, log, *(m.seen for m in rig.models)):
        assert place and code not in place and PASSWORD not in place


def test_no_mail_falls_back_to_the_person(rig, imap, monkeypatch):
    monkeypatch.setattr(emailcodes, "wait_for_verification", _none)
    rig.set_up()
    switch_on(rig)
    asked = []
    app = rig.run(rig.apply(ACCOUNT), on_action=lambda pending: asked.append(pending) or _type_it(rig))
    assert app["status"] == "filled_not_submitted", app["error"]
    assert len(asked) == 1 and "code" in asked[0]["prompt"].lower()


async def _none(**_):
    return None


def _type_it(rig):
    rig.browser.user_fill("#code", re.search(r"\b(\d{6})\b", rig.browser.user_reads("/demo/inbox"))[1])
