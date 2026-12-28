"""The viewer page, its assets, and the container files (static checks only)."""

import re
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

import jobrescue.api
from jobrescue import browserview, config

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "jobrescue" / "static"
VIEWER = STATIC / "browser-view"
NOVNC = STATIC / "vendor" / "novnc"


@pytest.fixture
def client(monkeypatch):
    try:
        from jobrescue.api import session as module
    except ImportError:
        module = types.ModuleType("jobrescue.api.session")
        module.COOKIE_NAME = "jr_session"
        monkeypatch.setitem(sys.modules, "jobrescue.api.session", module)
        monkeypatch.setattr(jobrescue.api, "session", module, raising=False)
    monkeypatch.setattr(module, "is_valid", lambda token: token == "good", raising=False)
    app = FastAPI()
    app.include_router(browserview.router)
    client = TestClient(app, follow_redirects=False)
    client.login = lambda: client.cookies.set(module.COOKIE_NAME, "good")
    return client


def test_page_in_server_mode(client, monkeypatch):
    monkeypatch.setenv("JOBRESCUE_MODE", "server")
    assert client.get("/browser/").status_code == 401
    client.login()
    page = client.get("/browser/")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert 'src="/browser-view/viewer.js"' in page.text and 'data-view="on"' in page.text
    assert client.get("/browser").headers["location"] == "/browser/"
    monkeypatch.setenv("JOBRESCUE_BROWSER_VIEW", "0")
    assert 'data-view="off"' in client.get("/browser/").text


def test_no_page_in_local_mode(client):
    client.login()
    assert client.get("/browser/").status_code == 404
    assert client.get("/browser").status_code == 404


def test_vnc_password_file(monkeypatch, tmp_path):
    assert config.vnc_password() == "" and not config.vnc_password_configured()
    path = tmp_path / "vnc-password"
    monkeypatch.setenv("JOBRESCUE_VNC_PASSWORD_FILE", str(path))
    assert config.vnc_password() == "" and config.vnc_password_configured()
    path.write_text("Abcd1234\n")
    assert config.vnc_password() == "Abcd1234"
    path.write_bytes(b"\xff\xfe")
    assert config.vnc_password() == ""


def test_credentials(client, monkeypatch, tmp_path, caplog):
    caplog.set_level("DEBUG")
    path = tmp_path / "vnc-password"
    path.write_text("Abcd1234\n")
    monkeypatch.setenv("JOBRESCUE_VNC_PASSWORD_FILE", str(path))
    client.login()
    assert client.get("/browser/credentials").status_code == 404  # local mode
    monkeypatch.setenv("JOBRESCUE_MODE", "server")
    reply = client.get("/browser/credentials")
    assert reply.status_code == 200 and reply.json() == {"password": "Abcd1234"}
    assert reply.headers["cache-control"] == "no-store"
    monkeypatch.delenv("JOBRESCUE_VNC_PASSWORD_FILE")
    assert client.get("/browser/credentials").json() == {"password": ""}
    client.cookies.clear()
    refused = client.get("/browser/credentials")
    assert refused.status_code == 401 and "Abcd1234" not in refused.text + caplog.text


def test_assets_exist_and_stay_on_this_server():
    assert (NOVNC / "core" / "rfb.js").is_file() and (NOVNC / "LICENSE.txt").is_file()
    script = (VIEWER / "viewer.js").read_text("utf-8")
    code = re.sub(r"^\s*//.*$", "", script, flags=re.MULTILINE)
    assert not re.search(r"https?://", code)
    page = (VIEWER / "viewer.html").read_text("utf-8")
    assert "//" not in page.replace("<!doctype", "")
    for path in re.findall(r'(?:src|href)="(/[^"]+)"', page) + re.findall(r'from "(/[^"]+)"', script):
        assert (STATIC / path.lstrip("/")).is_file(), path


def test_every_vendored_import_resolves():
    for file in NOVNC.rglob("*.js"):
        for target in re.findall(r'''^(?:import|export)\b[^;]*?from\s+["']([^"']+)["']''', file.read_text("utf-8"), re.M):
            assert (file.parent / target).is_file(), f"{file.name}: {target}"


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_viewer_js_parses():
    result = subprocess.run(["node", "--check", str(VIEWER / "viewer.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(not shutil.which("bash"), reason="bash is not installed")
def test_entrypoint_parses_and_keeps_vnc_shut():
    script = ROOT / "deploy" / "entrypoint.sh"
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    code = re.sub(r"^\s*#.*$", "", script.read_text("utf-8"), flags=re.MULTILINE)
    assert "-localhost" in code and '-rfbauth "$VNC_AUTH_FILE"' in code and "-nopw" not in code
