"""The REST side of autopilot, the inbox, focus and the pre-flight list."""

import pytest

from test_core_support import StubManager, StubRunner, add_job, make_client
from jobrescue import config, db, repo, services
from jobrescue.models import PendingRequest


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("JOBRESCUE_TESTING", "1")
    services.set_search_runner(StubRunner())
    services.set_apply_manager(StubManager())
    with make_client() as c:
        yield c
    services.set_search_runner(None)
    services.set_apply_manager(None)


def wait_for_user(kind="answer", status="needs_answer", since="2026-12-28T10:00:00Z", **fields):
    app = repo.create_application(add_job(**fields), None, "review", True).id
    repo.update_application(app, status=status, pending=PendingRequest(kind=kind, prompt=f"{kind}?"))
    with db.session() as conn:
        conn.execute("UPDATE applications SET updated_at = ? WHERE id = ?", (since, app))
    return app


def test_inbox_lists_every_waiting_application_oldest_first(client):
    late = wait_for_user(since="2026-12-28T12:00:00Z")
    early = wait_for_user("submit", "ready_to_submit", "2026-12-28T09:00:00Z", title="Platform Engineer")
    middle = wait_for_user("action", "needs_action", "2026-12-28T10:00:00Z")
    repo.create_application(add_job(), None, "review", True)
    items = client.get("/api/inbox").json()
    assert [i["id"] for i in items] == [early, middle, late]
    assert items[0]["job"]["title"] == "Platform Engineer" and items[0]["pending"]["kind"] == "submit"


def test_focus(client):
    app = wait_for_user("action", "needs_action")
    assert client.post(f"/api/applications/{app}/focus").json()["id"] == app
    assert services.get_apply_manager().calls == [("focus", app)]
    running = repo.create_application(add_job(), None, "review", True).id
    assert client.post(f"/api/applications/{running}/focus").status_code == 409
    assert client.post("/api/applications/999/focus").status_code == 404


def test_autopilot_status_and_run_now(client):
    status = client.get("/api/autopilot").json()
    assert (status["enabled"], status["state"], status["max_per_day"]) == (False, "off", 5)
    refused = client.post("/api/autopilot/run-now")
    assert refused.status_code == 409 and "Turn it on" in refused.json()["detail"]
    client.put("/api/settings", json={"autopilot_enabled": True})
    assert client.get("/api/autopilot").json()["state"] == "blocked"
    assert client.post("/api/autopilot/run-now").status_code == 409


@pytest.mark.parametrize("patch", [
    {"autopilot_min_fit": 101}, {"autopilot_max_per_day": 0}, {"max_parked": 0}, {"park_timeout_hours": 0},
    {"consent_reuse": "everywhere"},
])
def test_settings_out_of_range_are_refused(client, patch):
    assert client.put("/api/settings", json=patch).status_code == 422


def test_defaults_are_the_careful_ones():
    s = config.get_settings()
    assert (s.autopilot_enabled, s.autopilot_min_fit, s.autopilot_max_per_day, s.max_parked, s.park_timeout_hours) == (False, 75, 5, 6, 48)
    assert (s.notify_needs_you, s.consent_reuse) == (False, "site")


def test_batch_applications_say_so(client):
    config.set_secret(config.API_KEY_SECRET, "sk-test-not-a-real-key")
    resume = config.resumes_dir() / "r.pdf"
    resume.write_bytes(b"x")
    with db.session() as conn:
        conn.execute("INSERT INTO tracks (id, name, resume_path, created_at) VALUES (1, 'B', ?, ?)", (str(resume), db.now()))
    one, two = add_job(track_id=1), add_job(track_id=1, title="Other")
    queued = client.post("/api/jobs/apply-batch", json={"job_ids": [one]}).json()["queued"][0]
    single = client.post(f"/api/jobs/{two}/apply").json()
    assert client.get(f"/api/applications/{queued}").json()["origin"] == "batch" and single["origin"] == "user"


def test_preflight(client):
    items = client.get("/api/preflight").json()
    assert {i["key"] for i in items} >= {"notice_period", "expected_pay", "self_identification"}
    after = client.post("/api/preflight/notice_period", json={"value": "60 days"}).json()
    assert next(i for i in after if i["key"] == "notice_period")["answered"]
    assert client.get("/api/profile").json()["notice_period"] == "60 days"
    after = client.post("/api/preflight/current_pay", json={"value": None}).json()
    assert next(i for i in after if i["key"] == "current_pay")["skipped"]
    assert client.post("/api/preflight/nope", json={"value": "x"}).status_code == 422


def test_an_old_database_gets_the_new_column():
    with db.session() as conn:
        conn.execute("ALTER TABLE applications DROP COLUMN origin")
    db._initialised.clear()
    app = repo.create_application(add_job(), None, "review", True)
    assert app.origin == "user"
