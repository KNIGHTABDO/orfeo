"""iPhone Library Recovery cockpit: manifest sync, batch YouTube recovery, playlist/plays/rating restore."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import backups, config, media_enrich, navidrome_client
from .auth import require_auth
from .db import get_db, now_ts

router = APIRouter(prefix="/api/recovery", tags=["recovery"], dependencies=[Depends(require_auth)])

APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
_NORM_RE = re.compile(r"[^a-z0-9\u0600-\u06ff]+")

_batch_lock = threading.Lock()
_batch_running = False
_stop_event = threading.Event()

NODE_RETRY_DELAY = 300.0
NODE_MAX_TRIES = 8


def _norm(s: str | None) -> str:
    return _NORM_RE.sub(" ", (s or "").lower()).strip()


def _safe_target_file(rel_path: str) -> Path:
    rel = rel_path.replace("\\", "/").lstrip("/")
    dest = (config.MUSIC_DIR / rel).resolve()
    if not str(dest).startswith(str(config.MUSIC_DIR.resolve())):
        raise ValueError(f"Unsafe target path: {rel_path}")
    return dest


def load_manifest_into_db() -> dict[str, Any]:
    manifest_path = config.RECOVERY_DIR / "recovery-manifest.json"
    if not manifest_path.exists():
        return {"loaded": False, "reason": "recovery-manifest.json not uploaded yet"}

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    conn = get_db()
    ts = now_ts()
    loaded = 0
    for tier_key, tier_name in (
        ("tier1_raw_local", "tier1"),
        ("tier2_transcoded_local", "tier2"),
        ("tier3_missing_with_yt_id", "tier3"),
        ("tier4_missing_no_yt_id", "tier4"),
    ):
        for s in data.get(tier_key, []):
            sid = str(s["id"])
            tpath = (s.get("path") or f"{media_enrich.sanitize_segment(s.get('artist') or 'Unknown')}/{media_enrich.sanitize_segment(s.get('title') or sid)}.mp3").lstrip("/")
            dest = _safe_target_file(tpath)
            alt_mp3 = dest.with_suffix(".mp3")
            already_exists = dest.is_file() or alt_mp3.is_file()
            existing = conn.execute("SELECT status FROM recovery_items WHERE song_id = ?", (sid,)).fetchone()
            if existing is None:
                init_status = "restored_local" if (already_exists and tier_name in ("tier1", "tier2")) else ("recovered_yt" if already_exists else "pending")
                with conn:
                    conn.execute(
                        """
                        INSERT INTO recovery_items
                          (song_id, title, artist, album, duration, suffix, bit_rate, target_path, tier, yt_id, status, output_path, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sid,
                            s.get("title") or sid,
                            s.get("artist") or "Unknown",
                            s.get("album") or "",
                            float(s.get("duration") or 0),
                            s.get("suffix") or "mp3",
                            int(s.get("bitRate") or 0),
                            tpath,
                            tier_name,
                            s.get("_yt_id"),
                            init_status,
                            str((dest if dest.is_file() else alt_mp3).relative_to(config.MUSIC_DIR)).replace("\\", "/") if already_exists else None,
                            ts,
                        ),
                    )
                loaded += 1
            elif already_exists and existing["status"] in ("pending", "failed"):
                found_p = dest if dest.is_file() else alt_mp3
                with conn:
                    conn.execute(
                        "UPDATE recovery_items SET status = ?, output_path = ?, error = NULL, updated_at = ? WHERE song_id = ?",
                        (
                            "restored_local" if tier_name in ("tier1", "tier2") else "recovered_yt",
                            str(found_p.relative_to(config.MUSIC_DIR)).replace("\\", "/"),
                            ts,
                            sid,
                        ),
                    )
    return {"loaded": True, "inserted": loaded}


def _recover_one(item: dict) -> dict[str, Any]:
    conn = get_db()
    sid = item["song_id"]
    with conn:
        conn.execute(
            "UPDATE recovery_items SET status = 'downloading', error = NULL, updated_at = ? WHERE song_id = ?",
            (now_ts(), sid),
        )

    dest = _safe_target_file(item["target_path"])
    # Check if already present on disk
    if dest.is_file() or dest.with_suffix(".mp3").is_file():
        fp = dest if dest.is_file() else dest.with_suffix(".mp3")
        rel = str(fp.relative_to(config.MUSIC_DIR)).replace("\\", "/")
        with conn:
            conn.execute(
                "UPDATE recovery_items SET status = ?, output_path = ?, updated_at = ? WHERE song_id = ?",
                ("restored_local" if item["tier"] in ("tier1", "tier2") else "recovered_yt", rel, now_ts(), sid),
            )
        return {"ok": True, "song_id": sid, "path": rel, "cached": True}

    custom_url = (item.get("custom_url") or "").strip()
    yt_id = (item.get("yt_id") or "").strip()
    matched_title = None
    matched_duration = None
    if custom_url:
        url = custom_url
    elif yt_id:
        url = f"https://www.youtube.com/watch?v={yt_id}"
    else:
        query = f"{item['artist']} {item['title']} audio".strip()
        cands = media_enrich.search_youtube_candidates(query, count=5)
        best = media_enrich.pick_best_candidate(cands, item["title"], item.get("duration") or None)
        if not best:
            raise RuntimeError(f"No YouTube match for: {item['artist']} - {item['title']}")
        url = best["url"]
        matched_title = best["title"]
        matched_duration = best.get("duration") or None

    saved = media_enrich.download_audio_to_path(url, dest, fmt="mp3")

    # Apply metadata from recovery SQLite if available
    clean_db = config.RECOVERY_DIR / "library-clean.sqlite"
    year = genre = track = disc = album_artist = None
    if clean_db.exists():
        sc = sqlite3.connect(f"file:{clean_db}?mode=ro", uri=True)
        sc.row_factory = sqlite3.Row
        try:
            row = sc.execute("SELECT * FROM song WHERE id = ?", (sid,)).fetchone()
            if row:
                year = row["year"] or None
                genre = row["genre"] or None
                track = row["track"] or None
                disc = row["discNumber"] or None
                album_artist = row["artist"] or None
        finally:
            sc.close()

    cover = media_enrich.fetch_itunes_cover(item["artist"], item["title"], item.get("album") or "")
    synced_lrc, plain_lyrics = media_enrich.fetch_lrclib_lyrics(
        item["artist"], item["title"], item.get("album") or "", item.get("duration") or None
    )
    media_enrich.apply_audio_tags(
        saved,
        title=item["title"],
        artist=item["artist"],
        album=item.get("album") or None,
        album_artist=album_artist or item["artist"],
        year=year,
        genre=genre,
        track=track,
        disc=disc,
        cover_bytes=cover,
        plain_lyrics=plain_lyrics,
    )
    media_enrich.write_lrc_sidecar(saved, synced_lrc)

    rel = str(saved.relative_to(config.MUSIC_DIR)).replace("\\", "/")
    with conn:
        conn.execute(
            """
            UPDATE recovery_items
            SET status = 'recovered_yt', output_path = ?, matched_title = ?, matched_duration = ?, error = NULL, updated_at = ?
            WHERE song_id = ?
            """,
            (rel, matched_title, matched_duration, now_ts(), sid),
        )
    return {"ok": True, "song_id": sid, "path": rel, "matched_title": matched_title, "matched_duration": matched_duration}


def _run_batch(limit: int = 0):
    global _batch_running
    processed = 0
    consecutive_bot_errors = 0
    node_tries: dict[str, int] = defaultdict(int)
    retry_at: dict[str, float] = {}
    try:
        while not _stop_event.is_set():
            if limit and processed >= limit:
                break
            conn = get_db()
            pending = conn.execute(
                "SELECT * FROM recovery_items WHERE status = 'pending' ORDER BY tier ASC, artist ASC, title ASC"
            ).fetchall()
            if not pending:
                break
            row = next((r for r in pending if retry_at.get(r["song_id"], 0.0) <= time.time()), None)
            if row is None:
                _stop_event.wait(10)
                continue
            item = dict(row)
            try:
                _recover_one(item)
                consecutive_bot_errors = 0
            except media_enrich.MediaNodeUnreachable as exc:
                sid = item["song_id"]
                node_tries[sid] += 1
                retry_at[sid] = time.time() + NODE_RETRY_DELAY
                with conn:
                    conn.execute(
                        "UPDATE recovery_items SET status = ?, error = ?, updated_at = ? WHERE song_id = ?",
                        ("failed" if node_tries[sid] >= NODE_MAX_TRIES else "pending", str(exc), now_ts(), sid),
                    )
            except Exception as exc:
                msg = str(exc)[:600]
                with conn:
                    conn.execute(
                        "UPDATE recovery_items SET status = 'failed', error = ?, updated_at = ? WHERE song_id = ?",
                        (msg, now_ts(), item["song_id"]),
                    )
                if "confirm you're not a bot" in msg.lower() or "sign in to confirm" in msg.lower():
                    consecutive_bot_errors += 1
                    if consecutive_bot_errors >= 3:
                        # Stop spinning if YouTube blocks the datacenter IP cleanly
                        with conn:
                            conn.execute(
                                "INSERT OR REPLACE INTO kv (key, value) VALUES ('recovery_paused_reason', ?)",
                                ("YouTube requested bot verification. Upload a burner cookies.txt in Import → YouTube Cookies, then press Start Recovery.",),
                            )
                        break
            processed += 1
            time.sleep(1.5)
        try:
            navidrome_client.subsonic_call_sync("startScan", timeout=10.0)
        except Exception:
            pass
    finally:
        with _batch_lock:
            conn = get_db()
            with conn:
                conn.execute("DELETE FROM kv WHERE key = 'recovery_active'")
            _batch_running = False
            _stop_event.clear()


@router.get("/status")
def status(filter: str = "all", q: str = "", limit: int = 120):
    load_manifest_into_db()
    conn = get_db()
    counts_rows = conn.execute(
        "SELECT status, COUNT(*) AS cnt FROM recovery_items GROUP BY status"
    ).fetchall()
    counts = {r["status"]: int(r["cnt"]) for r in counts_rows}
    total = sum(counts.values())

    where = ["1=1"]
    params: list[Any] = []
    if filter == "pending":
        where.append("status IN ('pending', 'downloading')")
    elif filter == "failed":
        where.append("status = 'failed'")
    elif filter == "restored":
        where.append("status IN ('restored_local', 'recovered_yt')")
    if q.strip():
        like = f"%{q.strip()}%"
        where.append("(title LIKE ? OR artist LIKE ? OR album LIKE ? OR target_path LIKE ?)")
        params.extend([like, like, like, like])

    items = [
        dict(r)
        for r in conn.execute(
            f"SELECT * FROM recovery_items WHERE {' AND '.join(where)} ORDER BY CASE status WHEN 'downloading' THEN 0 WHEN 'failed' THEN 1 WHEN 'pending' THEN 2 ELSE 3 END, artist, title LIMIT ?",
            [*params, max(1, min(limit, 500))],
        ).fetchall()
    ]
    reason_row = conn.execute("SELECT value FROM kv WHERE key = 'recovery_paused_reason'").fetchone()
    return {
        "total": total,
        "counts": counts,
        "running": _batch_running,
        "paused_reason": reason_row["value"] if reason_row else None,
        "has_cookies": config.COOKIES_PATH.exists() and config.COOKIES_PATH.stat().st_size > 10,
        "items": items,
    }


class StartBody(BaseModel):
    limit: int = 0
    retry_failed: bool = False


@router.post("/start")
def start_batch(body: StartBody):
    global _batch_running
    load_manifest_into_db()
    conn = get_db()
    with conn:
        conn.execute("DELETE FROM kv WHERE key = 'recovery_paused_reason'")
        if body.retry_failed:
            conn.execute("UPDATE recovery_items SET status = 'pending', error = NULL, updated_at = ? WHERE status = 'failed'", (now_ts(),))
    with _batch_lock:
        if _batch_running:
            return {"ok": True, "already_running": True}
        # No batch is running, so any 'downloading' row was orphaned by a restart.
        with conn:
            conn.execute("UPDATE recovery_items SET status = 'pending' WHERE status = 'downloading'")
            if not body.limit:
                conn.execute("INSERT OR REPLACE INTO kv (key, value) VALUES ('recovery_active', '1')")
        _stop_event.clear()
        _batch_running = True
        threading.Thread(target=_run_batch, args=(body.limit,), name="recovery-worker", daemon=True).start()
    return {"ok": True, "started": True}


def resume_after_restart() -> None:
    """A full batch that was running when the container stopped carries on by itself."""
    if get_db().execute("SELECT 1 FROM kv WHERE key = 'recovery_active'").fetchone():
        start_batch(StartBody())


@router.post("/pause")
def pause_batch():
    _stop_event.set()
    return {"ok": True, "stopping": True}


class OverrideBody(BaseModel):
    custom_url: str


@router.post("/items/{song_id}/retry")
def retry_one(song_id: str, body: OverrideBody | None = None):
    conn = get_db()
    if body and body.custom_url.strip():
        with conn:
            conn.execute(
                "UPDATE recovery_items SET custom_url = ?, updated_at = ? WHERE song_id = ?",
                (body.custom_url.strip(), now_ts(), song_id),
            )
    row = conn.execute("SELECT * FROM recovery_items WHERE song_id = ?", (song_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Recovery item not found")
    try:
        res = _recover_one(dict(row))
        try:
            navidrome_client.subsonic_call_sync("startScan", timeout=10.0)
        except Exception:
            pass
        return res
    except Exception as exc:
        with conn:
            conn.execute(
                "UPDATE recovery_items SET status = 'failed', error = ?, updated_at = ? WHERE song_id = ?",
                (str(exc)[:600], now_ts(), song_id),
            )
        raise HTTPException(status_code=502, detail=str(exc)[:400])


@router.post("/sync-navidrome")
def sync_navidrome():
    """Trigger Navidrome scan, restore missing playlist songs from library-clean.sqlite, and plays & ratings."""
    clean_db = config.RECOVERY_DIR / "library-clean.sqlite"
    if not clean_db.exists():
        raise HTTPException(status_code=404, detail="library-clean.sqlite not found in recovery folder")
    if not config.NAVIDROME_DB.exists():
        raise HTTPException(status_code=503, detail="Navidrome DB not initialized yet")

    # 1. Pre-write backup
    backups.create_backup(trigger_type="pre_restore")

    # 2. Trigger full scan and wait up to 90s
    navidrome_client.subsonic_call_sync("startScan", {"fullScan": "true"}, timeout=15.0)
    time.sleep(2.0)
    for _ in range(45):
        st = navidrome_client.subsonic_call_sync("getScanStatus", timeout=10.0).get("scanStatus", {})
        if not st.get("scanning"):
            break
        time.sleep(2.0)

    # 3. Map old song IDs -> new Navidrome media_file IDs
    old_conn = sqlite3.connect(f"file:{clean_db}?mode=ro", uri=True)
    old_conn.row_factory = sqlite3.Row
    nd_conn = sqlite3.connect(str(config.NAVIDROME_DB), timeout=30)
    nd_conn.row_factory = sqlite3.Row
    try:
        nd_files = nd_conn.execute(
            "SELECT id, path, title, artist, album FROM media_file WHERE missing = 0"
        ).fetchall()
        by_path: dict[str, str] = {}
        by_stem: dict[str, str] = {}
        by_at: dict[tuple[str, str], str] = {}
        for f in nd_files:
            rel = (f["path"] or "").replace("\\", "/").lstrip("/")
            by_path[rel.lower()] = f["id"]
            by_stem[str(Path(rel).with_suffix("")).lower()] = f["id"]
            by_at[(_norm(f["artist"]), _norm(f["title"]))] = f["id"]

        old_songs = old_conn.execute("SELECT * FROM song").fetchall()
        id_map: dict[str, str] = {}
        for s in old_songs:
            rel = (s["path"] or "").replace("\\", "/").lstrip("/")
            nid = (
                by_path.get(rel.lower())
                or by_stem.get(str(Path(rel).with_suffix("")).lower())
                or by_at.get((_norm(s["artist"]), _norm(s["title"])))
            )
            if nid:
                id_map[str(s["id"])] = nid

        # 4. Add to the playlists by name. A playlist is never deleted: it may hold songs added since.
        existing_pls = {
            p["name"]: p["id"]
            for p in navidrome_client.subsonic_call_sync("getPlaylists", timeout=15.0)
            .get("playlists", {})
            .get("playlist", [])
        }
        old_pls = old_conn.execute("SELECT id, name FROM playlist ORDER BY name").fetchall()
        pl_entries: dict[str, list[str]] = defaultdict(list)
        for r in old_conn.execute("SELECT playlistId, songId FROM playlistEntry ORDER BY playlistId, position").fetchall():
            mapped = id_map.get(str(r["songId"]))
            if mapped:
                pl_entries[str(r["playlistId"])].append(mapped)

        playlists_created = 0
        playlists_updated = 0
        playlists_failed: list[str] = []
        for pl in old_pls:
            name = pl["name"]
            song_ids = pl_entries.get(str(pl["id"]), [])
            if not song_ids:
                continue
            existing = existing_pls.get(name)
            if existing:
                found = navidrome_client.subsonic_call_sync("getPlaylist", {"id": existing}, timeout=15.0)
                if found.get("status") != "ok":
                    playlists_failed.append(name)
                    continue
                present = {e.get("id") for e in found.get("playlist", {}).get("entry", [])}
                new = [sid for sid in dict.fromkeys(song_ids) if sid not in present]
                if not new:
                    continue
                endpoint, extra = "updatePlaylist", [("playlistId", existing)] + [("songIdToAdd", sid) for sid in new]
            else:
                # POST form: large playlists do not fit in a URL.
                endpoint, extra = "createPlaylist", [("name", name)] + [("songId", sid) for sid in song_ids]
            res = navidrome_client.subsonic_post_form_sync(endpoint, extra, timeout=30.0)
            if res.get("status") != "ok":
                playlists_failed.append(name)
            elif existing:
                playlists_updated += 1
            else:
                playlists_created += 1
                if res.get("playlist", {}).get("id"):
                    existing_pls[name] = res["playlist"]["id"]

        # 5. Restore lifetime play counts, last-played dates, and ratings via Subsonic/annotation table
        user_row = nd_conn.execute("SELECT id FROM user WHERE user_name = ? LIMIT 1", (config.NAVIDROME_ADMIN_USER,)).fetchone()
        plays_restored = 0
        ratings_restored = 0
        if user_row:
            uid = user_row["id"]
            ann_cols = {r[1] for r in nd_conn.execute("PRAGMA table_info(annotation)").fetchall()}
            with nd_conn:
                for s in old_songs:
                    nid = id_map.get(str(s["id"]))
                    if not nid:
                        continue
                    pc = int(s["playCount"] or 0)
                    rt = int(s["userRating"] or 0)
                    if pc == 0 and rt == 0:
                        continue
                    pdate = None
                    if s["played"] is not None:
                        try:
                            pdate = (APPLE_EPOCH + timedelta(seconds=float(s["played"]))).strftime("%Y-%m-%d %H:%M:%S+00:00")
                        except Exception:
                            pdate = None
                    existing_ann = nd_conn.execute(
                        "SELECT play_count, rating FROM annotation WHERE user_id = ? AND item_id = ? AND item_type = 'media_file'",
                        (uid, nid),
                    ).fetchone()
                    if existing_ann:
                        new_pc = max(int(existing_ann["play_count"] or 0), pc)
                        new_rt = max(int(existing_ann["rating"] or 0), rt)
                        nd_conn.execute(
                            "UPDATE annotation SET play_count = ?, rating = ?, play_date = COALESCE(?, play_date) WHERE user_id = ? AND item_id = ? AND item_type = 'media_file'",
                            (new_pc, new_rt, pdate, uid, nid),
                        )
                    else:
                        cols_ins = ["user_id", "item_id", "item_type", "play_count", "play_date", "rating", "starred"]
                        vals_ins: list[Any] = [uid, nid, "media_file", pc, pdate, rt, 0]
                        if "rated_at" in ann_cols:
                            cols_ins.append("rated_at")
                            vals_ins.append(pdate)
                        placeholders = ",".join("?" for _ in cols_ins)
                        nd_conn.execute(
                            f"INSERT INTO annotation ({','.join(cols_ins)}) VALUES ({placeholders})",
                            vals_ins,
                        )
                    if pc > 0:
                        plays_restored += pc
                    if rt > 0:
                        ratings_restored += 1

        return {
            "ok": True,
            "matched_songs": len(id_map),
            "total_old_songs": len(old_songs),
            "playlists_created": playlists_created,
            "playlists_updated": playlists_updated,
            "playlists_failed": playlists_failed,
            "plays_restored": plays_restored,
            "ratings_restored": ratings_restored,
        }
    finally:
        old_conn.close()
        nd_conn.close()
