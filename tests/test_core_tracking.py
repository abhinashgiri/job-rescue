"""Tracker, duplicate guard, batch apply, costs, token budget, notifications settings."""

import csv
import io
import sqlite3
import sys
import time
import types
from datetime import date, datetime, timedelta, timezone

import pytest

from jobrescue import autopilot, config, db, llm, pricing, repo, scoring, tracker
from jobrescue.models import FitScore, Profile, Settings
from test_core_support import FAKE_KEY, add_job, client, manager, rematches, runner  # noqa: F401


@pytest.fixture
def track_id(client):
    config.set_secret(config.API_KEY_SECRET, FAKE_KEY)
    track = client.post("/api/tracks", json={"name": "Backend"}).json()["id"]
    client.post(f"/api/tracks/{track}/resume", files={"file": ("cv.txt", b"Asha Rao")})
    return track


def submitted(job, **fields):
    app = repo.create_application(job, None, "review", False)
    repo.update_application(app.id, status="submitted", finished_at=db.now(), **fields)
    return app.id


# --- tracking -----------------------------------------------------------------


def test_stage_starts_at_submission_and_moves(client):
    app = repo.create_application(add_job(), None, "review", False)
    url = f"/api/applications/{app.id}/tracking"
    assert app.stage == "" and app.model == "claude-opus-5-6"
    assert client.put(url, json={"stage": "interview"}).status_code == 409
    r = client.put(url, json={"notes": " Referred by a friend ", "stage": ""})
    assert r.status_code == 200 and r.json()["notes"] == "Referred by a friend" and r.json()["stage"] == ""

    done = repo.update_application(app.id, status="submitted")
    assert done.stage == "applied" and done.stage_updated_at
    r = client.put(url, json={"stage": "interview", "next_step": "Call on Friday", "follow_up_on": "2027-01-08"}).json()
    assert (r["stage"], r["next_step"], r["follow_up_on"], r["notes"]) == (
        "interview", "Call on Friday", "2027-01-08", "Referred by a friend")  # fmt: skip
    assert r["events"][-1]["message"] == "You set the stage to Interview."
    assert repo.update_application(app.id, status="submitted").stage == "interview"  # not reset

    for bad in ({"stage": "hired"}, {"stage": ""}, {"follow_up_on": "8 Jan"}, {"follow_up_on": "2027-02-30"}, {"notes": None}):
        assert client.put(url, json=bad).status_code == 422, bad
    assert client.put(url, json={"follow_up_on": ""}).json()["follow_up_on"] == ""
    assert client.put("/api/applications/99/tracking", json={"notes": "x"}).status_code == 404


def test_filters(client):
    a = submitted(add_job(title="SRE", company="Beta"), notes="100% remote")
    b = submitted(add_job(title="Go Engineer"), stage="offer")
    c = repo.create_application(add_job(title="Data Engineer"), None, "review", True).id
    with db.session() as conn:  # submitted before stages existed
        conn.execute("UPDATE applications SET stage = '' WHERE id = ?", (a,))

    def ids(**params):
        r = client.get("/api/applications", params=params)
        assert r.status_code == 200, r.text
        return [x["id"] for x in r.json()]

    assert ids() == [c, b, a] and ids(stage="", status="", q="") == [c, b, a]
    assert ids(stage="applied") == [a] and ids(stage="offer") == [b]
    assert ids(status="submitted") == [b, a] and ids(status="queued") == [c]
    assert ids(q="beta") == [a] and ids(q="100%") == [a] and ids(q="_") == [] and ids(q="engineer") == [c, b]
    assert ids(q="engineer", status="submitted") == [b]
    for bad in ({"stage": "x"}, {"status": "x"}):
        assert client.get("/api/applications", params=bad).status_code == 422


def test_csv(client, track_id):
    job = add_job(title='=HYPERLINK("https://evil.example","x")', company="Acme, Inc", location="Pune", track_id=track_id)
    app = repo.create_application(job, track_id, "review", False).id
    repo.update_application(app, status="submitted", finished_at=db.now(), input_tokens=10, cache_read_tokens=5,
                            output_tokens=2, notes='Said "yes"\nthen ₹40 LPA', next_step="-1", follow_up_on="2027-01-08")  # fmt: skip
    repo.create_application(add_job(title=" @SUM(A1)", company="+Plus"), None, "review", True)
    r = client.get("/api/applications/export.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"].startswith("attachment;")
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[1] == {
        "Job title": "'=HYPERLINK(\"https://evil.example\",\"x\")", "Company": "Acme, Inc", "Location": "Pune",
        "Job URL": "http://127.0.0.1:8787/demo/jobs/x", "Status": "submitted", "Stage": "applied",
        "Applied date": date.today().isoformat(), "Role": "Backend", "Notes": 'Said "yes"\nthen ₹40 LPA',
        "Next step": "'-1", "Follow-up date": "2027-01-08", "Tokens": "17",
    }  # fmt: skip
    assert rows[0]["Job title"] == "' @SUM(A1)" and rows[0]["Company"] == "'+Plus" and rows[0]["Applied date"] == ""


def test_manual_record(client, manager):
    job = add_job()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    r = client.post("/api/applications/manual", json={"job_id": job, "applied_on": yesterday, "notes": "By email"})
    body = r.json()
    assert r.status_code == 200 and (body["status"], body["stage"], body["notes"]) == ("submitted", "applied", "By email")
    assert tracker.local_date(body["started_at"]) == yesterday and tracker.local_date(body["finished_at"]) == yesterday
    assert "by hand" in body["events"][0]["message"] and body["model"] == "" and body["dry_run"] is False
    assert manager.calls == []
    assert client.post("/api/applications/manual", json={"job_id": job}).status_code == 409
    other = add_job()
    for bad, status in (("2999-01-01", 422), ("yesterday", 422)):
        assert client.post("/api/applications/manual", json={"job_id": other, "applied_on": bad}).status_code == status
    assert client.post("/api/applications/manual", json={"job_id": 99}).status_code == 404
    today = client.post("/api/applications/manual", json={"job_id": other}).json()
    assert tracker.local_date(today["started_at"]) == date.today().isoformat()


def test_an_old_database_gains_the_columns():
    old = sqlite3.connect(config.db_path())
    old.executescript(db.SCHEMA)
    ts = db.now()
    old.execute("INSERT INTO jobs (ats, company, company_token, external_id, title, url, first_seen_at, last_seen_at) "
                "VALUES ('demo','A','a','1','T','u',?,?)", (ts, ts))  # fmt: skip
    old.execute("INSERT INTO applications (job_id, status, started_at, updated_at) VALUES (1,'submitted',?,?)", (ts, ts))
    old.commit()
    old.close()
    app = repo.get_application(1)
    assert app.stage == "applied" and app.model == "" and app.cache_read_tokens == 0 and app.estimated_cost is None


# --- duplicates ---------------------------------------------------------------


def test_titles_and_companies():
    same = tracker.normalise_title
    assert same("Sr. Backend Engineer") == same("  senior BACKEND-engineer ")
    assert same("C++ Developer") != same("C# Developer") and same("Engineer I") != same("Engineer II")


def test_duplicate_guard(client, manager, track_id):
    first = add_job(track_id=track_id, title="Sr. Backend Engineer", company="Acme", location="Pune")
    twin = add_job(track_id=track_id, title="Senior Backend Engineer", company="ACME", company_token="x", ats="other")
    other = add_job(track_id=track_id, title="Senior Backend Engineer", company="Beta", company_token="beta")
    url = f"/api/jobs/{first}/apply"
    # a dry run or a failure is no duplicate
    repo.update_application(client.post(url).json()["id"], status="filled_not_submitted")
    assert client.get(f"/api/jobs/{first}").json()["duplicate_warning"] == ""
    repo.update_application(client.post(url).json()["id"], status="submitted", finished_at=db.now())
    n = len(manager.calls)
    r = client.post(url)
    assert r.status_code == 409 and r.json()["detail"].startswith("You already applied for this job on ")
    r = client.post(f"/api/jobs/{twin}/apply")
    assert r.status_code == 409 and "the same title at ACME (Pune)" in r.json()["detail"]
    assert client.get(f"/api/jobs/{twin}").json()["duplicate_warning"] == r.json()["detail"]
    assert len(manager.calls) == n
    assert client.post(f"/api/jobs/{other}/apply").status_code == 200
    assert client.post(url, json={"again": True}).status_code == 200
    assert client.post(url, json={"again": True}).status_code == 409  # still one at a time


def test_pasted_links_with_the_same_host_are_not_one_company(track_id):
    a = add_job(ats="other", company="Acme", company_token="jobs.example")
    b = add_job(ats="other", company="Beta", company_token="jobs.example")
    submitted(a)
    assert tracker.find_duplicate(repo.get_job(b)) is None and tracker.find_duplicate(repo.get_job(a)) is not None


# --- batch --------------------------------------------------------------------


def test_batch_with_mixed_outcomes(client, manager, track_id):
    good = add_job(title="A", track_id=track_id)
    twin = add_job(title="a", track_id=track_id, location="Pune")
    no_role = add_job(title="B")
    done = add_job(title="C", track_id=track_id)
    submitted(done)
    active = add_job(title="D", track_id=track_id)
    repo.create_application(active, track_id, "review", True)
    last = add_job(title="E", track_id=track_id)
    r = client.post("/api/jobs/apply-batch",
                    json={"job_ids": [good, good, twin, no_role, done, active, 999, last], "mode": "review"})  # fmt: skip
    assert r.status_code == 200, r.text
    assert [repo.get_application(i).job_id for i in r.json()["queued"]] == [good, last]
    reasons = {s["job_id"]: s["reason"] for s in r.json()["skipped"]}
    assert list(reasons) == [twin, no_role, done, active, 999]
    assert "same title" in reasons[twin] and "resume" in reasons[no_role] and "already applied" in reasons[done]
    assert "in progress" in reasons[active] and reasons[999] == "Job not found."
    assert manager.calls == [("start", good, track_id, "review"), ("start", last, track_id, "review")]


def test_batch_limits(client, track_id):
    for ids in ([], list(range(1, 52))):
        assert client.post("/api/jobs/apply-batch", json={"job_ids": ids}).status_code == 422
    config.delete_secret(config.API_KEY_SECRET)
    assert client.post("/api/jobs/apply-batch", json={"job_ids": [add_job()]}).status_code == 400


# --- costs and the budget -----------------------------------------------------


def test_pricing():
    million = 1_000_000
    for model, (fresh, cached, out) in {
        "claude-opus-5-6": (4, 0.2, 20), "claude-fable-5-2": (8, 0.2, 40),
        "claude-sonnet-5-6": (2, 0.1, 10), "claude-haiku-5-5": (0.1, 0.01, 0.5),
    }.items():  # fmt: skip
        assert pricing.estimate(model, million, 0, 0) == pytest.approx(fresh)
        assert pricing.estimate(model, 0, million, 0) == pytest.approx(cached)
        assert pricing.estimate(model, 0, 0, million) == pytest.approx(out)
    assert pricing.estimate("claude-opus-5-6", 100_000, 2_000_000, 10_000) == pytest.approx(1.0)
    assert pricing.estimate("some-other-model", 1, 1, 1) is None and pricing.estimate("", 0, 0, 0) is None


def test_cost_on_applications_uses_the_model_at_creation(client):
    config.save_settings(Settings(model="claude-sonnet-5-6"))
    app = repo.create_application(add_job(), None, "review", True).id
    config.save_settings(Settings(model="mystery"))
    repo.update_application(app, input_tokens=500_000, cache_read_tokens=1_000_000, output_tokens=10_000)
    body = client.get(f"/api/applications/{app}").json()
    assert body["model"] == "claude-sonnet-5-6" and body["estimated_cost"] == pytest.approx(1.2)
    unknown = repo.create_application(add_job(), None, "review", True)
    assert unknown.model == "mystery" and unknown.estimated_cost is None


def test_daily_budget(client, manager, track_id):
    assert client.put("/api/settings", json={"daily_token_budget": -1}).status_code == 422
    client.put("/api/settings", json={"daily_token_budget": 1000})
    old = repo.create_application(add_job(title="Old"), None, "review", True).id
    repo.update_application(old, input_tokens=9999)
    midnight = datetime.combine(date.today(), datetime.min.time())
    with db.session() as conn:
        conn.execute("UPDATE applications SET started_at = ? WHERE id = ?", (tracker._utc(midnight - timedelta(seconds=1)), old))
    job = add_job(title="New", track_id=track_id)
    running = client.post(f"/api/jobs/{job}/apply").json()["id"]
    repo.update_application(running, status="running", input_tokens=300, cache_read_tokens=600, output_tokens=100)
    other = add_job(title="Other", track_id=track_id)
    for path, body in ((f"{other}/apply", {}), ("apply-batch", {"job_ids": [other]})):
        r = client.post(f"/api/jobs/{path}", json=body)
        assert r.status_code == 409 and "1,000 of 1,000 tokens" in r.json()["detail"]
    assert repo.get_application(running).status == "running" and [c[0] for c in manager.calls] == ["start"]
    client.put("/api/settings", json={"daily_token_budget": 1001})
    assert client.post(f"/api/jobs/{other}/apply").status_code == 200


def test_scoring_model_reaches_the_call(client, track_id, monkeypatch):
    seen = []

    async def structured(*, schema, model_override=None, **_):
        seen.append(model_override)
        return Profile(first_name="Asha") if schema is Profile else FitScore(score=70, verdict="good", summary="s")

    monkeypatch.setattr(llm, "structured", structured)
    job, track = repo.get_job(add_job()), repo.get_track(track_id)
    for value, expected in (("", None), (" claude-haiku-5-5 ", "claude-haiku-5-5")):
        client.put("/api/settings", json={"scoring_model": value})
        client.portal.call(scoring.score_fit, job, track, Profile())
        assert client.post("/api/profile/from-resume", json={"track_id": track_id}).status_code == 200
        assert seen == [expected, expected]
        seen.clear()


def test_structured_sends_the_override(client, monkeypatch):
    models = []

    async def parse(**kwargs):
        models.append(kwargs["model"])
        return types.SimpleNamespace(stop_reason="end_turn", parsed_output=Profile())

    fake = types.SimpleNamespace(beta=types.SimpleNamespace(messages=types.SimpleNamespace(parse=parse)))
    monkeypatch.setattr(llm, "client", lambda: fake)

    async def call(**kwargs):
        await llm.structured(system="s", user="u", schema=Profile, **kwargs)

    client.portal.call(call)
    client.portal.call(lambda: call(model_override="claude-haiku-5-5"))
    assert models == ["claude-opus-5-6", "claude-haiku-5-5"]


# --- notifications ------------------------------------------------------------

VALUES = {"ntfy_topic": "asha-example-topic", "telegram_bot_token": "123:example-only", "telegram_chat_id": "-100200"}


def test_notifications_are_write_only(client, monkeypatch):
    for name in (*VALUES, "ntfy_token"):
        monkeypatch.delenv(name.upper(), raising=False)
    empty = {"configured": [], "saved": [], "notify_new_matches": False}
    assert client.get("/api/notifications").json() == empty
    r = client.put("/api/notifications", json={"telegram_bot_token": VALUES["telegram_bot_token"]})
    assert r.json()["configured"] == [] and r.json()["saved"] == ["telegram_bot_token"]
    bodies = [r, client.put("/api/notifications", json=VALUES), client.get("/api/notifications"),
              client.put("/api/notifications", json={"ntfy_token": "secret with spaces"}), client.get("/api/settings")]  # fmt: skip
    assert bodies[1].json()["configured"] == ["ntfy", "telegram"] and bodies[3].status_code == 422
    for response in bodies:
        assert not any(v in response.text for v in (*VALUES.values(), "secret with spaces"))
    assert config.get_secret("ntfy_topic") == VALUES["ntfy_topic"]
    r = client.put("/api/notifications", json={"ntfy_topic": ""})
    assert r.json()["configured"] == ["telegram"] and config.get_secret("ntfy_topic") is None
    client.put("/api/settings", json={"notify_new_matches": True})
    assert client.get("/api/notifications").json()["notify_new_matches"] is True


def test_notifications_test_push(client, monkeypatch):
    from jobrescue import notify

    calls = []
    answers = [["ntfy"], [], ["ntfy"], RuntimeError("https://api.example/bot123:example-only/sendMessage failed")]

    async def send(title, body, click_url=None):  # the signature of notify.send
        calls.append(title)
        answer = answers[len(calls) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(notify, "send", send)
    url = "/api/notifications/test"
    assert client.post(url).status_code == 409 and not calls  # nothing set up
    client.put("/api/notifications", json={"ntfy_topic": "asha-example-topic"})
    assert client.post(url).json() == {"ok": True, "delivered": ["ntfy"]}
    r = client.post(url)  # nothing was delivered
    assert r.status_code == 502 and "could not be sent through ntfy" in r.json()["detail"]
    client.put("/api/notifications", json=VALUES)
    r = client.post(url)
    assert r.status_code == 502 and "through Telegram" in r.json()["detail"] and "other one arrived" in r.json()["detail"]
    r = client.post(url)
    assert r.status_code == 502 and "example-only" not in r.text


def test_notifications_from_the_environment(client, monkeypatch):
    monkeypatch.setenv("NTFY_TOPIC", "asha-example-topic")
    r = client.get("/api/notifications")
    assert r.json() == {"configured": ["ntfy"], "saved": [], "notify_new_matches": False}
    assert "asha-example-topic" not in r.text


@pytest.fixture
def time_zone(monkeypatch):
    def use(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield use
    monkeypatch.undo()
    time.tzset()


def test_today_starts_at_midnight_in_the_zone_of_tz(time_zone):
    now = datetime(2026, 12, 28, 19, 0, tzinfo=timezone.utc)  # 00:30 on the 29th in India
    for name, expected in (("UTC", "2026-12-28T00:00:00Z"), ("Asia/Kolkata", "2026-12-28T18:30:00Z"),
                           ("America/New_York", "2026-12-28T05:00:00Z")):
        time_zone(name)
        assert tracker.start_of_today(now) == expected
    summer = datetime(2026, 7, 1, 12, tzinfo=timezone.utc)
    assert tracker.start_of_today(summer) == "2026-07-01T04:00:00Z"  # New York, daylight saving


def test_daily_limit_and_budget_share_one_today(monkeypatch):
    monkeypatch.setattr(tracker, "start_of_today", lambda: "2026-12-28T18:30:00Z")
    for started, tokens in (("2026-12-28T18:29:59Z", 5), ("2026-12-28T18:30:00Z", 70)):
        app = repo.create_application(add_job(title=started), None, "review", True, origin="autopilot").id
        repo.update_application(app, input_tokens=tokens)
        with db.session() as conn:
            conn.execute("UPDATE applications SET started_at = ? WHERE id = ?", (started, app))
    assert (autopilot.started_today(), tracker.tokens_today()) == (1, 70)
