"""The mailbox that emailed codes are read from: write-only values, a login test, a switch."""

from __future__ import annotations

import asyncio
import re
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import config
from ..apply import emailcodes

router = APIRouter(prefix="/email-access")

_HOST = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]", re.I)
# imaplib sends the user name as it is, so nothing with a meaning in the IMAP protocol may pass.
_USER = re.compile(r"[^\s\"\\(){}%*\x00-\x20\x7f]{1,254}")
_GOOGLE_APP_PASSWORD = re.compile(r"([a-z]{4} ){3}[a-z]{4}")


class EmailAccessIn(BaseModel):
    """An empty string removes a value; a field that is not sent stays as it is."""

    imap_host: Optional[str] = None
    imap_port: Optional[int | str] = None
    imap_user: Optional[str] = None
    imap_password: Optional[str] = None
    enabled: Optional[bool] = None


class EmailAccessOut(BaseModel):
    enabled: bool
    tested: bool  # the saved values have logged in once
    saved: list[str]  # names of the stored values
    host: str
    port: int
    user_hint: str


class TestOut(BaseModel):
    ok: bool
    detail: str


def _user_hint(user: str) -> str:
    name, at, domain = user.rpartition("@")
    name = name if at else user
    return f"{name[: min(2, max(0, len(name) - 1))]}…{at}{domain if at else ''}" if user else ""


def _state() -> EmailAccessOut:
    values = {name: config.get_secret(name) or "" for name in emailcodes.SECRETS}
    port = values["imap_port"]
    return EmailAccessOut(
        enabled=emailcodes.enabled(),
        tested=emailcodes.tested() and emailcodes.credentials() is not None,
        saved=[name for name, value in values.items() if value],
        host=values["imap_host"],
        port=int(port) if port.isdigit() else emailcodes.DEFAULT_PORT,
        user_hint=_user_hint(values["imap_user"]),
    )


def _clean(body: EmailAccessIn) -> dict[str, str]:
    """The values that were sent, checked. Messages never repeat a value."""
    sent = {n: str(v).strip() for n in emailcodes.SECRETS if (v := getattr(body, n)) is not None}
    if host := sent.get("imap_host"):
        if not _HOST.fullmatch(host):
            raise HTTPException(422, "The server must be a host name such as imap.example.com.")
        sent["imap_host"] = host.lower()
    if port := sent.get("imap_port"):
        if not (port.isascii() and port.isdigit() and 1 <= int(port[:6]) <= 65535):
            raise HTTPException(422, "The port must be a number from 1 to 65535.")
        sent["imap_port"] = str(int(port))
    if (user := sent.get("imap_user")) and not (user.isascii() and _USER.fullmatch(user)):
        raise HTTPException(422, "That does not look like a mailbox user name.")
    if password := sent.get("imap_password"):
        if not (password.isascii() and password.isprintable() and len(password) <= 500):
            raise HTTPException(422, "The password holds characters this app cannot send. Use an app password.")
        if _GOOGLE_APP_PASSWORD.fullmatch(password):
            sent["imap_password"] = password.replace(" ", "")  # shown in groups of four, typed without
    return sent


def _set_enabled(on: bool) -> None:
    settings = config.get_settings()
    if settings.email_codes_enabled != on:
        config.save_settings(settings.model_copy(update={"email_codes_enabled": on}))


@router.get("")
def get_email_access() -> EmailAccessOut:
    return _state()


@router.put("")
def put_email_access(body: EmailAccessIn) -> EmailAccessOut:
    sent = _clean(body)
    changed = {n: v for n, v in sent.items() if v != (config.get_secret(n) or "")}
    if changed:
        # The saved password belongs to the server and user it was entered for. Without this,
        # whoever can use this page could have it sent to a server of their own.
        if set(changed) - {"imap_password"} and "imap_password" not in sent:
            changed["imap_password"] = ""
        emailcodes.set_tested(False)
        _set_enabled(False)
        if not changed.get("imap_password", "-"):
            config.delete_secret("imap_password")  # first, so it never sits next to a new host
        for name, value in changed.items():
            if value:
                config.set_secret(name, value)
            else:
                config.delete_secret(name)
    if body.enabled:
        if not (emailcodes.tested() and emailcodes.credentials()):
            raise HTTPException(409, "Test the mailbox first. It can be switched on once the test has passed.")
        _set_enabled(True)
    elif body.enabled is False:
        _set_enabled(False)
    return _state()


@router.post("/test")
async def test_email_access() -> TestOut:
    creds = emailcodes.credentials()
    if creds is None:
        raise HTTPException(409, "Save the server, the user name and the password first.")
    try:
        await asyncio.to_thread(emailcodes.check_login, creds)
    except emailcodes.MailboxError as exc:
        return TestOut(ok=False, detail=str(exc))
    except Exception:  # noqa: BLE001 - its text could hold what was sent
        return TestOut(ok=False, detail="The mailbox could not be opened.")
    if emailcodes.credentials() != creds:
        return TestOut(ok=False, detail="The saved values changed during the test. Test again.")
    emailcodes.set_tested(True)
    return TestOut(ok=True, detail="Logged in, and the inbox can be read.")
