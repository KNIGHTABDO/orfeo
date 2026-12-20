"""Subsonic API helper + read-only Navidrome SQLite queries."""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import urllib.parse
from typing import Any

import httpx

from . import config


def subsonic_params(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    salt = secrets.token_hex(6)
    token = hashlib.md5(f"{config.NAVIDROME_ADMIN_PASS}{salt}".encode("utf-8")).hexdigest()
    params: dict[str, Any] = {
        "u": config.NAVIDROME_ADMIN_USER,
        "t": token,
        "s": salt,
        "v": "1.16.1",
        "c": "OrfeoStudio",
        "f": "json",
    }
    if extra:
        params.update(extra)
    return params


async def subsonic_call(endpoint: str, extra: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
    url = f"{config.NAVIDROME_URL}/rest/{endpoint}.view"
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url, params=subsonic_params(extra))
        resp.raise_for_status()
        data = resp.json().get("subsonic-response", {})
        return data


def subsonic_call_sync(endpoint: str, extra: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
    url = f"{config.NAVIDROME_URL}/rest/{endpoint}.view"
    with httpx.Client(timeout=timeout) as client:
        resp = client.get(url, params=subsonic_params(extra))
        resp.raise_for_status()
        return resp.json().get("subsonic-response", {})


def subsonic_post_form_sync(endpoint: str, extra: list[tuple[str, str]], timeout: float = 30.0) -> dict[str, Any]:
    url = f"{config.NAVIDROME_URL}/rest/{endpoint}.view"
    pairs = [(k, str(v)) for k, v in subsonic_params().items()] + extra
    body = urllib.parse.urlencode(pairs).encode("utf-8")
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(
            url,
            content=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        resp.raise_for_status()
        return resp.json().get("subsonic-response", {})


def _ro_conn() -> sqlite3.Connection | None:
    if not config.NAVIDROME_DB.exists():
        return None
    conn = sqlite3.connect(f"file:{config.NAVIDROME_DB}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def library_summary() -> dict[str, Any]:
    conn = _ro_conn()
    if conn is None:
        return {"songs": 0, "albums": 0, "artists": 0, "playlists": 0, "total_bytes": 0, "plays": 0, "with_lyrics": 0}
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "media_file" not in tables:
            return {"songs": 0, "albums": 0, "artists": 0, "playlists": 0, "total_bytes": 0, "plays": 0, "with_lyrics": 0}
        row = conn.execute(
            "SELECT COUNT(*) AS songs, COALESCE(SUM(size),0) AS total_bytes FROM media_file WHERE missing = 0"
        ).fetchone()
        albums = conn.execute("SELECT COUNT(*) FROM album WHERE missing = 0").fetchone()[0] if "album" in tables else 0
        artists = conn.execute("SELECT COUNT(*) FROM artist WHERE missing = 0").fetchone()[0] if "artist" in tables else 0
        playlists = conn.execute("SELECT COUNT(*) FROM playlist").fetchone()[0] if "playlist" in tables else 0
        plays = 0
        if "annotation" in tables:
            plays = conn.execute(
                "SELECT COALESCE(SUM(play_count),0) FROM annotation WHERE item_type = 'media_file'"
            ).fetchone()[0]
        with_lyrics = 0
        cols = {r[1] for r in conn.execute("PRAGMA table_info(media_file)").fetchall()}
        if "lyrics" in cols:
            with_lyrics = conn.execute(
                "SELECT COUNT(*) FROM media_file WHERE missing = 0 AND lyrics IS NOT NULL AND lyrics NOT IN ('', '[]')"
            ).fetchone()[0]
        return {
            "songs": int(row["songs"]),
            "albums": int(albums),
            "artists": int(artists),
            "playlists": int(playlists),
            "total_bytes": int(row["total_bytes"]),
            "plays": int(plays),
            "with_lyrics": int(with_lyrics),
        }
    finally:
        conn.close()


def query_songs(search: str = "", limit: int = 120, offset: int = 0, fmt: str = "") -> dict[str, Any]:
    conn = _ro_conn()
    if conn is None:
        return {"items": [], "total": 0}
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "media_file" not in tables:
            return {"items": [], "total": 0}
        mf_cols = {r[1] for r in conn.execute("PRAGMA table_info(media_file)").fetchall()}
        has_lyrics_col = "lyrics" in mf_cols
        has_ann = "annotation" in tables

        where = ["m.missing = 0"]
        params: list[Any] = []
        if search:
            like = f"%{search}%"
            where.append("(m.title LIKE ? OR m.artist LIKE ? OR m.album LIKE ? OR m.path LIKE ?)")
            params.extend([like, like, like, like])
        if fmt:
            where.append("LOWER(m.suffix) = LOWER(?)")
            params.append(fmt)
        where_sql = " AND ".join(where)

        total = int(conn.execute(f"SELECT COUNT(*) FROM media_file m WHERE {where_sql}", params).fetchone()[0])
        lyrics_expr = "CASE WHEN m.lyrics IS NOT NULL AND m.lyrics NOT IN ('', '[]') THEN 1 ELSE 0 END AS has_lyrics" if has_lyrics_col else "0 AS has_lyrics"
        if has_ann:
            plays_join = "LEFT JOIN annotation a ON a.item_id = m.id AND a.item_type = 'media_file'"
            plays_expr = "COALESCE(MAX(a.play_count), 0) AS play_count, COALESCE(MAX(a.rating), 0) AS rating"
            group_by = "GROUP BY m.id"
        else:
            plays_join = ""
            plays_expr = "0 AS play_count, 0 AS rating"
            group_by = ""

        rows = conn.execute(
            f"""
            SELECT m.id, m.title, m.artist, m.album, m.duration, m.suffix, m.bit_rate, m.size, m.path,
                   {lyrics_expr}, {plays_expr}
            FROM media_file m
            {plays_join}
            WHERE {where_sql}
            {group_by}
            ORDER BY m.created_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()
        return {"items": [dict(r) for r in rows], "total": total}
    finally:
        conn.close()


def query_playlists() -> list[dict[str, Any]]:
    conn = _ro_conn()
    if conn is None:
        return []
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "playlist" not in tables:
            return []
        rows = conn.execute(
            """
            SELECT id, name, song_count, duration, public, comment, updated_at
            FROM playlist
            ORDER BY name COLLATE NOCASE
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
