"""Adds songs to playlists without ever making a second one of the same name.

Playlists made in the app have no .m3u8 file, so writing a file would import as another playlist. Those are edited
through the Subsonic API; playlists that come from a file are still edited through the file.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
import urllib.parse
import urllib.request

IMPORT_WAIT = float(os.environ.get("ORFEO_IMPORT_WAIT_SECONDS", "90"))


def credentials() -> tuple[str, str, str] | None:
    """(url, user, password): the brain's own settings, else the server stack's .env."""
    env = dict(os.environ)
    path = env.get("ORFEO_STACK_ENV", "/srv/orfeo/app/server/cloud/.env")
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                key, sep, value = line.strip().partition("=")
                if sep and not key.startswith("#"):
                    env.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    except OSError:
        pass
    url = env.get("ORFEO_NAVIDROME_URL") or (f"https://{env['MUSIC_DOMAIN']}" if env.get("MUSIC_DOMAIN") else "")
    user = env.get("ORFEO_NAVIDROME_USER") or env.get("NAVIDROME_ADMIN_USER") or "knight"
    password = env.get("ORFEO_NAVIDROME_PASSWORD") or env.get("NAVIDROME_ADMIN_PASS") or ""
    return (url.rstrip("/"), user, password) if url and password else None


def _api(creds: tuple[str, str, str], endpoint: str, params: list[tuple[str, str]]) -> dict:
    url, user, password = creds
    salt = secrets.token_hex(8)
    auth = [("u", user), ("t", hashlib.md5(f"{password}{salt}".encode()).hexdigest()), ("s", salt),
            ("v", "1.16.1"), ("c", "orfeo-knight"), ("f", "json")]
    # POST keeps the sign-in out of the access logs.
    req = urllib.request.Request(f"{url}/rest/{endpoint}.view", data=urllib.parse.urlencode(auth + params).encode())
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.load(resp).get("subsonic-response") or {}
    if body.get("status") != "ok":
        raise RuntimeError((body.get("error") or {}).get("message") or f"{endpoint} failed")
    return body


def _query(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def app_playlist(db_path: str, names: set[str], file_name: str) -> str | None:
    """Id of a playlist with this name that does not come from our own file, or None to use the file."""
    wanted = {n.casefold() for n in names}
    try:
        rows = _query(db_path, "select id, name, path from playlist")
    except sqlite3.Error:
        return None
    hits = [(pid, path or "") for pid, name, path in rows if (name or "").casefold() in wanted]
    for pid, path in hits:
        if not path:
            return pid
    for pid, path in hits:
        if os.path.basename(path).casefold() != file_name.casefold():
            return pid
    return None


def _song_id(db_path: str, rel: str, deadline: float) -> str | None:
    """A new file takes a few seconds to be imported."""
    while True:
        try:
            rows = _query(db_path, "select id from media_file where path = ? and missing = 0", (rel,))
        except sqlite3.Error:
            rows = []
        if rows:
            return rows[0][0]
        if time.monotonic() >= deadline:
            return None
        time.sleep(2)


def add_songs(db_path: str, playlist_id: str, name: str, songs: list[dict]) -> dict:
    """songs: {"rel": path in the library, "id": song id if known}."""
    refused = {"ok": False, "playlist": name, "added": 0}
    creds = credentials()
    if creds is None:
        return dict(refused, error=f"'{name}' was made in the app and there is no Navidrome sign-in to edit it, so "
                                   "the playlist was not changed. Add the song to it in the app.")
    deadline = time.monotonic() + IMPORT_WAIT
    ids, missing = [], []
    for song in songs:
        sid = song.get("id") or _song_id(db_path, song["rel"], deadline)
        if sid:
            ids.append(sid)
        else:
            missing.append(song["rel"])
    try:
        entries = (_api(creds, "getPlaylist", [("id", playlist_id)]).get("playlist") or {}).get("entry") or []
        present = {e.get("id") for e in entries}
        new = [i for i in dict.fromkeys(ids) if i not in present]
        if new:
            _api(creds, "updatePlaylist", [("playlistId", playlist_id)] + [("songIdToAdd", i) for i in new])
    except (OSError, ValueError, RuntimeError) as e:
        return dict(refused, error=f"could not edit '{name}': {e}")
    result = {"ok": not missing, "playlist": name, "added": len(new), "total": len(present) + len(new),
              "missing": missing}
    if missing:
        result["error"] = "some songs are not imported yet; try the playlist again in a minute"
    return result
