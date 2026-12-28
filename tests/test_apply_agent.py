import asyncio
import json
import logging
from logging.handlers import RotatingFileHandler

import pytest

from test_apply_helpers import (
    E, FINISH, READY, URL, ask, click, ended, fill_calls, form_page, make, result_texts, seed, until,
)
from jobrescue import config, db, repo
from jobrescue.apply import runlog, secrets_tool
from jobrescue.apply.fake import FakePage, FakeResponse, text_turn, usage
from jobrescue.apply.manager import ApplyError, ApplyManager


async def test_review_happy_path():
    job = seed()
    essay = "I want to build payment systems at Acme because I have done it before in Go."
    page = form_page(E("e4", "textarea", label="Why Acme?"))
    manager, browser, model = make([page], [
        [*fill_calls(), ("fill", {"ref": "e4", "text": essay, "source": "generated"})], READY, FINISH,
    ])
    app_id = await manager.start(job)
    app = await until(app_id, "ready_to_submit")
    assert app.pending.kind == "submit" and essay in app.pending.prompt
    assert (config.screenshots_dir() / app.pending.screenshot).is_file()
    assert not browser.clicked("e9") and not browser.closed
    with pytest.raises(ApplyError):
        await manager.answer(app_id, "yes")
    await manager.approve_submit(app_id)
    app = await ended(manager, app_id)
    assert app.status == "submitted" and app.pending is None and app.finished_at
    assert browser.clicked("e9") and browser.closed and model.closed
    assert [(f.label, f.value, f.source) for f in app.filled] == [
        ("First name", "Asha", "profile"),
        ("Email", "asha.rao@example.com", "profile"),
        ("Resume/CV", "Asha_Rao.pdf", "file"),
        ("Why Acme?", essay, "generated"),
    ]
    assert any(e.kind == "tool" and e.message == "Filled First name" for e in app.events)


async def test_results_go_back_in_one_message_and_history_is_append_only():
    job = seed()
    manager, _, model = make([form_page()], [fill_calls(), READY, FINISH])
    app_id = await manager.start(job)
    await until(app_id, "ready_to_submit")
    await manager.approve_submit(app_id)
    await ended(manager, app_id)
    first, second, third = (r["messages"] for r in model.requests)
    assert second[: len(first)] == first and third[: len(second)] == second
    assert len([b for b in second[-1]["content"] if b["type"] == "tool_result"]) == 3
    assert model.requests[0]["system"] == model.requests[2]["system"]
    assert model.requests[0]["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert model.requests[0]["tools"] == model.requests[2]["tools"]
    text = first[0]["content"][0]["text"]
    assert "Backend Engineer" in text and "Built payment services" in text and '"notice_period": "60 days"' in text
    assert "github_url" not in text  # empty profile fields are left out


async def test_declining_the_review_does_not_submit():
    job = seed()
    manager, browser, _ = make([form_page()], [fill_calls(), READY])
    app_id = await manager.start(job)
    await until(app_id, "ready_to_submit")
    await manager.cancel(app_id)
    app = repo.get_application(app_id)
    assert app.status == "filled_not_submitted" and not browser.clicked("e9") and browser.closed


@pytest.mark.parametrize("mode", ["review", "auto"])
async def test_dry_run_never_submits(mode):
    job = seed(dry_run=True, mode=mode)
    manager, browser, _ = make([form_page()], [fill_calls(), READY])
    app = await ended(manager, await manager.start(job))
    assert app.status == "filled_not_submitted" and "final submit was not pressed" in app.summary
    assert not browser.clicked("e9") and len(app.filled) == 3
    assert any(e.screenshot for e in app.events)


async def test_auto_mode_clicks_and_continues():
    job = seed(mode="auto")
    manager, browser, _ = make([form_page()], [fill_calls(), READY, FINISH])
    app = await ended(manager, await manager.start(job))
    assert app.status == "submitted" and browser.clicked("e9")


@pytest.mark.parametrize("label,ref", [
    ("Submit application", "e9"), ("Send my application", "e8"), ("Finish and submit", "e8"),
])
async def test_submit_looking_click_is_gated_whatever_the_intent(label, ref):
    job = seed(dry_run=True)
    page = form_page(*([E("e8", "button", label=label)] if ref == "e8" else []))
    manager, browser, _ = make([page], [click(ref, "next_step")])
    app = await ended(manager, await manager.start(job))
    assert app.status == "filled_not_submitted" and not browser.clicked(ref)


async def test_apply_button_opens_a_form_but_is_gated_once_the_form_is_filled():
    job = seed(dry_run=True)
    posting = FakePage(url=URL, elements=[E("e20", "button", label="Apply now")])
    form = form_page(E("e21", "button", label="Apply", submits=True), url=URL + "/apply")
    manager, browser, _ = make([posting, form], [click("e20", "open_form"), fill_calls(), click("e21", "open_form")],
                               on_click={"e20": URL + "/apply"})
    app = await ended(manager, await manager.start(job))
    assert browser.clicked("e20") and not browser.clicked("e21") and app.status == "filled_not_submitted"


async def test_ready_to_submit_points_out_empty_required_fields_once():
    job = seed(dry_run=True)
    manager, _, model = make([form_page()], [READY, READY])
    app = await ended(manager, await manager.start(job))
    assert app.status == "filled_not_submitted"
    assert "First name" in result_texts(model)[0] and model.results()[0]["is_error"]


async def test_ask_user_round_trip_and_remember():
    job = seed(dry_run=True)
    manager, _, model = make([form_page()], [
        ask("What is your expected salary?", "Expected salary", hint="Salary expectation"), READY, READY,
    ])
    app_id = await manager.start(job)
    app = await until(app_id, "needs_answer")
    assert app.pending.prompt == "What is your expected salary?" and app.pending.field_label == "Expected salary"
    await manager.answer(app_id, "INR 40 LPA", remember=True)
    await ended(manager, app_id)
    assert "INR 40 LPA" in result_texts(model)[0]
    saved = repo.list_answers()
    assert [(a.question, a.answer, a.scope) for a in saved] == [("Salary expectation", "INR 40 LPA", "global")]


async def test_consent_needs_the_user_and_is_remembered_for_the_site():
    label = "I agree to the Acme privacy policy and terms of use"
    job = seed(dry_run=True)
    box = E("e4", "checkbox", label=label, checked=False, required=True)
    tick = ("set_checked", {"ref": "e4", "checked": True, "source": "user"})
    manager, browser, model = make([form_page(box)], [
        tick, ask(f'May I tick "{label}"?', label, ["Yes", "No"], True), tick, fill_calls(), READY,
    ])
    app_id = await manager.start(job)
    app = await until(app_id, "needs_answer")
    assert app.pending.sensitive and ("set_checked", "e4", True) not in browser.actions
    await manager.answer(app_id, "Yes", remember=True)
    app = await ended(manager, app_id)
    assert ("set_checked", "e4", True) in browser.actions and app.status == "filled_not_submitted"
    assert repo.list_answers()[0].scope == "boards.greenhouse.io" and repo.list_answers()[0].question == label

    # Same site again: the saved consent is enough.
    box.checked = False
    manager, browser, _ = make([form_page(box)], [tick, fill_calls(), READY])
    await ended(manager, await manager.start(job))
    assert ("set_checked", "e4", True) in browser.actions


async def test_a_no_is_not_consent():
    label = "I certify that my answers are true and complete"
    job = seed()
    tick = ("set_checked", {"ref": "e4", "checked": True, "source": "user"})
    manager, browser, _ = make([form_page(E("e4", "checkbox", label=label, checked=False))], [
        ask("Certify?", label, sensitive=True), tick, ("finish", {"outcome": "blocked", "summary": "No consent."}),
    ])
    app_id = await manager.start(job)
    await until(app_id, "needs_answer")
    await manager.answer(app_id, "No, do not agree")
    app = await ended(manager, app_id)
    assert app.status == "failed" and app.error == "No consent." and "set_checked" not in browser.names()


async def test_human_check_is_left_to_the_user():
    job = seed(dry_run=True)
    check = E("e5", "checkbox", label="I'm not a robot", checked=False, human_check=True)
    action = ("request_user_action", {"action": "Complete the check.", "reason": "The site wants a person."})
    manager, browser, model = make([form_page(check)], [
        [click("e5"), ("set_checked", {"ref": "e5", "checked": True, "source": "user"})], action, fill_calls(), READY,
    ])
    app_id = await manager.start(job)
    app = await until(app_id, "needs_action")
    assert app.pending.kind == "action" and "Complete the check." in app.pending.prompt
    assert all(r["is_error"] and "request_user_action" in r["content"] for r in model.results())
    assert not {"click", "set_checked"} & set(browser.names()) and not browser.closed
    check.checked = True  # the user did it in the window
    await manager.resume(app_id)
    app = await ended(manager, app_id)
    assert app.status == "filled_not_submitted" and "e5" in result_texts(model)[2]


async def test_leaving_the_site_pauses_and_resume_allows_it():
    job = seed(dry_run=True)
    other = "https://careers.other.example/form"
    page = form_page(E("e6", "link", label="Continue on partner site"))
    manager, browser, model = make([page, form_page(url=other)], [click("e6", "navigate"), fill_calls(), READY],
                                   on_click={"e6": other})
    app_id = await manager.start(job)
    app = await until(app_id, "needs_action")
    assert "careers.other.example" in app.pending.prompt and "fill" not in browser.names()
    assert len(model.requests) == 1
    await manager.resume(app_id)
    assert (await ended(manager, app_id)).status == "filled_not_submitted"
    assert "fill" in browser.names()


async def test_leaving_the_site_and_cancelling_stops():
    job = seed()
    page = form_page(E("e6", "link", label="Elsewhere"))
    manager, browser, _ = make([page], [click("e6", "navigate")], on_click={"e6": "https://evil.example/"})
    app_id = await manager.start(job)
    await until(app_id, "needs_action")
    await manager.cancel(app_id)
    assert repo.get_application(app_id).status == "cancelled" and browser.closed


async def test_the_agent_can_never_reach_the_apps_own_pages():
    base = config.base_url()
    demo = f"{base}/demo/jobs/backend"
    job = seed(url=demo, ats="demo", dry_run=True)
    page = form_page(E("e6", "link", label="Home"), url=demo)
    own_ui = FakePage(url=f"{base}/", elements=[E("e9", "button", label="Submit")], text="SETTINGS PAGE")
    manager, browser, model = make([page, own_ui], [click("e6", "navigate"), fill_calls(), READY],
                                   on_click={"e6": f"{base}/"})
    app = await ended(manager, await manager.start(job))
    assert app.status == "filled_not_submitted" and browser.page.url == demo
    assert "SETTINGS PAGE" not in repr(model.requests)


async def test_unknown_embedded_form_asks_first():
    job = seed(dry_run=True)
    framed = E("f1-e7", label="City", frame_url="https://forms.other.example/x")
    manager, browser, _ = make([form_page(framed)], [
        ("fill", {"ref": "f1-e7", "text": "Pune", "source": "profile"}), fill_calls(), READY,
    ])
    app_id = await manager.start(job)
    app = await until(app_id, "needs_action")
    assert "forms.other.example" in app.pending.prompt and "fill" not in browser.names()
    await manager.resume(app_id)
    await ended(manager, app_id)
    assert ("fill", "f1-e7", "Pune") in browser.actions


async def test_third_party_sign_in_is_refused():
    job = seed()
    page = form_page(E("e6", "button", label="Sign in with Google"), E("e7", "link", label="Apply with LinkedIn"))
    manager, browser, model = make([page], [
        [click("e6"), click("e7", "open_form")], ("finish", {"outcome": "blocked", "summary": "Needs Google."}),
    ])
    await ended(manager, await manager.start(job))
    assert "click" not in browser.names()
    assert all(r["is_error"] for r in model.results())


async def test_password_never_leaks_and_is_reused(caplog):
    caplog.set_level(logging.DEBUG)
    job = seed(dry_run=True)
    pw, confirm = E("e4", label="Password", type="password"), E("e5", label="Confirm password", type="password")
    shown = E("e6", label="Preview")
    page = form_page(pw, confirm, shown)
    secret = {"ref": "e4", "name": "site_password"}

    def echo(_messages):  # the page shows the password back in clear text
        stored = config.get_secret(secrets_tool.secret_name("boards.greenhouse.io"))
        shown.value = f"your password is {stored}"
        page.text = page.errors and "" or f"password {stored}"
        page.errors = [f"weak: {stored}"]
        return ("snapshot", {"full": True})

    turns = [
        ("fill", {"ref": "e4", "text": "guess", "source": "generated"}),
        ("fill_secret", secret), ("fill_secret", {**secret, "ref": "e5"}), echo, fill_calls(), READY,
    ]
    manager, browser, model = make([page], turns)
    app_id = await manager.start(job)
    await until(app_id, "needs_answer")  # a dry run asks before it sets up a real account
    await manager.answer(app_id, "Yes, create the account")
    app = await ended(manager, app_id)
    password = config.get_secret(secrets_tool.secret_name("boards.greenhouse.io"))
    assert password and len(password) == 16
    typed = [a for a in browser.actions if a[0] == "fill" and a[1] in ("e4", "e5")]
    assert typed == [("fill", "e4", password), ("fill", "e5", password)]
    results = result_texts(model)
    assert "fill_secret" in results[0]
    assert "newly generated: yes" in results[1] and "newly generated: no" in results[2]
    with db.session() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM site_accounts")]
        dump = "\n".join(conn.iterdump())
    assert [(r["host"], r["email"]) for r in rows] == [("boards.greenhouse.io", "asha.rao@example.com")]
    for haystack in (repr(model.requests), app.model_dump_json(), json.dumps(rows), dump, caplog.text):
        assert password not in haystack
    assert {(f.label, f.value, f.source) for f in app.filled} >= {("Password", "•••", "secret")}
    assert "account on boards.greenhouse.io" in app.summary

    # A second run on the same host types the same password.
    pw.filled = confirm.filled = False
    manager, browser, _ = make([page], [("fill_secret", secret), fill_calls(), READY])
    await ended(manager, await manager.start(job))
    assert ("fill", "e4", password) in browser.actions


async def test_password_error_does_not_leak(monkeypatch):
    from jobrescue.apply.browser import BrowserError

    job = seed()
    manager, browser, model = make([form_page(E("e4", label="Password", type="password"))], [
        ("fill_secret", {"ref": "e4", "name": "site_password"}), ("finish", {"outcome": "failed", "summary": "Stuck."}),
    ])

    async def broken(ref, text):
        raise BrowserError(f'fill("{text}") timed out')

    monkeypatch.setattr(browser, "fill", broken)
    app = await ended(manager, await manager.start(job))
    password = config.get_secret(secrets_tool.secret_name("boards.greenhouse.io"))
    assert password not in repr(model.requests) + app.model_dump_json()


async def test_step_cap():
    job = seed(max_agent_steps=4)
    manager, _, model = make([form_page()], [("wait", {"seconds": 1})], repeat_last=True)
    app = await ended(manager, await manager.start(job))
    assert app.status == "failed" and "4 steps" in app.error and app.steps == 4 and len(model.requests) == 4


async def test_refusal_ends_the_run():
    job = seed()
    manager, browser, _ = make([form_page()], [FakeResponse(content=[], stop_reason="refusal")])
    app = await ended(manager, await manager.start(job))
    assert app.status == "failed" and "declined" in app.error and browser.closed


async def test_end_turn_is_nudged_once():
    job = seed()
    manager, _, model = make([form_page()], [text_turn("All done!"), text_turn("Really done.")])
    app = await ended(manager, await manager.start(job))
    assert app.status == "failed" and "without finishing" in app.error and len(model.requests) == 2
    assert "call finish" in model.requests[1]["messages"][-1]["content"][0]["text"]


@pytest.mark.parametrize("reason", ["max_tokens", "schema_enforcement_failed"])
async def test_cut_off_turn_runs_no_tools_and_is_retried_once(reason):
    def bad(_messages):
        from anthropic.types.beta import BetaToolUseBlock
        block = BetaToolUseBlock(type="tool_use", id="toolu_x", name="click", input=click("e9")[1])
        return FakeResponse(content=[block], stop_reason=reason)

    job = seed(mode="auto")
    manager, browser, model = make([form_page()], [bad, bad])
    app = await ended(manager, await manager.start(job))
    assert app.status == "failed" and reason in app.error
    assert model.requests[0]["messages"] == model.requests[1]["messages"] and not browser.clicked("e9")


async def test_api_error_message_reaches_the_user():
    from jobrescue.llm import LLMError
    job = seed()
    manager, _, _ = make([form_page()], [LLMError("Claude rejected the API key. Check it under Settings.")])
    app = await ended(manager, await manager.start(job))
    assert app.status == "failed" and app.error.startswith("Claude rejected the API key")


async def test_cancel_mid_run_while_queued_and_before_start():
    job = seed()
    with db.session() as conn:
        ids = [job] + [conn.execute(
            "INSERT INTO jobs (ats, company, company_token, external_id, title, url, first_seen_at, last_seen_at, track_id) "
            "SELECT ats, company, company_token, ?, title, url, first_seen_at, last_seen_at, track_id FROM jobs WHERE id = ?",
            (str(n), job)).lastrowid for n in (2, 3)]
    manager, browser, _ = make([form_page()], [ask("Relocate?")])
    first = await manager.start(ids[0])
    await until(first, "needs_answer")
    queued = await manager.start(ids[1])
    await asyncio.sleep(0.02)
    assert repo.get_application(queued).status == "queued"
    fresh = await manager.start(ids[2])
    await manager.cancel(fresh)  # cancelled before its task ever ran
    await manager.cancel(queued)
    assert repo.get_application(first).status == "needs_answer"
    with pytest.raises(ApplyError):
        await manager.start(ids[0])
    await manager.cancel(first)
    for app_id in (first, queued, fresh):
        app = repo.get_application(app_id)
        assert app.status == "cancelled" and app.pending is None and app.finished_at
    assert browser.closed
    await manager.cancel(first)  # harmless when already over


async def test_token_accounting():
    job = seed(dry_run=True)
    from anthropic.types.beta import BetaToolUseBlock
    name, args = ("snapshot", {"full": True})
    first = FakeResponse([BetaToolUseBlock(type="tool_use", id="t1", name=name, input=args)], usage=usage(100, 20, 1000, 30))
    second = FakeResponse(
        [BetaToolUseBlock(type="tool_use", id="t2", name="finish", input={"outcome": "blocked", "summary": "Closed."})],
        usage=usage(7, 3),
    )
    manager, _, _ = make([form_page()], [first, second])
    app = await ended(manager, await manager.start(job))
    # Cache reads are priced apart, so they are counted apart.
    assert (app.input_tokens, app.cache_read_tokens, app.output_tokens, app.steps) == (137, 1000, 23, 2)


async def test_interrupted_runs_are_marked_when_the_app_restarts():
    job = seed()
    old = repo.create_application(job, None, "review", False)
    repo.update_application(old.id, status="needs_answer")
    ApplyManager()
    app = repo.get_application(old.id)
    assert app.status == "failed" and "nterrupted" in app.error


async def test_shutdown_closes_everything():
    job = seed()
    manager, browser, _ = make([form_page()], [ask("Relocate?")])
    app_id = await manager.start(job)
    await until(app_id, "needs_answer")
    await manager.shutdown()
    assert repo.get_application(app_id).status == "failed" and browser.closed


async def test_finish_cannot_claim_a_submission():
    job = seed()
    manager, _, model = make([form_page()], [FINISH, ("finish", {"outcome": "failed", "summary": "Gave up."})])
    app = await ended(manager, await manager.start(job))
    assert model.results()[0]["is_error"] and app.status == "failed"


async def test_a_bad_ending_after_submit_warns_the_user():
    job = seed(mode="auto")
    manager, _, _ = make([form_page()], [fill_calls(), READY, FakeResponse([], stop_reason="refusal")])
    app = await ended(manager, await manager.start(job))
    assert app.status == "failed" and "Check the site or your email" in app.error


async def test_approved_button_that_disappeared_is_not_pressed():
    job = seed()
    page = form_page()
    manager, browser, _ = make([page], [fill_calls(), READY, ("finish", {"outcome": "failed", "summary": "Gone."})])
    app_id = await manager.start(job)
    await until(app_id, "ready_to_submit")
    page.elements[-1] = E("e30", "button", label="Withdraw application")
    await manager.approve_submit(app_id)
    app = await ended(manager, app_id)
    assert "click" not in browser.names() and app.status == "failed"


async def test_start_checks_the_basics():
    manager, _, _ = make([form_page()], [])
    with pytest.raises(ApplyError):
        await manager.start(999)
    job = seed()
    with db.session() as conn:
        conn.execute("UPDATE tracks SET resume_path = ''")
    with pytest.raises(ApplyError, match='Upload a resume to the "Backend" role first.'):
        await manager.start(job)
    with pytest.raises(ApplyError, match="That role was not found."):
        await manager.start(job, track_id=999)
    with db.session() as conn:
        conn.execute("UPDATE jobs SET track_id = NULL")
    with pytest.raises(ApplyError, match="Choose which role's resume"):
        await manager.start(job)


async def test_screenshot_returns_an_image_and_dialogs_are_reported():
    job = seed(dry_run=True)
    manager, browser, model = make([form_page()], [("screenshot", {}), fill_calls(), READY])
    browser.dialogs.append("alert: Session expires soon")
    await ended(manager, await manager.start(job))
    blocks = model.results()[0]["content"]
    assert blocks[-1]["type"] == "image" and blocks[-1]["source"]["media_type"] == "image/png"
    assert "Session expires soon" in blocks[0]["text"]


SECRET = ("fill_secret", {"ref": "p1", "name": "site_password"})
HOST = "boards.greenhouse.io"


def account_page(url=URL):
    return FakePage(url=url, elements=[
        E("p0", label="Email", type="email"), E("p1", label="Password", type="password"),
        E("p2", label="Confirm password", type="password"), E("p3", "button", label="Create account", submits=True),
    ])


async def test_dry_run_asks_before_a_real_account_and_no_stops():
    job = seed(dry_run=True)
    manager, browser, _ = make([account_page()], [SECRET])
    app_id = await manager.start(job)
    app = await until(app_id, "needs_answer")
    assert app.pending.kind == "answer" and app.pending.sensitive
    assert app.pending.options == ["Yes, create the account", "No, stop here"]
    assert "Dry run is on" in app.pending.prompt and HOST in app.pending.prompt and "email" in app.pending.prompt
    assert not secrets_tool.has_site_password(HOST)
    await manager.answer(app_id, "No, stop here")
    app = await ended(manager, app_id)
    assert app.status == "filled_not_submitted"
    assert app.summary == f"Dry run: stopped before creating an account on {HOST}. Nothing was sent."
    assert "fill" not in browser.names() and not secrets_tool.has_site_password(HOST)
    with db.session() as conn:
        assert conn.execute("SELECT count(*) FROM site_accounts").fetchone()[0] == 0


async def test_dry_run_account_question_comes_once_and_the_summary_tells_what_was_sent():
    job = seed(dry_run=True)
    form = form_page(url=URL + "/form")
    turns = [
        ("fill", {"ref": "p0", "text": "asha.rao@example.com", "source": "profile"}),
        [SECRET, ("fill_secret", {"ref": "p2", "name": "site_password"})], click("p3", "other"), fill_calls(), READY,
    ]
    manager, browser, _ = make([account_page(), form], turns, on_click={"p3": form.url})
    app_id = await manager.start(job)
    await until(app_id, "needs_answer")
    await manager.answer(app_id, "Yes, create the account")
    app = await ended(manager, app_id)
    assert [e.kind for e in app.events].count("question") == 1 and secrets_tool.has_site_password(HOST)
    first = app.summary.split("\n")[0]
    assert "final submit was not pressed" in first and f"An account was created on {HOST}." in first
    assert "earlier steps were saved" in first and "Files were attached" in first
    assert "nothing was sent" not in app.summary.lower()


@pytest.mark.parametrize("url,dry_run,stored", [
    (URL, False, False), (URL, True, True), ("http://127.0.0.1:9911/demo/jobs/x", True, False),
])
async def test_no_account_question_when_it_is_not_needed(url, dry_run, stored):
    job = seed(url=url, dry_run=dry_run)
    if stored:
        secrets_tool.site_password(HOST, "asha.rao@example.com")
    manager, browser, _ = make([account_page(url)], [SECRET, ("finish", {"outcome": "blocked", "summary": "x"})])
    app = await ended(manager, await manager.start(job))
    assert "fill" in browser.names() and not any(e.kind == "question" for e in app.events)


async def test_the_page_is_checked_again_after_the_account_question():
    job = seed(dry_run=True)
    page = account_page()
    manager, browser, model = make([page], [SECRET, ("finish", {"outcome": "blocked", "summary": "x"})])
    app_id = await manager.start(job)
    await until(app_id, "needs_answer")
    page.elements[1] = E("p1", label="Nickname")
    await manager.answer(app_id, "Yes, create the account")
    await ended(manager, app_id)
    assert model.results()[0]["is_error"] and "fill" not in browser.names()


async def test_summaries_claim_only_what_happened():
    job = seed(dry_run=True)
    calls = fill_calls()[:2]
    manager, _, _ = make([form_page()], [calls, READY, READY])
    first = (await ended(manager, await manager.start(job))).summary.split("\n")[0]
    assert first == "Dry run: the form was filled in and the final submit was not pressed."

    # A step saved without a new address, then a "no" at the review.
    job = seed(url=URL + "?again")
    step = form_page(E("e8", "button", label="Save and continue"), url=URL + "?again")
    manager, _, _ = make([step], [calls, click("e8", "next_step"), READY, READY])
    app_id = await manager.start(job)
    await until(app_id, "ready_to_submit")
    await manager.cancel(app_id)
    first = repo.get_application(app_id).summary.split("\n")[0]
    assert first == (
        "You chose not to submit, so the final submit was not pressed. "
        "The details entered in earlier steps were saved on the site."
    )


async def test_going_back_does_not_count_as_a_saved_step():
    job = seed(dry_run=True)
    form = form_page(url=URL + "/form")
    posting = form_page(E("e20", "link", label="Open form"))
    manager, _, _ = make([posting, form], [
        click("e20", "open_form"), fill_calls()[:2], ("press_key", {"key": "Back"}), READY, READY,
    ], on_click={"e20": form.url})
    app = await ended(manager, await manager.start(job))
    assert "earlier steps" not in app.summary


async def test_declining_after_a_rejected_submit_does_not_deny_the_first_one():
    job = seed()
    manager, _, _ = make([form_page()], [fill_calls(), READY, READY], on_click={})
    app_id = await manager.start(job)
    await until(app_id, "ready_to_submit")
    await manager.approve_submit(app_id)
    await until(app_id, "ready_to_submit")
    await manager.cancel(app_id)
    assert "was pressed, but the result was not confirmed" in repo.get_application(app_id).summary


def test_has_site_password():
    assert not secrets_tool.has_site_password(HOST)
    password, new = secrets_tool.site_password(HOST, "asha.rao@example.com")
    assert new and secrets_tool.has_site_password(HOST.upper())
    config.delete_secret(secrets_tool.secret_name(HOST))
    assert not secrets_tool.has_site_password(HOST)


# --- the run log --------------------------------------------------------------


def log_text():
    return runlog.log_path().read_text("utf-8")


async def test_log_has_the_traceback_but_never_the_password(monkeypatch):
    job = seed()
    manager, browser, _ = make([account_page()], [
        ("fill", {"ref": "p0", "text": "typed-by-the-agent", "source": "profile"}),
        ("fill", {"ref": "p1", "text": "x", "source": "profile"}), SECRET, ("scroll", {"direction": "down"}),
    ])

    async def boom(direction):
        raise KeyError(f"lost {config.get_secret(secrets_tool.secret_name(HOST))} sk-ant-api03-abc_DEF")

    monkeypatch.setattr(browser, "scroll", boom)
    app = await ended(manager, await manager.start(job))
    password = config.get_secret(secrets_tool.secret_name(HOST))
    text = log_text()
    assert app.status == "failed" and "(KeyError)" in app.error
    assert app.error.endswith(f"Details are in {config.data_dir() / 'logs' / 'jobrescue.log'}.")
    assert "Traceback" in text and "in boom" in text and "KeyError" in text and "•••" in text
    assert password and password not in text + app.model_dump_json() and "sk-ant" not in text
    assert "typed-by-the-agent" not in text and "tool fill: ok" in text and "tool fill: refused" in text
    assert "model turn 1: tool_use, tokens in 10" in text and "out 5" in text


async def test_log_without_a_redactor_drops_exception_text(monkeypatch):
    job = seed()
    manager, browser, _ = make([form_page()], [])

    word = "hu" + "sh"  # a traceback quotes source lines, so keep the word out of them

    async def boom():
        try:
            raise ValueError(f"inner {word}")
        except ValueError as exc:
            raise RuntimeError(f"outer {word}") from exc

    monkeypatch.setattr(browser, "start", boom)
    app = await ended(manager, await manager.start(job))
    text = log_text()
    assert app.status == "failed" and "Details are in" in app.error and browser.closed
    assert "RuntimeError" in text and "ValueError" in text and "in boom" in text and word not in text


async def test_an_error_outside_the_agent_does_not_leave_the_run_stuck(monkeypatch):
    job = seed()
    manager, _, _ = make([form_page()], [])
    monkeypatch.setattr(repo, "get_job", lambda _id, _real=repo.get_job, _n=iter([0]): _real(_id) if next(_n, 1) == 0 else 1 / 0)
    app = await ended(manager, await manager.start(job))
    assert app.status == "failed" and "(ZeroDivisionError)" in app.error


async def test_model_error_detail_goes_to_the_log():
    from jobrescue.llm import LLMError
    job = seed()
    manager, _, _ = make([form_page()], [LLMError("Claude rejected the request.", detail="tools.5: bad schema")])
    app = await ended(manager, await manager.start(job))
    assert app.error.startswith("Claude rejected the request. Details are in") and "tools.5: bad schema" in log_text()


async def test_a_log_that_cannot_be_written_does_not_matter():
    (config.data_dir() / "logs").write_text("in the way")
    job = seed(dry_run=True)
    manager, _, _ = make([form_page()], [fill_calls(), READY])
    assert (await ended(manager, await manager.start(job))).status == "filled_not_submitted"


def test_log_handler_is_attached_once_and_hides_other_modules_exception_text():
    assert runlog.attach() and runlog.attach()
    app_log = logging.getLogger("jobrescue")
    files = [h for h in app_log.handlers if isinstance(h, RotatingFileHandler)]
    assert len(files) == 1 and (files[0].maxBytes, files[0].backupCount) == (1_000_000, 3)
    word = "hu" + "sh"
    try:
        raise ValueError(word)
    except ValueError:
        logging.getLogger("jobrescue.services").exception("search failed")
    assert "search failed" in log_text() and "ValueError" in log_text() and word not in log_text()


async def test_a_consent_label_with_quote_marks_is_asked_about_once():
    """The listing shows " as ', so that is how the model quotes the label back."""
    label = 'I have read the "Candidate Notice" and agree to it'
    job = seed(dry_run=True)
    box = E("e4", "checkbox", label=label, checked=False, required=True)
    manager, browser, model = make([form_page(box)], [
        ask("May I tick this?", label.replace('"', "'"), ["Yes", "No"], True),
        ("set_checked", {"ref": "e4", "checked": True, "source": "user"}), fill_calls(), READY,
    ])
    app_id = await manager.start(job)
    await until(app_id, "needs_answer")
    await manager.answer(app_id, "Yes")
    app = await ended(manager, app_id)
    assert app.status == "filled_not_submitted" and ("set_checked", "e4", True) in browser.actions


async def test_a_remembered_answer_fits_the_same_question_with_another_mark():
    job = seed(dry_run=True)
    manager, _, _ = make([form_page()], [ask("Veteran status", "Veteran status *"), fill_calls(), READY])
    app_id = await manager.start(job)
    await until(app_id, "needs_answer")
    await manager.answer(app_id, "I am not a veteran", remember=True)
    await ended(manager, app_id)
    assert repo.list_answers()[0].question == "Veteran status"
    manager, _, model = make([form_page()], [ask("Please choose", "Veteran status (optional)"), fill_calls(), READY])
    app = await ended(manager, await manager.start(job))
    assert app.status == "filled_not_submitted" and "I am not a veteran" in result_texts(model)[0]


async def test_a_rejected_form_is_checked_for_empty_fields_again():
    """Browsers empty file fields when a site shows the form again with errors."""
    job = seed(mode="auto")
    page = form_page()

    def reject(browser):
        for el, ref in zip(page.elements, ("e11", "e12", "e13", "e19")):
            el.ref = ref
        page.elements[2].value = ""
        page.errors = ["Email: use your work address"]

    again = ("ready_to_submit", {"ref": "e19", "summary": "Again."})
    manager, _, model = make(
        [page], [READY, fill_calls(), READY, again, ("finish", {"outcome": "failed", "summary": "Rejected."})],
        on_click={"e9": reject},
    )
    await ended(manager, await manager.start(job))
    refusals = [r["content"] for r in model.results() if r.get("is_error")]
    assert len(refusals) == 2 and "Attach" in refusals[1] and "First name" not in refusals[1]


async def test_the_review_does_not_blame_the_site_for_the_agents_own_entries():
    job = seed()
    page = form_page(E("e4", label="Prefilled", value="by the site"))

    def redraw(browser):  # same form, same values, new elements
        for el in page.elements:
            el.ref += "0"

    ready = ("ready_to_submit", {"ref": "e90", "summary": "Again."})
    manager, _, _ = make([page], [fill_calls(), READY, ready], on_click={"e9": redraw})
    app_id = await manager.start(job)
    app = await until(app_id, "ready_to_submit")
    assert "- Prefilled: by the site" in app.pending.prompt
    await manager.approve_submit(app_id)
    app = await until(app_id, "ready_to_submit")
    assert "- Prefilled: by the site" in app.pending.prompt and "First name: Asha" not in app.pending.prompt
    await manager.cancel(app_id)
