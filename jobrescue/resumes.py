"""Resume storage and text extraction (PDF, DOCX, TXT, MD)."""

from __future__ import annotations

import logging
import os
import re
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from . import config

log = logging.getLogger(__name__)

SUPPORTED_SUFFIXES = (".pdf", ".docx", ".txt", ".md")
MAX_BYTES = 10 * 1024 * 1024
_MAX_XML_BYTES = 20 * 1024 * 1024  # a small .docx can unzip to gigabytes

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


def display_name(filename: str) -> str:
    """The last path component of whatever the browser sent, without control characters."""
    base = PurePosixPath(filename.replace("\\", "/")).name
    return "".join(ch for ch in base if ch.isprintable()).strip()


def suffix_of(filename: str) -> str:
    return Path(filename).suffix.lower()


def safe_name(filename: str) -> str:
    base = display_name(filename)
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(base).stem).strip("._-")[:80] or "resume"
    return stem + suffix_of(base)


def store(track_id: int, filename: str, data: bytes) -> Path:
    path = config.resumes_dir() / f"track-{track_id}-{safe_name(filename)}"
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return path


def delete_stored(path: str) -> None:
    """Delete a stored resume; ignores anything outside the resumes folder."""
    if not path:
        return
    target = Path(path).resolve()
    if target.parent != config.resumes_dir().resolve():
        return
    try:
        target.unlink(missing_ok=True)
    except OSError:
        log.warning("could not delete an old resume file")


def extract_text(path: str | Path) -> str:
    """Plain text of a resume, or "" when the file cannot be read. Never raises."""
    path = Path(path)
    try:
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            text = _pdf_text(path)
        elif suffix == ".docx":
            text = _docx_text(path)
        elif suffix in (".txt", ".md"):
            text = _decode(path.read_bytes())
        else:
            return ""
        return _clean(text)
    except Exception as exc:
        log.warning("could not read text from a resume (%s)", type(exc).__name__)
        return ""


def _pdf_text(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(path)
    if reader.is_encrypted:
        reader.decrypt("")  # many "protected" PDFs open with an empty password
    return "\n\n".join(page.extract_text() or "" for page in reader.pages)


def _docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        # Contact details often sit in the page header.
        parts = sorted(n for n in names if re.fullmatch(r"word/header\d*\.xml", n))
        parts.append("word/document.xml")
        parts += sorted(n for n in names if re.fullmatch(r"word/footer\d*\.xml", n))
        texts = []
        for name in parts:
            if archive.getinfo(name).file_size > _MAX_XML_BYTES:
                raise ValueError("document part too large")
            xml = archive.read(name)
            if b"<!DOCTYPE" in xml:
                raise ValueError("unexpected DTD")
            out: list[str] = []
            _walk_docx(ElementTree.fromstring(xml), out)
            texts.append("".join(out).strip())
    return "\n".join(t for t in texts if t)


def _walk_docx(node: ElementTree.Element, out: list[str]) -> None:
    if node.tag == _MC_FALLBACK:  # repeats the text of the preferred rendering
        return
    if node.tag == _W + "p":
        out.append("\n")
    elif node.tag == _W + "t":
        out.append(node.text or "")
    elif node.tag == _W + "tab":
        out.append("\t")
    elif node.tag in (_W + "br", _W + "cr"):
        out.append("\n")
    for child in node:
        _walk_docx(child, out)


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def _clean(text: str) -> str:
    # Some PDFs yield lone surrogates, which SQLite cannot store.
    text = text.encode("utf-8", "replace").decode("utf-8").replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text.replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()
