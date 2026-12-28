"""Passwords for accounts created on employer sites.

They are generated here, kept in the local secret store, and typed into the page by the
app. The model only ever learns that a password was typed.
"""

from __future__ import annotations

import html
import secrets
import string
from urllib.parse import quote, quote_plus

from .. import config, db

MASK = "•••"
_SPECIAL = "!@#$%*"
_LENGTH = 16  # long enough to be strong, short enough for sites that cap at 16-20


def secret_name(host: str) -> str:
    return f"site_password:{host.lower()}"


def generate_password() -> str:
    """Random, with every character class that sign-up forms usually insist on."""
    classes = [string.ascii_uppercase, string.ascii_lowercase, string.digits, _SPECIAL]
    chars = [secrets.choice(c) for c in classes]
    chars += [secrets.choice("".join(classes)) for _ in range(_LENGTH - len(chars))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _stored(host: str) -> str:
    with db.session() as conn:
        row = conn.execute("SELECT secret_name FROM site_accounts WHERE host = ?", (host.lower(),)).fetchone()
    return (config.get_secret(row["secret_name"]) or "") if row else ""


def has_site_password(host: str) -> bool:
    """Whether `site_password` would reuse a password rather than create one."""
    return bool(_stored(host))


def site_password(host: str, email: str) -> tuple[str, bool]:
    """The password for this host, creating and recording one if there is none.

    Returns (password, newly_generated).
    """
    host = host.lower()
    stored = _stored(host)
    if stored:
        return stored, False
    name = secret_name(host)
    password = generate_password()
    config.set_secret(name, password)
    with db.session() as conn:
        conn.execute(
            "INSERT INTO site_accounts (host, email, secret_name, created_at) VALUES (?,?,?,?) "
            "ON CONFLICT(host) DO UPDATE SET email = excluded.email, secret_name = excluded.secret_name, "
            "created_at = excluded.created_at",
            (host, email, name, db.now()),
        )
    return password, True


class Redactor:
    """Replaces known secrets in any text before it is shown, stored or sent to the model."""

    def __init__(self) -> None:
        self._forms: set[str] = set()

    def add(self, secret: str) -> None:
        self._forms |= {secret, quote(secret), quote(secret, safe=""), quote_plus(secret), html.escape(secret)}

    def __call__(self, text: str) -> str:
        for form in sorted(self._forms, key=len, reverse=True):
            text = text.replace(form, MASK)
        return text
