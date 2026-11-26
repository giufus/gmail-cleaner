"""Cache SQLite locale dei mittenti: evita di rileggere tutta la casella ogni volta."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id            TEXT PRIMARY KEY,
    thread_id     TEXT,
    from_raw      TEXT,
    address       TEXT,
    host          TEXT,
    internal_date INTEGER,
    label_ids     TEXT,
    applied_label TEXT,   -- etichetta di dominio già applicata da questa app
    gone          INTEGER NOT NULL DEFAULT 0  -- messaggio non più esistente in Gmail
);
CREATE INDEX IF NOT EXISTS idx_messages_host ON messages(host);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def known_ids(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT id FROM messages")}


def insert_messages(conn: sqlite3.Connection, rows: Iterable[tuple]) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO messages"
        " (id, thread_id, from_raw, address, host, internal_date, label_ids)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        rows,
    )


def mark_applied(conn: sqlite3.Connection, ids: Iterable[str], label: str) -> None:
    conn.executemany("UPDATE messages SET applied_label = ? WHERE id = ?", ((label, i) for i in ids))


def mark_gone(conn: sqlite3.Connection, ids: Iterable[str]) -> None:
    conn.executemany("UPDATE messages SET gone = 1 WHERE id = ?", ((i,) for i in ids))


def live_messages(conn: sqlite3.Connection) -> list[tuple[str, str | None, str | None, str | None]]:
    """(id, address, host, applied_label) dei messaggi ancora esistenti."""
    return conn.execute(
        "SELECT id, address, host, applied_label FROM messages WHERE gone = 0"
        " AND COALESCE(label_ids, '') NOT LIKE '%TRASH%'"
        " AND COALESCE(label_ids, '') NOT LIKE '%SPAM%'"
    ).fetchall()


def live_label_rows(conn: sqlite3.Connection) -> list[tuple[str | None, str | None, int | None]]:
    """(applied_label, label_ids, internal_date) dei messaggi ancora esistenti."""
    return conn.execute(
        "SELECT applied_label, label_ids, internal_date FROM messages WHERE gone = 0"
        " AND COALESCE(label_ids, '') NOT LIKE '%TRASH%'"
        " AND COALESCE(label_ids, '') NOT LIKE '%SPAM%'"
    ).fetchall()


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))
