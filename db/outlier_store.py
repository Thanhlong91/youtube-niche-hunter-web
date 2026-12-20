"""
db/outlier_store.py
SQLite-based storage for Outlier Hunter results and scan history.
"""
from __future__ import annotations

import sqlite3
import json
import os
from datetime import datetime

from db.session_store import DB_PATH, _db_lock


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    return c


def init_outlier_tables():
    with _db_lock:
        with _conn() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS outlier_scans (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                mode        TEXT,
                seed_url    TEXT,
                scanned_at  TEXT DEFAULT (datetime('now','localtime')),
                row_count   INTEGER DEFAULT 0,
                min_ratio   REAL DEFAULT 2.0,
                max_subs    INTEGER DEFAULT 500000
            );

            CREATE TABLE IF NOT EXISTS outlier_videos (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                scan_id         INTEGER REFERENCES outlier_scans(id) ON DELETE CASCADE,
                video_id        TEXT,
                title           TEXT,
                channel_id      TEXT,
                channel_name    TEXT,
                subscriber_count INTEGER,
                video_views     INTEGER,
                channel_avg_views REAL,
                outlier_ratio   REAL,
                upload_date_text TEXT,
                video_url       TEXT,
                channel_url     TEXT,
                thumbnail_url   TEXT
            );
            """)


def save_outlier_scan(
    mode: str,
    seed_url: str,
    results: list,
    min_ratio: float = 2.0,
    max_subs: int = 500_000,
) -> int:
    """Save an Outlier scan result. Returns scan_id."""
    init_outlier_tables()
    with _db_lock:
        with _conn() as conn:
            cur = conn.execute(
                "INSERT INTO outlier_scans (mode, seed_url, row_count, min_ratio, max_subs) VALUES (?,?,?,?,?)",
                (mode, seed_url, len(results), min_ratio, max_subs)
            )
            scan_id = cur.lastrowid
            for v in results:
                conn.execute("""
                    INSERT INTO outlier_videos
                        (scan_id, video_id, title, channel_id, channel_name,
                         subscriber_count, video_views, channel_avg_views, outlier_ratio,
                         upload_date_text, video_url, channel_url, thumbnail_url)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (
                    scan_id,
                    getattr(v, "video_id", ""),
                    getattr(v, "title", ""),
                    getattr(v, "channel_id", ""),
                    getattr(v, "channel_name", ""),
                    getattr(v, "subscriber_count", 0),
                    getattr(v, "video_views", 0),
                    getattr(v, "channel_avg_views", 0.0),
                    getattr(v, "outlier_ratio", 0.0),
                    getattr(v, "upload_date_text", ""),
                    getattr(v, "video_url", ""),
                    getattr(v, "channel_url", ""),
                    getattr(v, "thumbnail_url", ""),
                ))
            conn.commit()
    return scan_id


def list_outlier_scans(limit: int = 30) -> list[dict]:
    """Return list of past scan summaries."""
    init_outlier_tables()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, mode, seed_url, scanned_at, row_count, min_ratio, max_subs"
            " FROM outlier_scans ORDER BY id DESC LIMIT ?",
            (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def load_outlier_scan(scan_id: int) -> list[dict]:
    """Load all videos from a saved scan."""
    init_outlier_tables()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM outlier_videos WHERE scan_id = ? ORDER BY outlier_ratio DESC",
            (scan_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def delete_outlier_scan(scan_id: int):
    init_outlier_tables()
    with _db_lock:
        with _conn() as conn:
            conn.execute("DELETE FROM outlier_scans WHERE id = ?", (scan_id,))
            conn.commit()


def load_last_outlier_scan() -> tuple[dict | None, list[dict]]:
    """Load the most recent scan. Returns (scan_meta, videos) or (None, [])."""
    scans = list_outlier_scans(limit=1)
    if not scans:
        return None, []
    return scans[0], load_outlier_scan(scans[0]["id"])
