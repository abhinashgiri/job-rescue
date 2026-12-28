from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from .. import db, repo, resumes
from ..models import ACTIVE_STATUSES, Track, TrackIn
from .deps import clean_words, rematch, require_track

router = APIRouter(prefix="/tracks")

_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
}


def _columns(body: TrackIn) -> tuple[str, str, str, str]:
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Give the role a name.")
    return (
        name,
        db.dumps(clean_words(body.title_keywords)),
        db.dumps(clean_words(body.exclude_keywords)),
        body.notes.strip(),
    )


@router.get("")
def list_tracks() -> list[Track]:
    return repo.list_tracks()


@router.post("")
async def create_track(body: TrackIn) -> Track:
    if not clean_words(body.title_keywords):
        # A role with no title words matches nothing; its own name is the obvious first word.
        body = body.model_copy(update={"title_keywords": [body.name]})
    columns = _columns(body)
    with db.session() as conn:
        cur = conn.execute(
            "INSERT INTO tracks (name, title_keywords, exclude_keywords, notes, created_at) VALUES (?,?,?,?,?)",
            (*columns, db.now()),
        )
        track_id = cur.lastrowid
    await rematch()
    return require_track(track_id)


@router.put("/{track_id}")
async def update_track(track_id: int, body: TrackIn) -> Track:
    require_track(track_id)
    columns = _columns(body)
    with db.session() as conn:
        conn.execute(
            "UPDATE tracks SET name = ?, title_keywords = ?, exclude_keywords = ?, notes = ? WHERE id = ?",
            (*columns, track_id),
        )
    await rematch()
    return require_track(track_id)


@router.delete("/{track_id}")
async def delete_track(track_id: int) -> dict[str, bool]:
    track = require_track(track_id)
    marks = ",".join("?" * len(ACTIVE_STATUSES))
    with db.session() as conn:
        busy = conn.execute(
            f"SELECT 1 FROM applications WHERE track_id = ? AND status IN ({marks})", (track_id, *ACTIVE_STATUSES)
        ).fetchone()
        if busy:
            raise HTTPException(409, "An application is using this role. Finish or cancel it first.")
        conn.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
    resumes.delete_stored(track.resume_path)
    await rematch()
    return {"ok": True}


@router.post("/{track_id}/resume")
async def upload_resume(track_id: int, file: UploadFile = File(...)) -> Track:
    track = require_track(track_id)
    filename = resumes.display_name(file.filename or "")
    if resumes.suffix_of(filename) not in resumes.SUPPORTED_SUFFIXES:
        raise HTTPException(422, "Unsupported file type. Upload a PDF, DOCX, TXT or MD file.")
    data = await file.read(resumes.MAX_BYTES + 1)
    if len(data) > resumes.MAX_BYTES:
        raise HTTPException(413, "The resume is larger than 10 MB.")
    if not data:
        raise HTTPException(422, "The file is empty.")
    path = resumes.store(track_id, filename, data)
    text = await asyncio.to_thread(resumes.extract_text, path)
    with db.session() as conn:
        conn.execute(
            "UPDATE tracks SET resume_filename = ?, resume_path = ?, resume_text = ? WHERE id = ?",
            (filename, str(path), text, track_id),
        )
    if track.resume_path and Path(track.resume_path) != path:
        resumes.delete_stored(track.resume_path)
    return require_track(track_id)


@router.get("/{track_id}/resume")
def download_resume(track_id: int) -> FileResponse:
    track = require_track(track_id)
    if not track.resume_path or not Path(track.resume_path).is_file():
        raise HTTPException(404, "This role has no resume yet.")
    return FileResponse(
        track.resume_path,
        filename=track.resume_filename,
        media_type=_MEDIA_TYPES.get(resumes.suffix_of(track.resume_path), "application/octet-stream"),
    )
