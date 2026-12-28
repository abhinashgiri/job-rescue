"""SQLite schema and small helpers. FOUNDATION file: see ARCHITECTURE.md before changing."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL            -- JSON
);

CREATE TABLE IF NOT EXISTS answers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    question   TEXT NOT NULL,
    answer     TEXT NOT NULL,
    scope      TEXT NOT NULL DEFAULT 'global',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tracks (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    title_keywords   TEXT NOT NULL DEFAULT '[]',   -- JSON list
    exclude_keywords TEXT NOT NULL DEFAULT '[]',   -- JSON list
    notes            TEXT NOT NULL DEFAULT '',
    resume_filename  TEXT NOT NULL DEFAULT '',
    resume_path      TEXT NOT NULL DEFAULT '',
    resume_text      TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS companies (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT NOT NULL,
    ats            TEXT NOT NULL,
    token          TEXT NOT NULL,
    careers_url    TEXT NOT NULL DEFAULT '',
    enabled        INTEGER NOT NULL DEFAULT 1,
    source         TEXT NOT NULL DEFAULT 'user',
    last_ok_at     TEXT NOT NULL DEFAULT '',
    last_error     TEXT NOT NULL DEFAULT '',
    last_job_count INTEGER NOT NULL DEFAULT 0,
    UNIQUE (ats, token)
);

CREATE TABLE IF NOT EXISTS jobs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ats              TEXT NOT NULL,
    company          TEXT NOT NULL,
    company_token    TEXT NOT NULL,
    external_id      TEXT NOT NULL,
    title            TEXT NOT NULL,
    location         TEXT NOT NULL DEFAULT '',
    remote           INTEGER,                      -- NULL unknown, 0/1
    url              TEXT NOT NULL,
    apply_url        TEXT NOT NULL DEFAULT '',
    description_text TEXT NOT NULL DEFAULT '',
    department       TEXT NOT NULL DEFAULT '',
    posted_at        TEXT NOT NULL DEFAULT '',
    updated_at       TEXT NOT NULL DEFAULT '',
    pay              TEXT,                         -- JSON PayRange or NULL
    raw              TEXT NOT NULL DEFAULT '{}',
    first_seen_at    TEXT NOT NULL,
    last_seen_at     TEXT NOT NULL,
    closed_at        TEXT NOT NULL DEFAULT '',     -- set when a sweep no longer lists it
    track_id         INTEGER REFERENCES tracks(id) ON DELETE SET NULL,
    passed_filters   INTEGER NOT NULL DEFAULT 0,
    filter_reasons   TEXT NOT NULL DEFAULT '[]',
    filter_notes     TEXT NOT NULL DEFAULT '[]',
    fit              TEXT,                         -- JSON FitScore or NULL
    fit_track_id     INTEGER,                      -- track the fit was scored against
    user_state       TEXT NOT NULL DEFAULT 'new',  -- new | saved | hidden
    UNIQUE (ats, company_token, external_id)
);
CREATE INDEX IF NOT EXISTS jobs_match_idx ON jobs (passed_filters, user_state, closed_at);

CREATE TABLE IF NOT EXISTS applications (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id        INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    track_id      INTEGER REFERENCES tracks(id) ON DELETE SET NULL,
    status        TEXT NOT NULL DEFAULT 'queued',
    mode          TEXT NOT NULL DEFAULT 'review',
    dry_run       INTEGER NOT NULL DEFAULT 1,
    started_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    finished_at   TEXT NOT NULL DEFAULT '',
    summary       TEXT NOT NULL DEFAULT '',
    error         TEXT NOT NULL DEFAULT '',
    pending       TEXT,                            -- JSON PendingRequest or NULL
    filled        TEXT NOT NULL DEFAULT '[]',      -- JSON list[FilledField]
    steps         INTEGER NOT NULL DEFAULT 0,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS application_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    ts             TEXT NOT NULL,
    kind           TEXT NOT NULL,
    message        TEXT NOT NULL DEFAULT '',
    data           TEXT NOT NULL DEFAULT '{}',
    screenshot     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS app_events_idx ON application_events (application_id, id);

-- Accounts the agent created on employer sites. The password itself lives in the
-- secret store under secret_name, never here.
CREATE TABLE IF NOT EXISTS site_accounts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    host        TEXT NOT NULL UNIQUE,
    email       TEXT NOT NULL,
    secret_name TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

-- What the built-in practice board received (so the user can see a dry run land).
CREATE TABLE IF NOT EXISTS demo_submissions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_slug   TEXT NOT NULL,
    fields     TEXT NOT NULL,                      -- JSON
    files      TEXT NOT NULL DEFAULT '[]',         -- JSON list of {field, filename, size}
    created_at TEXT NOT NULL
);
"""


# Columns added after the first release. New columns go HERE (never into SCHEMA above), so
# a fresh database and an existing one take the same path: SCHEMA creates the base tables,
# then every entry whose column is missing is added. Entries: (table, column, column DDL).
MIGRATIONS: list[tuple[str, str, str]] = [
    ("applications", "stage", "TEXT NOT NULL DEFAULT ''"),
    ("applications", "stage_updated_at", "TEXT NOT NULL DEFAULT ''"),
    ("applications", "notes", "TEXT NOT NULL DEFAULT ''"),
    ("applications", "next_step", "TEXT NOT NULL DEFAULT ''"),
    ("applications", "follow_up_on", "TEXT NOT NULL DEFAULT ''"),
    ("applications", "cache_read_tokens", "INTEGER NOT NULL DEFAULT 0"),
    ("applications", "model", "TEXT NOT NULL DEFAULT ''"),
    ("companies", "config", "TEXT NOT NULL DEFAULT '{}'"),  # JSON object, see models.Company
    ("jobs", "notified_at", "TEXT NOT NULL DEFAULT ''"),  # set once the job needs no push alert any more
    ("applications", "origin", "TEXT NOT NULL DEFAULT 'user'"),  # user | autopilot | batch
]


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, ddl in MIGRATIONS:
        have = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def loads(text: str | None, default: Any = None) -> Any:
    if text is None or text == "":
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


_initialised: set[str] = set()


def connect() -> sqlite3.Connection:
    """Open a connection (creating the schema on first use for this data dir)."""
    path = config.db_path()
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    key = str(path)
    if key not in _initialised:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
        _initialised.add(key)
    return conn


@contextmanager
def session() -> Iterator[sqlite3.Connection]:
    """`with db.session() as conn:` commits on success, rolls back on error, closes."""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


# --- kv helpers (settings / profile / filters live here as JSON) ---------------


def kv_get(key: str, default: Any = None) -> Any:
    with session() as conn:
        row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return loads(row["value"], default) if row else default


def kv_set(key: str, value: Any) -> None:
    with session() as conn:
        conn.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, dumps(value)),
        )
