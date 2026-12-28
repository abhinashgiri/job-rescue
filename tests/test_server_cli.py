"""`python -m jobrescue --server`: start conditions, and the real uvicorn setup."""

import os
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from jobrescue import __main__ as cli
from jobrescue.api import session
from test_core_support import manager, rematches, runner  # noqa: F401

PASSWORD = "correct-horse-battery-staple-test"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    # main() writes these itself; setting them first makes monkeypatch restore them.
    monkeypatch.setenv("JOBRESCUE_MODE", "")
    monkeypatch.setenv("JOBRESCUE_BASE_URL", "")
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.setattr(session, "_sessions", session.SessionStore())
    monkeypatch.setattr(session, "_limiter", session.LoginLimiter())


@pytest.fixture
def started(monkeypatch):
    seen = []
    monkeypatch.setattr(cli._Server, "run", lambda self: seen.append(self))
    return seen


@pytest.mark.parametrize("value, word", [("", "not set"), ("hunter2-abc", "too short")])
@pytest.mark.parametrize("by_env", [True, False])
def test_refuses_without_a_password(monkeypatch, capsys, started, value, word, by_env):
    monkeypatch.setenv("JOBRESCUE_PASSWORD", value)
    if by_env:
        monkeypatch.setenv("JOBRESCUE_MODE", "server")
    with pytest.raises(SystemExit) as stop:
        cli.main([] if by_env else ["--server"])
    out = "".join(capsys.readouterr())
    assert stop.value.code == 2 and not started
    assert "JOBRESCUE_PASSWORD" in out and "12 characters" in out and word in out
    assert not value or value not in out


def test_server_start(monkeypatch, capsys, started):
    monkeypatch.setenv("JOBRESCUE_PASSWORD", PASSWORD)
    monkeypatch.setenv("PORT", "9123")
    cli.main(["--server"])
    server = started[0]
    assert (server.config.host, server.config.port, server.open_url) == ("0.0.0.0", 9123, "")
    assert server.config.proxy_headers is False
    assert os.environ["JOBRESCUE_MODE"] == "server" and os.environ["JOBRESCUE_BASE_URL"] == "http://127.0.0.1:9123"
    out = capsys.readouterr().out
    assert "server mode" in out and "WARNING" in out and PASSWORD not in out
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "jobs.example.test")
    out = cli.server_banner(1)
    assert "jobs.example.test" in out and "WARNING" not in out and os.environ["JOBRESCUE_HOME"] in out


def test_local_start_ignores_the_environment(monkeypatch, started):
    monkeypatch.setenv("PORT", "9123")
    monkeypatch.setenv("JOBRESCUE_PUBLIC_HOST", "jobs.example.test")
    cli.main([])
    server = started[0]
    assert (server.config.host, server.config.port) == ("127.0.0.1", 8787)
    assert server.open_url == "http://127.0.0.1:8787"


def test_port_choice(monkeypatch):
    monkeypatch.setenv("PORT", "9123")
    assert cli.parse_args(["--server", "--port", "9000"]).port == 9000
    for bad in ("x", "0", "70000"):
        monkeypatch.setenv("PORT", bad)
        with pytest.raises(SystemExit) as stop:
            cli.parse_args(["--server"])
        assert stop.value.code == 2
    monkeypatch.setenv("PORT", "")
    assert cli.parse_args(["--server"]).port == 8787


def test_forwarded_headers_over_real_server(monkeypatch, runner, manager, rematches):  # noqa: F811
    """uvicorn must hand over the true TCP peer: a client-written X-Forwarded-For neither
    passes for the agent's browser nor resets the login limit."""
    from jobrescue.app import create_app

    monkeypatch.setenv("JOBRESCUE_MODE", "server")
    monkeypatch.setenv("JOBRESCUE_PASSWORD", PASSWORD)
    monkeypatch.setenv("JOBRESCUE_PUBLIC_HOST", "jobs.example.test")
    peers = []
    app = create_app()

    async def recording(scope, receive, send):
        if scope["type"] == "http":
            peers.append(scope["client"][0])
        await app(scope, receive, send)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = cli._Server(uvicorn.Config(recording, **{**cli.uvicorn_options(True, 1), "log_level": "error"}))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.01)
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        with httpx.Client(trust_env=False, timeout=5, base_url=base, headers={"X-JobRescue": "1"}) as http:
            assert http.get("/demo/").status_code == 200
            assert http.get("/demo/", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 303
            assert http.get("/demo/", headers={"Host": "jobs.example.test"}).status_code == 303
            codes = [
                http.post("/api/login", json={"password": "wrong"}, headers={"X-Forwarded-For": f"9.9.9.{i}, 1.1.1.1"}).status_code
                for i in range(6)
            ]
            assert codes == [401] * 5 + [429]
            assert set(session._limiter._by_address) == {"1.1.1.1"}
            assert set(peers) == {"127.0.0.1"}
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()
