"""Dashboard local SQLite store (WAL mode)."""

from __future__ import annotations

import sqlite3
import threading
import time
from .config import DASHBOARD_DB

_local = threading.local()


def get_db() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        DASHBOARD_DB.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(DASHBOARD_DB), timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn = conn
    return conn


def init_db() -> None:
    conn = get_db()
    with conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS import_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,              -- 'youtube' | 'search' | 'upload'
                source TEXT NOT NULL,            -- URL, search query, or filename
                title TEXT,
                artist TEXT,
                album TEXT,
                status TEXT NOT NULL DEFAULT 'pending', -- pending|running|done|failed
                progress_note TEXT,
                output_path TEXT,
                error TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS recovery_items (
                song_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                album TEXT,
                duration REAL,
                suffix TEXT,
                bit_rate INTEGER,
                target_path TEXT NOT NULL,
                tier TEXT NOT NULL,              -- 'tier1' | 'tier2' | 'tier3' | 'tier4'
                yt_id TEXT,
                custom_url TEXT,
                status TEXT NOT NULL DEFAULT 'pending', -- restored_local|recovered_yt|pending|downloading|failed|skipped
                output_path TEXT,
                matched_title TEXT,
                matched_duration REAL,
                error TEXT,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS backup_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                bytes INTEGER NOT NULL,
                trigger_type TEXT NOT NULL,      -- 'manual' | 'scheduled' | 'pre_restore'
                songs_count INTEGER,
                playlists_count INTEGER,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS kv (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )


def now_ts() -> float:
    return time.time()
