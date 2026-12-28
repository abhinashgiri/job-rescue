"""The browser view's WebSocket <-> TCP bridge, against a fake VNC server on loopback."""

import asyncio
import contextlib
import logging
import socket
import sys
import threading
import types

import pytest
import uvicorn
import websockets
from fastapi import FastAPI
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import jobrescue.api
from jobrescue import browserview

GOOD = "good-token"
ORIGIN = "http://testserver"


class FakeVnc:
    """A listening socket; the test accepts and talks by hand."""

    def __init__(self):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.listener.settimeout(5)
        self.port = self.listener.getsockname()[1]
        self.peers = []

    def accept(self):
        peer, _ = self.listener.accept()
        peer.settimeout(5)
        self.peers.append(peer)
        return peer

    def nobody_connected(self):
        self.listener.settimeout(0.1)
        try:
            self.accept()
        except TimeoutError:
            return True
        return False

    def close(self):
        for sock in (self.listener, *self.peers):
            sock.close()


def read_exactly(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(65536)
        assert chunk, "the bridge closed early"
        data += chunk
    return bytes(data)


def ended(sock):
    """True once the bridge has closed its side (EOF or reset)."""
    try:
        while sock.recv(65536):
            pass
        return True
    except ConnectionError:
        return True
    except TimeoutError:
        return False


@pytest.fixture
def session_module(monkeypatch):
    try:
        from jobrescue.api import session as module
    except ImportError:
        module = types.ModuleType("jobrescue.api.session")
        module.COOKIE_NAME = "jr_session"
        monkeypatch.setitem(sys.modules, "jobrescue.api.session", module)
        monkeypatch.setattr(jobrescue.api, "session", module, raising=False)
    tokens = {GOOD}
    monkeypatch.setattr(module, "is_valid", lambda token: token in tokens, raising=False)
    return types.SimpleNamespace(cookie=module.COOKIE_NAME, tokens=tokens)


@pytest.fixture
def server_env(monkeypatch):
    monkeypatch.setenv("JOBRESCUE_MODE", "server")


@pytest.fixture
def vnc(monkeypatch, server_env):
    fake = FakeVnc()
    monkeypatch.setenv("JOBRESCUE_VNC_PORT", str(fake.port))
    yield fake
    fake.close()


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(browserview.router)
    return app


@pytest.fixture
def client(app, session_module):
    with TestClient(app) as client:
        client.jr_cookie = session_module.cookie
        yield client
    assert browserview._current is None


def connect(client, *, origin=ORIGIN, token=GOOD, subprotocols=("binary",)):
    headers = {}
    if origin is not None:
        headers["origin"] = origin
    if token is not None:
        headers["cookie"] = f"{client.jr_cookie}={token}"
    return client.websocket_connect("/browser/ws", headers=headers, subprotocols=list(subprotocols))


# --- carrying bytes ---------------------------------------------------------


def test_bytes_flow_both_ways(client, vnc):
    with connect(client) as ws:
        assert ws.accepted_subprotocol == "binary"
        peer = vnc.accept()
        peer.sendall(b"RFB 003.008\n")
        assert ws.receive_bytes() == b"RFB 003.008\n"
        ws.send_bytes(b"\x00\xff keys")
        assert read_exactly(peer, 7) == b"\x00\xff keys"


def test_subprotocol_is_only_chosen_when_offered(client, vnc):
    with connect(client, subprotocols=()) as ws:
        assert ws.accepted_subprotocol is None


def test_large_payloads(client, vnc):
    payload = bytes(range(256)) * 4096 * 3  # 3 MiB
    with connect(client) as ws:
        peer = vnc.accept()
        sender = threading.Thread(target=peer.sendall, args=(payload,))
        sender.start()
        got = bytearray()
        while len(got) < len(payload):
            got += ws.receive_bytes()
        sender.join(5)
        assert bytes(got) == payload

        step = 256 * 1024
        for start in range(0, len(payload), step):
            ws.send_bytes(payload[start:start + step])
        assert read_exactly(peer, len(payload)) == payload


def test_vnc_end_closes_the_viewer(client, vnc):
    with connect(client) as ws:
        peer = vnc.accept()
        peer.sendall(b"last")
        peer.close()
        assert ws.receive_bytes() == b"last"
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_bytes()
        assert closed.value.code == 1000


def test_viewer_end_closes_the_vnc_connection(client, vnc):
    with connect(client) as ws:
        peer = vnc.accept()
        ws.send_bytes(b"bye")
    assert read_exactly(peer, 3) == b"bye"
    assert ended(peer)


@pytest.mark.parametrize("send,code", [
    (lambda ws: ws.send_bytes(b"x" * (browserview.MAX_FRAME + 1)), 1009),
    (lambda ws: ws.send_text("hello"), 1003),
])
def test_odd_frames_end_the_view(client, vnc, send, code):
    with connect(client) as ws:
        peer = vnc.accept()
        send(ws)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_bytes()
        assert closed.value.code == code
        assert ended(peer)


def test_a_second_viewer_replaces_the_first(client, vnc):
    with connect(client) as first:
        first_peer = vnc.accept()
        with connect(client) as second:
            second_peer = vnc.accept()
            with pytest.raises(WebSocketDisconnect) as closed:
                first.receive_bytes()
            assert closed.value.code == browserview.REPLACED
            assert ended(first_peer)
            second_peer.sendall(b"still here")
            assert second.receive_bytes() == b"still here"


def test_logging_out_ends_an_open_view(client, vnc, session_module, monkeypatch):
    monkeypatch.setattr(browserview, "SESSION_CHECK_SECONDS", 0.02)
    with connect(client) as ws:
        peer = vnc.accept()
        peer.sendall(b"hi")
        assert ws.receive_bytes() == b"hi"
        session_module.tokens.clear()
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_bytes()
        assert closed.value.code == 1008
        assert ended(peer)


def test_nothing_from_the_stream_is_logged(client, vnc, caplog):
    caplog.set_level(logging.DEBUG)
    with connect(client) as ws:
        peer = vnc.accept()
        ws.send_bytes(b"typed-secret")
        read_exactly(peer, 12)
        peer.sendall(b"screen-secret")
        ws.receive_bytes()
    assert "secret" not in caplog.text


# --- refusals ---------------------------------------------------------------


@pytest.mark.parametrize("env,kwargs", [
    ({"JOBRESCUE_MODE": ""}, {}),
    ({"JOBRESCUE_BROWSER_VIEW": "0"}, {}),
    ({}, {"token": None}),
    ({}, {"token": "wrong"}),
    ({}, {"origin": None}),
    ({}, {"origin": ""}),
    ({}, {"origin": "null"}),
    ({}, {"origin": "https://evil.example"}),
    ({}, {"origin": "http://testserver.evil.example"}),
    ({}, {"origin": "http://testserver:8080"}),
    ({}, {"origin": "http://testserver@evil.example"}),
    ({}, {"origin": "http://["}),
], ids=str)
def test_refused_before_the_handshake(client, vnc, monkeypatch, env, kwargs):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(WebSocketDisconnect) as refused:
        with connect(client, **kwargs):
            pytest.fail("the handshake was accepted")
    assert refused.value.code == 1008
    assert vnc.nobody_connected()


def test_no_session_module_means_no_session(app, vnc, monkeypatch):
    monkeypatch.setitem(sys.modules, "jobrescue.api.session", None)
    monkeypatch.delattr(jobrescue.api, "session", raising=False)
    with TestClient(app) as client, pytest.raises(WebSocketDisconnect) as refused:
        client.jr_cookie = "jr_session"
        with connect(client):
            pytest.fail("the handshake was accepted")
    assert refused.value.code == 1008


def test_1011_when_nothing_listens(client, vnc):
    vnc.close()
    with connect(client) as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_bytes()
    assert closed.value.code == 1011


@pytest.mark.parametrize("content", [None, "", "\n"])
def test_1011_when_the_vnc_password_cannot_be_read(client, vnc, monkeypatch, tmp_path, content):
    path = tmp_path / "vnc-password"
    if content is not None:
        path.write_text(content)
    monkeypatch.setenv("JOBRESCUE_VNC_PASSWORD_FILE", str(path))
    with connect(client) as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_bytes()
    assert closed.value.code == 1011
    assert vnc.nobody_connected()
    path.write_text("Abcd1234\n")
    with connect(client) as ws:
        vnc.accept().sendall(b"RFB")
        assert ws.receive_bytes() == b"RFB"


# --- status -----------------------------------------------------------------


def test_status(vnc, monkeypatch):
    assert browserview.status() == {"enabled": True, "running": True}
    vnc.close()
    assert browserview.status() == {"enabled": True, "running": False}
    monkeypatch.setenv("JOBRESCUE_BROWSER_VIEW", "0")
    assert browserview.status() == {"enabled": False, "running": False}
    monkeypatch.setenv("JOBRESCUE_MODE", "")
    assert browserview.status() == {"enabled": False, "running": False}


# --- over a real server and socket ------------------------------------------


@contextlib.asynccontextmanager
async def serve(app):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="critical", lifespan="off"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        await task


def dial(port, cookie, origin=None):
    return websockets.connect(
        f"ws://127.0.0.1:{port}/browser/ws", origin=origin or f"http://127.0.0.1:{port}",
        additional_headers={"Cookie": f"{cookie}={GOOD}"}, subprotocols=["binary"], proxy=None, max_size=None,
        compression=None,  # the backpressure test counts real bytes
    )


def bridge_tasks():
    return [t for t in asyncio.all_tasks() if t.get_name().startswith("browser-view-")]


async def test_real_server_refuses_with_403_and_carries_bytes(app, session_module, vnc):
    async with serve(app) as port:
        with pytest.raises(websockets.InvalidStatus) as refused:
            await dial(port, session_module.cookie, origin="https://evil.example")
        assert refused.value.response.status_code == 403
        async with dial(port, session_module.cookie) as ws:
            assert ws.subprotocol == "binary"
            peer = await asyncio.to_thread(vnc.accept)
            await ws.send(b"ping")
            assert await asyncio.to_thread(read_exactly, peer, 4) == b"ping"


async def test_real_server_slow_viewer_holds_back_the_vnc_side_and_leaves_nothing(app, session_module, vnc):
    async with serve(app) as port:
        ws = await dial(port, session_module.cookie)
        peer = await asyncio.to_thread(vnc.accept)
        peer.settimeout(0.5)

        def flood():
            sent = 0
            with contextlib.suppress(TimeoutError):
                while sent < 256 * 1024 * 1024:
                    sent += peer.send(b"\x5a" * 65536)
            return sent

        assert await asyncio.to_thread(flood) < 128 * 1024 * 1024  # stopped by backpressure, not by the end
        assert bridge_tasks()
        ws.transport.abort()  # the viewer vanishes without a closing handshake
        peer.settimeout(5)
        assert await asyncio.to_thread(ended, peer)
        for _ in range(100):
            if not bridge_tasks() and browserview._current is None:
                break
            await asyncio.sleep(0.02)
        assert not bridge_tasks() and browserview._current is None
