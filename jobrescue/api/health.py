from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request

from .. import config, repo
from . import session

router = APIRouter()


def _browsers_dir() -> Path:
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if custom == "0":  # Playwright's switch for "inside the package"
        package = importlib.import_module("playwright")
        return Path(package.__file__ or "").parent / "driver" / "package" / ".local-browsers"
    if custom:
        return Path(custom).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def playwright_ready() -> bool:
    """Is Chromium installed? Looks at the disk only; never starts the driver."""
    try:
        importlib.import_module("playwright")
        return any(p.is_dir() and any(p.iterdir()) for p in _browsers_dir().glob("chromium-*"))
    except (ImportError, OSError):
        return False


def _browser_view() -> bool:
    try:
        from .. import browserview

        return bool(browserview.status()["enabled"])
    except Exception:
        return False


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    server = config.server_mode()
    if server and not session.is_valid(request.cookies.get(session.COOKIE_NAME)):
        return {"ok": True, "version": config.VERSION, "server_mode": True}
    source = config.credential_source()
    return {
        "ok": True,
        "version": config.VERSION,
        "data_dir": str(config.data_dir()),
        "api_key_set": bool(source),
        "credential_source": source,
        "has_profile": config.get_profile().is_minimal(),
        "tracks": len(repo.list_tracks()),
        "playwright_ready": playwright_ready(),
        "server_mode": server,
        "browser_view": _browser_view(),
    }
