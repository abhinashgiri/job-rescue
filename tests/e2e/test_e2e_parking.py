"""Several applications at once: each in its own tab, one acting at a time, answered from the inbox."""

import re

from jobrescue import scoring
from jobrescue.models import FitScore

from rig import OVER

FIRST, SECOND = "nimbus-backend-engineer", "lanternfish-devops-engineer"


def test_the_second_reaches_its_review_while_the_first_waits_and_both_finish_from_the_inbox(rig):
    rig.set_up()
    # A rehearsal of the second one, with every answer remembered. "Have you worked at this
    # company before?" is remembered for that company alone, so the first one still has to ask.
    assert rig.run(rig.apply(SECOND), remember=True)["status"] == "filled_not_submitted"
    rig.call("PUT", "/api/settings", json={"dry_run": False})
    rig.asked.clear()

    ids = rig.call("POST", "/api/jobs/apply-batch", json={"job_ids": [rig.jobs[FIRST]["id"], rig.jobs[SECOND]["id"]]})["queued"]
    first, second = rig.waiting_in_inbox(2)
    assert (first["id"], first["pending"]["kind"]) == (ids[0], "answer")
    assert first["pending"]["field_label"].startswith("Have you worked at this company before?")
    assert first["pending"]["remember_scope"].startswith("company:nimbus")
    assert (second["id"], second["pending"]["kind"]) == (ids[1], "submit")
    assert [a["job"]["title"] for a in (first, second)] == [rig.jobs[s]["title"] for s in (FIRST, SECOND)]
    assert second["filled"] and rig.submissions() == [] and {a["origin"] for a in (first, second)} == {"batch"}
    tabs = rig.browsers[-2:]
    rig.call("POST", f"/api/applications/{ids[1]}/focus")
    assert [b.raised for b in tabs] == [0, 1]

    # The opposite order of their starts.
    rig.call("POST", f"/api/applications/{ids[1]}/submit")
    assert rig.run(ids[1])["status"] == "submitted"
    waiting = rig.waiting_in_inbox(1)[0]
    rig.answer(waiting)
    waiting = rig.waiting_in_inbox(1)[0]
    assert (waiting["id"], waiting["pending"]["kind"]) == (ids[0], "submit") and len(rig.asked) == 1
    rig.call("POST", f"/api/applications/{ids[0]}/submit")
    assert rig.run(ids[0])["status"] == "submitted"
    assert rig.get("/api/inbox") == []
    assert [s["job_slug"] for s in rig.submissions()] == [FIRST, SECOND]  # newest first
    # Neither tab ever showed the other's form.
    for browser, slug in zip(tabs, (FIRST, SECOND)):
        assert all(slug in url for op, url in browser.log if op == "goto")


def test_autopilot_queues_the_best_up_to_the_daily_limit(rig, monkeypatch):
    rig.set_up(dry_run=False)
    scores = {FIRST: 80, SECOND: 92, "banyan-site-reliability-engineer": 75, "kestrel-platform-engineer": 74}

    async def fixed(job, track, profile):
        score = scores.get(job.url.rsplit("/", 1)[-1], 10)
        return FitScore(score=score, verdict="good", summary="Fixed for the test.")

    monkeypatch.setattr(scoring, "score_fit", fixed)
    rig.call("PUT", "/api/settings", json={"score_with_claude": True, "autopilot_enabled": True, "autopilot_max_per_day": 2})
    assert rig.get("/api/autopilot")["state"] == "idle"
    rig.call("POST", "/api/autopilot/run-now")
    waiting = rig.waiting_in_inbox(2)
    apps = rig.get("/api/applications")
    started = [next(s for s, j in rig.jobs.items() if j["id"] == a["job_id"]) for a in sorted(apps, key=lambda a: a["id"])]
    assert started == [SECOND, FIRST] and {a["origin"] for a in apps} == {"autopilot"}
    assert {a["mode"] for a in waiting} == {"review"} and rig.submissions() == []
    status = rig.get("/api/autopilot")
    assert (status["state"], status["started_today"], status["parked"], status["queued"]) == ("waiting_for_you", 2, 2, 0)
    assert "daily limit" in status["reason"].lower() and re.search("2 applications started", status["last_result"])

    # Another search the same day starts nothing more, although one more job scored 75.
    rig.call("POST", "/api/search/run")
    rig.until(lambda: not rig.get("/api/search/status")["running"] and rig.get("/api/autopilot")["state"] != "searching", "the search")
    assert len(rig.get("/api/applications")) == 2
    for app in waiting:
        done = rig.run(app["id"], until=("ready_to_submit",))
        assert done["status"] == "ready_to_submit"  # autopilot stops at the review as well
        rig.call("POST", f"/api/applications/{app['id']}/cancel")
    assert all(a["status"] in OVER for a in rig.get("/api/applications")) and rig.submissions() == []
    assert rig.get("/api/autopilot")["state"] == "blocked"


def test_two_applications_to_one_employer_go_one_after_the_other(rig):
    rig.set_up()
    rig.call("PUT", "/api/filters", json={"title_exclude": []})  # Nimbus also looks for a manager
    everything = rig.get("/api/jobs?view=all")["items"]
    rig.jobs = {job["url"].rsplit("/", 1)[-1]: job for job in everything}
    slugs = (FIRST, "nimbus-engineering-manager", SECOND)
    first, same, other = [rig.apply(slug) for slug in slugs]
    # The practice board is one host: another employer's application starts, the same employer's waits.
    rig.until(lambda: {a["id"] for a in rig.get("/api/inbox")} == {first, other}, "two applications in the inbox")
    waiting = rig.application(same)
    assert waiting["status"] == "queued" and len(rig.browsers) == 2
    assert [e["message"] for e in waiting["events"] if e["kind"] == "note"] == [
        "Waits until your other application at Nimbus Freight (practice) is finished, because both use the same site account."
    ]
    assert rig.run(first)["status"] == "filled_not_submitted"
    assert rig.run(same)["status"] == "filled_not_submitted" and len(rig.browsers) == 3
    assert all(slugs[1] in url for op, url in rig.browser.log if op == "goto")
    assert rig.run(other)["status"] == "filled_not_submitted"
