"""The practice application: real manager, agent loop, tools and practice board; fake browser."""

import asyncio
import json
import os
import sys

import pytest

from jobrescue import config, db, practicerun, repo, selfcheck, services
from jobrescue.apply import manager as manager_module
from jobrescue.apply.fake import ScriptedModel
from jobrescue.models import PendingRequest, SystemCheckOptions
from jobrescue.practicerun import Request
from test_selfcheck_support import BoardBrowser, Sleeper, child_printing, dump_user_data, fake_child, fill_user_data, leftovers

ONLY_LOCAL = SystemCheckOptions(include_sources=False)


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr("tempfile.tempdir", None)
    services.set_apply_manager(None)
    yield
    services.set_apply_manager(None)


def ctx():
    return selfcheck.Context(ONLY_LOCAL)


async def test_rules_submit_the_form():
    outcome = await practicerun.run(Request(timeout=30), browser_factory=BoardBrowser)
    assert outcome.status == "ok", outcome
    assert "submitted" in outcome.detail and not outcome.log
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM demo_submissions").fetchone()[0] == 1


async def test_the_claude_kind_is_a_dry_run_and_reports_its_use():
    done = ScriptedModel([("finish", {"outcome": "filled_not_submitted", "summary": "Filled."})])
    outcome = await practicerun.run(Request(kind="claude", timeout=30), browser_factory=BoardBrowser, model_factory=lambda: done)
    assert outcome.status == "ok" and "1 step, 10 tokens in and 5 out" in outcome.detail
    app = repo.list_applications()[0]
    assert app.dry_run and app.status == "filled_not_submitted"


def test_tokens_read_from_the_cache_are_counted():
    from jobrescue.models import Application

    app = Application(id=1, job_id=1, status="filled_not_submitted", steps=2, input_tokens=1000, cache_read_tokens=4500, output_tokens=50)
    assert "2 steps, 5,500 tokens in and 50 out" in practicerun._judge(app, "claude", "")[1]


async def test_failures_are_told_apart(monkeypatch):
    finish = ScriptedModel([("finish", {"outcome": "failed", "summary": "No button."})])
    outcome = await practicerun.run(Request(timeout=30), browser_factory=BoardBrowser, model_factory=lambda: finish)
    assert outcome.status == "fail" and "No button." in outcome.detail and any("tool finish" in x for x in outcome.log)


async def test_a_step_by_hand_ends_the_run():
    hand = ScriptedModel([("request_user_action", {"action": "Do it", "reason": "r"})])
    outcome = await practicerun.run(Request(timeout=30), browser_factory=BoardBrowser, model_factory=lambda: hand)
    assert outcome.status == "fail" and "step by hand" in outcome.detail


async def test_a_run_that_hangs_ends_in_time():
    outcome = await practicerun.run(Request(timeout=0.5), browser_factory=BoardBrowser, model_factory=Sleeper)
    assert outcome.status == "fail" and "still going after" in outcome.detail


async def test_a_missing_stand_in_is_skipped(monkeypatch):
    monkeypatch.setitem(sys.modules, "jobrescue.apply.rulemodel", None)
    outcome = await practicerun.run(Request(), browser_factory=BoardBrowser)
    assert (outcome.status, outcome.detail) == ("skipped", "stand-in agent not available")


@pytest.mark.parametrize("fields, files, problem", [
    (None, None, "nothing arrived"),
    ({"first_name": "Asha", "last_name": "Rao", "email": "x"}, [], "email, resume"),
])
def test_what_arrived_is_compared(fields, files, problem):
    if fields is not None:
        with db.session() as conn:
            conn.execute("INSERT INTO demo_submissions (job_slug, fields, files, created_at) VALUES ('x',?,?,'')",
                         (json.dumps(fields), json.dumps(files)))
    else:
        db.connect().close()
    assert problem in practicerun._submission_problem()


@pytest.mark.parametrize("prompt, options, sensitive, wanted", [
    ("Tick it?", ["Yes, I agree", "No"], True, "Yes, I agree"),
    ("Are you authorized?", ["Yes", "No", "Yes, but later"], False, "Yes"),
    ("Have you worked at this company before?", ["Yes", "No"], False, "No"),
    ("Disability status", ["Yes, I have", "No", "I do not want to answer"], False, "I do not want to answer"),
    ("Something else", [], False, "Yes"),
])
def test_fixed_answers(prompt, options, sensitive, wanted):
    pending = PendingRequest(kind="answer", prompt=prompt, options=options, sensitive=sensitive)
    assert practicerun.answer_for(pending) == wanted


# --- through the child process ------------------------------------------------------


async def test_child_run_leaves_the_users_data_alone(monkeypatch, tmp_path):
    fill_user_data()
    before = dump_user_data()
    monkeypatch.setattr(selfcheck, "practice_command", fake_child)
    monkeypatch.setattr(selfcheck, "_session", BoardBrowser)
    async with practicerun.serve_on_loopback(_board()):
        launch = await selfcheck._browser_launch(ctx())
        status, detail = await selfcheck._practice("rules")(ctx())
    assert launch[0] == "ok", launch
    assert status == "ok", detail
    assert dump_user_data() == before
    assert not leftovers(tmp_path)


def _board():
    from fastapi import FastAPI

    from jobrescue.demo.router import router

    app = FastAPI()
    app.include_router(router, prefix="" if router.prefix.startswith("/demo") else "/demo")
    return app


async def test_child_gets_no_secrets_and_the_key_only_for_claude(monkeypatch):
    for name in ("JOBRESCUE_PASSWORD", "JOBRESCUE_VNC_PASSWORD_FILE", "JOBRESCUE_STARTUP_CHECK", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, "very-secret-value")
    monkeypatch.setenv("JOBRESCUE_MODE", "server")
    env = selfcheck.practice_env("/tmp/x", False)
    assert "very-secret-value" not in env.values()
    assert env["JOBRESCUE_HOME"] == "/tmp/x" and env["JOBRESCUE_MODE"] == "server" and env["JOBRESCUE_NO_KEYRING"] == "1"
    assert selfcheck.practice_env("/tmp/x", True)["ANTHROPIC_API_KEY"] == "very-secret-value"
    config.set_secret(config.API_KEY_SECRET, "sk-ant-saved")
    assert selfcheck._practice_request("rules").api_key == ""
    assert selfcheck._practice_request("claude").api_key == "sk-ant-saved"
    client = practicerun._claude_factory("sk-ant-saved")()
    assert client._client.api_key == "sk-ant-saved"
    assert os.environ["ANTHROPIC_API_KEY"] == "very-secret-value"
    await client.close()


async def test_child_that_crashes_is_reported(monkeypatch):
    monkeypatch.setattr(selfcheck, "practice_command",
                        lambda: child_printing("raise RuntimeError('no module\\nmore')"))
    with pytest.raises(selfcheck.Failed, match="stopped with code 1"):
        await selfcheck._practice("rules")(ctx())


async def test_child_is_killed_on_timeout(monkeypatch, tmp_path):
    pid = tmp_path / "pid"
    monkeypatch.setattr(selfcheck, "practice_command", lambda: child_printing(
        f"import os, time; open({str(pid)!r}, 'w').write(str(os.getpid())); time.sleep(60)"))
    result = await selfcheck._one(selfcheck.Check("practice-run", "P", 1.5, selfcheck._practice("rules")), ctx())
    assert result.status == "fail" and "No result after" in result.detail
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)
    assert not leftovers(tmp_path)


async def test_child_log_is_passed_on_when_it_failed(monkeypatch, caplog):
    line = practicerun.RESULT_PREFIX + json.dumps({"status": "fail", "detail": "It broke.", "log": ["tool click: refused"]})
    monkeypatch.setattr(selfcheck, "practice_command", lambda: child_printing(f"print('noise'); print({line!r})"))
    assert await selfcheck._practice("rules")(ctx()) == ("fail", "It broke.")
    assert "tool click: refused" in caplog.text


# --- one at a time ---------------------------------------------------------------------


async def test_skipped_while_an_application_is_active():
    fill_user_data()
    repo.update_application(1, status="needs_answer")
    for check in (selfcheck._practice("rules"), selfcheck._browser_launch):
        result = await selfcheck._one(selfcheck.Check("x", "X", 5, check), selfcheck.Context(ONLY_LOCAL, standalone=True))
        assert result.status == "skipped" and "application is running" in result.detail


async def test_holds_the_lock_of_real_applications():
    fill_user_data()
    real = manager_module.ApplyManager(browser_factory=BoardBrowser, model_factory=Sleeper)
    services.set_apply_manager(real)
    async with selfcheck._browser_turn(ctx()):
        application_id = await real.start(1, 1)
        await asyncio.sleep(0.05)
        assert repo.get_application(application_id).status == "queued"
        with db.session() as conn:  # even if the database did not show it
            conn.execute("UPDATE applications SET status = 'cancelled'")
        with pytest.raises(selfcheck.Skip):
            async with selfcheck._browser_turn(ctx()):
                pass
    await real.shutdown()


def test_the_command_is_not_for_people(monkeypatch):
    monkeypatch.delenv("JOBRESCUE_PRACTICE_RUN", raising=False)
    with pytest.raises(SystemExit, match="jobrescue check"):
        practicerun.main()
