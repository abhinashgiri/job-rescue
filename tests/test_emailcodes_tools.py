"""fill_email_code and open_email_link, through the real manager, agent and tools."""

import asyncio
import json

import pytest

from emailcodes_fake import PASSWORD, VALUES, FakeImap, mail
from test_apply_helpers import E, URL, ended, make, result_texts, seed
from jobrescue import config, repo
from jobrescue.apply import emailcodes, prompts, tools
from jobrescue.apply.fake import FakePage

CODE = "482913"
STOP = ("finish", {"outcome": "failed", "summary": "Stopped here."})
FILL = ("fill_email_code", {"ref": "c1"})
OPEN = ("open_email_link", {})
LINK = "https://boards.greenhouse.io/verify-email/u/9?token=Zx81kQpLm3nR7vT2wY5"


def code_page(**kw):
    return FakePage(url=URL, elements=[E("c1", label="Verification code", required=True, **kw), E("c2", "button", label="Verify")])


def switch_on():
    for name, value in VALUES.items():
        config.set_secret(name, value)
    emailcodes.set_tested(True)
    config.save_settings(config.get_settings().model_copy(update={"email_codes_enabled": True}))


@pytest.fixture
def imap(monkeypatch):
    fake = FakeImap().install(monkeypatch)
    waits = emailcodes.wait_for_verification

    async def quickly(**kw):
        return await waits(**{**kw, "timeout_s": 0.05, "poll_s": 0.01})

    monkeypatch.setattr(emailcodes, "wait_for_verification", quickly)
    yield fake
    fake.stop()


async def run(turns, page=None, pages=(), **kw):
    job = seed(dry_run=True)
    manager, browser, model = make([page or code_page(), *pages], [*turns, STOP], **kw)
    app = await ended(manager, await manager.start(job))
    return app, browser, model


def everything(app, model):
    log = (config.data_dir() / "logs" / "jobrescue.log").read_text("utf-8")
    return "\n".join([json.dumps(model.requests, default=str), app.model_dump_json(), log])


def test_the_tools_are_always_listed_last_and_the_prompt_names_them():
    assert [t["name"] for t in tools.TOOLS[-2:]] == ["fill_email_code", "open_email_link"]
    assert all(name in prompts.SYSTEM_PROMPT for name in ("fill_email_code", "open_email_link"))


@pytest.mark.parametrize("call", [FILL, OPEN])
async def test_off_means_the_user_is_asked(imap, call):
    app, browser, model = await run([call])
    assert model.results()[0]["is_error"] and "request_user_action" in result_texts(model)[0]
    assert not imap.commands and "fill" not in browser.names()


async def test_saved_but_not_switched_on_reads_nothing(imap):
    switch_on()
    config.save_settings(config.get_settings().model_copy(update={"email_codes_enabled": False}))
    await run([FILL])
    assert not imap.commands


async def test_the_code_is_typed_and_shown_to_nobody(imap):
    switch_on()
    imap.add(mail("Acme <no-reply@greenhouse-mail.io>", f"{CODE} is your code", f"Your verification code is {CODE}"))
    app, browser, model = await run([FILL, ("snapshot", {"full": True}), ("screenshot", {})])
    assert ("fill", "c1", CODE) in browser.actions
    first, listing, picture = result_texts(model)
    assert first.startswith("typed the emailed code") and 'value="•••"' in listing
    assert "emailed code is showing" in picture and ("screenshot",) not in browser.actions
    assert [(f.label, f.value, f.source) for f in app.filled] == [("Verification code", "•••", "secret")]
    assert any(e.message == "Read the verification email from greenhouse-mail.io" for e in app.events)
    seen = everything(app, model)
    assert CODE not in seen and PASSWORD not in seen
    imap.assert_only_read()


async def test_a_used_mail_is_not_used_again(imap):
    switch_on()
    imap.add(mail("no-reply@greenhouse.io", "Code", f"Your code is {CODE}"))
    _, browser, model = await run([FILL, FILL])
    assert browser.names().count("fill") == 1 and "No code from this site arrived" in result_texts(model)[1]


@pytest.mark.parametrize("text,reason", [
    ("Your code is 111222\nYour code is 333444", "Several different codes"), ("Welcome", "No code from this site arrived"),
])
async def test_unclear_mail_goes_to_the_user(imap, text, reason):
    switch_on()
    imap.add(mail("no-reply@greenhouse.io", "Hello", text))
    _, browser, model = await run([FILL])
    assert reason in result_texts(model)[0] and "request_user_action" in result_texts(model)[0]
    assert "111222" not in json.dumps(model.requests, default=str) and "fill" not in browser.names()


@pytest.mark.parametrize("call", [FILL, OPEN])
async def test_unverified_mail_goes_to_the_user(imap, call):
    switch_on()
    imap.add(mail("no-reply@greenhouse.io", f"Private {CODE}", f"Your code is {CODE}", f'<a href="{LINK}">Verify email</a>', auth=None))
    app, browser, model = await run([call])
    said = result_texts(model)[0]
    assert "the email could not be verified as coming from greenhouse.io" in said and "request_user_action" in said
    assert CODE not in everything(app, model) and "fill" not in browser.names() and ("goto", LINK) not in browser.actions


async def test_wrong_fields_are_refused_before_the_mailbox_is_read(imap):
    switch_on()
    page = FakePage(url=URL, elements=[
        E("c1", label="Password", type="password"), E("c3", "textarea", label="Why us?"), E("c4", "human_check", label="I'm not a robot"),
    ])
    _, _, model = await run([FILL, ("fill_email_code", {"ref": "c3"}), ("fill_email_code", {"ref": "c4"})], page)
    assert all(r["is_error"] for r in model.results()) and not imap.commands


async def test_a_page_outside_the_jobs_site_is_refused(imap):
    switch_on()
    imap.add(mail("no-reply@evil.example", "Code", f"Your code is {CODE}"))
    job = seed(dry_run=True)
    manager, browser, model = make([code_page(), FakePage(url="https://evil.example/x", elements=[E("c1", label="Code")])], [])
    model.turns = [lambda _: (browser.open("https://evil.example/x"), [FILL, OPEN])[1], STOP]
    await ended(manager, await manager.start(job))
    assert all("not part of this job's site" in t for t in result_texts(model)) and not imap.commands


async def test_one_box_per_digit_goes_to_the_user(imap):
    switch_on()
    imap.add(mail("no-reply@greenhouse.io", "Code", f"Your code is {CODE}"))
    job = seed(dry_run=True)
    manager, browser, model = make([code_page()], [FILL, STOP])
    plain = browser.fill

    async def one_character(ref, text):
        await plain(ref, text[:1])

    browser.fill = one_character
    await ended(manager, await manager.start(job))
    assert "whole code at once" in result_texts(model)[0] and browser.element("c1").value == ""


async def test_the_link_opens_here_and_stays_secret(imap):
    switch_on()
    imap.add(mail("no-reply@greenhouse.io", "Verify your email", "Hello", f'<a href="{LINK}">Verify email</a>'))
    landing = FakePage(url=LINK, title="Verified", text="Token Zx81kQpLm3nR7vT2wY5 accepted")
    app, browser, model = await run([OPEN], pages=[landing])
    assert ("goto", LINK) in browser.actions
    said = result_texts(model)[0]
    assert said.startswith("Opened the link from the email on boards.greenhouse.io.") and "Title: Verified" in said
    assert "Zx81kQpLm3nR7vT2wY5" not in everything(app, model)


async def test_a_link_to_a_site_this_run_does_not_allow_is_not_opened(imap, monkeypatch):
    switch_on()
    imap.add(mail("no-reply@greenhouse.io", "Verify", "Hello", '<a href="https://jobs.other.example/verify?t=abc12345">Verify email</a>'))
    monkeypatch.setattr(emailcodes, "allowed_link_sites", lambda sites: {"other.example"})
    _, browser, model = await run([OPEN])
    said = result_texts(model)[0]
    assert "jobs.other.example" in said and "request_user_action" in said and "abc12345" not in said
    assert not [a for a in browser.actions if a[0] == "goto" and "other.example" in a[1]]


async def test_cancel_while_waiting(monkeypatch):
    imap = FakeImap().install(monkeypatch)
    try:
        switch_on()
        manager, _, _ = make([code_page()], [FILL])
        app_id = await manager.start(seed(dry_run=True))
        while not imap.said("SEARCH"):
            await asyncio.sleep(0.01)
        await asyncio.wait_for(manager.cancel(app_id), 3)
        assert repo.get_application(app_id).status == "cancelled"
    finally:
        imap.stop()
