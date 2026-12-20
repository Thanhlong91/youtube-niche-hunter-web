"""
db/watchlist.py
Lightweight SQLite database to store and retrieve tracked channels.
"""
import sqlite3
import json
import threading
from functools import lru_cache
from models import ChannelInfo
from config import DB_PATH

_db_lock = threading.Lock()
_db_init_done = False

def _conn():
    c = sqlite3.connect(str(DB_PATH), timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    return c

def init_db():
    global _db_init_done
    if _db_init_done:
        return
    with _db_lock:
        if _db_init_done:
            return
        with _conn() as conn:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS watchlist (
                    channel_id TEXT PRIMARY KEY,
                    channel_name TEXT,
                    channel_url TEXT,
                    subscriber_count INTEGER,
                    total_videos INTEGER,
                    avg_view_recent10 REAL,
                    spike_ratio REAL,
                    trigger_video_title TEXT,
                    trigger_video_id TEXT,
                    recent_views TEXT
                )
            ''')
            conn.commit()
        _db_init_done = True

def save_to_watchlist(info: ChannelInfo):
    init_db()
    with _conn() as conn:
        conn.execute('''
            INSERT OR REPLACE INTO watchlist 
            (channel_id, channel_name, channel_url, subscriber_count, total_videos, 
             avg_view_recent10, spike_ratio, trigger_video_title, trigger_video_id, recent_views)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            info.channel_id, info.channel_name, info.channel_url, 
            info.subscriber_count, info.total_videos, info.avg_view_recent10, 
            info.spike_ratio, info.trigger_video_title, info.trigger_video_id,
            json.dumps(info.recent_views)
        ))
        conn.commit()

def load_watchlist() -> list[ChannelInfo]:
    init_db()
    conn = _conn()
    rows = conn.execute('SELECT * FROM watchlist').fetchall()
    conn.close()
    
    channels = []
    for r in rows:
        info = ChannelInfo(
            channel_id=r[0],
            channel_name=r[1],
            channel_url=r[2],
            subscriber_count=r[3],
            total_videos=r[4],
            avg_view_recent10=r[5],
            spike_ratio=r[6],
            trigger_video_title=r[7],
            trigger_video_id=r[8],
            scan_status="done"
        )
        try:
            info.recent_views = json.loads(r[9]) if r[9] else []
        except (ValueError, TypeError, json.JSONDecodeError):
            info.recent_views = []
        channels.append(info)
        
    return channels

def remove_from_watchlist(channel_id: str):
    init_db()
    with _conn() as conn:
        conn.execute('DELETE FROM watchlist WHERE channel_id = ?', (channel_id,))
        conn.commit()
