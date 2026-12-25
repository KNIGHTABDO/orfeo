"""Shared audio enrichment helpers: yt-dlp (with bgutil PO token), iTunes cover art, LRCLIB lyrics, mutagen tags."""

from __future__ import annotations

import json
import os
import re
import subprocess
import shutil
import tempfile
import sys
from pathlib import Path
from typing import Any

import httpx
from mutagen.id3 import APIC, ID3, TALB, TDRC, TIT2, TCON, TPE1, TPE2, TRCK, TPOS, USLT
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover

from . import config

SAFE_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_segment(text: str, fallback: str = "Unknown") -> str:
    cleaned = SAFE_NAME_RE.sub("_", (text or "").strip()).strip(". ")
    return cleaned[:120] or fallback


def ytdlp_base_args() -> list[str]:
    args = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--no-warnings",
        "--js-runtimes",
        "deno",
        "--remote-components",
        "ejs:github",
        "--extractor-args",
        f"youtubepot-bgutilhttp:base_url={config.BGUTIL_URL}",
    ]
    return args


def run_ytdlp(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
    # yt-dlp saves its cookie jar on exit. Keep Studio's uploaded session immutable.
    with tempfile.TemporaryDirectory() as folder:
        try:
            session = shutil.copyfile(config.COOKIES_PATH, os.path.join(folder, "session.txt"))
        except FileNotFoundError:
            return subprocess.run(cmd, **kwargs)
        return subprocess.run([*cmd[:3], "--cookies", session, *cmd[3:]], **kwargs)


def fetch_itunes_cover(artist: str, title: str, album: str = "") -> bytes | None:
    term = f"{artist} {title}".strip() or album.strip()
    if not term:
        return None
    for country in ("US", "FR", "GB"):
        try:
            with httpx.Client(timeout=10.0) as client:
                r = client.get(
                    "https://itunes.apple.com/search",
                    params={"term": term, "media": "music", "entity": "song", "limit": 3, "country": country},
                )
                r.raise_for_status()
                results = r.json().get("results") or []
                if not results:
                    continue
                art = results[0].get("artworkUrl100")
                if not art:
                    continue
                hi_res = art.replace("100x100bb", "1000x1000bb")
                img = client.get(hi_res)
                if img.status_code == 200 and len(img.content) > 2000:
                    return img.content
        except Exception:
            continue
    return None


def fetch_lrclib_lyrics(artist: str, title: str, album: str = "", duration: float | None = None) -> tuple[str | None, str | None]:
    """Return (synced_lrc, plain_lyrics)."""
    if not artist or not title:
        return (None, None)
    headers = {"User-Agent": "OrfeoCloud/1.0"}
    params: dict[str, Any] = {"artist_name": artist, "track_name": title}
    if album:
        params["album_name"] = album
    if duration and duration > 0:
        params["duration"] = int(round(duration))
    try:
        with httpx.Client(timeout=10.0, headers=headers) as client:
            r = client.get("https://lrclib.net/api/get", params=params)
            if r.status_code == 200:
                d = r.json()
                return (d.get("syncedLyrics"), d.get("plainLyrics"))
            # Fallback search
            rs = client.get("https://lrclib.net/api/search", params={"artist_name": artist, "track_name": title})
            if rs.status_code == 200:
                hits = rs.json() or []
                if hits:
                    best = hits[0]
                    if duration and duration > 0:
                        close = [h for h in hits if abs((h.get("duration") or 0) - duration) <= 5]
                        if close:
                            best = min(close, key=lambda h: abs((h.get("duration") or 0) - duration))
                    return (best.get("syncedLyrics"), best.get("plainLyrics"))
    except Exception:
        pass
    return (None, None)


def apply_audio_tags(
    file_path: Path,
    *,
    title: str | None = None,
    artist: str | None = None,
    album: str | None = None,
    album_artist: str | None = None,
    year: int | str | None = None,
    genre: str | None = None,
    track: int | None = None,
    disc: int | None = None,
    cover_bytes: bytes | None = None,
    plain_lyrics: str | None = None,
) -> None:
    ext = file_path.suffix.lower()
    try:
        if ext == ".mp3":
            audio = MP3(str(file_path))
            if audio.tags is None:
                audio.add_tags()
            tags: ID3 = audio.tags  # type: ignore[assignment]
            if title:
                tags.setall("TIT2", [TIT2(encoding=3, text=title)])
            if artist:
                tags.setall("TPE1", [TPE1(encoding=3, text=artist)])
            if album:
                tags.setall("TALB", [TALB(encoding=3, text=album)])
            if album_artist:
                tags.setall("TPE2", [TPE2(encoding=3, text=album_artist)])
            if year:
                tags.setall("TDRC", [TDRC(encoding=3, text=str(year))])
            if genre:
                tags.setall("TCON", [TCON(encoding=3, text=genre)])
            if track:
                tags.setall("TRCK", [TRCK(encoding=3, text=str(track))])
            if disc:
                tags.setall("TPOS", [TPOS(encoding=3, text=str(disc))])
            if cover_bytes:
                tags.setall(
                    "APIC",
                    [APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover_bytes)],
                )
            if plain_lyrics:
                tags.setall("USLT", [USLT(encoding=3, lang="eng", desc="", text=plain_lyrics)])
            audio.save(v2_version=3)
        elif ext in (".m4a", ".mp4"):
            mp4 = MP4(str(file_path))
            if mp4.tags is None:
                mp4.add_tags()
            if title:
                mp4.tags["\xa9nam"] = [title]
            if artist:
                mp4.tags["\xa9ART"] = [artist]
            if album:
                mp4.tags["\xa9alb"] = [album]
            if album_artist:
                mp4.tags["aART"] = [album_artist]
            if year:
                mp4.tags["\xa9day"] = [str(year)]
            if genre:
                mp4.tags["\xa9gen"] = [genre]
            if track:
                mp4.tags["trkn"] = [(int(track), 0)]
            if disc:
                mp4.tags["disk"] = [(int(disc), 0)]
            if cover_bytes:
                mp4.tags["covr"] = [MP4Cover(cover_bytes, imageformat=MP4Cover.FORMAT_JPEG)]
            if plain_lyrics:
                mp4.tags["\xa9lyr"] = [plain_lyrics]
            mp4.save()
    except Exception:
        pass


def write_lrc_sidecar(audio_path: Path, synced_lrc: str | None) -> None:
    if not synced_lrc:
        return
    lrc_path = audio_path.with_suffix(".lrc")
    try:
        lrc_path.write_text(synced_lrc, encoding="utf-8")
    except OSError:
        pass


def search_youtube_candidates(query: str, count: int = 5) -> list[dict[str, Any]]:
    cmd = ytdlp_base_args() + [
        f"ytsearch{count}:{query}",
        "--dump-json",
        "--flat-playlist",
        "--no-playlist",
    ]
    proc = run_ytdlp(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "yt-dlp search failed").strip()
        raise RuntimeError(err[-500:])
    out: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        vid = item.get("id")
        if not vid:
            continue
        out.append(
            {
                "id": vid,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "title": item.get("title") or "",
                "uploader": item.get("uploader") or item.get("channel") or "",
                "duration": float(item.get("duration") or 0),
            }
        )
    return out


BAD_TITLE_WORDS = ("live", "concert", "reaction", "cover", "karaoke", "instrumental", "8d audio", "nightcore")


def pick_best_candidate(candidates: list[dict[str, Any]], target_title: str, target_duration: float | None) -> dict[str, Any] | None:
    if not candidates:
        return None
    tl = (target_title or "").lower()

    def score(c: dict[str, Any]) -> float:
        s = 0.0
        ct = (c.get("title") or "").lower()
        dur = c.get("duration") or 0
        if target_duration and target_duration > 0 and dur > 0:
            diff = abs(dur - target_duration)
            if diff <= 3:
                s += 100
            elif diff <= 8:
                s += 75
            elif diff <= 20:
                s += 40
            elif diff <= 45:
                s += 10
            else:
                s -= diff
        if "official audio" in ct or "topic" in (c.get("uploader") or "").lower():
            s += 25
        if "lyrics" in ct:
            s += 10
        for bad in BAD_TITLE_WORDS:
            if bad in ct and bad not in tl:
                s -= 35
        return s

    return max(candidates, key=score)


class MediaNodeUnreachable(RuntimeError):
    """The googlevideo node YouTube assigned cannot be reached from this host.

    YouTube keeps assigning the same node group for a few minutes, so retrying at once is
    useless: callers should move on and try again later.
    """


_UNREACHABLE_MARKERS = ("unreachable", "timed out", "failed to establish a new connection", "failed to resolve")


def download_audio_to_path(url: str, target_path: Path, fmt: str = "mp3") -> Path:
    """Download URL via yt-dlp directly into target_path (transcoding cleanly to mp3 or m4a)."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    stem_out = str(target_path.with_suffix("")) + ".%(ext)s"
    ext = "mp3" if fmt == "mp3" else "m4a"
    cmd = ytdlp_base_args() + [
        "--force-ipv4",
        "--socket-timeout",
        "10",
        "--retries",
        "1",
        "-f",
        "bestaudio[ext=m4a]/bestaudio/best",
        "--no-playlist",
        "--extract-audio",
        "--audio-format",
        ext,
        "--audio-quality",
        "0" if ext == "mp3" else "256K",
        "--embed-thumbnail",
        "--convert-thumbnails",
        "jpg",
        "-o",
        stem_out,
        url,
    ]
    proc = run_ytdlp(cmd, capture_output=True, text=True, timeout=240)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "yt-dlp download failed").strip()
        if "googlevideo.com" in err and any(m in err.lower() for m in _UNREACHABLE_MARKERS):
            raise MediaNodeUnreachable(err[-600:])
        raise RuntimeError(err[-600:])
    final = target_path.with_suffix(f".{ext}")
    if not final.exists():
        matches = list(target_path.parent.glob(target_path.stem + ".*"))
        audio_matches = [m for m in matches if m.suffix.lower() in (".mp3", ".m4a", ".opus", ".ogg", ".webm")]
        if not audio_matches:
            raise RuntimeError("Download finished but output file was not found")
        final = audio_matches[0]
    os.chmod(final, 0o644)
    return final


def ytdlp_version() -> str:
    try:
        p = subprocess.run([sys.executable, "-m", "yt_dlp", "--version"], capture_output=True, text=True, timeout=15)
        return p.stdout.strip() or "unknown"
    except Exception:
        return "unknown"
