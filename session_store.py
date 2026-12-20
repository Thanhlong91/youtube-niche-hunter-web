"""
db/session_store.py
SQLite-based session/result store: saves deep scan results & keyword history.
Thread-safe with WAL mode and write lock for concurrent access.
"""
from __future__ import annotations

import sqlite3
import json
import threading

from config import DB_PATH

_db_lock = threading.Lock()
_db_init_done = False


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(str(DB_PATH), timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    return c


def init_session_tables():
    global _db_init_done
    if _db_init_done:
        return
    with _db_lock:
        with _conn() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS scan_sessions (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                keyword     TEXT,
                mode        TEXT,
                scanned_at  TEXT DEFAULT (datetime('now','localtime')),
                row_count   INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS session_channels (
                session_id  INTEGER REFERENCES scan_sessions(id) ON DELETE CASCADE,
                channel_id  TEXT,
                data_json   TEXT,
                PRIMARY KEY (session_id, channel_id)
            );

            CREATE TABLE IF NOT EXISTS keyword_history (
                keyword     TEXT PRIMARY KEY,
                used_at     TEXT DEFAULT (datetime('now','localtime')),
                use_count   INTEGER DEFAULT 1
            );
            """)
        _db_init_done = True


# ── Keyword History ──────────────────────────────────────────────────────────

def add_keyword_history(keyword: str):
    init_session_tables()
    with _conn() as conn:
        conn.execute("""
            INSERT INTO keyword_history (keyword, used_at, use_count)
            VALUES (?, datetime('now','localtime'), 1)
            ON CONFLICT(keyword) DO UPDATE SET
                used_at   = datetime('now','localtime'),
                use_count = use_count + 1
        """, (keyword,))
        conn.commit()


def get_keyword_history(limit: int = 15) -> list[str]:
    init_session_tables()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT keyword FROM keyword_history ORDER BY used_at DESC LIMIT ?",
            (limit,)
        ).fetchall()
    return [r["keyword"] for r in rows]


# ── Session Save/Restore ─────────────────────────────────────────────────────

def save_session(keyword: str, mode: str, channels: list) -> int:
    """
    Save a deep-scan session. channels is a list of ChannelInfo objects.
    Returns the new session id.
    """
    init_session_tables()
    with _conn() as conn:
        cur = conn.execute(
            "INSERT INTO scan_sessions (keyword, mode, row_count) VALUES (?, ?, ?)",
            (keyword, mode, len(channels))
        )
        session_id = cur.lastrowid

        for info in channels:
            d = info.to_dict() if hasattr(info, "to_dict") else {}
            d["channel_id"]   = getattr(info, "channel_id", "")
            d["channel_name"] = getattr(info, "channel_name", "")
            d["channel_url"]  = getattr(info, "channel_url", "")
            d["scan_status"]  = getattr(info, "scan_status", "done")
            d["recent_views"] = getattr(info, "recent_views", [])
            d["trigger_video_title"] = getattr(info, "trigger_video_title", "")
            d["trigger_video_id"]    = getattr(info, "trigger_video_id", "")
            
            # New fields added to prevent data loss
            d["trigger_video_thumb"] = getattr(info, "trigger_video_thumb", "")
            d["first_video_date"]    = getattr(info, "first_video_date", "")
            d["last_video_date"]     = getattr(info, "last_video_date", "")
            d["recent_views_long"]   = getattr(info, "recent_views_long", [])
            d["recent_views_shorts"] = getattr(info, "recent_views_shorts", [])
            d["error_message"]       = getattr(info, "error_message", "")

            conn.execute(
                "INSERT OR REPLACE INTO session_channels (session_id, channel_id, data_json)"
                " VALUES (?, ?, ?)",
                (session_id, d["channel_id"], json.dumps(d, ensure_ascii=False))
            )
        conn.commit()
    return session_id


def list_sessions(limit: int = 20) -> list[dict]:
    init_session_tables()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, keyword, mode, scanned_at, row_count FROM scan_sessions"
            " ORDER BY id DESC LIMIT ?",
            (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def load_session(session_id: int) -> list[dict]:
    """Return list of raw dicts restored from a saved session."""
    init_session_tables()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT data_json FROM session_channels WHERE session_id = ?",
            (session_id,)
        ).fetchall()
    result = []
    for r in rows:
        try:
            data = json.loads(r["data_json"])
            if isinstance(data, dict) and "channel_id" in data:
                result.append(data)
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
    return result


def delete_session(session_id: int):
    init_session_tables()
    with _conn() as conn:
        conn.execute("DELETE FROM scan_sessions WHERE id = ?", (session_id,))
        conn.commit()
