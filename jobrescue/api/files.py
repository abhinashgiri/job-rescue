"""Screenshots, and the single-page UI."""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from .. import config

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

# Windows can map .js to text/plain in its registry; with nosniff that would block the UI.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")

_PLACEHOLDER = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Job Rescue</title>
<body><h1>Job Rescue is running</h1><p>The interface files are missing from this copy of the app.</p></body></html>"""

router = APIRouter()


@router.get("/files/screenshots/{name}")
def screenshot(name: str) -> FileResponse:
    root = config.screenshots_dir().resolve()
    path = (root / name).resolve() if re.fullmatch(r"[A-Za-z0-9._-]+\.(png|jpe?g|webp)", name) else None
    if path is None or path.parent != root or not path.is_file():
        raise HTTPException(404, "Screenshot not found.")
    return FileResponse(path, headers={"Cache-Control": "no-store"})


@router.get("/{path:path}")
def static_or_index(path: str) -> Response:
    """Registered last: static assets, and index.html for the UI's own paths."""
    if path == "demo":  # the catch-all runs before Starlette's own trailing-slash redirect
        return RedirectResponse("/demo/")
    if path.split("/", 1)[0] in ("api", "files", "demo", "browser"):
        raise HTTPException(404, "Not found.")
    root = STATIC_DIR.resolve()
    index = root / "index.html"
    # no-cache = revalidate, so an updated copy of the app never runs on stale scripts.
    headers = {"Cache-Control": "no-cache"}
    if path:
        try:
            target = (root / path).resolve()
            if target.is_relative_to(root) and target.is_file():
                return FileResponse(target, headers=headers)
        except (OSError, ValueError):  # e.g. a NUL byte in the path
            pass
        if Path(path).suffix:
            raise HTTPException(404, "Not found.")
    if index.is_file():
        return FileResponse(index, headers=headers)
    return HTMLResponse(_PLACEHOLDER, headers=headers)
