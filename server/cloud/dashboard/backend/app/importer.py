"""Music Importer: YouTube URL/search queue + direct file uploads + cookies.txt & yt-dlp maintenance."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from mutagen import File as MutagenFile
from pydantic import BaseModel

from . import config, media_enrich, navidrome_client
from .auth import require_auth
from .db import get_db, now_ts

router = APIRouter(prefix="/api/import", tags=["import"], dependencies=[Depends(require_auth)])

ALLOWED_AUDIO_EXTS = {".mp3", ".m4a", ".flac", ".wav", ".ogg", ".opus", ".aac", ".alac", ".aiff"}
URL_RE = re.compile(r"^https?://", re.I)

_worker_lock = threading.Lock()
_worker_running = False


def _ensure_worker():
    global _worker_running
    with _worker_lock:
        if _worker_running:
            return
        _worker_running = True
        threading.Thread(target=_run_queue, name="import-worker", daemon=True).start()


def resume_after_restart() -> None:
    """A job that was running when the container stopped starts again, and queued ones carry on."""
    conn = get_db()
    with conn:
        conn.execute(
            "UPDATE import_jobs SET status = 'pending', progress_note = 'Queued', updated_at = ? WHERE status = 'running'",
            (now_ts(),),
        )
    _ensure_worker()


def _run_queue():
    global _worker_running
    try:
        while True:
            conn = get_db()
            row = conn.execute(
                "SELECT * FROM import_jobs WHERE status = 'pending' ORDER BY id ASC LIMIT 1"
            ).fetchone()
            if not row:
                break
            job_id = row["id"]
            with conn:
                conn.execute(
                    "UPDATE import_jobs SET status = 'running', progress_note = 'Starting…', updated_at = ? WHERE id = ?",
                    (now_ts(), job_id),
                )
            try:
                _process_job(dict(row))
            except Exception as exc:
                with conn:
                    conn.execute(
                        "UPDATE import_jobs SET status = 'failed', error = ?, progress_note = 'Failed', updated_at = ? WHERE id = ?",
                        (str(exc)[:600], now_ts(), job_id),
                    )
    finally:
        with _worker_lock:
            _worker_running = False


def _process_job(job: dict) -> None:
    conn = get_db()
    job_id = job["id"]
    source = (job["source"] or "").strip()
    is_url = bool(URL_RE.match(source))

    with conn:
        conn.execute(
            "UPDATE import_jobs SET progress_note = 'Resolving metadata…', updated_at = ? WHERE id = ?",
            (now_ts(), job_id),
        )

    target_url = source
    meta_title = job.get("title") or ""
    meta_artist = job.get("artist") or ""
    meta_album = job.get("album") or ""
    duration = None

    if not is_url:
        cands = media_enrich.search_youtube_candidates(source, count=5)
        best = media_enrich.pick_best_candidate(cands, source, None)
        if not best:
            raise RuntimeError(f"No YouTube results found for: {source}")
        target_url = best["url"]
        if not meta_title:
            meta_title = best["title"]
        if not meta_artist:
            meta_artist = best["uploader"]
        duration = best.get("duration") or None
    else:
        proc = media_enrich.run_ytdlp(
            media_enrich.ytdlp_base_args() + ["--dump-single-json", "--no-playlist", source],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                info = json.loads(proc.stdout)
                meta_title = meta_title or info.get("track") or info.get("title") or "Untitled"
                meta_artist = meta_artist or info.get("artist") or info.get("uploader") or "Unknown Artist"
                meta_album = meta_album or info.get("album") or meta_title
                duration = info.get("duration")
            except json.JSONDecodeError:
                pass

    meta_artist = media_enrich.sanitize_segment(meta_artist or "Unknown Artist")
    meta_title = media_enrich.sanitize_segment(meta_title or "Untitled")
    meta_album = media_enrich.sanitize_segment(meta_album or meta_title)

    with conn:
        conn.execute(
            "UPDATE import_jobs SET title = ?, artist = ?, album = ?, progress_note = 'Downloading audio…', updated_at = ? WHERE id = ?",
            (meta_title, meta_artist, meta_album, now_ts(), job_id),
        )

    out_path = config.MUSIC_DIR / "YouTube" / meta_artist / meta_album / f"{meta_title}.mp3"
    saved = media_enrich.download_audio_to_path(target_url, out_path, fmt="mp3")

    with conn:
        conn.execute(
            "UPDATE import_jobs SET progress_note = 'Fetching art & lyrics…', updated_at = ? WHERE id = ?",
            (now_ts(), job_id),
        )
    cover = media_enrich.fetch_itunes_cover(meta_artist, meta_title, meta_album)
    synced_lrc, plain_lyrics = media_enrich.fetch_lrclib_lyrics(meta_artist, meta_title, meta_album, duration)
    media_enrich.apply_audio_tags(
        saved,
        title=meta_title,
        artist=meta_artist,
        album=meta_album,
        album_artist=meta_artist,
        cover_bytes=cover,
        plain_lyrics=plain_lyrics,
    )
    media_enrich.write_lrc_sidecar(saved, synced_lrc)

    try:
        navidrome_client.subsonic_call_sync("startScan", timeout=10.0)
    except Exception:
        pass

    rel = str(saved.relative_to(config.MUSIC_DIR)).replace("\\", "/")
    with conn:
        conn.execute(
            "UPDATE import_jobs SET status = 'done', output_path = ?, progress_note = 'Indexed', error = NULL, updated_at = ? WHERE id = ?",
            (rel, now_ts(), job_id),
        )


class EnqueueBody(BaseModel):
    query: str
    title: str | None = None
    artist: str | None = None
    album: str | None = None


@router.get("/jobs")
def list_jobs(limit: int = 60):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM import_jobs ORDER BY id DESC LIMIT ?", (max(1, min(limit, 200)),)
    ).fetchall()
    return {
        "items": [dict(r) for r in rows],
        "ytdlp_version": media_enrich.ytdlp_version(),
        "has_cookies": config.COOKIES_PATH.exists() and config.COOKIES_PATH.stat().st_size > 10,
    }


@router.post("/enqueue")
def enqueue_job(body: EnqueueBody):
    q = body.query.strip()
    if not q:
        raise HTTPException(status_code=400, detail="Query or URL required")
    kind = "youtube" if URL_RE.match(q) else "search"
    conn = get_db()
    ts = now_ts()
    with conn:
        cur = conn.execute(
            """
            INSERT INTO import_jobs (kind, source, title, artist, album, status, progress_note, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'pending', 'Queued', ?, ?)
            """,
            (kind, q, body.title, body.artist, body.album, ts, ts),
        )
        jid = cur.lastrowid
    _ensure_worker()
    return {"ok": True, "id": jid}


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: int):
    conn = get_db()
    with conn:
        cur = conn.execute(
            "UPDATE import_jobs SET status = 'pending', error = NULL, progress_note = 'Queued', updated_at = ? WHERE id = ?",
            (now_ts(), job_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Job not found")
    _ensure_worker()
    return {"ok": True}


@router.delete("/jobs/{job_id}")
def delete_job(job_id: int):
    conn = get_db()
    with conn:
        conn.execute("DELETE FROM import_jobs WHERE id = ?", (job_id,))
    return {"ok": True}


def _move_into_library(tmp: Path, dest: Path) -> None:
    """The data folder and the music folder are separate mounts, so a plain rename between them fails."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(f".{dest.name}.part")
    try:
        shutil.copyfile(tmp, part)
        os.chmod(part, 0o644)
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)


@router.post("/upload")
async def upload_audio(files: list[UploadFile] = File(...)):
    saved_items: list[dict] = []
    skipped: list[str] = []
    for up in files:
        filename = Path(up.filename or "track.mp3").name
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_AUDIO_EXTS:
            continue
        tmp = config.DASHBOARD_DATA / f"upload_{int(time.time() * 1000)}_{media_enrich.sanitize_segment(filename)}"
        tmp.write_bytes(await up.read())

        artist = "Uploads"
        album = "Singles"
        title = Path(filename).stem
        try:
            mf = MutagenFile(str(tmp), easy=True)
            if mf and mf.tags:
                artist = (mf.tags.get("artist") or mf.tags.get("albumartist") or [artist])[0]
                album = (mf.tags.get("album") or [album])[0]
                title = (mf.tags.get("title") or [title])[0]
        except Exception:
            pass

        dest = (
            config.MUSIC_DIR
            / "Uploads"
            / media_enrich.sanitize_segment(artist)
            / media_enrich.sanitize_segment(album)
            / f"{media_enrich.sanitize_segment(title)}{ext}"
        )
        if dest.exists():
            tmp.unlink()
            skipped.append(filename)
            continue
        _move_into_library(tmp, dest)
        rel = str(dest.relative_to(config.MUSIC_DIR)).replace("\\", "/")
        ts = now_ts()
        conn = get_db()
        with conn:
            conn.execute(
                """
                INSERT INTO import_jobs (kind, source, title, artist, album, status, progress_note, output_path, created_at, updated_at)
                VALUES ('upload', ?, ?, ?, ?, 'done', 'Uploaded', ?, ?, ?)
                """,
                (filename, title, artist, album, rel, ts, ts),
            )
        saved_items.append({"filename": filename, "path": rel})

    if skipped and not saved_items:
        raise HTTPException(status_code=409, detail="Already in the library, nothing replaced: " + ", ".join(skipped))
    if not saved_items:
        raise HTTPException(status_code=400, detail="No supported audio files uploaded")
    try:
        navidrome_client.subsonic_call_sync("startScan", timeout=10.0)
    except Exception:
        pass
    return {"ok": True, "uploaded": saved_items, "skipped": skipped}


def _subdomain_flag(domain: str) -> str:
    """yt-dlp rejects the whole file unless this matches the leading dot, and iOS exports get hostOnly wrong."""
    return "TRUE" if domain.startswith(".") else "FALSE"


def _fix_netscape_line(line: str) -> str:
    fields = line.split("\t")
    if len(fields) != 7:
        return line
    domain = fields[0].removeprefix("#HttpOnly_")
    if domain.startswith("#"):
        return line
    fields[1] = _subdomain_flag(domain)
    return "\t".join(fields)


def _normalize_cookies_bytes(raw: bytes) -> tuple[bytes, str]:
    """Accept either Netscape cookies.txt or browser-extension JSON export and emit valid Netscape format."""
    text = raw.decode("utf-8", errors="replace").lstrip("\ufeff").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Cookies file is empty")

    if text.startswith("[") or text.startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON cookies: {exc}") from exc
        items = parsed.get("cookies", []) if isinstance(parsed, dict) else parsed
        if not isinstance(items, list):
            raise HTTPException(status_code=400, detail="JSON cookies must be a list of cookie objects")
        lines = ["# Netscape HTTP Cookie File", "# Converted from JSON by Orfeo Studio", ""]
        for c in items:
            if not isinstance(c, dict):
                continue
            domain = str(c.get("domain") or "").strip()
            name = str(c.get("name") or "").strip()
            value = str(c.get("value") or "")
            if not domain or not name:
                continue
            path = str(c.get("path") or "/")
            secure = "TRUE" if c.get("secure") else "FALSE"
            exp_raw = c.get("expirationDate", c.get("expires", 0))
            try:
                exp = max(0, int(float(exp_raw or 0)))
            except (TypeError, ValueError):
                exp = 0
            lines.append("\t".join((domain, _subdomain_flag(domain), path, secure, str(exp), name, value)))
        if len(lines) <= 3:
            raise HTTPException(status_code=400, detail="No valid cookie entries found in JSON")
        return (("\n".join(lines) + "\n").encode("utf-8"), "json_converted")

    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    norm = "\n".join(_fix_netscape_line(line) for line in norm.split("\n"))
    if not norm.startswith("# Netscape HTTP Cookie File"):
        norm = "# Netscape HTTP Cookie File\n\n" + norm
    return ((norm + "\n").encode("utf-8"), "netscape")


@router.post("/cookies")
async def upload_cookies(file: UploadFile = File(...)):
    raw = await file.read()
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="cookies.txt too large")
    out, fmt = _normalize_cookies_bytes(raw)
    config.COOKIES_PATH.write_bytes(out)
    os.chmod(config.COOKIES_PATH, 0o600)
    # Studio runs as root in its container; Knight reads the same file as the user who owns the folder.
    folder = config.COOKIES_PATH.parent.stat()
    os.chown(config.COOKIES_PATH, folder.st_uid, folder.st_gid)
    return {"ok": True, "bytes": len(out), "format": fmt}


@router.delete("/cookies")
def delete_cookies():
    if config.COOKIES_PATH.exists():
        config.COOKIES_PATH.unlink()
    return {"ok": True}


@router.post("/update-ytdlp")
def update_ytdlp():
    proc = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--no-cache-dir", "-U", "yt-dlp"],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=(proc.stderr or proc.stdout)[-400:])
    return {"ok": True, "version": media_enrich.ytdlp_version()}
