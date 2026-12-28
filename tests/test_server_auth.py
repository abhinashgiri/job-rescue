"""Server mode: who gets in, and what is reachable before that."""

import logging
import re

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection
from starlette.websockets import WebSocket, WebSocketDisconnect

from jobrescue import config
from jobrescue.api import session
from jobrescue.app import create_app
from test_core_support import manager, rematches, runner  # noqa: F401

PASSWORD = "correct-horse-battery-staple-test"
WRONG = "wrong-guess-that-must-not-leak"
HOST = "jobs.example.test"
PEER = ("203.0.113.9", 40000)


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(session, "_sessions", session.SessionStore(clock))
    monkeypatch.setattr(session, "_limiter", session.LoginLimiter(clock))
    return clock


@pytest.fixture
def app(monkeypatch, clock, runner, manager, rematches):  # noqa: F811
    monkeypatch.setenv("JOBRESCUE_MODE", "server")
    monkeypatch.setenv("JOBRESCUE_PASSWORD", PASSWORD)
    monkeypatch.setenv("JOBRESCUE_PUBLIC_HOST", HOST)
    return create_app()


def visitor(app, base_url=f"https://{HOST}", peer=PEER, **kw):
    return TestClient(app, base_url=base_url, client=peer, headers={"X-JobRescue": "1"}, follow_redirects=False, **kw)


@pytest.fixture
def web(app):
    with visitor(app) as c:
        yield c


def login(c, password=PASSWORD, **headers):
    return c.post("/api/login", json={"password": password}, headers=headers)


# --- without a session ----------------------------------------------------------


def test_every_api_route_needs_a_session(app, web):
    open_routes = {("GET", "/api/session"), ("POST", "/api/login"), ("GET", "/api/health")}
    seen = set()
    for route in iter_route_contexts(app.routes):
        path = getattr(route, "path", None) or ""
        for method in getattr(route, "methods", None) or ():
            if not path.startswith(("/api", "/files", "/browser")) or (method, path) in open_routes:
                continue
            seen.add((method, path))
            r = web.request(method, re.sub(r"\{[^}]+\}", "1", path))
            assert r.status_code == 401 and r.json() == {"detail": "Log in first."}, (method, path)
            assert r.headers["cache-control"] == "no-store"
    assert len(seen) > 30 and ("GET", "/api/events") in seen and ("GET", "/files/screenshots/{name}") in seen


@pytest.mark.parametrize("path", ["/api", "/api/nope", "/api/session/x", "/api/login", "/api/health/", "/files/x.png",
                                  "/browser", "/browser/", "/browser/ws", "/browser/credentials",
                                  "/browser/anything"])  # fmt: skip
def test_unknown_protected_paths_401(web, path):
    assert web.get(path).status_code == 401


@pytest.mark.parametrize("path", ["/demo", "/demo/", "/demo/jobs/x", "/jobs/3", "/package.json", "/API/settings",
                                  "//api/settings", "/js/..%2Fpackage.json", "/browser-view/x.html"])  # fmt: skip
def test_other_pages_redirect_to_login(web, path):
    r = web.get(f"https://{HOST}{path}")
    assert r.status_code == 303 and r.headers["location"] == "/"


@pytest.mark.parametrize("path", ["/", "/index.html", "/app.js", "/styles.css", "/icon.svg", "/js/api.js", "/vendor/preact-htm.js"])
def test_login_page_assets_are_open(web, path):
    assert web.get(path).status_code == 200


def test_health_is_reduced(web):
    assert web.get("/api/health").json() == {"ok": True, "version": config.VERSION, "server_mode": True}
    login(web)
    full = web.get("/api/health").json()
    assert full["server_mode"] is True and isinstance(full["browser_view"], bool) and "data_dir" in full


def test_bad_cookie_is_no_session(web):
    for value in ("", "x", "None", '"'):
        assert web.get("/api/settings", headers={"Cookie": f"jr_session={value}"}).status_code == 401


# --- with one -------------------------------------------------------------------


def test_login_opens_everything(web):
    assert web.get("/api/session").json() == {"server_mode": True, "authenticated": False}
    r = login(web)
    assert r.status_code == 200 and r.json() == {"authenticated": True}
    assert web.get("/api/session").json() == {"server_mode": True, "authenticated": True}
    for path in ("settings", "profile", "tracks", "jobs", "applications", "accounts"):
        assert web.get(f"/api/{path}").status_code == 200
    (config.screenshots_dir() / "a.png").write_bytes(b"\x89PNG")
    shot = web.get("/files/screenshots/a.png")
    assert shot.status_code == 200 and shot.headers["cache-control"] == "no-store"
    secret = web.get("/browser/credentials")
    assert secret.json() == {"password": ""} and secret.headers["cache-control"] == "no-store"
    assert web.get("/demo/").status_code == 200
    assert web.get("/jobs/3").status_code == 200
    for path in ("/api/nope", "/files/nope", "/browser/nope"):
        r = web.get(path)
        assert r.status_code == 404 and r.json()["detail"], path


def test_cookie_attributes(app, web):
    header = login(web).headers["set-cookie"].lower()
    parts = {p.strip() for p in header.split(";")}
    assert {"httponly", "samesite=strict", "path=/", "secure", "max-age=604800"} <= parts
    assert not any(p.startswith("domain") for p in parts)
    # The browser's copy slides with the server's.
    assert "max-age=604800" in web.get("/api/session").headers["set-cookie"].lower()

    def secure(base_url, **headers):
        return "secure" in login(visitor(app, base_url), **headers).headers["set-cookie"].lower()

    assert secure(f"http://{HOST}")  # public name, even if the proxy does not say https
    assert not secure("http://127.0.0.1:8787")
    assert secure("http://127.0.0.1:8787", **{"X-Forwarded-Proto": "https"})


def test_logout(web, monkeypatch):
    closed = []
    monkeypatch.setattr(session, "close_streams", lambda: closed.append(1))
    login(web)
    token = web.cookies[session.COOKIE_NAME]
    r = web.post("/api/logout")
    assert r.status_code == 200 and "max-age=0" in r.headers["set-cookie"].lower() and closed
    assert not session.is_valid(token)
    assert web.get("/api/settings", headers={"Cookie": f"jr_session={token}"}).status_code == 401
    assert web.post("/api/logout").status_code == 401


def test_new_login_replaces_the_old_session(web):
    login(web)
    old = web.cookies[session.COOKIE_NAME]
    login(web)
    assert web.cookies[session.COOKIE_NAME] != old and not session.is_valid(old)


def test_sessions_expire_and_slide(web, clock):
    login(web)
    for _ in range(3):
        clock.now += session.SESSION_SECONDS - 1
        assert web.get("/api/settings").status_code == 200
    clock.now += session.SESSION_SECONDS
    assert web.get("/api/settings").status_code == 401


def test_session_store(clock):
    a, b = session.create(), session.create()
    assert a != b and len(a) >= 43 and session.is_valid(a) and not session.is_valid(None) and not session.is_valid("")
    clock.now += session.SESSION_SECONDS + 1
    c = session.create()
    assert set(session._sessions._expiry) == {c}  # expired ones are purged
    session.destroy("unknown")
    session.destroy_all()
    assert not session.is_valid(c)


# --- the password ---------------------------------------------------------------


@pytest.mark.parametrize("value", [None, "", "short", "elevenchars"])
def test_short_password_never_authenticates(app, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("JOBRESCUE_PASSWORD")
    else:
        monkeypatch.setenv("JOBRESCUE_PASSWORD", value)
    assert not session.check_password(value or "")
    assert login(visitor(app), value or "").status_code == 401


def test_check_password(monkeypatch):
    monkeypatch.setenv("JOBRESCUE_PASSWORD", "pässwörd-längre")
    assert session.check_password("pässwörd-längre")
    for wrong in ("", "pässwörd-längr", "pässwörd-längre ", "PÄSSWÖRD-LÄNGRE", "\ud800"):
        assert not session.check_password(wrong)


def test_password_is_never_echoed(app, caplog):
    caplog.set_level(logging.DEBUG)
    seen = []
    with visitor(app, raise_server_exceptions=False) as c:
        for kw in (
            {"json": {"password": WRONG}},
            {"json": {"password": [WRONG]}},
            {"json": {"password": {WRONG: WRONG}}},
            {"json": {"pass": WRONG}},
            {"json": {WRONG: 1}},
            {"json": WRONG},
            {"content": f'{{"password": "{WRONG}"'},
            {"content": b"\xff" + WRONG.encode()},
            {"data": {"password": WRONG}},
            {"content": "[" * 4000 + WRONG},
            {"json": {"password": WRONG * 200}},
            {"json": {"password": PASSWORD}},
        ):
            seen.append(c.post("/api/login", **kw))
    assert [r.status_code for r in seen] == [401] + [422] * 9 + [413, 200]
    text = "\n".join(r.text + str(r.headers) for r in seen) + caplog.text + "".join(str(r.__dict__) for r in caplog.records)
    assert WRONG not in text and PASSWORD not in text
    assert "failed login from 203.0.113.9" in caplog.text


# --- rate limit -----------------------------------------------------------------


def test_lockout_doubles_and_resets(web, clock, monkeypatch):
    for _ in range(5):
        assert login(web, WRONG).status_code == 401
    checks = []
    real = session.check_password
    monkeypatch.setattr(session, "check_password", lambda p: checks.append(1) or real(p))
    r = login(web)  # the right password does not help during a lockout, and is not looked at
    assert r.status_code == 429 and r.headers["retry-after"] == "30" and not checks
    assert "set-cookie" not in r.headers
    waits = []
    for _ in range(7):
        clock.now += int(login(web).headers["retry-after"])
        assert login(web, WRONG).status_code == 401
        waits.append(int(login(web).headers["retry-after"]))
    assert waits == [60, 120, 240, 480, 900, 900, 900]
    clock.now += 900
    assert login(web).status_code == 200
    for _ in range(4):
        assert login(web, WRONG).status_code == 401
    assert login(web).status_code == 200


def test_lockout_is_global_too(app):
    for i in range(5):
        assert login(visitor(app, peer=(f"203.0.113.{i}", 1)), WRONG).status_code == 401
    assert login(visitor(app, peer=("198.51.100.7", 1))).status_code == 429


def test_limiter_per_address_and_bounded(clock):
    limiter = session.LoginLimiter(clock)
    for _ in range(5):
        limiter.failed("a")
    limiter._everyone = session._Failures()
    assert limiter.retry_after("a") == 30 and limiter.retry_after("b") == 0
    for i in range(limiter.MAX_ADDRESSES + 50):
        limiter.failed(f"n{i}")
    assert len(limiter._by_address) == limiter.MAX_ADDRESSES
    clock.now += limiter.FORGET_AFTER
    assert limiter.retry_after("a") == 0
    limiter.failed("a")
    assert len(limiter._by_address) == 1 and limiter._everyone.count == 1


def test_lockout_does_not_touch_a_live_session(app, web):
    login(web)
    other = visitor(app)
    for _ in range(6):
        login(other, WRONG)
    assert web.get("/api/settings").status_code == 200


# --- client address -------------------------------------------------------------


@pytest.mark.parametrize(
    "peer, forwarded, expected",
    [
        ("203.0.113.9", [], "203.0.113.9"),
        ("8.8.8.8", ["1.1.1.1"], "8.8.8.8"),  # a public peer is believed about nobody
        ("127.0.0.1", ["1.1.1.1"], "1.1.1.1"),
        ("10.0.0.2", ["6.6.6.6, 1.1.1.1"], "1.1.1.1"),  # the client may send the first hops itself
        ("10.0.0.2", ["1.1.1.1", "9.9.9.9"], "9.9.9.9"),
        ("100.64.0.3", ["1.1.1.1"], "1.1.1.1"),
        ("::1", ["[2606:4700::1]:443"], "2606:4700::1"),
        ("::ffff:10.0.0.2", ["1.1.1.1:5000"], "1.1.1.1"),
        ("10.0.0.2", ["1.1.1.1, garbage"], "10.0.0.2"),
        ("10.0.0.2", [""], "10.0.0.2"),
        ("10.0.0.2", [], "10.0.0.2"),
        (None, ["1.1.1.1"], "unknown"),
    ],
)
def test_client_address(peer, forwarded, expected):
    scope = {
        "type": "http", "client": (peer, 1) if peer else None,
        "headers": [(b"x-forwarded-for", v.encode()) for v in forwarded],
    }  # fmt: skip
    assert session.client_address(scope) == session.client_address(HTTPConnection(scope)) == expected


# --- host, headers, practice board ----------------------------------------------


@pytest.mark.parametrize("host, ok", [
    (HOST, True), (f"{HOST}:443", True), (HOST.upper(), True), ("127.0.0.1:8787", True), ("localhost", True),
    ("evil.example", False), (f"{HOST}.evil.example", False), (f"evil.{HOST}", False), (f"{HOST}:", False),
    (f"{HOST}:80@evil.example", False), (f"{HOST}\n", False), ("", False),
])  # fmt: skip
def test_host_allowlist(web, host, ok):
    assert web.get("/api/session", headers={"Host": host}).status_code == (200 if ok else 403)


def test_public_host_means_nothing_in_local_mode(app, monkeypatch):
    monkeypatch.setenv("JOBRESCUE_MODE", "")
    assert visitor(app).get("/api/session").status_code == 403


def test_header_rule_covers_login_and_logout(web):
    del web.headers["X-JobRescue"]
    assert login(web).status_code == 403
    assert login(web, **{"X-JobRescue": "1"}).status_code == 200
    assert web.post("/api/logout").status_code == 403
    assert web.get("/api/settings").status_code == 200


def test_security_headers(app):
    plain = visitor(app, f"http://{HOST}")
    assert "strict-transport-security" not in plain.get("/").headers
    for path in ("/", "/api/session", "/api/settings", "/jobs/3"):  # errors and redirects included
        r = plain.get(path, headers={"X-Forwarded-Proto": "https"})
        assert r.headers["strict-transport-security"] == "max-age=31536000"
        assert r.headers["x-frame-options"] == "SAMEORIGIN" and r.headers["x-content-type-options"] == "nosniff"
    assert plain.get("/api/session").headers["cache-control"] == "no-store"


@pytest.mark.parametrize("base_url, peer, headers, ok", [
    ("http://127.0.0.1:8787", "127.0.0.1", {}, True),
    ("http://localhost:8787", "::1", {}, True),
    (f"https://{HOST}", "127.0.0.1", {}, False),
    ("http://127.0.0.1:8787", "172.17.0.1", {}, False),
    ("http://127.0.0.1:8787", "203.0.113.9", {}, False),
    ("http://127.0.0.1:8787", "203.0.113.9", {"X-Forwarded-For": "127.0.0.1"}, False),
    ("http://127.0.0.1:8787", "127.0.0.1", {"X-Forwarded-For": "203.0.113.9"}, False),
    ("http://127.0.0.1:8787", "127.0.0.1", {"X-Forwarded-Proto": "https"}, False),
])  # fmt: skip
def test_demo_only_for_the_containers_own_browser(app, base_url, peer, headers, ok):
    c = visitor(app, base_url, (peer, 1))
    assert c.get("/demo/", headers=headers).status_code == (200 if ok else 303)
    assert (c.post("/demo/no-such-page", headers=headers).status_code == 303) is not ok
    assert c.get("/api/settings", headers=headers).status_code == 401  # the exemption is for /demo alone


# --- websockets -----------------------------------------------------------------


def test_websocket_host_rule(app):
    async def echo(ws: WebSocket):
        await ws.accept()
        await ws.send_text(await ws.receive_text())
        await ws.close()

    app.router.add_websocket_route("/ws-test", echo)
    app.router.routes.insert(0, app.router.routes.pop())
    c = visitor(app)
    with c.websocket_connect(f"wss://{HOST}/ws-test") as ws:
        ws.send_text("hi")
        assert ws.receive_text() == "hi"
    with pytest.raises(WebSocketDisconnect) as refused:
        with c.websocket_connect(f"wss://{HOST}/ws-test", headers={"Host": "evil.example"}):
            pass
    assert refused.value.code == 1008


# --- local mode -----------------------------------------------------------------


def test_local_mode_has_no_login(app, monkeypatch):
    monkeypatch.delenv("JOBRESCUE_MODE")
    c = visitor(app, "http://127.0.0.1:8787")
    assert c.get("/api/session").json() == {"server_mode": False, "authenticated": True}
    assert login(c).status_code == 404 and c.post("/api/logout").status_code == 404
    for path in ("/api/settings", "/demo/", "/jobs/3"):
        r = c.get(path, headers={"X-Forwarded-Proto": "https"})
        assert r.status_code == 200 and "strict-transport-security" not in r.headers
        assert session.COOKIE_NAME not in r.headers.get("set-cookie", "")
