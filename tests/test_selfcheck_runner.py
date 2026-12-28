"""The system check's own checks, runner, API, command line and startup log."""

import asyncio
import json
import logging
import re
import types

import httpx
import pytest

from jobrescue import __main__ as cli
from jobrescue import browserview, config, db, events, llm, logsetup, practicerun, repo, selfcheck, services
from jobrescue.apply import runlog
from jobrescue.models import CheckResult, Company, JobPosting, Profile, SystemCheckOptions, SystemCheckReport
from jobrescue.sources import ADAPTERS, SourceError
from jobrescue.sources.greenhouse import GreenhouseAdapter
from test_core_support import client, manager, rematches, runner  # noqa: F401
from test_selfcheck_support import PRIVATE, BoardBrowser, fake_child, fill_user_data

PASSWORD = "correct-horse-battery-staple-test"
KEY = "sk-ant-api03-FAKEFAKEFAKE"
NOTHING = SystemCheckOptions(include_sources=False, include_browser=False)
CTX = selfcheck.Context(NOTHING)


@pytest.fixture(autouse=True)
def _state(monkeypatch):
    monkeypatch.setattr(selfcheck, "_report", None)
    monkeypatch.setattr(selfcheck, "_task", None)
    monkeypatch.setenv("JOBRESCUE_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.delenv("JOBRESCUE_STARTUP_CHECK", raising=False)


def simple(id="a", result=("ok", "Fine."), wait=0.0, timeout=5.0):
    async def run(_):
        await asyncio.sleep(wait)
        if isinstance(result, BaseException):
            raise result
        return result

    return selfcheck.Check(id, id.title(), timeout, run)


def planned(monkeypatch, *checks):
    monkeypatch.setattr(selfcheck, "plan", lambda options: [[c] for c in checks])


# --- single checks ---------------------------------------------------------------------


def test_data(monkeypatch):
    assert selfcheck._data()[0] == "ok"
    assert not [p for p in config.data_dir().iterdir() if "system-check" in p.name]
    monkeypatch.setattr(selfcheck.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=100 * 1024 * 1024))
    assert selfcheck._data() == ("warn", "Works, but only 100 MB of disk space is free.")
    monkeypatch.setattr(db, "connect", lambda: (_ for _ in ()).throw(OSError("disk I/O error")))
    assert selfcheck._data()[0] == "fail"


def test_data_folder_not_writable(monkeypatch):
    def refuse(**_):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(selfcheck.tempfile, "NamedTemporaryFile", refuse)
    assert selfcheck._data() == ("fail", "The data folder cannot be written to (Permission denied).")


def test_secrets(monkeypatch):
    config.set_secret("mine", "keep")
    assert selfcheck._secrets()[0] == "ok"
    assert config._read_file_secrets() == {"mine": "keep"}
    monkeypatch.setattr(config, "get_secret", lambda name: "other")
    assert selfcheck._secrets()[0] == "fail"
    assert config._read_file_secrets() == {"mine": "keep"}


def test_profile():
    status, detail = selfcheck._profile()
    assert status == "warn" and "first name" in detail and "role with a resume" in detail
    fill_user_data()
    assert selfcheck._profile()[0] == "ok"
    (config.resumes_dir() / "mine.txt").unlink()
    assert "upload it again" in selfcheck._profile()[1]


def test_credential(monkeypatch):
    assert selfcheck._credential()[0] == "warn"
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    status, detail = selfcheck._credential()
    assert status == "ok" and "environment" in detail and KEY not in detail


async def test_claude_call(monkeypatch):
    async def ping():
        return True, "claude-x answered."

    async def structured(**kw):
        return kw["schema"](word="ready", number=7)

    async def broken(**_):
        raise llm.LLMError("Claude rejected the request.", detail="output_format: unknown")

    monkeypatch.setattr(llm, "ping", ping)
    monkeypatch.setattr(llm, "structured", structured)
    status, detail = await selfcheck._claude_call(CTX)
    assert status == "ok" and "few tokens" in detail
    monkeypatch.setattr(llm, "structured", broken)
    status, detail = await selfcheck._claude_call(CTX)
    assert status == "fail" and "Structured" not in detail and "output_format: unknown" in detail


def test_browser_installed(monkeypatch):
    from jobrescue.api import health

    monkeypatch.setattr(health, "playwright_ready", lambda: False)
    assert selfcheck._browser_installed()[0] == "fail"
    monkeypatch.setattr(health, "playwright_ready", lambda: True)
    assert selfcheck._browser_installed()[0] == "ok"


def test_browser_view(monkeypatch, tmp_path):
    state = {"enabled": False, "running": False}
    monkeypatch.setattr(browserview, "status", lambda: state)
    assert selfcheck._browser_view()[0] == "warn"
    state["enabled"] = True
    assert "does not answer" in selfcheck._browser_view()[1]
    state["running"] = True
    assert "no password" in selfcheck._browser_view()[1]
    (tmp_path / "vnc").write_text("abcd1234")
    monkeypatch.setenv("JOBRESCUE_VNC_PASSWORD_FILE", str(tmp_path / "vnc"))
    assert selfcheck._browser_view()[0] == "ok"


@pytest.fixture
def board(monkeypatch):
    from test_selfcheck_practice import _board

    monkeypatch.setattr(selfcheck, "_session", BoardBrowser)
    return practicerun.serve_on_loopback(_board())


async def test_browser_launch_finds_a_missing_field(monkeypatch, board):
    monkeypatch.setattr(BoardBrowser, "hide", "Phone")
    async with board:
        status, detail = await selfcheck._browser_launch(selfcheck.Context(NOTHING, standalone=True))
    assert (status, detail) == ("fail", "The practice form opened, but these fields were not found: Phone.")


async def test_browser_launch_names_the_reason(monkeypatch, board):
    async def start(self):
        try:
            raise RuntimeError("closed\nBrowser logs:\nchrome: error while loading shared libraries: libnss3.so: cannot open\nmore")
        except RuntimeError:
            raise selfcheck.Failed("The browser could not start: closed") from None

    closed = []
    monkeypatch.setattr(BoardBrowser, "start", start)
    monkeypatch.setattr(BoardBrowser, "close", lambda self: closed.append(1) or asyncio.sleep(0))
    with pytest.raises(selfcheck.Failed) as failure:
        await selfcheck._browser_launch(selfcheck.Context(NOTHING, standalone=True))
    assert "libnss3.so" in str(failure.value) and "more" not in str(failure.value) and closed


# --- job boards -----------------------------------------------------------------------------


class FakeAdapter:
    def __init__(self, result):
        self.result = result
        self.asked = []

    async def list_jobs(self, company, http):
        self.asked.append(company.token)
        if isinstance(self.result, Exception):
            raise self.result
        if self.result == "hang":
            await asyncio.sleep(60)
        return self.result


def posting(**fields):
    return JobPosting(ats="lever", company="C", company_token="c", external_id="1", title="T", url="https://x.test/1", **fields)


async def read(monkeypatch, result, timeout=5.0):
    monkeypatch.setitem(ADAPTERS, "lever", FakeAdapter(result))
    return await selfcheck._source_check(Company(name="Acme", ats="lever", token="acme"), timeout)(CTX)


@pytest.mark.parametrize("result, status, words", [
    ([posting(description_text="d", location="Pune"), posting()], "ok", "2 jobs read (1 with a description, 1 with a place)"),
    ([], "warn", "no open jobs"),
    (SourceError("board not found", not_found=True), "warn", "no board with this name"),
    (SourceError("the job board took too long to answer"), "fail", "took too long"),
    (SourceError("could not reach the job board (ConnectError)"), "fail", "could not reach"),
    (RuntimeError("odd"), "fail", "RuntimeError: odd"),
])
async def test_source_outcomes(monkeypatch, result, status, words):
    got = await read(monkeypatch, result)
    assert got[0] == status and words.lower() in got[1].lower() and got[1].startswith("Acme: ")


async def test_source_that_hangs(monkeypatch):
    assert await read(monkeypatch, "hang", timeout=1.1) == ("fail", "Acme: The job board took too long to answer.")


@pytest.mark.parametrize("code, payload, status, words", [
    (200, {"error": 1, "message": "secret page text"}, "fail", "the field 'jobs' is missing; it has: error, message"),
    (200, {"jobs": [{"uid": 1, "name": "x"}]}, "fail", "listed 1 jobs, but none could be read. A job has: uid, name"),
    (403, {}, "fail", "blocked the request (HTTP 403)"),
    (404, {}, "warn", "no board with this name"),
])
async def test_source_shapes_over_http(monkeypatch, code, payload, status, words):
    real = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(code, json=payload))
    monkeypatch.setattr(selfcheck.httpx, "AsyncClient", lambda **kw: real(transport=transport, **kw))
    monkeypatch.setitem(ADAPTERS, "greenhouse", GreenhouseAdapter())
    got = await selfcheck._source_check(Company(name="Acme", ats="greenhouse", token="acme"), 5)(CTX)
    assert got[0] == status and words in got[1] and "secret page text" not in got[1]


@pytest.mark.parametrize("ats, token, config, answer", [
    ("workday", "acme.wd5.myworkdayjobs.com/careers", {"queries": ["one", "two"]},
     {"total": 90, "jobPostings": [{"title": "T", "externalPath": f"/job/P/T_R-{i}"} for i in range(20)]}),
    ("eightfold", "jobs.acme.example", {"domain": "acme.example"}, {"count": 90, "positions": [{"id": i, "name": "T"} for i in range(1, 11)]}),
    ("oracle", "acme.fa.oraclecloud.com/CX_1", {}, {"items": [{"TotalJobsCount": 90, "requisitionList": [{"Id": i, "Title": "T"} for i in range(1, 26)]}]}),
    ("amazon", "amazon", {}, {"hits": 900, "jobs": [{"id_icims": i, "title": "T"} for i in range(1, 101)]}),
    ("smartrecruiters", "acme", {}, {"totalFound": 900, "content": [{"id": str(i), "name": "T"} for i in range(1, 101)]}),
])
async def test_big_systems_are_read_with_one_request(monkeypatch, ats, token, config, answer):
    real, asked = httpx.AsyncClient, []
    transport = httpx.MockTransport(lambda request: asked.append(request) or httpx.Response(200, json=answer))
    monkeypatch.setattr(selfcheck.httpx, "AsyncClient", lambda **kw: real(transport=transport, **kw))
    company = Company(name="Acme", ats=ats, token=token, config=dict(config))
    status, detail = await selfcheck._source_check(company, 5)(CTX)
    assert status == "ok" and "from one page" in detail and len(asked) == 1
    assert company.config == config  # the real search is not cut


async def test_a_big_system_that_is_slow_is_a_warning(monkeypatch):
    monkeypatch.setitem(ADAPTERS, "workday", FakeAdapter("hang"))
    slow = Company(name="Acme", ats="workday", token="a.wd1.myworkdayjobs.com/x")
    late = ("warn", "Acme: Timed out (the full search may still work).")
    assert await selfcheck._source_check(slow, 1.1)(CTX) == late
    check = selfcheck.Check("s", "S", 0.05, selfcheck._source_check(slow, 5), late=late)
    result = await selfcheck._one(check, CTX)
    assert (result.status, result.detail) == late


async def test_source_missing_key():
    watch = selfcheck._Watch("lever")
    watch.status = 200
    assert "'title' is missing" in selfcheck._source_problem(KeyError("title"), watch)[1]


def test_one_company_per_board():
    companies = [
        Company(name="a", ats="lever", token="a"),
        Company(name="b", ats="lever", token="b", last_ok_at="2026-01-01T00:00:00Z"),
        Company(name="c", ats="ashby", token="c", enabled=False),
        Company(name="d", ats="greenhouse", token="d"),
        Company(name="e", ats="auto", token="e"),
        Company(name="f", ats="manual", token="f"),
    ]
    assert [c.token for c in selfcheck.pick_companies(companies)] == ["d", "b"]


async def test_practice_board_is_always_checked():
    checks = selfcheck._source_checks()
    assert [c.id for c in checks] == ["source-demo"]
    assert (await selfcheck._one(checks[0], CTX)).status == "ok"


# --- the runner --------------------------------------------------------------------------------


async def test_one_broken_check_does_not_stop_the_rest(monkeypatch):
    planned(monkeypatch, simple("boom", ValueError("bad\nsecond line")), simple("slow", wait=9, timeout=0.05),
            simple("skip", selfcheck.Skip("Not now.")), simple("last"))
    seen = []
    report = await selfcheck.run(NOTHING, on_result=lambda r: seen.append(r.id))
    assert [(c.id, c.status) for c in report.checks] == [("boom", "fail"), ("slow", "fail"), ("skip", "skipped"), ("last", "ok")]
    assert seen == ["boom", "slow", "skip", "last"]
    assert report.status == "fail" and not report.running and report.finished_at
    assert "second line" not in report.checks[0].detail and "No result after" in report.checks[1].detail


@pytest.mark.parametrize("statuses, overall", [(["ok", "skipped"], "ok"), (["ok", "warn"], "warn"), (["warn", "fail"], "fail")])
async def test_overall_status(monkeypatch, statuses, overall):
    planned(monkeypatch, *(simple(f"c{i}", (s, "")) for i, s in enumerate(statuses)))
    assert (await selfcheck.run(NOTHING)).status == overall


def test_what_is_planned(monkeypatch):
    def ids(**options):
        return [c.id for stage in selfcheck.plan(SystemCheckOptions(**options)) for c in stage]

    assert ids() == ["data", "secrets", "profile", "claude-credential", "browser-installed", "browser-launch", "practice-run"]
    assert "practice-run-claude" not in ids(include_claude=True, include_browser=False)
    monkeypatch.setenv("JOBRESCUE_MODE", "server")
    assert ids(include_claude=True)[-4:] == ["browser-launch", "browser-view", "practice-run", "practice-run-claude"]
    assert "claude-call" in ids(include_claude=True)


async def test_events_and_persistence(monkeypatch):
    planned(monkeypatch, simple("a"), simple("b", ("warn", "Hm.")))
    with events.Subscription() as subscription:
        await selfcheck.run(NOTHING)
        got = [subscription.queue.get_nowait() for _ in range(subscription.queue.qsize())]
    assert got == [("system-check", {"id": "a", "status": "ok"}), ("system-check", {"id": "b", "status": "warn"}),
                   ("system-check", {"status": "done"})]
    stored = selfcheck.latest()  # nothing in memory any more: this is what a restart would see
    assert [c.id for c in stored.checks] == ["a", "b"] and stored.status == "warn" and not stored.interrupted


async def test_a_crash_leaves_a_trace(monkeypatch):
    planned(monkeypatch, simple("a"), simple("b", wait=30))
    task = asyncio.create_task(selfcheck.run(NOTHING))
    await asyncio.sleep(0.05)
    assert selfcheck.latest().current == "B"
    stored = SystemCheckReport.model_validate(db.kv_get(selfcheck.KV_KEY))
    assert stored.running and [c.id for c in stored.checks] == ["a"]  # what a killed process leaves
    monkeypatch.setattr(selfcheck, "_report", None)
    assert selfcheck.latest().interrupted and not selfcheck.latest().running
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert selfcheck.latest().interrupted and selfcheck.latest().finished_at


async def test_an_unwritable_database_still_gives_a_report(monkeypatch):
    planned(monkeypatch, simple("a"))
    monkeypatch.setattr(db, "kv_set", lambda *a: (_ for _ in ()).throw(OSError("full")))
    assert (await selfcheck.run(NOTHING)).status == "ok"


async def test_nothing_private_gets_out(monkeypatch, capsys):
    monkeypatch.setenv("JOBRESCUE_PASSWORD", PASSWORD)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "auth-token-value")
    config.set_secret(config.API_KEY_SECRET, "saved-key-value")
    config.save_profile(Profile(**PRIVATE))
    secrets = [PASSWORD, KEY, "auth-token-value", "saved-key-value", "Zenobia Quillfeather",
               PRIVATE["email"], PRIVATE["phone"], PRIVATE["address_line"]]
    planned(monkeypatch, simple("a", RuntimeError(" ".join(secrets))), simple("b", ("fail", "\x1b[31m" + " ".join(secrets))),
            simple("c", ("ok", "x" * 1000)))
    await selfcheck.startup_check(0)
    text = json.dumps(selfcheck.latest().model_dump()) + capsys.readouterr().out
    for secret in secrets:
        assert secret not in text
    assert "\x1b" not in text and "\\u001b" not in text
    assert max(len(c.detail) for c in selfcheck.latest().checks) <= selfcheck.MAX_DETAIL


async def test_real_checks_leave_no_private_values(monkeypatch):
    fill_user_data()
    monkeypatch.setenv("JOBRESCUE_PASSWORD", PASSWORD)
    text = (await selfcheck.run(SystemCheckOptions(include_browser=False))).model_dump_json()
    for value in (*PRIVATE.values(), PASSWORD, "My own resume"):
        assert value not in text


# --- API ----------------------------------------------------------------------------------------


def test_api(client, monkeypatch):  # noqa: F811
    empty = client.get("/api/system-check").json()
    assert empty["started_at"] == "" and empty["checks"] == [] and not empty["running"]
    asked = []
    release = asyncio.Event()

    async def hold(_):
        await release.wait()
        return "ok", "Fine."

    def plan(options):
        asked.append(options)
        return [[selfcheck.Check("a", "A", 30, hold)]]

    monkeypatch.setattr(selfcheck, "plan", plan)
    first = client.post("/api/system-check", json={"include_sources": False})
    assert first.status_code == 200 and first.json()["running"] and first.json()["current"] == "A"
    assert asked[0] == SystemCheckOptions(include_sources=False)
    second = client.post("/api/system-check", json={})
    assert second.status_code == 409 and "already running" in second.json()["detail"]
    client.portal.call(release.set)
    for _ in range(200):
        report = client.get("/api/system-check").json()
        if not report["running"]:
            break
    assert report["status"] == "ok" and report["checks"][0]["detail"] == "Fine."
    assert client.post("/api/system-check", headers={"X-JobRescue": "0"}).status_code == 403


# --- command line -----------------------------------------------------------------------------------


@pytest.mark.parametrize("statuses, code", [(["ok", "warn", "skipped"], 0), (["ok", "fail"], 1)])
def test_cli_exit_code_and_output(monkeypatch, capsys, statuses, code):
    asked = []
    checks = [simple(f"c{i}", (s, f"About {s}.")) for i, s in enumerate(statuses)]
    monkeypatch.setattr(selfcheck, "plan", lambda options: asked.append(options) or [[c] for c in checks])
    with pytest.raises(SystemExit) as stop:
        cli.main(["check", "--no-sources", "--no-browser", "--claude"])
    assert stop.value.code == code
    assert asked == [SystemCheckOptions(include_sources=False, include_browser=False, include_claude=True)]
    out = capsys.readouterr().out
    assert re.search(r"^  ok       C0 \(0\.\d s\)$", out, re.M)
    assert "About ok." not in out  # details only for the others
    for status in statuses[1:]:
        assert f"About {status}." in out
    assert out.rstrip().endswith("1 ok, 1 failed" if code else "1 ok, 1 warning, 1 skipped")


async def test_terminal_run_uses_the_real_app_and_leaves_a_running_one_alone(monkeypatch, capsys):
    """The whole check with only the browser and the network replaced; an application that
    another process is running must not be marked as interrupted."""
    fill_user_data()
    for name in ADAPTERS:
        if name != "demo":
            monkeypatch.setitem(ADAPTERS, name, FakeAdapter([posting()]))
    monkeypatch.setattr(selfcheck, "_session", BoardBrowser)
    monkeypatch.setattr(selfcheck, "practice_command", fake_child)
    monkeypatch.setattr(selfcheck, "_browser_installed", lambda: ("ok", "Yes."))
    assert await selfcheck.run_in_terminal(SystemCheckOptions()) == 0, capsys.readouterr().out
    by_id = {c.id: c for c in selfcheck.latest().checks}
    assert by_id["practice-run"].status == by_id["browser-launch"].status == by_id["source-greenhouse"].status == "ok"

    repo.update_application(1, status="needs_answer", finished_at="")
    assert await selfcheck.run_in_terminal(SystemCheckOptions(include_sources=False)) == 0
    assert repo.get_application(1).status == "needs_answer"
    assert services._apply_manager is None
    assert "skipped  Practice application" in capsys.readouterr().out


# --- after a server start -------------------------------------------------------------------------------


async def test_startup_log_format(monkeypatch, capsys):
    asked = []
    checks = [simple("a"), simple("b", ("fail", "Broken.\nPage text")), simple("c", ("warn", "Hm.")), simple("d", ("skipped", "No."))]
    monkeypatch.setattr(selfcheck, "plan", lambda options: asked.append(options) or [[c] for c in checks])
    await selfcheck.startup_check(0)
    assert capsys.readouterr().out.splitlines() == [
        "SYSTEMCHECK ok a: Fine.", "SYSTEMCHECK fail b: Broken.", "SYSTEMCHECK warn c: Hm.", "SYSTEMCHECK skipped d: No.",
        "SYSTEMCHECK DONE ok=1 warn=1 fail=1 skipped=1",
    ]  # fmt: skip
    assert asked == [SystemCheckOptions(include_sources=True, include_browser=True, include_claude=False)]


async def test_startup_leaves_the_browser_out_after_a_crash(monkeypatch, capsys):
    asked = []
    monkeypatch.setattr(selfcheck, "plan", lambda options: asked.append(options.include_browser) or [[simple("a")]])
    db.kv_set(selfcheck.KV_KEY, SystemCheckReport(running=True, started_at="x", current="Browser opens a page").model_dump())
    await selfcheck.startup_check(0)
    assert 'SYSTEMCHECK warn previous-check: The app stopped during "Browser opens a page"' in capsys.readouterr().out
    await selfcheck.startup_check(0)
    assert asked == [False, True]


@pytest.mark.parametrize("value, runs", [("1", 1), ("0", 0), (None, 0)])
def test_startup_hook(monkeypatch, runner, manager, rematches, value, runs):  # noqa: F811
    from test_core_support import make_client

    monkeypatch.setenv("JOBRESCUE_TESTING", "1")
    if value is not None:
        monkeypatch.setenv("JOBRESCUE_STARTUP_CHECK", value)
    started = []

    async def fake():
        started.append(1)

    monkeypatch.setattr(selfcheck, "startup_check", fake)
    with make_client() as http:
        http.get("/api/health")
    assert len(started) == runs


# --- the host's log -----------------------------------------------------------------------------------------


@pytest.fixture
def stdout_log(capsys):
    """Call attach_stdout() in the test itself: pytest swaps sys.stdout between setup and test."""
    yield capsys
    logsetup.detach_stdout()
    runlog.detach()


def test_run_lines_reach_stdout_once_and_redacted(stdout_log):
    message = 'the page said: private words\n  File "private" too\nmore words'
    logsetup.attach_stdout()
    logsetup.attach_stdout()  # twice changes nothing
    runlog.info(3, f"tool click: ok {KEY}")
    logging.getLogger("jobrescue.x").info("hello")
    logging.getLogger("jobrescue.x").debug("quiet")
    try:
        raise ValueError(message)
    except ValueError as exc:
        runlog.unexpected(3, exc, lambda text: text)
        logging.getLogger("jobrescue.x").exception("broke")
    out = stdout_log.readouterr().out
    assert out.count("application 3: tool click: ok •••") == 1 and out.count("hello") == 1 and "quiet" not in out
    assert "ValueError" in out and "test_selfcheck_runner.py" in out
    assert "private" not in out and "more words" not in out and KEY not in out
    assert "tool click" in runlog.log_path().read_text("utf-8")


def test_local_mode_logging_is_unchanged(capsys):
    runlog.info(3, "tool click: ok")
    logging.getLogger("jobrescue.x").info("hello")
    runlog.detach()
    assert capsys.readouterr().out == ""
    assert logging.getLogger("jobrescue").propagate and logging.getLogger("jobrescue").level == logging.NOTSET


async def test_search_summary(stdout_log):
    logsetup.attach_stdout()
    for token in ("good", "bad", "off"):
        repo.upsert_company(Company(name=token, ats="lever", token=token, enabled=token != "off"))
    task = asyncio.create_task(logsetup.follow_searches())
    await asyncio.sleep(0)
    status = {"running": True, "started_at": "2026-01-01T00:00:00Z", "phase": "fetching"}
    events.publish("search", status)
    await asyncio.sleep(0.05)
    with db.session() as conn:
        conn.execute("UPDATE companies SET last_ok_at = '2026-01-01T00:00:05Z', last_job_count = 12 WHERE token = 'good'")
        conn.execute("UPDATE companies SET last_error = 'board not found\nmore', enabled = 0 WHERE token = 'bad'")
    events.publish("search", {**status, "running": False, "phase": "done", "companies_total": 2, "jobs_seen": 12})
    await asyncio.sleep(0.2)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    out = stdout_log.readouterr().out
    assert "search: lever/good: 12 jobs" in out
    assert "search: lever/bad: error: board not found (switched off)" in out and "more" not in out
    assert "lever/off" not in out and "search: done, 2 companies, 12 jobs seen" in out


def test_result_line_words():
    assert set(selfcheck.WORDS) == {"ok", "warn", "fail", "skipped"}
    assert selfcheck.result_line(CheckResult(id="x", title="X", status="fail", seconds=1.24)) == "  FAILED   X (1.2 s)"
