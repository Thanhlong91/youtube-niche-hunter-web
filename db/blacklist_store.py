"""
db/blacklist_store.py
SQLite-based channel blacklist — channels to skip in Outlier Hunter.
"""
from __future__ import annotations
from db.session_store import DB_PATH, _db_lock
import sqlite3


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init_blacklist_table():
    with _db_lock:
        with _conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS channel_blacklist (
                    channel_id   TEXT PRIMARY KEY,
                    channel_name TEXT,
                    added_at     TEXT DEFAULT (datetime('now','localtime'))
                )
            """)
            conn.commit()


def add_to_blacklist(channel_id: str, channel_name: str = "") -> None:
    init_blacklist_table()
    with _db_lock:
        with _conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO channel_blacklist (channel_id, channel_name) VALUES (?,?)",
                (channel_id, channel_name)
            )
            conn.commit()


def remove_from_blacklist(channel_id: str) -> None:
    init_blacklist_table()
    with _db_lock:
        with _conn() as conn:
            conn.execute("DELETE FROM channel_blacklist WHERE channel_id=?", (channel_id,))
            conn.commit()


def get_blacklist() -> set[str]:
    init_blacklist_table()
    with _conn() as conn:
        rows = conn.execute("SELECT channel_id FROM channel_blacklist").fetchall()
    return {r["channel_id"] for r in rows}


def get_blacklist_full() -> list[dict]:
    init_blacklist_table()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT channel_id, channel_name, added_at FROM channel_blacklist ORDER BY added_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def is_blacklisted(channel_id: str) -> bool:
    return channel_id in get_blacklist()
