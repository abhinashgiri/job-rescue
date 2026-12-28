import asyncio
import json
import logging
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from jobrescue import config, db, events, repo, services
from jobrescue.api import files
from jobrescue.api.events import event_stream
from test_core_support import FAKE_KEY, add_job, client, make_client, manager, rematches, runner  # noqa: F401


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:8787", "localhost:9000", "LOCALHOST", "[::1]", "[::1]:8787"])
def test_loopback_hosts_allowed(client, host):
    assert client.get("/api/health", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize(
    "host", ["evil.example", "127.0.0.1.evil.example", "localhost.evil.example:8787", "evil.example:80@127.0.0.1", "", "::1", "0.0.0.0", "127.0.0.1:"]
)
@pytest.mark.parametrize("path", ["/api/health", "/", "/demo", "/files/screenshots/a.png"])
def test_other_hosts_rejected(client, host, path):
    r = client.get(path, headers={"Host": host})
    assert r.status_code == 403 and isinstance(r.json()["detail"], str)


def test_testserver_host_needs_env(client, monkeypatch):
    assert client.get("/api/health").status_code == 200
    monkeypatch.delenv("JOBRESCUE_TESTING")
    assert client.get("/api/health").status_code == 403


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_api_writes_need_header(client, value):
    del client.headers["X-JobRescue"]
    headers = {} if value is None else {"X-JobRescue": value}
    for method, path in [
        ("PUT", "/api/settings"), ("POST", "/api/search/run"), ("DELETE", "/api/tracks/1"), ("PATCH", "/api/x"),
    ]:  # fmt: skip
        assert client.request(method, path, headers=headers).status_code == 403
    assert client.get("/api/settings", headers=headers).status_code == 200


def test_demo_posts_exempt_from_header_but_not_host(client):
    del client.headers["X-JobRescue"]
    assert client.post("/demo/no-such-page").status_code != 403
    assert client.post("/demo/no-such-page", headers={"Host": "evil.example"}).status_code == 403


def test_no_cors_and_hardening_headers(client):
    r = client.get("/api/settings", headers={"Origin": "https://evil.example"})
    assert not [h for h in r.headers if h.startswith("access-control")]
    preflight = client.options(
        "/api/settings", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "PUT"}
    )
    assert not [h for h in preflight.headers if h.startswith("access-control")]
    assert r.headers["x-frame-options"] == "SAMEORIGIN" and r.headers["cache-control"] == "no-store"


def test_secrets_never_leave(client, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr("jobrescue.llm.client", lambda: (_ for _ in ()).throw(RuntimeError("offline")))
    bodies = [client.put("/api/settings/api-key", json={"api_key": f"  {FAKE_KEY}\n"}).text]
    # Rejected input must not be echoed either.
    bodies.append(client.put("/api/settings/api-key", json={"key": FAKE_KEY}).text)
    bodies.append(client.put("/api/settings/api-key", json={"api_key": [FAKE_KEY]}).text)
    bodies.append(client.put("/api/settings", json={"effort": FAKE_KEY}).text)
    config.set_secret("site:x", "pw-value-xyz")
    with db.session() as conn:
        conn.execute(
            "INSERT INTO site_accounts (host, email, secret_name, created_at) VALUES ('x.example','asha.rao@example.com','site:x','t')"
        )
    for path in ("health", "settings", "profile", "tracks", "filters", "companies", "search/status", "jobs",
                 "applications", "answers", "accounts", "demo/submissions"):  # fmt: skip
        r = client.get(f"/api/{path}")
        assert r.status_code == 200, path
        bodies.append(r.text)
    bodies.append(client.post("/api/settings/test-key").text)
    joined = "\n".join(bodies)
    assert FAKE_KEY not in joined and "pw-value-xyz" not in joined and "site:x" not in joined
    assert FAKE_KEY not in caplog.text
    assert config.get_secret(config.API_KEY_SECRET) == FAKE_KEY
    assert FAKE_KEY.encode() not in config.db_path().read_bytes()


# --- files --------------------------------------------------------------------


def test_screenshots_served_and_contained(client):
    (config.screenshots_dir() / "shot-1.png").write_bytes(b"\x89PNG")
    (config.screenshots_dir() / "notes.txt").write_text("private")
    (config.data_dir() / "outside.png").write_bytes(b"secret-bytes")
    (config.screenshots_dir() / "link.png").symlink_to(config.data_dir() / "outside.png")
    ok = client.get("/files/screenshots/shot-1.png")
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/png"
    for name in ("missing.png", "notes.txt", "link.png", "..%2Foutside.png", "%2e%2e%2foutside.png", "..%5Coutside.png",
                 "..%2fsecrets.json", "%2Fetc%2Fpasswd", "a%00.png", "%2e%2e"):  # fmt: skip
        r = client.get(f"/files/screenshots/{name}")
        assert r.status_code == 404, name
        assert b"secret-bytes" not in r.content


def test_static_ui(client, tmp_path, monkeypatch):
    monkeypatch.setattr(files, "STATIC_DIR", tmp_path / "static")
    assert "Job Rescue is running" in client.get("/").text
    (tmp_path / "static").mkdir()
    (tmp_path / "private.txt").write_text("private")
    (tmp_path / "static/index.html").write_text("<p>ui</p>")
    (tmp_path / "static/app.js").write_text("1")
    assert client.get("/").text == client.get("/jobs/3").text == "<p>ui</p>"
    assert client.get("/app.js").headers["content-type"].startswith("text/javascript")
    assert client.get("/missing.js").status_code == 404
    assert "private" not in client.get("/..%2Fprivate.txt").text
    assert client.get("/a%00b").status_code == 200  # falls back to the UI, no crash
    assert client.get("/demo", follow_redirects=False).headers["location"] == "/demo/"
    r = client.get("/api/nope")
    assert r.status_code == 404 and r.json()["detail"]


def test_missing_modules_give_503(client, monkeypatch):
    services.set_search_runner(None)
    services.set_apply_manager(None)
    monkeypatch.setitem(__import__("sys").modules, "jobrescue.apply.manager", None)
    r = client.get("/api/search/status")  # the stub module has no SearchRunner
    assert r.status_code == 503 and "search" in r.json()["detail"].lower()
    app_id = repo.create_application(add_job(), None, "review", True).id
    assert client.post(f"/api/applications/{app_id}/cancel").status_code == 503


# --- lifespan -----------------------------------------------------------------


def test_startup_seeds_and_shutdown_stops_manager(monkeypatch, runner, manager, rematches):
    monkeypatch.setenv("JOBRESCUE_TESTING", "1")
    with make_client():
        assert rematches == ["seed"] and not manager.stopped
    assert manager.stopped


def test_startup_closes_interrupted_applications(monkeypatch, runner, manager, rematches):
    monkeypatch.setenv("JOBRESCUE_TESTING", "1")
    ids = [repo.create_application(add_job(), None, "review", True).id for _ in range(3)]
    repo.update_application(ids[1], status="submitting")
    repo.update_application(ids[2], status="submitted")
    with make_client():
        apps = [repo.get_application(i) for i in ids]
    assert [a.status for a in apps] == ["failed", "failed", "submitted"]
    assert "check your email" in apps[1].error and "check your email" not in apps[0].error


async def test_periodic_search(monkeypatch):
    from jobrescue import app as app_module

    started = []

    async def start():
        started.append(1)

    clock = iter(range(0, 10_000, 30))
    monkeypatch.setattr(app_module.services, "start_search", start)
    monkeypatch.setattr(app_module, "time", type("T", (), {"monotonic": staticmethod(lambda: next(clock))}))

    async def run_for(seconds):
        task = asyncio.create_task(app_module.periodic_search(tick_seconds=0.001))
        await asyncio.sleep(seconds)
        task.cancel()

    await run_for(0.05)
    assert started == []
    config.save_settings(config.get_settings().model_copy(update={"search_interval_minutes": 1}))
    await run_for(0.1)
    assert started


# --- SSE ----------------------------------------------------------------------


async def test_sse_framing_and_cleanup():
    stream = event_stream(ping_seconds=0.02)
    assert await anext(stream) == "event: ping\ndata: {}\n\n"
    events.publish("application", {"id": 7, "status": "running", "note": "a\nb"})
    frame = await anext(stream)
    head, data, *rest = frame.split("\n")
    assert head == "event: application" and rest == ["", ""]
    assert json.loads(data.removeprefix("data: ")) == {"id": 7, "status": "running", "note": "a\nb"}
    assert (await anext(stream)).startswith("event: ping")
    before = len(events._subscribers)
    await stream.aclose()
    assert len(events._subscribers) == before - 1


async def test_close_streams_ends_the_stream():
    from jobrescue.api.events import close_streams

    stream = event_stream()
    await anext(stream)
    close_streams()
    assert [frame async for frame in stream] == []


def test_sse_over_real_server(monkeypatch, runner, manager, rematches):
    from jobrescue.__main__ import _Server
    from jobrescue.app import create_app

    monkeypatch.delenv("JOBRESCUE_TESTING", raising=False)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = _Server(uvicorn.Config(create_app(), log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.01)
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/api/events"
        with httpx.Client(trust_env=False, timeout=5) as http, http.stream("GET", url) as r:
            assert r.headers["content-type"].startswith("text/event-stream")
            lines = r.iter_lines()
            assert next(lines) == "event: ping"
            events.publish_threadsafe("jobs", {"changed": 2})
            seen = [next(lines) for _ in range(4)]
            assert seen == ["data: {}", "", "event: jobs", 'data: {"changed": 2}']
            # An open stream must not hold up shutdown.
            server.should_exit = True
            thread.join(timeout=5)
            assert not thread.is_alive()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()
