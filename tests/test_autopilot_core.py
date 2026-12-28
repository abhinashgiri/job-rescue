"""What autopilot picks, when it does nothing and why, and the pre-flight list."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from jobrescue import autopilot, config, db, repo, search, services
from jobrescue.models import Company, FitScore, Profile, SearchStatus


class StubManager:
    def __init__(self):
        self.started = []

    async def start(self, job_id, track_id=None, mode=None, origin="user"):
        settings = config.get_settings()
        self.started.append(job_id)
        return repo.create_application(job_id, track_id, mode or settings.apply_mode, settings.dry_run, origin=origin).id


class StubRunner:
    def __init__(self):
        self.runs = 0

    def status(self):
        return SearchStatus()

    async def run(self):
        self.runs += 1


@pytest.fixture
def manager():
    services.set_apply_manager(stub := StubManager())
    services.set_search_runner(None)
    yield stub
    services.set_apply_manager(None)
    services.set_search_runner(None)


def settings(**changes):
    return config.save_settings(config.get_settings().model_copy(update=changes))


@pytest.fixture
def ready(manager):
    """Everything in place, and autopilot on."""
    config.save_profile(Profile(first_name="Asha", email="asha.rao@example.com"))
    config.set_secret(config.API_KEY_SECRET, "sk-test-not-a-real-key")
    settings(autopilot_enabled=True, dry_run=False)
    resume = config.resumes_dir() / "r.pdf"
    resume.write_bytes(b"x")
    with db.session() as conn:
        conn.execute("INSERT INTO tracks (id, name, resume_path, created_at) VALUES (1, 'Backend', ?, ?)", (str(resume), db.now()))
        conn.execute("INSERT INTO tracks (id, name, created_at) VALUES (2, 'No resume', ?)", (db.now(),))
    return manager


_count = iter(range(1, 10_000))


def job(score, *, title=None, company=None, ats="lever", track=1, **columns):
    n = next(_count)
    fit = db.dumps(FitScore(score=score, verdict="good", summary="x").model_dump()) if score is not None else None
    row = {
        "ats": ats, "company": company or f"Company {n}", "company_token": company or f"c{n}", "external_id": str(n),
        "title": title or "Backend Engineer", "url": f"https://jobs.lever.co/c{n}/1", "first_seen_at": db.now(),
        "last_seen_at": db.now(), "track_id": track, "fit_track_id": track, "passed_filters": 1, "fit": fit, **columns,
    }  # fmt: skip
    with db.session() as conn:
        return conn.execute(
            f"INSERT INTO jobs ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values())
        ).lastrowid


async def picked(manager):
    manager.started.clear()
    await autopilot.after_search()
    return list(manager.started)


async def test_best_fit_first_above_the_threshold_with_a_resume(ready):
    low, good, best, edge = job(74), job(80), job(95), job(75)
    job(None), job(99, track=2), job(99, track=None), job(99, passed_filters=0), job(99, user_state="hidden")
    job(99, closed_at=db.now()), job(99, fit_track_id=2)
    assert await picked(ready) == [best, good, edge]
    apps = repo.list_applications()
    assert {a.origin for a in apps} == {"autopilot"} and {a.mode for a in apps} == {"review"}
    assert low not in ready.started
    assert await picked(ready) == []  # each job once
    settings(autopilot_min_fit=74)
    assert await picked(ready) == [low]


async def test_the_daily_limit_counts_only_its_own_and_only_today(ready):
    settings(autopilot_max_per_day=2)
    by_hand, yesterday = job(50), job(50)
    repo.create_application(by_hand, 1, "review", False)
    old = repo.create_application(yesterday, 1, "review", False, origin="autopilot").id
    with db.session() as conn:
        past = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute("UPDATE applications SET started_at = ? WHERE id = ?", (past, old))
    jobs = [job(90 - n) for n in range(4)]
    assert await picked(ready) == jobs[:2] and autopilot.started_today() == 2
    assert await picked(ready) == []
    for app in repo.list_applications():
        repo.update_application(app.id, status="submitted")
    status = autopilot.status()
    assert status.state == "blocked" and "daily limit is reached" in status.reason.lower() and status.started_today == 2


async def test_duplicates_and_jobs_tried_before_are_left_alone(ready):
    a = job(90, title="Sr. Backend Engineer", company="Acme")
    b = job(89, title="Senior Backend Engineer", company="acme")  # same title, same company
    assert await picked(ready) == [a]
    assert await picked(ready) == [] and "already in progress" in autopilot.status().last_result
    assert b not in ready.started
    for status in ("failed", "cancelled", "filled_not_submitted", "submitted"):
        tried = job(90)
        repo.update_application(repo.create_application(tried, 1, "review", False).id, status=status, finished_at=db.now())
    assert await picked(ready) == []


async def test_what_the_app_itself_cut_short_is_tried_again(ready):
    cut, waiting = job(90), job(88)
    app = repo.create_application(cut, 1, "review", False).id
    repo.update_application(app, status="failed", finished_at=db.now())
    repo.add_event(app, "note", "closed", data={"retry": True})
    repo.create_application(waiting, 1, "review", False)
    assert await picked(ready) == [cut]


async def test_a_rehearsal_counts_only_while_dry_run_is_on(ready):
    settings(dry_run=True)
    one = job(90)
    assert await picked(ready) == [one]
    app = repo.list_applications()[0]
    assert app.dry_run
    assert await picked(ready) == []
    settings(dry_run=False)
    assert await picked(ready) == []  # the rehearsal still runs
    repo.update_application(app.id, status="filled_not_submitted", finished_at=db.now())
    assert await picked(ready) == [one]


async def test_practice_jobs_only_while_there_are_no_real_ones(ready):
    demo = job(99, ats="demo")
    assert autopilot.candidates(config.get_settings()) == [demo]
    real = job(80)
    assert autopilot.candidates(config.get_settings()) == [real]


async def test_off_means_off(ready):
    settings(autopilot_enabled=False)
    job(99)
    assert await picked(ready) == [] and autopilot.status().state == "off"
    with pytest.raises(autopilot.CannotRun, match="Turn it on"):
        await autopilot.run_now()


@pytest.mark.parametrize("break_it,reason", [
    (lambda: config.save_profile(Profile(first_name="Asha")), "first name and email"),
    (lambda: settings(score_with_claude=False), "Scoring is switched off"),
    (lambda: settings(max_scores_per_search=0), "Scoring is switched off"),
    (lambda: config.delete_secret(config.API_KEY_SECRET), "no Claude credential"),
    (lambda: (config.resumes_dir() / "r.pdf").unlink(), "resume"),
])
async def test_blocked_reasons(ready, break_it, reason):
    job(99)
    assert autopilot.status().state == "idle"
    break_it()
    status = autopilot.status()
    assert status.state == "blocked" and reason in status.reason
    before = config.get_settings()
    assert await picked(ready) == []
    with pytest.raises(autopilot.CannotRun, match=reason):
        await autopilot.run_now()
    assert config.get_settings() == before  # it never changes a setting


async def test_the_token_budget_stops_it(ready):
    settings(daily_token_budget=1_000)
    spent = repo.create_application(job(10), 1, "review", False).id
    repo.update_application(spent, status="failed", input_tokens=1_000)
    job(99)
    assert await picked(ready) == []
    status = autopilot.status()
    assert status.state == "blocked" and "token budget" in status.reason


def test_the_state_follows_what_is_going_on(ready):
    settings(dry_run=True)
    status = autopilot.status()
    assert status.state == "idle" and "only rehearses" in status.reason
    first = repo.create_application(job(90), 1, "review", True).id
    assert (autopilot.status().state, autopilot.status().queued) == ("applying", 1)
    repo.update_application(first, status="needs_answer")
    status = autopilot.status()
    assert (status.state, status.parked) == ("waiting_for_you", 1)
    settings(max_parked=1)
    assert "no new one starts" in autopilot.status().reason


def test_interval():
    s = config.get_settings()
    assert autopilot.interval_minutes(s) == 0
    assert autopilot.interval_minutes(s.model_copy(update={"autopilot_enabled": True})) == 180
    assert autopilot.interval_minutes(s.model_copy(update={"autopilot_enabled": True, "search_interval_minutes": 60})) == 60


async def test_run_now_searches_and_then_starts(ready):
    best = job(90)
    services.set_search_runner(runner := StubRunner())
    status = await autopilot.run_now()
    assert status.state == "searching" or ready.started
    async with asyncio.timeout(2):
        while not ready.started or services.search_running():
            await asyncio.sleep(0.005)
    assert runner.runs == 1 and ready.started == [best]
    assert autopilot.status().last_result == "1 application started."


async def test_it_runs_once_after_the_last_company(ready, monkeypatch):
    for token in ("one", "two"):
        repo.upsert_company(Company(name=token, ats="lever", token=token))

    class Board:
        async def list_jobs(self, company, http):
            return []

    monkeypatch.setitem(search.ADAPTERS, "lever", Board())
    runner, seen = search.SearchRunner(), []

    async def after_search():
        seen.append((runner.status().phase, runner.status().companies_done))

    monkeypatch.setattr(autopilot, "after_search", after_search)
    services.set_search_runner(runner)
    await services.start_search()
    async with asyncio.timeout(5):
        while services.search_running():
            await asyncio.sleep(0.005)
    assert seen == [("done", 2)]


async def test_a_failed_search_starts_nothing(ready):
    job(90)

    class Broken(StubRunner):
        async def run(self):
            raise RuntimeError("no network")

    services.set_search_runner(Broken())
    await services.start_search()
    async with asyncio.timeout(2):
        while services.search_running():
            await asyncio.sleep(0.005)
    assert ready.started == []


# --- before you start -----------------------------------------------------------------


def open_items():
    return [i.key for i in autopilot.preflight() if not i.answered and not i.skipped]


def test_preflight_lists_what_is_missing_and_saves_each_once():
    config.save_profile(Profile(first_name="Asha", email="asha.rao@example.com", notice_period="60 days", gender="Woman"))
    repo.add_answer("What is your expected CTC?", "INR 38 LPA")
    repo.add_answer("Can you relocate?", "Yes", scope="company:acme")  # one employer's answer is no general one
    assert open_items() == ["work_authorization", "current_pay", "relocation", "start_date", "self_identification"]
    autopilot.answer_preflight("work_authorization", " Indian  citizen ")
    autopilot.answer_preflight("start_date", "60 days after an offer")
    autopilot.answer_preflight("self_identification", "Prefer not to say")
    autopilot.answer_preflight("current_pay", None)
    assert open_items() == ["relocation"]
    profile = config.get_profile()
    assert profile.work_authorization == "Indian citizen" and profile.gender == "Woman"
    assert profile.ethnicity == profile.disability_status == profile.veteran_status == "Prefer not to say"
    saved = repo.list_answers()[0]
    assert (saved.question, saved.answer, saved.scope) == ("Earliest start date", "60 days after an offer", "global")
    autopilot.answer_preflight("current_pay", "INR 28 LPA")
    assert config.get_profile().current_ctc == "INR 28 LPA"
    for key, value in (("nope", "x"), ("relocation", "  "), ("self_identification", "Man")):
        with pytest.raises(ValueError):
            autopilot.answer_preflight(key, value)
