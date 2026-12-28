"""Board discovery, the starter-company migration, the push alert and the title options."""

import asyncio
import json
import logging

import httpx
import pytest

from jobrescue import config, db, notify, repo, search
from jobrescue.matching import apply_filters, match_job, parse_years
from jobrescue.models import Company, Filters, FitScore, JobPosting, Profile, Settings, Track
from jobrescue.sources import ADAPTERS, SourceError, base, discover
from jobrescue.sources.base import JobList

run = asyncio.run
VARS = ("NTFY_TOPIC", "NTFY_SERVER", "NTFY_TOKEN", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    async def no_wait(seconds):
        return None

    monkeypatch.setattr(base, "_sleep", no_wait)
    for var in VARS:
        monkeypatch.delenv(var, raising=False)


def posting(external_id, title="Backend Engineer", ats="lever", token="fernway", **kw):
    values = dict(company="Fernway", location="Pune, India", description_text="Build things.", url=f"https://jobs.example/{external_id}")
    return JobPosting(ats=ats, company_token=token, external_id=external_id, title=title, **{**values, **kw})


def add_track():
    with db.session() as conn:
        conn.execute("INSERT INTO tracks (name, title_keywords, created_at) VALUES ('Backend', '[\"backend\"]', ?)", (db.now(),))


def rows():
    return {c.name: c for c in repo.list_companies()}


# --- discovery ----------------------------------------------------------------


def auto(name="Fernway Labs", **settings):
    return repo.upsert_company(Company(name=name, ats="auto", token=discover.slugify(name), config=settings, source="seed"))


def look(handler, budget=None):
    found = []

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            autos = [c for c in repo.list_companies(enabled_only=True) if c.ats == "auto"]
            await discover.run(autos, http, lambda c, p: found.append((c, p)), budget)

    run(go())
    return found


def test_slug_candidates():
    assert discover.slug_candidates("Eternal (Zomato)", ["zomato"]) == ["zomato", "eternal"]
    assert discover.slug_candidates("Pine Labs") == ["pinelabs", "pine-labs", "pine"]


def test_discovery_hit_is_kept_in_the_row():
    auto(slugs=["fernway"], group="G")

    def handler(request):
        if request.url.host == "api.ashbyhq.com" and request.url.path.endswith("/fernway"):
            return httpx.Response(200, json={"jobs": [{"id": "1", "title": "SRE", "jobUrl": "https://jobs.ashbyhq.com/fernway/1"}]})
        return httpx.Response(404)

    ((company, postings),) = look(handler)
    row = rows()["Fernway Labs"]
    assert (row.ats, row.token, row.careers_url) == ("ashby", "fernway", "https://jobs.ashbyhq.com/fernway")
    assert row == company.model_copy(update={"config": row.config}) and postings[0].company_token == "fernway"
    assert row.config["discovered"]["confirmed"] is False and row.config["group"] == "G" and "slugs" not in row.config
    assert look(lambda r: pytest.fail("known boards are not probed")) == []


@pytest.mark.parametrize("board, found", [("Fernway Labs Inc", True), ("Something Else", False)])
def test_greenhouse_hits_are_checked_by_name(board, found):
    auto(slugs=["fernway"])

    def handler(request):
        if request.url.host == "boards-api.greenhouse.io":
            if request.url.path == "/v1/boards/fernway":
                return httpx.Response(200, json={"name": board})
            return httpx.Response(200, json={"jobs": [{"id": 1, "title": "SRE"}]}) if "/fernway/" in request.url.path else httpx.Response(404)
        return httpx.Response(404)

    assert bool(look(handler)) is found
    assert rows()["Fernway Labs"].ats == ("greenhouse" if found else "auto")


def test_misses_give_up_and_switching_on_starts_over():
    company = auto()
    calls = []

    def nothing(request):
        calls.append(str(request.url))
        return httpx.Response(404)

    for sweep in range(3):
        assert rows()["Fernway Labs"].enabled
        look(nothing)
    row = rows()["Fernway Labs"]
    assert not row.enabled and row.last_error.startswith("no public board found")
    before = len(calls)
    look(nothing)
    assert len(calls) == before
    with db.session() as conn:
        conn.execute("UPDATE companies SET enabled = 1 WHERE id = ?", (company.id,))
    look(nothing)
    assert len(calls) > before and rows()["Fernway Labs"].enabled and rows()["Fernway Labs"].config["discovery"]["misses"] == 1


def test_probe_cap_and_carrying_on():
    auto(slugs=["fernway"])
    boards = []

    def handler(request):
        boards.append(request.url.host)
        return httpx.Response(404)

    look(handler, discover.Budget(2))
    assert len(boards) == 3 and rows()["Fernway Labs"].config["discovery"]["next"] == 2
    look(handler, discover.Budget(1))
    assert boards == ["boards-api.greenhouse.io", "api.lever.co", "api.eu.lever.co", "api.ashbyhq.com"]
    assert rows()["Fernway Labs"].config["discovery"].get("misses", 0) == 0


def test_an_outage_is_not_a_miss_and_stops_early():
    for i in range(5):
        auto(f"Company {i}")
    calls = []

    def down(request):
        calls.append(1)
        raise httpx.ConnectError("no route")

    look(down)
    assert len(calls) < 12
    assert all(c.enabled and not c.last_error and not c.config.get("discovery", {}).get("misses") for c in repo.list_companies())


def test_discovered_board_the_user_already_has():
    repo.upsert_company(Company(name="Mine", ats="lever", token="fernway"))
    auto(slugs=["fernway"])

    def handler(request):
        ok = request.url.host == "api.lever.co" and request.url.path.endswith("/fernway")
        return httpx.Response(200, json=[{"id": "1", "text": "SRE"}]) if ok else httpx.Response(404)

    assert look(handler) == [] and set(rows()) == {"Mine"}


def test_sweep_finds_boards_and_leaves_manual_ones_alone(monkeypatch):
    class Board:
        async def list_jobs(self, company, http):
            return [posting("1")] if company.token == "fernway" else []

    class Nothing:
        async def list_jobs(self, company, http):
            raise SourceError("board not found", not_found=True, status=404)

    for ats in discover.SLUG_ATS:
        monkeypatch.setitem(ADAPTERS, ats, Board() if ats == "lever" else Nothing())
    add_track()
    auto(slugs=["fernway"])
    repo.upsert_company(Company(name="Big", ats="manual", token="big", careers_url="https://big.example"))
    status = run(search.SearchRunner().run())
    assert (status.companies_total, status.companies_done, status.jobs_new, status.jobs_matched, status.errors) == (1, 1, 1, 1, [])
    assert rows()["Fernway Labs"].last_job_count == 1 and rows()["Big"].last_error == ""


# --- starter companies in an existing database ----------------------------------


def test_old_starter_list_is_migrated():
    def old(name, ats, token, source="seed", **values):
        repo.upsert_company(Company(name=name, ats=ats, token=token, source=source))
        with db.session() as conn:
            for column, value in values.items():
                conn.execute(f"UPDATE companies SET {column} = ? WHERE ats = ? AND token = ?", (value, ats, token))

    old("Databricks", "greenhouse", "databricks", enabled=0)  # the same board: the switch stays
    old("PhonePe", "greenhouse", "phonepe", enabled=0, last_error="board not found")  # dead board, now a link
    old("Paytm", "lever", "paytm", last_ok_at="2026-12-01T00:00:00Z", last_job_count=4)  # works: stays
    old("Swiggy", "smartrecruiters", "SWIGGY", last_ok_at="2026-12-01T00:00:00Z")  # answers, but empty
    old("Atomicwork", "greenhouse", "atomicwork")  # not in the new list
    old("Razorpay", "ashby", "rzp", source="user")
    search.ensure_seeded()
    companies = repo.list_companies()
    by_name = rows()
    assert len({c.name for c in companies}) == len(companies) == 258 + 2  # + Atomicwork and the practice board
    assert not by_name["Databricks"].enabled and by_name["Databricks"].config["group"]
    assert (by_name["PhonePe"].ats, by_name["PhonePe"].enabled, by_name["PhonePe"].last_error) == ("manual", True, "")
    assert by_name["Paytm"].ats == "lever" and by_name["Swiggy"].ats == "auto" and by_name["Atomicwork"].ats == "greenhouse"
    assert (by_name["Razorpay"].ats, by_name["Razorpay"].token) == ("ashby", "rzp")

    with db.session() as conn:
        conn.execute("DELETE FROM companies WHERE name = 'Stripe'")
    search.ensure_seeded()
    assert rows().keys() == by_name.keys() - {"Stripe"}  # nothing twice, and a removed one stays removed


def test_a_database_without_the_new_columns_is_upgraded(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(db, "MIGRATIONS", [m for m in db.MIGRATIONS if m[:2] not in (("companies", "config"), ("jobs", "notified_at"))])
        with db.session() as conn:
            conn.execute("INSERT INTO companies (name, ats, token) VALUES ('Old', 'lever', 'old')")
    db._initialised.clear()
    assert rows()["Old"].config == {}


# --- storing jobs whose places come from their own page ----------------------------


def test_details_outlast_a_vaguer_listing(monkeypatch):
    class Lazy:
        ats = "workday"
        detail_fields = ("location", "remote", "posted_at")
        seen = []

        async def list_jobs(self, company, http):
            return [posting(i, ats="workday", token="w", location="2 Locations", description_text="", posted_at="2026-12-01T00:00:00Z") for i in "12"]

        async def fill_details(self, p, http):
            self.seen.append(p.raw["config"])
            place = "Pune; Chennai, India" if p.external_id == "1" else "Austin; Denver, United States"
            return p.model_copy(update={"description_text": "Hi", "location": place, "posted_at": "2026-11-30T00:00:00Z"})

    lazy = Lazy()
    monkeypatch.setitem(ADAPTERS, "workday", lazy)
    add_track()
    config.save_filters(Filters(locations=["India"]))
    repo.upsert_company(Company(name="W", ats="workday", token="w", config={"url": "u"}))
    for _ in range(2):
        assert run(search.SearchRunner().run()).jobs_matched == 1
        jobs = {j.external_id: j for j in search._open_jobs()}
        assert jobs["1"].location == "Pune; Chennai, India" and jobs["1"].posted_at == "2026-11-30T00:00:00Z"
        assert "Austin" in jobs["2"].filter_reasons[0]
    assert lazy.seen == [{"url": "u"}] * 2  # each page is read once


def test_details_stop_at_a_board_that_fails(monkeypatch):
    class Broken:
        ats = "workday"
        calls = 0

        async def list_jobs(self, company, http):
            return [posting(str(i), ats="workday", token="w", description_text="") for i in range(30)]

        async def fill_details(self, p, http):
            self.calls += 1
            raise SourceError("no")

    broken = Broken()
    monkeypatch.setitem(ADAPTERS, "workday", broken)
    add_track()
    repo.upsert_company(Company(name="W", ats="workday", token="w"))
    assert run(search.SearchRunner().run()).phase == "done" and broken.calls <= search.MAX_DETAIL_FAILURES + search.MAX_FETCHES


def test_cut_short_listing_closes_only_jobs_long_unseen():
    company = repo.upsert_company(Company(name="F", ats="lever", token="fernway"))
    search._store_listing(company, [posting("1"), posting("2")])
    with db.session() as conn:
        conn.execute("UPDATE jobs SET last_seen_at = '2020-01-01T00:00:00Z' WHERE external_id = '1'")
    short = JobList([posting("3")])
    short.truncated = True
    assert search._store_listing(company, short) == (1, 1)
    assert {j.external_id for j in search._open_jobs()} == {"2", "3"}


def test_add_workday_link(monkeypatch):
    def handler(request):
        assert request.url.path == "/wday/cxs/acme/ext/job/Pune/Backend-Engineer_R-7"
        info = {"title": "Backend Engineer", "jobReqId": "R-7", "location": "Pune", "country": {"descriptor": "India"}, "jobDescription": "Hi"}
        return httpx.Response(200, json={"jobPostingInfo": info})

    async def resolve(host):
        return ["93.184.215.14"]

    monkeypatch.setattr(search, "_resolve", resolve)
    monkeypatch.setattr(search, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    job = run(search.SearchRunner().add_job_url("https://acme.wd5.myworkdayjobs.com/ext/job/Pune/Backend-Engineer_R-7"))
    assert (job.ats, job.external_id, job.location, job.company) == ("workday", "R-7", "Pune, India", "Acme")


# --- title, place and date options ----------------------------------------------


def check(title, track=None, location="Pune, India", **filters):
    return apply_filters(posting("1", title, location=location), Filters(**filters), Profile(), track)


# The watcher's own tables.
KEEP = [
    "Software Engineer II, Backend", "Senior Software Engineer - Platform", "SDE 2 - Infrastructure", "Senior Site Reliability Engineer",
    "DevOps Engineer II", "Sr. Backend Engineer", "Software Development Engineer II", "Software Engineer III", "Lead Software Engineer",
    "Software Engineer, Payments", "Senior Engineer, Distributed Systems", "MTS 2, Backend",
]
DROP = [
    "Software Engineer I", "SDE-1 Backend", "Junior Backend Developer", "Associate Software Engineer", "Senior Frontend Engineer",
    "Android Engineer II", "Senior QA Engineer", "SDET II", "Staff Software Engineer, Platform", "Principal SRE",
    "Engineering Manager, Platform", "Senior Product Manager, Platform", "Software Engineer Intern", "Senior Data Analyst",
    "Senior Solutions Engineer", "Senior Data Scientist", "Senior ASIC Verification Engineer", "Recruiter, Engineering",
]


@pytest.mark.parametrize("title", KEEP)
def test_titles_kept(title):
    assert check(title).passed, check(title).reasons


@pytest.mark.parametrize("title", DROP)
def test_titles_dropped(title):
    result = check(title)
    assert not result.passed and all('"' in r for r in result.reasons)
    everything = dict(allow_staff=True, allow_junior=True, allow_managers=True, allow_other_disciplines=True)
    assert check(title, **everything).passed


def test_title_options():
    assert check("Staff Backend Engineer").reasons == ['staff level or above ("Staff"), and those are switched off']
    assert not check("Software Engineer, Payments", allow_unlevelled=False).passed
    assert check("Senior Backend Engineer", allow_unlevelled=False).passed
    assert not check("Senior Software Engineer", require_role_word=True).passed
    assert check("Senior Backend Engineer", require_role_word=True).passed
    assert check("Staff Backend Engineer", title_include_patterns=[r"\bstaff\b"]).passed
    assert 'excluded pattern "sales\\s?force"' in check("Salesforce Engineer", title_exclude_patterns=[r"sales\s?force"]).reasons[0]
    with pytest.raises(ValueError, match="not a valid pattern"):
        Filters(title_exclude_patterns=["("])


def test_a_role_that_asks_for_a_level_gets_it():
    tracks = [Track(id=1, name="Lead", title_keywords=["staff engineer", "engineering manager"])]
    for title in ("Staff Engineer, Platform", "Engineering Manager"):
        assert match_job(posting("1", title), tracks, Filters(), Profile())[1].passed
    assert not match_job(posting("1", "Principal Engineering Manager"), tracks, Filters(), Profile())[1].passed


@pytest.mark.parametrize(
    "location, passed",
    [("Hosur, TN, IN", True), ("IND-Remote Office", True), ("Pune, MH, IN", True), ("Indianapolis, IN, USA", False), ("Carmel, IN", False),
     ("San Francisco, CA", False), ("3 Locations", True), ("London; Hosur, IN", True)],
)
def test_india(location, passed):
    result = check("SDE 2", location=location, locations=["India"])
    assert result.passed is passed, result
    if location == "3 Locations":
        assert "3 locations" in result.notes[0]


def test_company_config_can_only_tighten_the_filters():
    add_track()
    company = repo.upsert_company(Company(name="F", ats="lever", token="fernway", config={"allow_unlevelled": False, "allow_staff": True}))
    search._store_listing(company, [posting("1"), posting("2", "Backend Engineer II"), posting("3", "Staff Backend Engineer")])
    search.rematch_all()
    assert [j.external_id for j in search._open_jobs("AND j.passed_filters = 1")] == ["2"]


def test_an_edit_is_not_a_posting_date():
    old = posting("1", updated_at="2020-01-01T00:00:00Z")
    assert "last updated" in apply_filters(old, Filters(posted_within_days=7), Profile()).reasons[0]
    fresh = posting("1", updated_at=db.now())
    assert "posting date not listed" in apply_filters(fresh, Filters(posted_within_days=7), Profile()).notes


@pytest.mark.parametrize("text", ["Nice to have: 10+ years of experience in Go", "8+ years of experience preferred", "a 10 year anniversary working here"])
def test_years_that_are_not_required(text):
    assert parse_years(text) == (None, None)


# --- push alerts ------------------------------------------------------------------

TOPIC, TOKEN = "jobs-secret-topic-9", "123456:secret-bot-token"


def capture(monkeypatch, status=200, error=None):
    sent = []

    def handler(request):
        sent.append(request)
        if error:
            raise error
        return httpx.Response(status)

    monkeypatch.setattr(notify, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return sent


def test_notify_channels(monkeypatch):
    sent = capture(monkeypatch)
    assert notify.configured() == [] and run(notify.send("t", "b")) == [] and sent == []
    config.set_secret("ntfy_topic", TOPIC)
    config.set_secret("ntfy_token", "tk")
    config.set_secret("telegram_bot_token", TOKEN)
    assert notify.configured() == ["ntfy"]
    config.set_secret("telegram_chat_id", "42")
    assert run(notify.send("2 new – matches\r\nX: y", "SRE at Zoë", "https://a.example/1")) == ["ntfy", "telegram"]
    ntfy, telegram = sent
    assert str(ntfy.url) == f"https://ntfy.sh/{TOPIC}" and ntfy.content.decode() == "SRE at Zoë"
    assert ntfy.headers["title"] == "2 new matches X: y" and ntfy.headers["click"] == "https://a.example/1"
    assert ntfy.headers["authorization"] == "Bearer tk" and "x" not in ntfy.headers
    assert str(telegram.url) == f"https://api.telegram.org/bot{TOKEN}/sendMessage" and b"chat_id=42" in telegram.content
    monkeypatch.setenv("NTFY_TOPIC", "from-env")
    monkeypatch.setenv("NTFY_SERVER", "https://push.example/")
    run(notify.send("t", "b", "javascript:alert(1)"))
    assert str(sent[2].url) == "https://push.example/from-env" and "click" not in sent[2].headers


@pytest.mark.parametrize("failure", [{}, {"status": 403}, {"error": httpx.ConnectError(f"no route to {TOPIC} {TOKEN}")}])
def test_secrets_never_reach_the_logs(monkeypatch, caplog, failure):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("NTFY_TOPIC", TOPIC)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "4242424")
    sent = capture(monkeypatch, **failure)
    assert len(run(notify.send("t", "b"))) == (0 if failure else 2) and len(sent) == 2
    assert ("push alert" in caplog.text) is bool(failure)
    assert not any(s in caplog.text for s in (TOPIC, TOKEN, "4242424"))


@pytest.fixture
def sweep(monkeypatch):
    board = [posting(str(i), f"Backend Engineer {i}0") for i in range(7)] + [posting("x", "Accountant")]

    class Board:
        async def list_jobs(self, company, http):
            return list(board)

    monkeypatch.setitem(ADAPTERS, "lever", Board())
    repo.upsert_company(Company(name="Fernway", ats="lever", token="fernway"))
    add_track()
    pushes, state = [], {"ok": True}

    async def send(title, body, click_url=None):
        pushes.append((title, body, click_url))
        return ["ntfy"] if state["ok"] else []

    monkeypatch.setattr(notify, "send", send)
    monkeypatch.setenv("NTFY_TOPIC", TOPIC)
    config.save_settings(Settings(notify_new_matches=True, score_with_claude=False))
    return board, pushes, state


def go():
    return run(search.SearchRunner().run())


def test_one_push_per_sweep_and_never_the_same_job_twice(sweep):
    board, pushes, state = sweep
    state["ok"] = False
    go()
    state["ok"] = True
    go()  # a push that failed goes out with the next search
    go()
    assert [p[0] for p in pushes] == ["7 new job matches"] * 2
    assert pushes[1][1].count(" at Fernway (Pune, India)") == 5 and pushes[1][1].endswith("and 2 more") and "Accountant" not in pushes[1][1]
    board.append(posting("new", "Backend Engineer, Ledger"))
    go()
    assert pushes[2:] == [("1 new job match", "Backend Engineer, Ledger at Fernway (Pune, India)", "https://jobs.example/new")]


def test_push_puts_the_best_fit_first(sweep):
    _, pushes, _ = sweep
    company = repo.list_companies()[0]
    search._store_listing(company, [posting("3", "Backend Engineer 30"), posting("4", "Backend Engineer 40")])
    search.rematch_all()
    for job in search._open_jobs():
        search._save_fit(job.id, FitScore(score=90 if job.external_id == "3" else 40, verdict="strong", summary="x"), job.track_id)
    config.save_filters(Filters(min_fit_score=50))
    go()
    assert pushes[0][1].startswith("90% Backend Engineer 30 at") and "Engineer 40" not in pushes[0][1] and pushes[0][0].startswith("6 new")


def test_no_push_while_switched_off_and_no_backlog_later(sweep):
    board, pushes, _ = sweep
    config.save_settings(Settings(score_with_claude=False))
    go()
    config.save_settings(Settings(notify_new_matches=True, score_with_claude=False))
    go()
    assert pushes == []
    board.append(posting("new"))
    go()
    assert len(pushes) == 1


def test_a_failing_alert_does_not_fail_the_search(sweep, monkeypatch):
    async def broken(*args):
        raise RuntimeError(TOPIC)

    monkeypatch.setattr(notify, "send", broken)
    assert go().phase == "done"


def test_push_links_to_the_app_on_a_server(sweep, monkeypatch):
    monkeypatch.setenv("JOBRESCUE_MODE", "server")
    monkeypatch.setenv("JOBRESCUE_PUBLIC_HOST", "rescue.example")
    go()
    assert sweep[1][0][2] == "https://rescue.example/"
