"""One push when applications start waiting for the user."""

import asyncio

import pytest

from test_core_support import add_job
from jobrescue import attention, config, notify, repo
from jobrescue.models import PendingRequest


@pytest.fixture
def sent(monkeypatch):
    pushes = []

    async def send(title, body, click_url=None):
        pushes.append((title, body, click_url))
        return ["ntfy"]

    monkeypatch.setattr(notify, "configured", lambda: ["ntfy"])
    monkeypatch.setattr(notify, "send", send)
    monkeypatch.setattr(attention, "GRACE_SECONDS", 0.01)
    config.save_settings(config.get_settings().model_copy(update={"notify_needs_you": True}))
    attention.stop()
    yield pushes
    attention.stop()


def waiting(title="Backend Engineer", company="Acme"):
    app = repo.create_application(add_job(title=title, company=company), None, "review", True).id
    secret = PendingRequest(kind="answer", prompt="What is your PRIVATE salary?", options=["PRIVATE"])
    repo.update_application(app, status="needs_answer", pending=secret)
    attention.waiting_started(app)
    return app


async def test_one_push_for_several_and_nothing_private(sent):
    waiting()
    waiting("Other", "Zenith")
    waiting("Third", "Banyan")
    await asyncio.sleep(0.05)
    assert sent == [("3 applications need you", "Backend Engineer at Acme, and 2 more", None)]


async def test_at_most_one_in_twenty_minutes(sent, monkeypatch):
    monkeypatch.setattr(attention, "MIN_GAP_SECONDS", 0.15)
    waiting()
    await asyncio.sleep(0.05)
    waiting("Second")
    await asyncio.sleep(0.03)
    assert len(sent) == 1
    await asyncio.sleep(0.15)
    assert [title for title, *_ in sent] == ["1 application needs you", "2 applications need you"]
    await asyncio.sleep(0.2)
    assert len(sent) == 2  # nobody new


async def test_a_quick_reply_needs_no_push(sent):
    repo.update_application(waiting(), status="running", pending=None)
    await asyncio.sleep(0.05)
    assert sent == []


@pytest.mark.parametrize("off", ["setting", "channels"])
async def test_only_when_wanted_and_set_up(sent, monkeypatch, off):
    if off == "setting":
        config.save_settings(config.get_settings().model_copy(update={"notify_needs_you": False}))
    else:
        monkeypatch.setattr(notify, "configured", lambda: [])
    waiting()
    await asyncio.sleep(0.05)
    assert sent == []


async def test_a_failing_push_is_survived_and_the_next_one_is_not_held_back(sent, monkeypatch):
    real = notify.send

    async def broken(*_args):
        raise RuntimeError("topic-in-the-text")

    monkeypatch.setattr(notify, "send", broken)
    waiting()
    await asyncio.sleep(0.05)
    monkeypatch.setattr(notify, "send", real)
    waiting("Second")
    await asyncio.sleep(0.05)
    assert len(sent) == 1


async def test_the_link_opens_the_inbox_on_a_server(sent, monkeypatch):
    monkeypatch.setenv("JOBRESCUE_MODE", "server")
    monkeypatch.setenv("JOBRESCUE_PUBLIC_HOST", "jobs.example.com,other.example.com")
    waiting()
    await asyncio.sleep(0.05)
    assert sent[0][2] == "https://jobs.example.com/#/inbox"
