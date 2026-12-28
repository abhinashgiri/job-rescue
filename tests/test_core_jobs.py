"""Search, jobs, applications, answers, accounts, demo submissions."""

import sys

import httpx
import pytest

from jobrescue import config, db, repo, search
from jobrescue.llm import LLMError
from jobrescue.models import Filters, PendingRequest
from test_core_support import FAKE_KEY, add_job, client, manager, rematches, runner  # noqa: F401


def ids(client, **params):
    r = client.get("/api/jobs", params=params)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] >= len(body["items"])
    return [j["id"] for j in body["items"]]


@pytest.fixture
def track_id(client):
    track = client.post("/api/tracks", json={"name": "Backend"}).json()["id"]
    client.post(f"/api/tracks/{track}/resume", files={"file": ("cv.txt", b"Asha Rao")})
    return track


# --- search -------------------------------------------------------------------


def test_search_run_and_conflict(client, runner):
    assert client.get("/api/search/status").json()["running"] is False
    r = client.post("/api/search/run")
    assert r.status_code == 200 and r.json()["running"] is True
    assert client.post("/api/search/run").status_code == 409
    client.portal.call(runner.release.set)
    while client.get("/api/search/status").json()["running"]:
        pass
    assert client.post("/api/search/run").status_code == 200 and runner.runs == 2


def test_search_failure_does_not_block_the_next(client, runner):
    runner.error = RuntimeError("boom")
    assert client.post("/api/search/run").status_code == 200
    runner.error = None
    assert client.post("/api/search/run").status_code == 200


# --- job lists ----------------------------------------------------------------


def test_views(client):
    match = add_job()
    saved = add_job(user_state="saved")
    hidden = add_job(user_state="hidden")
    closed = add_job(closed_at=db.now())
    failed = add_job(passed_filters=0)
    repo.create_application(closed, None, "review", True)
    assert ids(client) == [saved, match]
    assert ids(client, view="filtered") == [failed]
    assert ids(client, view="saved") == [saved]
    assert ids(client, view="hidden") == [hidden]
    assert ids(client, view="applied") == [closed]
    assert len(ids(client, view="all")) == 5
    assert client.get("/api/jobs", params={"view": "nope"}).status_code == 422


def test_sorting_scores_and_paging(client):
    old = add_job(first_seen_at="2026-01-01T00:00:00Z")
    new = add_job(first_seen_at="2026-02-01T00:00:00Z")
    low = add_job(fit=40)
    high = add_job(fit=90)
    assert ids(client) == [high, low, new, old]
    assert ids(client, min_score=50) == [high]
    assert ids(client, limit=1, offset=1) == [low]
    assert client.get("/api/jobs", params={"limit": 1}).json()["total"] == 4
    assert len(ids(client, limit=99999)) == 4 and len(ids(client, limit=0)) == 1
    config.save_filters(Filters(min_fit_score=60))
    assert ids(client) == [high, new, old]  # unscored roles still show
    assert ids(client, view="all") == [high, low, new, old]


def test_search_text_and_track(client, track_id):
    a = add_job(title="Senior 100% Go Engineer", company="Beta", location="Pune", track_id=track_id)
    b = add_job(title="SRE", company="Gamma_Co", location="Remote")
    assert ids(client, q="go eng") == [a] and ids(client, q="pune") == [a] and ids(client, q="GAMMA") == [b]
    assert ids(client, q="100%") == [a] and ids(client, q="_") == [b] and ids(client, q="' OR 1=1 --") == []
    assert ids(client, track_id=track_id) == [a]


def test_job_detail_and_state(client):
    job = add_job()
    assert client.get("/api/jobs").json()["items"][0]["description_text"] == ""
    assert client.get(f"/api/jobs/{job}").json()["description_text"] == "Long text"
    assert client.post(f"/api/jobs/{job}/state", json={"user_state": "saved"}).json()["user_state"] == "saved"
    assert client.post(f"/api/jobs/{job}/state", json={"user_state": "x"}).status_code == 422
    assert client.post("/api/jobs/99/state", json={"user_state": "saved"}).status_code == 404
    assert client.get("/api/jobs/99").status_code == 404


def test_score(client, runner):
    job = add_job()
    assert client.post(f"/api/jobs/{job}/score").json()["fit"]["score"] == 81 and runner.scored == [job]
    assert client.post("/api/jobs/99/score").status_code == 404
    runner.error = LLMError("Claude declined this request.")
    assert client.post(f"/api/jobs/{job}/score").status_code == 502
    runner.error = ValueError("This job has no track.")
    r = client.post(f"/api/jobs/{job}/score")
    assert r.status_code == 422 and r.json()["detail"] == "This job has no track."


def test_add_url(client, runner, track_id):
    r = client.post("/api/jobs/add-url", json={"url": " https://jobs.example/1 ", "track_id": track_id})
    assert r.json()["title"] == "Added" and runner.added == [("https://jobs.example/1", track_id)]
    for body in ({"url": "file:///etc/passwd"}, {"url": ""}, {"url": "https://x.example", "track_id": 99}):
        assert client.post("/api/jobs/add-url", json=body).status_code == 422
    for error, status in ((ValueError("No posting there."), 422), (KeyError("title"), 422), (httpx.ConnectError("x"), 502)):
        runner.error = error
        r = client.post("/api/jobs/add-url", json={"url": "https://x.example/1"})
        assert r.status_code == status and r.json()["detail"] != "'title'"


def test_set_track(client, track_id, monkeypatch):
    monkeypatch.setitem(sys.modules, "jobrescue.search", search)  # the real one, not the stub
    job = add_job(title="Gardener", passed_filters=0)
    r = client.put(f"/api/jobs/{job}/track", json={"track_id": track_id})
    assert r.status_code == 200 and r.json()["track_id"] == track_id and r.json()["track_name"] == "Backend"
    assert r.json()["passed_filters"] is True
    r = client.put(f"/api/jobs/{job}/track", json={"track_id": None})
    assert r.json()["track_id"] is None and r.json()["passed_filters"] is False
    assert client.put(f"/api/jobs/{job}/track", json={}).status_code == 422  # missing is not null
    r = client.put(f"/api/jobs/{job}/track", json={"track_id": 99})
    assert r.status_code == 422 and r.json()["detail"] == "That role does not exist."
    assert client.put("/api/jobs/99/track", json={"track_id": track_id}).status_code == 404


# --- applying -----------------------------------------------------------------


def test_apply_checks_then_starts(client, manager, track_id):
    job = add_job()
    assert client.post("/api/jobs/99/apply", json={}).status_code == 404
    assert client.post(f"/api/jobs/{job}/apply", json={}).status_code == 422  # no track
    assert client.post(f"/api/jobs/{job}/apply", json={"track_id": 99}).status_code == 422
    bare = client.post("/api/tracks", json={"name": "Bare"}).json()["id"]
    assert client.post(f"/api/jobs/{job}/apply", json={"track_id": bare}).status_code == 422
    r = client.post(f"/api/jobs/{job}/apply", json={"track_id": track_id})
    assert r.status_code == 400 and "API key" in r.json()["detail"]
    config.set_secret(config.API_KEY_SECRET, FAKE_KEY)
    assert client.post(f"/api/jobs/{job}/apply", json={"track_id": track_id, "mode": "x"}).status_code == 422
    assert manager.calls == []

    r = client.post(f"/api/jobs/{job}/apply", json={"track_id": track_id, "mode": "review"})
    assert r.status_code == 200 and r.json()["status"] == "queued" and r.json()["job"]["id"] == job
    assert manager.calls == [("start", job, track_id, "review")]
    assert client.post(f"/api/jobs/{job}/apply", json={"track_id": track_id}).status_code == 409
    repo.update_application(r.json()["id"], status="cancelled")
    assert client.post(f"/api/jobs/{job}/apply", json={"track_id": track_id}).status_code == 200


def test_apply_uses_job_track_without_body(client, manager, track_id):
    config.set_secret(config.API_KEY_SECRET, FAKE_KEY)
    job = add_job(track_id=track_id)
    assert client.post(f"/api/jobs/{job}/apply").status_code == 200
    assert manager.calls == [("start", job, track_id, None)]
    other = add_job(track_id=track_id)
    manager.error = ValueError("Not now.")
    assert client.post(f"/api/jobs/{other}/apply").json() == {"detail": "Not now."}
    manager.error.status_code = 400  # as jobrescue.apply.manager.ApplyError does
    assert client.post(f"/api/jobs/{other}/apply").status_code == 400
    manager.error = None
    assert client.post(f"/api/jobs/{other}/apply").status_code == 200  # the failed start left no lock


def test_apply_with_missing_resume_file(client, track_id):
    from pathlib import Path

    config.set_secret(config.API_KEY_SECRET, FAKE_KEY)
    Path(repo.get_track(track_id).resume_path).unlink()
    assert client.post(f"/api/jobs/{add_job(track_id=track_id)}/apply").status_code == 422


def test_application_actions(client, manager):
    app = repo.create_application(add_job(), None, "review", True).id
    base = f"/api/applications/{app}"
    repo.add_event(app, "note", "hello")
    assert client.get(base).json()["events"][0]["message"] == "hello"
    listed = client.get("/api/applications").json()
    assert listed[0]["id"] == app and listed[0]["job"]["title"] == "Backend Engineer"

    for path, body in (("answer", {"answer": "x"}), ("resume", None), ("submit", None)):
        assert client.post(f"{base}/{path}", json=body).status_code == 409  # only queued
    assert manager.calls == []

    repo.update_application(app, status="needs_answer", pending=PendingRequest(kind="answer", prompt="?"))
    r = client.post(f"{base}/answer", json={"answer": "60 days", "remember": True})
    assert r.json()["status"] == "running" and r.json()["pending"] is None and r.json()["events"]
    repo.update_application(app, status="needs_action")
    assert client.post(f"{base}/resume").json()["status"] == "running"
    repo.update_application(app, status="ready_to_submit")
    assert client.post(f"{base}/submit").json()["status"] == "submitted"
    assert client.post(f"{base}/submit").status_code == 409
    assert client.post(f"{base}/cancel").status_code == 409
    assert [c[0] for c in manager.calls] == ["answer", "resume", "submit"]
    assert manager.calls[0] == ("answer", app, "60 days", True)


def test_application_cancel_errors_and_unknown(client, manager):
    app = repo.create_application(add_job(), None, "review", True).id
    manager.error = KeyError(app)
    r = client.post(f"/api/applications/{app}/cancel")
    assert r.status_code == 409 and "no longer running" in r.json()["detail"]
    manager.error = None
    assert client.post(f"/api/applications/{app}/cancel").json()["status"] == "cancelled"
    assert client.get("/api/applications/99").status_code == 404
    for path, body in (("answer", {"answer": "x"}), ("resume", None), ("submit", None), ("cancel", None)):
        assert client.post(f"/api/applications/99/{path}", json=body).status_code == 404


# --- answers, accounts, demo submissions --------------------------------------


def test_answers(client):
    a = repo.add_answer("Notice period?", "60 days")
    b = repo.add_answer("Notice period?", "30 days", scope="jobs.example")
    assert [x["id"] for x in client.get("/api/answers").json()] == [b.id, a.id]
    r = client.put(f"/api/answers/{b.id}", json={"question": " notice  period? ", "answer": "45 days"})
    assert r.json()["scope"] == "global" and r.json()["question"] == "notice period?"
    assert [x["answer"] for x in client.get("/api/answers").json()] == ["45 days"]  # replaced its duplicate
    assert client.put(f"/api/answers/{b.id}", json={"question": " ", "answer": "x"}).status_code == 422
    assert client.put("/api/answers/99", json={"question": "q", "answer": "x"}).status_code == 404
    assert client.delete(f"/api/answers/{b.id}").json() == {"ok": True}
    assert client.delete(f"/api/answers/{b.id}").status_code == 404


def test_accounts(client):
    config.set_secret("site:jobs.example", "made-up-pw")
    with db.session() as conn:
        conn.execute(
            "INSERT INTO site_accounts (host, email, secret_name, created_at) VALUES (?,?,?,?)",
            ("jobs.example", "asha.rao@example.com", "site:jobs.example", "2026-01-01T00:00:00Z"),
        )
    assert client.get("/api/accounts").json() == [
        {"id": 1, "host": "jobs.example", "email": "asha.rao@example.com", "created_at": "2026-01-01T00:00:00Z"}
    ]
    r = client.post("/api/accounts/1/reveal")
    assert r.json() == {"password": "made-up-pw"} and r.headers["cache-control"] == "no-store"
    assert client.get("/api/accounts/1/reveal").status_code in (404, 405)
    config.delete_secret("site:jobs.example")
    assert client.post("/api/accounts/1/reveal").status_code == 404
    config.set_secret("site:jobs.example", "made-up-pw")
    assert client.delete("/api/accounts/1").json() == {"ok": True}
    assert config.get_secret("site:jobs.example") is None and client.get("/api/accounts").json() == []
    assert client.delete("/api/accounts/1").status_code == 404


def test_demo_submissions(client):
    with db.session() as conn:
        conn.execute(
            "INSERT INTO demo_submissions (job_slug, fields, files, created_at) VALUES (?,?,?,?)",
            ("backend", '{"email": "asha.rao@example.com"}', '[{"field": "resume", "filename": "cv.pdf", "size": 3}]', "t"),
        )
    assert client.get("/api/demo/submissions").json() == [
        {"id": 1, "job_slug": "backend", "fields": {"email": "asha.rao@example.com"},
         "files": [{"field": "resume", "filename": "cv.pdf", "size": 3}], "created_at": "t"}
    ]  # fmt: skip
