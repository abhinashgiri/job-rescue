import imaplib
import json
import logging
import socket
import ssl

import pytest
from fastapi.testclient import TestClient

from emailcodes_fake import PASSWORD, USER, VALUES, FakeImap
from jobrescue import config
from jobrescue.app import create_app
from jobrescue.apply import emailcodes

URL = "/api/email-access"


@pytest.fixture
def client():
    with TestClient(create_app(), base_url="http://127.0.0.1:8787", headers={"X-JobRescue": "1"}) as c:
        yield c


@pytest.fixture
def imap(monkeypatch):
    fake = FakeImap().install(monkeypatch)
    yield fake
    fake.stop()


def test_off_by_default_and_write_only(client, imap, caplog):
    caplog.set_level(logging.DEBUG)
    assert client.get(URL).json() == {"enabled": False, "tested": False, "saved": [], "host": "", "port": 993, "user_hint": ""}
    assert client.get("/api/settings").json()["email_codes_enabled"] is False
    body = client.put(URL, json=VALUES).json()
    assert body == {"enabled": False, "tested": False, "saved": ["imap_host", "imap_user", "imap_password"],
                    "host": "imap.example.com", "port": 993, "user_hint": "as…@example.com"}
    assert client.put(URL, json={"enabled": True}).status_code == 409
    assert client.post(f"{URL}/test").json() == {"ok": True, "detail": "Logged in, and the inbox can be read."}
    imap.assert_only_read()
    assert client.put(URL, json={"enabled": True}).json()["enabled"] is True
    assert emailcodes.enabled()
    pages = [client.get(p).text for p in (URL, "/api/settings", "/api/health")]
    assert not [p for p in pages if PASSWORD in p or USER in p]
    assert PASSWORD not in caplog.text and USER not in caplog.text
    body = client.put(URL, json=dict.fromkeys(VALUES, "")).json()
    assert body["saved"] == [] and not body["enabled"] and config.get_secret("imap_password") is None


def test_a_saved_password_never_follows_to_another_server(client, imap):
    client.put(URL, json=VALUES)
    client.post(f"{URL}/test")
    client.put(URL, json={"enabled": True})
    assert client.put(URL, json={"imap_host": VALUES["imap_host"]}).json()["enabled"] is True  # nothing changed
    body = client.put(URL, json={"imap_host": "imap.evil.example"}).json()
    assert body["saved"] == ["imap_host", "imap_user"] and not body["enabled"] and not body["tested"]
    assert client.post(f"{URL}/test").status_code == 409


def test_the_general_settings_cannot_switch_on_what_was_not_tested(client):
    client.put(URL, json=VALUES)
    client.put("/api/settings", json={"email_codes_enabled": True})
    assert not emailcodes.enabled() and client.get(URL).json()["enabled"] is False


@pytest.mark.parametrize("field,value", [
    ("imap_host", "imap"), ("imap_host", "127.0.0.1"), ("imap_host", "[::1]"), ("imap_host", "https://imap.example.com"),
    ("imap_host", "imap.example.com:993"), ("imap_host", "a b.example"), ("imap_host", "x\r\ny.example"),
    ("imap_port", 0), ("imap_port", 65536), ("imap_port", "99x"), ("imap_port", -1),
    ("imap_user", "a b"), ("imap_user", 'a"b'), ("imap_user", "a\r\nX LOGOUT"), ("imap_user", "a{5}"),
    ("imap_password", "secret-ø"), ("imap_password", "secret-\r\nX LOGOUT"),
])
def test_validation(client, field, value):
    reply = client.put(URL, json={field: value})
    assert reply.status_code == 422
    assert "secret-" not in reply.text and client.get(URL).json()["saved"] == []


def test_wrong_types_are_not_echoed(client):
    reply = client.put(URL, json={"imap_password": ["secret-value"]})
    assert reply.status_code == 422 and "secret-value" not in reply.text


def test_port_and_spaced_app_password(client):
    client.put(URL, json={"imap_port": "1993", "imap_password": "abcd efgh ijkl mnop"})
    assert config.get_secret("imap_password") == "abcdefghijklmnop" and client.get(URL).json()["port"] == 1993
    assert client.put(URL, json={"imap_port": ""}).json()["port"] == 993


@pytest.mark.parametrize("reply,expected", [
    ("NO [AUTHENTICATIONFAILED] Invalid credentials (Failure)", "refused this user name and password"),
    ("NO [ALERT] Your account is not enabled for IMAP use.", "IMAP access is switched off"),
    ("NO [ALERT] Application-specific password required", "wants an app password"),
])
def test_login_problems(client, imap, reply, expected):
    imap.login_reply = reply
    client.put(URL, json=VALUES)
    body = client.post(f"{URL}/test").json()
    assert body["ok"] is False and expected in body["detail"] and client.get(URL).json()["tested"] is False


@pytest.mark.parametrize("error,expected", [
    (socket.gaierror(-2, "x"), "no server called"), (TimeoutError(), "did not answer"),
    (ssl.SSLCertVerificationError("x"), "No secure connection"), (imaplib.IMAP4.abort("x"), "did not answer"),
    (RuntimeError(PASSWORD), "could not be opened"),
])
def test_connection_problems(client, monkeypatch, error, expected):
    def fail(*a, **k):
        raise error

    monkeypatch.setattr(imaplib, "IMAP4_SSL", fail)
    client.put(URL, json=VALUES)
    body = client.post(f"{URL}/test").json()
    assert body["ok"] is False and expected in body["detail"] and PASSWORD not in json.dumps(body)


def test_needs_the_app_header():
    with TestClient(create_app(), base_url="http://127.0.0.1:8787") as c:
        assert c.put(URL, json=VALUES).status_code == 403 and c.post(f"{URL}/test").status_code == 403
