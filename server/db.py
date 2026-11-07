"""SQLite: one shared control file, one file per account (02 4.3).

An account's data file is opened only through ``account()``. Isolation between accounts is
the file boundary, so no query can forget a ``WHERE account_id``; deleting an account is
deleting its folder. Schema changes only ever add.
"""

import re
import sqlite3
from contextlib import contextmanager

from server import settings

ACCOUNT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

CONTROL_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, account TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS notice_acceptances(account TEXT NOT NULL, meeting TEXT NOT NULL,
    version TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS audit(at REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL);
"""

ACCOUNT_SCHEMA = """
CREATE TABLE IF NOT EXISTS decks(id TEXT PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL,
    page_count INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, error TEXT, warning TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS pages(deck_id TEXT NOT NULL, no INTEGER NOT NULL, label TEXT NOT NULL,
    text TEXT NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL, PRIMARY KEY(deck_id, no));
CREATE TABLE IF NOT EXISTS meetings(id TEXT PRIMARY KEY, customer TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '', language TEXT NOT NULL DEFAULT 'ko', translate INTEGER NOT NULL DEFAULT 0,
    coaching INTEGER NOT NULL DEFAULT 1, deck_ids TEXT NOT NULL DEFAULT '[]', started REAL NOT NULL,
    ended REAL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS turns(meeting TEXT NOT NULL, seq INTEGER NOT NULL, t_start REAL NOT NULL,
    t_end REAL NOT NULL, text TEXT NOT NULL, lang TEXT NOT NULL, rms_db REAL, tags TEXT NOT NULL DEFAULT '',
    translation TEXT, translation_lang TEXT, received REAL NOT NULL, PRIMARY KEY(meeting, seq));
CREATE TABLE IF NOT EXISTS cards(id TEXT PRIMARY KEY, meeting TEXT NOT NULL, kind TEXT NOT NULL,
    heard_seq INTEGER, verdict TEXT, lines TEXT NOT NULL DEFAULT '[]', pages TEXT NOT NULL DEFAULT '[]',
    created REAL NOT NULL, done REAL, dropped TEXT, follow TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS notes(meeting TEXT NOT NULL, t REAL NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS goals(meeting TEXT NOT NULL, id TEXT NOT NULL, position INTEGER NOT NULL,
    label TEXT NOT NULL, question TEXT NOT NULL, done_when TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open', summary TEXT NOT NULL DEFAULT '', seq INTEGER,
    quote TEXT NOT NULL DEFAULT '', asked_seq INTEGER, user_edited INTEGER NOT NULL DEFAULT 0,
    final INTEGER NOT NULL DEFAULT 0, next_question TEXT NOT NULL DEFAULT '', updated REAL,
    PRIMARY KEY(meeting, id));
CREATE TABLE IF NOT EXISTS keypoints(meeting TEXT NOT NULL, id TEXT NOT NULL, position INTEGER NOT NULL,
    text TEXT NOT NULL, page TEXT NOT NULL DEFAULT '', covered_seq INTEGER, quote TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(meeting, id));
CREATE TABLE IF NOT EXISTS events(meeting TEXT, name TEXT NOT NULL, value REAL, at REAL NOT NULL);
"""


def _open(path, schema):
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA secure_delete=ON")  # a deleted transcript is overwritten, not left in free pages
    connection.executescript(schema)
    _add_columns(connection)
    return connection


ADDED_COLUMNS = {"cards": [("follow", "TEXT NOT NULL DEFAULT ''"), ("refused", "TEXT NOT NULL DEFAULT ''")],
                 "meetings": [("planned_minutes", "INTEGER NOT NULL DEFAULT 60"),
                              ("calendar_event_id", "TEXT NOT NULL DEFAULT ''"), ("last_token", "REAL")],
                 "decks": [("brief", "TEXT NOT NULL DEFAULT ''")],
                 "accounts": [("email", "TEXT"), ("status", "TEXT NOT NULL DEFAULT 'active'"),
                              ("minutes_limit", "INTEGER"), ("retention_days", "INTEGER"),
                              ("theme", "TEXT NOT NULL DEFAULT ''")]}


def _add_columns(connection):
    """Columns added after a file was created: schema changes only ever add."""
    for table, columns in ADDED_COLUMNS.items():
        have = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        if not have:
            continue
        for name, kind in columns:
            if name not in have:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


@contextmanager
def control():
    connection = _open(settings.DATA_DIR / "control.db", CONTROL_SCHEMA)
    try:
        yield connection
    finally:
        connection.close()


def account_dir(account_id):
    if not ACCOUNT_ID.match(account_id or ""):
        raise ValueError("bad account id")
    return settings.DATA_DIR / "accounts" / account_id


@contextmanager
def account(account_id):
    """The one way to an account's data."""
    connection = _open(account_dir(account_id) / "data.db", ACCOUNT_SCHEMA)
    try:
        yield connection
    finally:
        connection.close()


def account_file(account_id, name):
    """A file of the account kept next to its database (the calendar token). Only fixed names."""
    if name not in {"calendar_token.json"}:
        raise ValueError("unknown account file")
    return account_dir(account_id) / name


def rows(cursor):
    return [dict(row) for row in cursor.fetchall()]
