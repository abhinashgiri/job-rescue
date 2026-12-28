"""Applications that wait for the user park: they keep their tab and let the next one work."""

import asyncio

import pytest

from test_apply_helpers import DONE, FINISH, READY, ask, ended, fill_calls, form_page, seed, until
from jobrescue import config, db, repo
from jobrescue.apply.fake import FakeBrowser, FakePage, ScriptedModel
from jobrescue.apply.manager import ApplyError, ApplyManager


def more_jobs(job, count):
    """Copies of one job, each at a company of its own."""
    with db.session() as conn:
        return [job] + [conn.execute(
            "INSERT INTO jobs (ats, company, company_token, external_id, title, url, first_seen_at, last_seen_at, track_id) "
            "SELECT ats, ?, ?, ?, title, url, first_seen_at, last_seen_at, track_id FROM jobs WHERE id = ?",
            (f"Company {n}", f"c{n}", str(n), job)).lastrowid for n in range(2, count + 1)]


class Bench:
    """A manager whose applications each get a browser and a scripted model, in start order.
    `running` never exceeds one: that is the point of the turn."""

    def __init__(self, *scripts):
        self.browsers, self.models, self.order = [], [], []
        self.acting = self.most_acting = 0
        self._scripts = [list(s) for s in scripts]
        self.manager = ApplyManager(browser_factory=self._browser, model_factory=self._model)

    def _browser(self):
        browser = FakeBrowser([form_page(), FakePage(url=DONE, title="Thanks", text="Thank you.")], {"e9": DONE})
        self.browsers.append(browser)
        return browser

    def _model(self):
        number = len(self.models)
        model = ScriptedModel(self._scripts[number])
        create = model.create

        async def counted(**kwargs):
            self.order.append(number)
            self.acting += 1
            self.most_acting = max(self.most_acting, self.acting)
            await asyncio.sleep(0.002)
            self.acting -= 1
            return await create(**kwargs)

        model.create = counted
        self.models.append(model)
        return model


STOP = ("finish", {"outcome": "blocked", "summary": "Closed."})


async def test_the_next_one_starts_while_the_first_waits_and_both_finish():
    jobs = more_jobs(seed(), 2)
    bench = Bench([ask("Relocate?"), fill_calls(), READY, FINISH], [fill_calls(), READY, FINISH])
    first, second = [await bench.manager.start(j) for j in jobs]
    await until(second, "ready_to_submit")
    assert repo.get_application(first).status == "needs_answer"
    assert bench.manager.parked() == 2 and not bench.manager._turn.locked()
    assert not any(b.closed for b in bench.browsers)
    # In the opposite order of their starts.
    await bench.manager.approve_submit(second)
    assert (await ended(bench.manager, second)).status == "submitted"
    assert bench.browsers[1].closed and not bench.browsers[0].closed
    await bench.manager.answer(first, "Yes")
    await until(first, "ready_to_submit")
    await bench.manager.approve_submit(first)
    assert (await ended(bench.manager, first)).status == "submitted"
    assert bench.most_acting == 1
    # Each acted only in its own tab.
    assert [b.names().count("click") for b in bench.browsers] == [1, 1]


async def test_answered_runs_go_before_new_ones_in_the_order_of_the_replies():
    jobs = more_jobs(seed(max_parked=2), 4)
    bench = Bench([ask("A?"), STOP], [ask("B?"), STOP], [("wait", {"seconds": 1}), STOP], [STOP])
    ids = [await bench.manager.start(j) for j in jobs[:2]]
    await until(ids[1], "needs_answer")
    ids += [await bench.manager.start(j) for j in jobs[2:]]
    await asyncio.sleep(0.02)
    # Two are parked, so nothing new starts.
    assert [repo.get_application(i).status for i in ids[2:]] == ["queued", "queued"] and len(bench.browsers) == 2

    # Hold the turn, as the system check does, and answer in reverse.
    async with bench.manager._turn:
        await bench.manager.answer(ids[1], "Yes")
        await bench.manager.answer(ids[0], "Yes")
        await asyncio.sleep(0.02)
        assert bench.order == [0, 1]
        assert any("Continues as soon as" in e.message for e in repo.get_application(ids[0], with_events=True).events)
    for app_id in ids:
        await ended(bench.manager, app_id)
    assert bench.order == [0, 1, 1, 0, 2, 2, 3] and bench.most_acting == 1


async def test_max_parked_frees_up_when_one_is_cancelled():
    jobs = more_jobs(seed(max_parked=1), 2)
    bench = Bench([ask("A?")], [STOP])
    first, second = [await bench.manager.start(j) for j in jobs]
    await until(first, "needs_answer")
    await asyncio.sleep(0.02)
    assert repo.get_application(second).status == "queued"
    await bench.manager.cancel(first)
    app = repo.get_application(first)
    assert app.status == "cancelled" and app.pending is None and bench.browsers[0].closed
    assert (await ended(bench.manager, second)).status == "failed"  # it ran: the posting was closed


async def test_a_raised_limit_is_noticed(monkeypatch):
    monkeypatch.setattr("jobrescue.apply.manager._BLOCKED_RECHECK_SECONDS", 0.01)
    jobs = more_jobs(seed(max_parked=1), 2)
    bench = Bench([ask("A?")], [ask("B?")])
    first, second = [await bench.manager.start(j) for j in jobs]
    await until(first, "needs_answer")
    config.save_settings(config.get_settings().model_copy(update={"max_parked": 2}))
    await until(second, "needs_answer")
    await bench.manager.shutdown()


async def test_no_reply_in_time_ends_it_and_says_what_it_waited_for(monkeypatch):
    jobs = more_jobs(seed(), 1)
    monkeypatch.setattr(ApplyManager, "park_timeout_hours", staticmethod(lambda: 0.05 / 3600))
    bench = Bench([ask("Would you move to Pune?", "Relocation"), STOP])
    app_id = await bench.manager.start(jobs[0])
    app = await ended(bench.manager, app_id)
    assert app.status == "cancelled" and not app.error and bench.browsers[0].closed
    assert 'waiting for your answer to "Relocation"' in app.summary and "apply again" in app.summary
    assert "not submitted" in app.summary
    with pytest.raises(ApplyError, match="already over"):
        await bench.manager.answer(app_id, "Yes")


async def test_a_timeout_after_the_button_was_pressed_does_not_claim_nothing_was_sent(monkeypatch):
    job = seed()
    bench = Bench([fill_calls(), READY, ask("What now?")])
    app_id = await bench.manager.start(job)
    await until(app_id, "ready_to_submit")
    monkeypatch.setattr(ApplyManager, "park_timeout_hours", staticmethod(lambda: 0.05 / 3600))
    await bench.manager.approve_submit(app_id)
    app = await ended(bench.manager, app_id)
    assert app.status == "cancelled" and "was pressed" in app.error and "not submitted" not in app.summary


async def test_queued_and_parked_ones_can_be_cancelled_in_any_order():
    jobs = more_jobs(seed(max_parked=1), 3)
    bench = Bench([ask("A?")])
    first = await bench.manager.start(jobs[0])
    await until(first, "needs_answer")
    queued = await bench.manager.start(jobs[1])
    await asyncio.sleep(0.01)
    fresh = await bench.manager.start(jobs[2])
    await bench.manager.cancel(fresh)  # before its task ever ran
    await bench.manager.cancel(queued)
    assert repo.get_application(first).status == "needs_answer"
    with pytest.raises(ApplyError):
        await bench.manager.start(jobs[0])
    await bench.manager.cancel(first)
    for app_id in (first, queued, fresh):
        app = repo.get_application(app_id)
        assert app.status == "cancelled" and app.pending is None and app.finished_at
    assert bench.browsers[0].closed and len(bench.browsers) == 1
    await bench.manager.cancel(first)  # harmless when already over
    assert not bench.manager._turn.locked() and bench.manager._acting is None


async def test_cancelling_an_answered_run_that_waits_for_the_turn():
    jobs = more_jobs(seed(), 2)
    bench = Bench([ask("A?"), STOP], [STOP])
    first = await bench.manager.start(jobs[0])
    await until(first, "needs_answer")
    async with bench.manager._turn:
        await bench.manager.answer(first, "Yes")
        await asyncio.sleep(0.01)
        await bench.manager.cancel(first)
        assert repo.get_application(first).status == "cancelled"
    second = await bench.manager.start(jobs[1])
    assert (await ended(bench.manager, second)).status == "failed" and bench.order == [0, 1]


async def test_declining_a_review_does_not_wait_for_the_turn():
    jobs = more_jobs(seed(), 1)
    bench = Bench([fill_calls(), READY])
    app_id = await bench.manager.start(jobs[0])
    await until(app_id, "ready_to_submit")
    async with bench.manager._turn:  # another application is busy
        async with asyncio.timeout(1):
            await bench.manager.cancel(app_id)
        assert repo.get_application(app_id).status == "filled_not_submitted"
    assert "click" not in bench.browsers[0].names()


async def test_shutdown_ends_parked_running_and_queued_ones():
    jobs = more_jobs(seed(max_parked=2), 4)
    bench = Bench([ask("A?")], [ask("B?")])
    ids = [await bench.manager.start(j) for j in jobs]
    await until(ids[1], "needs_answer")
    await bench.manager.shutdown()
    for app_id in ids:
        app = repo.get_application(app_id, with_events=True)
        assert app.status == "failed" and "nterrupted" in app.error and app.pending is None
        assert any(e.data.get("retry") for e in app.events)
    assert all(b.closed for b in bench.browsers) and len(bench.browsers) == 2


async def test_focus_shows_the_right_tab():
    jobs = more_jobs(seed(max_parked=2), 3)
    bench = Bench([ask("A?")], [ask("B?")])
    ids = [await bench.manager.start(j) for j in jobs]
    await until(ids[1], "needs_answer")
    await bench.manager.focus(ids[0])
    assert [b.names().count("bring_to_front") for b in bench.browsers] == [1, 0]
    with pytest.raises(ApplyError, match="not started"):
        await bench.manager.focus(ids[2])
    with pytest.raises(ApplyError, match="not found"):
        await bench.manager.focus(999)
    await bench.manager.shutdown()
    with pytest.raises(ApplyError, match="already over"):
        await bench.manager.focus(ids[0])


async def test_the_budget_is_checked_when_a_queued_one_is_about_to_start():
    jobs = more_jobs(seed(daily_token_budget=1_000), 2)
    bench = Bench([STOP])
    repo.update_application(repo.create_application(jobs[0], None, "review", True).id, status="failed", input_tokens=2_000)
    app_id = await bench.manager.start(jobs[1])
    app = await ended(bench.manager, app_id)
    assert app.status == "cancelled" and app.summary.startswith("Today's token budget is used up")
    assert bench.browsers == [] and any(e.data.get("retry") for e in app.events)


async def test_the_model_in_use_is_recorded_at_the_start():
    job = seed()
    bench = Bench([STOP])
    app_id = await bench.manager.start(job)
    config.save_settings(config.get_settings().model_copy(update={"model": "claude-sonnet-5-6"}))  # while queued
    assert (await ended(bench.manager, app_id)).model == "claude-sonnet-5-6"


# --- two applications to one employer on one site share a sign-in and a draft ----------------

BOARD, OWN = "https://boards.greenhouse.io", "https://careers.acme.com"


def jobs_at(*places):
    """seed()'s job (Acme on BOARD, without an apply address), then one for each (company, site)."""
    first = seed()
    ids = [first]
    with db.session() as conn:
        for n, (company, site) in enumerate(places):
            ids.append(conn.execute(
                "INSERT INTO jobs (ats, company, company_token, external_id, title, url, apply_url, first_seen_at, last_seen_at, track_id) "
                "SELECT ats, ?, ?, ?, title, ?, ?, first_seen_at, last_seen_at, track_id FROM jobs WHERE id = ?",
                (company, f"p{n}", str(n), f"https://www.example.com/{n}", f"{site}/{n}", first)).lastrowid)
    return ids


def waits(app_id):
    app = repo.get_application(app_id, with_events=True)
    return [e.message for e in app.events if e.message.startswith("Waits until your other application")]


async def test_a_second_application_to_one_employer_on_one_site_waits_and_others_pass_it_in_order():
    jobs = jobs_at(("ACME, Inc.", BOARD), ("Birch", BOARD), ("Acme", OWN), ("Cedar", OWN))
    bench = Bench([ask("A?"), STOP], [ask("Birch?")], [ask("Own site?")], [ask("Cedar?")], [STOP])
    first, same, *others = [await bench.manager.start(j) for j in jobs]
    for app_id in others:  # another employer on the same host, and the same employer on another host
        await until(app_id, "needs_answer")
    assert bench.order == [0, 1, 2, 3] and bench.manager.parked() == 4
    started = [repo.get_application(i, with_events=True) for i in (first, *others)]
    begun = [next(e.id for e in a.events if e.data.get("status") == "running") for a in started]
    assert begun == sorted(begun)
    assert repo.get_application(same).status == "queued"
    assert waits(same) == [
        "Waits until your other application at ACME, Inc. is finished, because both use the same site account."
    ]  # once, although it was passed over four times
    assert not any(waits(i) for i in (first, *others))

    await bench.manager.answer(first, "Yes")
    assert (await ended(bench.manager, first)).status == "failed"
    assert (await ended(bench.manager, same)).status == "failed" and bench.order == [0, 1, 2, 3, 0, 4]
    assert bench.most_acting == 1
    await bench.manager.shutdown()


@pytest.mark.parametrize("how", ["cancel", "timeout", "decline"])
async def test_the_waiting_one_starts_however_the_other_ends(how, monkeypatch):
    jobs = jobs_at(("Acme", BOARD))
    if how == "timeout":
        monkeypatch.setattr(ApplyManager, "park_timeout_hours", staticmethod(lambda: 0.05 / 3600))
    bench = Bench([fill_calls(), READY], [STOP])
    first, second = [await bench.manager.start(j) for j in jobs]
    if how != "timeout":
        await until(first, "ready_to_submit")
        await asyncio.sleep(0.02)
        # Everything waits for the user: nobody has the turn, and nothing else is going on.
        assert repo.get_application(second).status == "queued" and len(waits(second)) == 1
        assert bench.manager._acting is None and not bench.manager._turn.locked()
        if how == "cancel":
            bench.manager._runs[first].task.cancel()
        else:
            await bench.manager.cancel(first)
    status = "filled_not_submitted" if how == "decline" else "cancelled"
    assert (await ended(bench.manager, first)).status == status
    assert (await ended(bench.manager, second)).status == "failed" and bench.order == [0, 0, 1]
    assert len(waits(second)) == 1 and bench.manager._acting is None


async def test_the_other_goes_on_after_a_reply_while_the_second_still_waits():
    jobs = jobs_at(("Acme", BOARD))
    bench = Bench([ask("A?"), ask("B?"), STOP], [STOP])
    first, second = [await bench.manager.start(j) for j in jobs]
    await until(first, "needs_answer")
    await bench.manager.answer(first, "Yes")
    await until(first, "needs_answer")
    await asyncio.sleep(0.02)
    assert bench.order == [0, 0] and len(waits(second)) == 1
    await bench.manager.cancel(first)
    await ended(bench.manager, second)
    assert bench.order == [0, 0, 1]


async def test_cancelling_the_waiting_one_leaves_the_rest_alone():
    jobs = jobs_at(("Acme", BOARD), ("Acme", BOARD))
    bench = Bench([ask("A?")], [STOP])
    first, second, third = [await bench.manager.start(j) for j in jobs]
    await until(first, "needs_answer")
    await bench.manager.cancel(second)
    app = repo.get_application(second)
    assert app.status == "cancelled" and app.finished_at
    assert [repo.get_application(i).status for i in (first, third)] == ["needs_answer", "queued"]
    await bench.manager.cancel(first)
    assert (await ended(bench.manager, third)).status == "failed"
    assert bench.order == [0, 1] and not bench.manager._queued and bench.manager._acting is None


async def test_the_turn_reaches_the_next_one_when_its_owner_was_cancelled_a_moment_ago():
    jobs = more_jobs(seed(), 3)
    bench = Bench([STOP])
    async with bench.manager._turn:
        first, second, third = [await bench.manager.start(j) for j in jobs]
        await asyncio.sleep(0.01)
        bench.manager._runs[second].task.cancel()
        bench.manager._runs[first].task.cancel()
        bench.manager.pass_turn(bench.manager._runs[first])  # before the second's task noticed
    assert (await ended(bench.manager, third)).status == "failed" and bench.order == [0]
    assert [repo.get_application(i).status for i in (first, second)] == ["cancelled", "cancelled"]
