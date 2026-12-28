"""Shared test setup: every test gets a fresh, private data dir and no keychain."""

import os

import pytest


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBRESCUE_HOME", str(tmp_path / "jobrescue-home"))
    monkeypatch.setenv("JOBRESCUE_NO_KEYRING", "1")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("ANTHROPIC_PROFILE", raising=False)
    for var in ("JOBRESCUE_MODE", "JOBRESCUE_PASSWORD", "JOBRESCUE_PUBLIC_HOST", "RAILWAY_PUBLIC_DOMAIN",
                "JOBRESCUE_VNC_PORT", "JOBRESCUE_VNC_PASSWORD_FILE", "JOBRESCUE_BROWSER_VIEW", "JOBRESCUE_CHROMIUM_NO_SANDBOX"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "no-ant-profile"))
    yield
