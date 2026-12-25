#!/usr/bin/env python3
"""High-speed compound music operations for Knight AI (orfeo-brain).

Collapses the 6-10 sequential shell turns of adding a track into one parallel
invocation:
  1. Fast SQLite + filesystem duplicate check (<50ms).
  2. Concurrent yt-dlp search/download + iTunes 1000x1000 cover + LRCLIB search.
  3. Duration-matched synced .lrc selection (<=2.0s drift, HTTP 503 retry).
  4. Single-pass ffmpeg retag (ID3v2.3 + embedded cover) + atomic move.
  5. Optional .m3u8 playlist upsert + disk verification JSON.

Pure Python 3 standard library plus external yt-dlp / ffmpeg / ffprobe binaries.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import navidrome_playlists
import song_match

USER_AGENT = "OrfeoKnight/2.1 (https://github.com/KNIGHTABDO/orfeo)"
BAD_TITLE_WORDS = (
    "live",
    "concert",
    "reaction",
    "cover",
    "karaoke",
    "instrumental",
    "8d audio",
    "nightcore",
    "slowed",
    "reverb",
    "remix",
)
SAFE_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
SPACE_RE = re.compile(r"\s+")
AUDIO_EXTS = (".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav")
COVER_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")
# A longer video is a loop or a whole album, not the song.
MIN_SONG_SECONDS = 20
MAX_SONG_SECONDS = 25 * 60


class SongNotFound(RuntimeError):
    def __init__(self, message: str, candidates: list[str]):
        super().__init__(message)
        self.candidates = candidates


def default_music_dir() -> str:
    env = os.environ.get("ORFEO_MUSIC_DIR")
    if env:
        return env
    for candidate in ("/srv/orfeo/music", "/home/knight/Music", os.path.expanduser("~/Music")):
        if os.path.isdir(candidate):
            return candidate
    return "/home/knight/Music"


def default_navidrome_db() -> str:
    env = os.environ.get("ORFEO_NAVIDROME_DB")
    if env:
        return env
    for candidate in (
        "/home/knight/Navidrome/data/navidrome.db",
        "/srv/orfeo/data/navidrome/navidrome.db",
    ):
        if os.path.exists(candidate):
            return candidate
    return "/home/knight/Navidrome/data/navidrome.db"


def default_cookies_file() -> str:
    env = os.environ.get("ORFEO_COOKIES_FILE")
    if env:
        return env
    for candidate in (
        "/srv/orfeo/data/dashboard/cookies.txt",
        os.path.expanduser("~/.config/orfeo/cookies.txt"),
    ):
        if os.path.isfile(candidate):
            return candidate
    return ""


def sanitize_filename(value: str, fallback: str = "Unknown") -> str:
    cleaned = SAFE_CHARS_RE.sub(" ", (value or "").strip())
    cleaned = SPACE_RE.sub(" ", cleaned).strip(" .")
    return cleaned[:120] or fallback


def format_duration(seconds: float | None) -> str | None:
    if seconds is None or seconds < 0:
        return None
    whole = int(round(seconds))
    mins, secs = divmod(whole, 60)
    return f"{mins}:{secs:02d}"


def _find_deno() -> str | None:
    hit = shutil.which("deno")
    if hit:
        return hit
    for candidate in (
        os.path.expanduser("~/.deno/bin/deno"),
        "/usr/local/bin/deno",
        "/root/.deno/bin/deno",
    ):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _bgutil_reachable(url: str) -> bool:
    if not url:
        return False
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=0.2):
            return True
    except OSError:
        return False


def _ytdlp_launcher() -> list[str]:
    env_bin = os.environ.get("ORFEO_YTDLP_BIN")
    if env_bin:
        return [env_bin]
    for name in ("yt-dlp", os.path.expanduser("~/.local/bin/yt-dlp")):
        hit = shutil.which(name) if not os.path.isabs(name) else (name if os.path.isfile(name) else None)
        if hit:
            return [hit]
    if shutil.which("uvx"):
        return ["uvx", "yt-dlp"]
    return ["yt-dlp"]


def private_cookies(cookies_file: str | None, tmp_dir: str) -> tuple[str, str | None]:
    """A copy of the shared cookies for one yt-dlp run, and why there is none.

    yt-dlp writes its cookie file back when it exits, so it needs a file it may write and that no other run uses.
    """
    source = cookies_file if cookies_file is not None else default_cookies_file()
    if not source or not os.path.isfile(source):
        return "", None
    copy = os.path.join(tmp_dir, "cookies.txt")
    try:
        data = Path(source).read_bytes()
        fd = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    except OSError as e:
        return "", f"YouTube cookies could not be read ({source}: {e.strerror})"
    return copy, None


def build_ytdlp_cmd(cookies_file: str | None = None, bgutil_url: str | None = None) -> list[str]:
    cmd = _ytdlp_launcher() + ["--no-warnings"]
    if _find_deno():
        cmd += ["--js-runtimes", "deno", "--remote-components", "ejs:github"]
    url = bgutil_url if bgutil_url is not None else os.environ.get("ORFEO_BGUTIL_URL", "http://127.0.0.1:4416")
    if _bgutil_reachable(url):
        cmd += ["--extractor-args", f"youtubepot-bgutilhttp:base_url={url}"]
    cookies = cookies_file if cookies_file is not None else default_cookies_file()
    if cookies and os.path.isfile(cookies) and os.path.getsize(cookies) > 10:
        cmd += ["--cookies", cookies]
    return cmd


def find_duplicate(
    artist: str,
    title: str,
    navidrome_db: str | None = None,
    music_dir: str | None = None,
) -> dict[str, Any]:
    """Fast duplicate check against both Navidrome SQLite and the Music directory."""
    db_path = navidrome_db if navidrome_db is not None else default_navidrome_db()
    mdir = music_dir if music_dir is not None else default_music_dir()
    wanted = song_match.song_key(title)
    matches: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    if db_path and os.path.exists(db_path):
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3)
            con.row_factory = sqlite3.Row
            try:
                # Compared in Python: SQLite only folds ASCII, so it misses "Ва Марьяна" or "Aïcha".
                rows = con.execute(
                    "SELECT id, title, artist, album, path, round(duration) AS seconds "
                    "FROM media_file WHERE missing = 0"
                ).fetchall()
                for row in rows:
                    if song_match.song_key(row["title"] or "") != wanted:
                        continue
                    if song_match.same_artist(artist, row["artist"] or ""):
                        p = row["path"] or ""
                        seen_paths.add(os.path.normpath(p).lower())
                        matches.append(
                            {
                                "source": "navidrome",
                                "id": row["id"],
                                "title": row["title"],
                                "artist": row["artist"],
                                "album": row["album"],
                                "path": p,
                                "seconds": row["seconds"],
                            }
                        )
            finally:
                con.close()
        except sqlite3.Error:
            pass

    if mdir and os.path.isdir(mdir):
        for root, dirs, files in os.walk(mdir):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in files:
                if name.startswith(".") or not name.lower().endswith(AUDIO_EXTS):
                    continue
                path = os.path.relpath(os.path.join(root, name), mdir)
                if os.path.normpath(path).lower() in seen_paths:
                    continue
                folders = Path(path).parts[:-1]
                if _file_is_song(os.path.splitext(name)[0], folders, artist, wanted):
                    matches.append({"source": "disk", "path": path, "folder": folders[0] if folders else ""})

    return {"exists": bool(matches), "matches": matches}


def _file_is_song(stem: str, folders: tuple[str, ...], artist: str, wanted: tuple[str, frozenset[str]]) -> bool:
    """A file is the song when its whole name is, leaving out "Artist - ", "Album - " and track numbers."""
    pieces = stem.split(" - ")
    known = {song_match.fold(f) for f in folders} | {song_match.fold(artist)}
    where = " ".join((stem,) + folders)
    if not song_match.same_artist(artist, where):
        return False
    while True:
        if song_match.song_key(" - ".join(pieces)) == wanted:
            return True
        head = pieces[0].strip()
        if len(pieces) < 2 or not (head.replace("-", "").isdigit() or song_match.fold(head) in known):
            return False
        pieces = pieces[1:]


def score_candidate(
    cand: dict[str, Any],
    target_artist: str,
    target_title: str,
    target_duration: float | None = None,
) -> float:
    score = 0.0
    title = (cand.get("title") or "").lower()
    uploader = (cand.get("uploader") or cand.get("channel") or "").lower()
    dur = float(cand.get("duration") or 0)
    t_title = (target_title or "").lower()
    t_artist = (target_artist or "").lower()

    if "official audio" in title:
        score += 30.0
    elif "audio" in title:
        score += 10.0
    if "topic" in uploader:
        score += 25.0
    if "lyrics" in title or "lyric video" in title:
        score += 10.0
    if t_artist and (t_artist in title or t_artist in uploader):
        score += 15.0
    if t_title and t_title in title:
        score += 15.0

    for bad in BAD_TITLE_WORDS:
        if bad in title and bad not in t_title:
            score -= 35.0

    if target_duration and target_duration > 0 and dur > 0:
        diff = abs(dur - target_duration)
        if diff <= 2.0:
            score += 45.0
        elif diff <= 5.0:
            score += 25.0
        elif diff <= 15.0:
            score += 5.0
        elif diff > 30.0:
            score -= min(60.0, diff * 0.5)

    return score


def _http_get_json(url: str, timeout: float = 10.0, retries_503: int = 0) -> tuple[int, Any]:
    last_code = 0
    for attempt in range(retries_503 + 1):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                return resp.status, (json.loads(data.decode("utf-8")) if data else None)
        except urllib.error.HTTPError as e:
            last_code = e.code
            if e.code == 503 and attempt < retries_503:
                time.sleep(0.8)
                continue
            return e.code, None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            if attempt < retries_503:
                time.sleep(0.5)
                continue
            return 0, None
    return last_code, None


def _http_get_bytes(url: str, timeout: float = 12.0) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return resp.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def _is_valid_image(data: bytes | None) -> bool:
    if not data or len(data) < 2000:
        return False
    return data.startswith(b"\xff\xd8\xff") or data.startswith(b"\x89PNG\r\n\x1a\n")


def fetch_itunes_cover(artist: str, title: str, album: str = "") -> bytes | None:
    term = f"{artist} {title}".strip() or album.strip()
    if not term:
        return None
    for country in ("US", "GB", "FR", "DE", "IT"):
        qs = urllib.parse.urlencode(
            {"term": term, "media": "music", "entity": "song", "limit": "5", "country": country}
        )
        code, body = _http_get_json(f"https://itunes.apple.com/search?{qs}", timeout=8.0)
        if code != 200 or not isinstance(body, dict):
            continue
        # Never an unrelated first result: the song by that artist, else anything by that artist.
        by_artist = [r for r in body.get("results") or [] if song_match.same_artist(artist, r.get("artistName") or "")]
        if not by_artist:
            continue
        best = next((r for r in by_artist if song_match.same_song(title, r.get("trackName") or "")), by_artist[0])
        art = best.get("artworkUrl100")
        if not art:
            continue
        hi_res = art.replace("100x100bb", "1000x1000bb")
        img = _http_get_bytes(hi_res, timeout=10.0)
        if _is_valid_image(img):
            return img
    return None


def fetch_lrclib_search(artist: str, title: str) -> list[dict[str, Any]]:
    qs = urllib.parse.urlencode({"track_name": title, "artist_name": artist})
    code, body = _http_get_json(f"https://lrclib.net/api/search?{qs}", timeout=10.0, retries_503=2)
    if code == 200 and isinstance(body, list):
        return body
    return []


def match_lrclib(
    artist: str,
    title: str,
    duration_sec: float | None,
    prefetched: list[dict[str, Any]] | None = None,
) -> tuple[str | None, float | None]:
    """Return (synced_lrc, matched_duration_sec) within <=2.0s of audio duration."""
    if not artist or not title:
        return None, None
    if duration_sec is not None and duration_sec > 0:
        qs = urllib.parse.urlencode(
            {"artist_name": artist, "track_name": title, "duration": str(int(round(duration_sec)))}
        )
        code, data = _http_get_json(f"https://lrclib.net/api/get?{qs}", timeout=8.0, retries_503=2)
        if code == 200 and isinstance(data, dict):
            synced = (data.get("syncedLyrics") or "").strip()
            lrc_dur = float(data.get("duration") or 0)
            if synced and (not lrc_dur or abs(lrc_dur - duration_sec) <= 2.0):
                return synced + "\n", lrc_dur or duration_sec

    hits = prefetched if prefetched is not None else fetch_lrclib_search(artist, title)
    synced_hits = [h for h in hits if isinstance(h, dict) and (h.get("syncedLyrics") or "").strip()]
    if not synced_hits:
        return None, None

    if duration_sec is not None and duration_sec > 0:
        close = [
            h
            for h in synced_hits
            if h.get("duration") and abs(float(h["duration"]) - duration_sec) <= 2.0
        ]
        if not close:
            return None, None
        best = min(close, key=lambda h: abs(float(h["duration"]) - duration_sec))
        return best["syncedLyrics"].strip() + "\n", float(best["duration"])

    best = synced_hits[0]
    dur = float(best["duration"]) if best.get("duration") else None
    return best["syncedLyrics"].strip() + "\n", dur


def probe_audio(path: str | Path) -> tuple[float | None, dict[str, Any]]:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:format_tags",
        "-of",
        "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if proc.returncode != 0:
        return None, {}
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        return None, {}
    fmt = data.get("format") or {}
    dur = None
    if fmt.get("duration") is not None:
        try:
            dur = float(fmt["duration"])
        except (TypeError, ValueError):
            dur = None
    tags = fmt.get("tags") or {}
    return dur, tags


def pick_candidate(candidates: list[dict[str, Any]], artist: str, title: str) -> dict[str, Any] | None:
    """The best video that names the song and has the length of a song, the wanted artist's first; else None."""
    good = [
        c for c in candidates
        if song_match.title_in(title, c["title"])
        and MIN_SONG_SECONDS <= float(c["duration"] or 0) <= MAX_SONG_SECONDS
    ]
    return max(
        good,
        key=lambda c: (song_match.artist_in(artist, f"{c['title']} {c['uploader']}"), score_candidate(c, artist, title)),
        default=None,
    )


def find_video(base: list[str], artist: str, title: str, cookies_error: str | None) -> dict[str, Any]:
    seen: list[str] = []
    searched = False
    error = ""
    for query in (f"{artist} {title} official audio", f"{artist} {title}"):
        sp = subprocess.run(
            base + [f"ytsearch5:{query}", "--dump-json", "--flat-playlist", "--no-playlist"],
            capture_output=True, text=True, timeout=45,
        )
        if sp.returncode != 0:
            error = (sp.stderr or sp.stdout or "yt-dlp failed").strip()[-300:]
            continue
        searched = True
        candidates: list[dict[str, Any]] = []
        for line in sp.stdout.splitlines():
            try:
                item = json.loads(line.strip())
            except ValueError:
                continue
            vid = item.get("id")
            if not vid:
                continue
            candidates.append(
                {
                    "id": vid,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "title": item.get("title") or "",
                    "uploader": item.get("uploader") or item.get("channel") or "",
                    "duration": item.get("duration") or 0,
                }
            )
        best = pick_candidate(candidates, artist, title)
        if best:
            return best
        seen += [f"{c['title']} ({format_duration(c['duration'])}) {c['url']}" for c in candidates]
    if not searched:
        hint = f"{cookies_error}. " if cookies_error else ""
        raise RuntimeError(f"{hint}YouTube search failed: {error}")
    raise SongNotFound(f"not found: no video on YouTube is '{title}' by {artist}. Nothing was downloaded.",
                       list(dict.fromkeys(seen))[:5])


def _download_youtube_mp3(
    artist: str,
    title: str,
    tmp_dir: str,
    url: str | None = None,
    cookies_file: str | None = None,
    bgutil_url: str | None = None,
) -> tuple[str, dict[str, Any]]:
    cookies, cookies_error = private_cookies(cookies_file, tmp_dir)
    base = build_ytdlp_cmd(cookies_file=cookies, bgutil_url=bgutil_url)
    chosen_url = url
    chosen_info: dict[str, Any] = {}

    if not chosen_url:
        chosen_info = find_video(base, artist, title, cookies_error)
        chosen_url = chosen_info["url"]

    out_tpl = os.path.join(tmp_dir, "src.%(ext)s")
    dl_cmd = base + [
        "-f",
        "bestaudio[ext=m4a]/bestaudio/best",
        "--no-playlist",
        "-x",
        "--audio-format",
        "mp3",
        "--audio-quality",
        "0",
        "--embed-thumbnail",
        "--convert-thumbnails",
        "jpg",
        "-o",
        out_tpl,
        chosen_url,
    ]
    proc = subprocess.run(dl_cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "yt-dlp failed").strip()
        hint = f"{cookies_error}. " if cookies_error else ""
        raise RuntimeError(f"{hint}yt-dlp failed: {err[-300:]}")
    src_mp3 = os.path.join(tmp_dir, "src.mp3")
    if not os.path.isfile(src_mp3):
        hits = [f for f in os.listdir(tmp_dir) if f.startswith("src.") and f.lower().endswith(AUDIO_EXTS)]
        if not hits:
            raise RuntimeError("yt-dlp finished but no audio file was created")
        src_mp3 = os.path.join(tmp_dir, hits[0])
    return src_mp3, chosen_info


def _extract_embedded_cover(src_audio: str, cover_path: str) -> bytes | None:
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-i",
        src_audio,
        "-an",
        "-vcodec",
        "mjpeg",
        "-frames:v",
        "1",
        cover_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=20)
    if proc.returncode == 0 and os.path.isfile(cover_path):
        data = Path(cover_path).read_bytes()
        if _is_valid_image(data):
            return data
    return None


def _retag_mp3(
    src_mp3: str,
    dest_mp3: str,
    *,
    cover_path: str | None,
    title: str,
    artist: str,
    album: str,
    year: str | None = None,
) -> None:
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src_mp3]
    if cover_path and os.path.isfile(cover_path):
        cmd += [
            "-i",
            cover_path,
            "-map",
            "0:a",
            "-map",
            "1:v:0",
            "-c:a",
            "copy",
            "-c:v",
            "mjpeg",
            "-disposition:v",
            "attached_pic",
        ]
    else:
        cmd += ["-map", "0:a", "-c:a", "copy"]
    cmd += [
        "-map_metadata",
        "-1",
        "-metadata",
        f"title={title}",
        "-metadata",
        f"artist={artist}",
        "-metadata",
        f"album={album}",
    ]
    if year:
        cmd += ["-metadata", f"date={year}"]
    cmd += ["-id3v2_version", "3", dest_mp3]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg retag failed: {(proc.stderr or '')[-300:]}")


def playlist_upsert(
    name: str,
    tracks: list[str],
    mode: str = "create",
    music_dir: str | None = None,
) -> dict[str, Any]:
    """Create or append an .m3u8 playlist under music_dir with relative POSIX paths."""
    mdir = Path(music_dir if music_dir is not None else default_music_dir())
    mdir.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_filename(name, "Playlist")
    pl_path = mdir / f"{safe_name}.m3u8"

    existing: list[str] = []
    if mode == "add" and pl_path.exists():
        for line in pl_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                existing.append(s)

    seen = {e.lower() for e in existing}
    added: list[str] = []
    missing: list[str] = []
    for t in tracks:
        rel = str(t).replace("\\", "/").lstrip("/")
        full = mdir / rel
        if not full.exists():
            missing.append(rel)
            continue
        if rel.lower() not in seen:
            existing.append(rel)
            seen.add(rel.lower())
            added.append(rel)

    content = "#EXTM3U\n" + "\n".join(existing) + ("\n" if existing else "")
    tmp_pl = mdir / f".{safe_name}.{os.getpid()}.m3u8.tmp"
    tmp_pl.write_text(content, encoding="utf-8")
    os.replace(tmp_pl, pl_path)
    return {
        "ok": True,
        "playlist": safe_name,
        "file": str(pl_path),
        "total": len(existing),
        "added": len(added),
        "missing": missing,
    }


def add_to_playlist(
    name: str,
    tracks: list[str],
    mode: str = "add",
    music_dir: str | None = None,
    navidrome_db: str | None = None,
    ids: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Appends to the playlist the user already has by that name, or creates an .m3u8 one."""
    mdir = Path(music_dir if music_dir is not None else default_music_dir())
    db_path = navidrome_db if navidrome_db is not None else default_navidrome_db()
    safe_name = sanitize_filename(name, "Playlist")
    existing = None
    if db_path and os.path.exists(db_path):
        existing = navidrome_playlists.app_playlist(db_path, {name, safe_name}, f"{safe_name}.m3u8")
    if existing is None:
        return playlist_upsert(name, tracks, mode=mode, music_dir=str(mdir))
    songs, missing = [], []
    for t in tracks:
        rel = str(t).replace("\\", "/").lstrip("/")
        known = (ids or {}).get(rel)
        if known or (mdir / rel).exists():
            songs.append({"rel": rel, "id": known})
        else:
            missing.append(rel)
    result = navidrome_playlists.add_songs(db_path, existing, name, songs)
    result["missing"] = missing + result.get("missing", [])
    return result


def _existing_song(matches: list[dict[str, Any]]) -> tuple[str, dict[str, str]]:
    """The library path (and id when Navidrome knows it) of a song the duplicate check found."""
    rel = str(matches[0]["path"]).replace("\\", "/")
    return rel, ({rel: matches[0]["id"]} if matches[0].get("id") else {})


def _has_own_art(folder: str, new_file: str) -> bool:
    """True when the folder already has a cover, or other songs whose art a new cover.jpg would override."""
    for name in os.listdir(folder):
        low = name.lower()
        if low.startswith(("cover.", "folder.", "front.")) and low.endswith(COVER_EXTS):
            return True
        if low.endswith(AUDIO_EXTS) and name != new_file:
            return True
    return False


def music_add(
    artist: str,
    title: str,
    *,
    album: str | None = None,
    url: str | None = None,
    playlist: str | None = None,
    year: str | None = None,
    folder: str | None = None,
    force: bool = False,
    music_dir: str | None = None,
    navidrome_db: str | None = None,
    cookies_file: str | None = None,
    bgutil_url: str | None = None,
) -> dict[str, Any]:
    """Add a single track in one parallelized call."""
    t0 = time.monotonic()
    artist = (artist or "").strip()
    title = (title or "").strip()
    if not artist or not title:
        return {"ok": False, "error": "artist and title are required"}

    mdir = music_dir if music_dir is not None else default_music_dir()
    db_path = navidrome_db if navidrome_db is not None else default_navidrome_db()

    if not force:
        dup = find_duplicate(artist, title, navidrome_db=db_path, music_dir=mdir)
        if dup["exists"]:
            result = {
                "ok": True,
                "duplicate": True,
                "artist": artist,
                "title": title,
                "existing": dup["matches"],
                "elapsed_sec": round(time.monotonic() - t0, 3),
                "message": f"{title} by {artist} is already in the library.",
            }
            if playlist:
                rel, ids = _existing_song(dup["matches"])
                result["playlist"] = add_to_playlist(playlist, [rel], music_dir=mdir, navidrome_db=db_path, ids=ids)
            return result

    album_tag = (album or "").strip() or f"{title} - Single"
    safe_artist = sanitize_filename(artist)
    safe_title = sanitize_filename(title)
    if folder:
        folder_name = sanitize_filename(folder)
    elif album and album.strip() and album.strip().lower() != f"{title} - single".lower():
        folder_name = sanitize_filename(f"{artist} - {album.strip()}")
    else:
        folder_name = f"{safe_artist} - {safe_title}"
    stem = f"{safe_artist} - {safe_title}"

    tmp_dir = tempfile.mkdtemp(prefix="orfeo-add-")
    try:
        # Run download, cover art fetch, and LRCLIB search in parallel.
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            f_dl = pool.submit(
                _download_youtube_mp3,
                artist,
                title,
                tmp_dir,
                url,
                cookies_file,
                bgutil_url,
            )
            f_cover = pool.submit(fetch_itunes_cover, artist, title, album_tag)
            f_lyrics = pool.submit(fetch_lrclib_search, artist, title)

            try:
                src_mp3, cand_info = f_dl.result()
            except SongNotFound as e:
                return {"ok": False, "not_found": True, "artist": artist, "title": title, "error": str(e),
                        "candidates": e.candidates}
            cover_bytes = f_cover.result()
            lrc_candidates = f_lyrics.result()

        duration_sec, _ = probe_audio(src_mp3)
        synced_lrc, lrc_dur = match_lrclib(artist, title, duration_sec, prefetched=lrc_candidates)

        cover_tmp = os.path.join(tmp_dir, "cover.jpg")
        if cover_bytes:
            Path(cover_tmp).write_bytes(cover_bytes)
        else:
            cover_bytes = _extract_embedded_cover(src_mp3, cover_tmp)
        cover_path_for_tag = cover_tmp if (cover_bytes and os.path.isfile(cover_tmp)) else None

        retagged_tmp = os.path.join(tmp_dir, f"{stem}.mp3")
        _retag_mp3(
            src_mp3,
            retagged_tmp,
            cover_path=cover_path_for_tag,
            title=title,
            artist=artist,
            album=album_tag,
            year=year,
        )

        final_dir = os.path.join(mdir, folder_name)
        os.makedirs(final_dir, exist_ok=True)
        keep_cover = _has_own_art(final_dir, f"{stem}.mp3")
        final_mp3 = os.path.join(final_dir, f"{stem}.mp3")
        final_cover = os.path.join(final_dir, "cover.jpg")
        final_lrc = os.path.join(final_dir, f"{stem}.lrc")

        shutil.move(retagged_tmp, final_mp3)
        try:
            os.chmod(final_mp3, 0o644)
        except OSError:
            pass

        cover_size = 0
        if cover_path_for_tag and not keep_cover:
            shutil.move(cover_path_for_tag, final_cover)
            try:
                os.chmod(final_cover, 0o644)
            except OSError:
                pass
            cover_size = os.path.getsize(final_cover)

        lyrics_lines = 0
        if synced_lrc:
            Path(final_lrc).write_text(synced_lrc, encoding="utf-8")
            try:
                os.chmod(final_lrc, 0o644)
            except OSError:
                pass
            lyrics_lines = len(synced_lrc.splitlines())

        rel_path = f"{folder_name}/{stem}.mp3"
        playlist_result = None
        if playlist:
            playlist_result = add_to_playlist(playlist, [rel_path], music_dir=mdir, navidrome_db=db_path)

        if not os.path.isfile(final_mp3) or os.path.getsize(final_mp3) < 10_000:
            raise RuntimeError("verification failed: final mp3 is missing or too small")

        knight_added: dict[str, Any] = {
            "artist": artist,
            "title": title,
            "album": album_tag,
            "folder": folder_name,
        }
        if playlist and playlist_result["ok"]:
            knight_added["playlist"] = playlist

        return {
            "ok": True,
            "duplicate": False,
            "artist": artist,
            "title": title,
            "album": album_tag,
            "folder": folder_name,
            "mp3_path": final_mp3,
            "mp3_bytes": os.path.getsize(final_mp3),
            "cover_bytes": cover_size,
            "duration_sec": round(duration_sec, 1) if duration_sec else None,
            "duration_fmt": format_duration(duration_sec),
            "lyrics_lines": lyrics_lines,
            "lyrics_duration_fmt": format_duration(lrc_dur),
            "source_url": cand_info.get("url") or url,
            "playlist": playlist_result,
            "elapsed_sec": round(time.monotonic() - t0, 2),
            "knight_added": knight_added,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def music_batch(
    items: list[dict[str, Any]],
    *,
    max_workers: int = 4,
    default_album: str | None = None,
    playlist: str | None = None,
    music_dir: str | None = None,
    navidrome_db: str | None = None,
    cookies_file: str | None = None,
    bgutil_url: str | None = None,
) -> dict[str, Any]:
    """Add multiple tracks concurrently (up to 4 workers)."""
    t0 = time.monotonic()
    workers = min(4, max(1, int(max_workers)))
    results: list[dict[str, Any]] = []

    def _run_one(item: dict[str, Any]) -> dict[str, Any]:
        try:
            return music_add(
                item.get("artist", ""),
                item.get("title", ""),
                album=item.get("album") or default_album,
                url=item.get("url"),
                year=item.get("year"),
                folder=item.get("folder"),
                force=bool(item.get("force", False)),
                music_dir=music_dir,
                navidrome_db=navidrome_db,
                cookies_file=cookies_file,
                bgutil_url=bgutil_url,
            )
        except Exception as e:
            return {
                "ok": False,
                "artist": item.get("artist", ""),
                "title": item.get("title", ""),
                "error": str(e)[:400],
            }

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_run_one, items))

    added_tracks = [r for r in results if r.get("ok") and not r.get("duplicate")]
    duplicates = [r for r in results if r.get("ok") and r.get("duplicate")]
    failed = [r for r in results if not r.get("ok")]

    playlist_result = None
    if playlist:
        rels = [f"{r['folder']}/{os.path.basename(r['mp3_path'])}" for r in added_tracks]
        ids: dict[str, str] = {}
        for r in duplicates:
            rel, known = _existing_song(r["existing"])
            rels.append(rel)
            ids.update(known)
        if rels:
            playlist_result = add_to_playlist(playlist, rels, music_dir=music_dir, navidrome_db=navidrome_db, ids=ids)

    knight_added = [r["knight_added"] for r in added_tracks]
    if playlist_result and playlist_result["ok"] and knight_added:
        knight_added[0] = {**knight_added[0], "playlist": playlist}

    return {
        "ok": len(failed) == 0,
        "total": len(items),
        "added": len(added_tracks),
        "duplicates": len(duplicates),
        "failed": len(failed),
        "elapsed_sec": round(time.monotonic() - t0, 2),
        "results": results,
        "playlist": playlist_result,
        "knight_added": knight_added,
    }
