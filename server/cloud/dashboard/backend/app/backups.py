"""WAL-safe SQLite backups + manifest/playlist archive snapshots + optional GitHub Vault & Cloudflare R2 S3 sync."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import logging
import os
import sqlite3
import tarfile
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import config, navidrome_client
from .auth import require_auth
from .db import get_db, now_ts

router = APIRouter(prefix="/api/backups", tags=["backups"], dependencies=[Depends(require_auth)])

KEEP_MAX = 14
log = logging.getLogger("studio.backups")
OFFSITE_CONFIG_FILE = config.DASHBOARD_DATA / "offsite.json"
_scheduler_started = False


def _load_offsite_cfg() -> dict[str, Any]:
    if not OFFSITE_CONFIG_FILE.exists():
        return {}
    try:
        return json.loads(OFFSITE_CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_offsite_cfg(cfg: dict[str, Any]) -> None:
    OFFSITE_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    OFFSITE_CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    os.chmod(OFFSITE_CONFIG_FILE, 0o600)


def _sqlite_safe_copy(src: Path, dst: Path) -> bool:
    if not src.exists():
        return False
    mode = "mode=ro"
    # A stopped writer leaves no -wal file, and a WAL database on a read-only mount then only opens as immutable.
    if not os.access(src.parent, os.W_OK) and not Path(f"{src}-wal").exists():
        mode += "&immutable=1"
    src_conn = sqlite3.connect(f"file:{src}?{mode}", uri=True, timeout=30)
    try:
        dst_conn = sqlite3.connect(str(dst))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()
    return True


def _github_put_file(repo: str, token: str, rel_path: str, content: bytes, message: str) -> None:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    url = f"https://api.github.com/repos/{repo}/contents/{rel_path}"
    with httpx.Client(timeout=20.0, headers=headers) as client:
        sha = None
        existing = client.get(url)
        if existing.status_code == 200:
            sha = existing.json().get("sha")
        payload: dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(content).decode("ascii"),
        }
        if sha:
            payload["sha"] = sha
        resp = client.put(url, json=payload)
        if resp.status_code >= 300:
            raise RuntimeError(f"GitHub {rel_path}: HTTP {resp.status_code} {resp.text[:160]}")


def _sync_github_vault(manifest_bytes: bytes, playlists_bytes: bytes, cfg: dict[str, Any]) -> str | None:
    repo = (cfg.get("github_repo") or "").strip()
    token = (cfg.get("github_token") or "").strip()
    if not repo or not token:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    _github_put_file(repo, token, "library-manifest.json", manifest_bytes, f"backup: manifest {stamp}")
    _github_put_file(repo, token, "playlists.json", playlists_bytes, f"backup: playlists {stamp}")
    for fn in ("docker-compose.yml", "Caddyfile"):
        p = Path("/stack-config") / fn
        if p.exists():
            _github_put_file(repo, token, f"config/{fn}", p.read_bytes(), f"backup: {fn} {stamp}")
    return f"GitHub synced ({repo})"


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _sync_r2_s3(archive_path: Path, cfg: dict[str, Any]) -> str | None:
    endpoint = (cfg.get("r2_endpoint") or "").strip().rstrip("/")
    bucket = (cfg.get("r2_bucket") or "").strip()
    access_key = (cfg.get("r2_access_key") or "").strip()
    secret_key = (cfg.get("r2_secret_key") or "").strip()
    region = (cfg.get("r2_region") or "auto").strip()
    if not (endpoint and bucket and access_key and secret_key):
        return None

    body = archive_path.read_bytes()
    payload_hash = hashlib.sha256(body).hexdigest()
    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    parsed = urlparse(endpoint)
    host = parsed.netloc
    object_key = f"snapshots/{archive_path.name}"
    canonical_uri = "/" + "/".join(quote(seg, safe="-_.~") for seg in f"{bucket}/{object_key}".split("/"))
    canonical_headers = f"host:{host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
    signed_headers = "host;x-amz-content-sha256;x-amz-date"
    canonical_request = f"PUT\n{canonical_uri}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = (
        f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n"
        f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
    )

    k_date = _hmac_sha256(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, "s3")
    k_signing = _hmac_sha256(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    auth_header = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    url = f"{endpoint}{canonical_uri}"
    headers = {
        "Authorization": auth_header,
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_hash,
        "Content-Type": "application/gzip",
    }
    with httpx.Client(timeout=60.0) as client:
        resp = client.put(url, content=body, headers=headers)
        if resp.status_code >= 300:
            raise RuntimeError(f"R2 upload: HTTP {resp.status_code} {resp.text[:160]}")
    return f"R2 uploaded ({bucket}/{object_key})"


def _error_file() -> Path:
    return config.DASHBOARD_DATA / "backup_error.txt"


def _note_error(message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    log.error("backup failed: %s", message)
    _error_file().write_text(f"{stamp}: {message[:400]}", encoding="utf-8")


def create_backup(trigger_type: str = "manual") -> dict:
    """Raises when any database could not be copied; what could be saved is kept, marked incomplete."""
    try:
        result, failed = _write_backup(trigger_type)
    except Exception as exc:
        _note_error(str(exc))
        raise
    if failed:
        message = "not in the backup: " + "; ".join(failed)
        _note_error(message)
        raise HTTPException(status_code=500, detail=f"Backup incomplete, {message}")
    _error_file().unlink(missing_ok=True)
    return result


def _write_backup(trigger_type: str) -> tuple[dict, list[str]]:
    failed: list[str] = []
    config.BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    archive_name = f"orfeo-vault-{stamp}.tar.gz"
    archive_path = config.BACKUPS_DIR / archive_name

    summary = navidrome_client.library_summary()
    playlists = navidrome_client.query_playlists()
    manifest_bytes = json.dumps(
        {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "music_domain": config.MUSIC_DOMAIN,
            "summary": summary,
            "playlists": playlists,
        },
        indent=2,
        ensure_ascii=False,
    ).encode("utf-8")
    playlists_bytes = json.dumps(playlists, indent=2, ensure_ascii=False).encode("utf-8")

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        with tarfile.open(archive_path, "w:gz") as tar:
            for label, db_path in (
                ("navidrome.db", config.NAVIDROME_DB),
                ("analysis.db", config.AUTOMIX_DB),
                ("queue.db", config.ARTWORK_DB),
                ("dashboard.db", config.DASHBOARD_DB),
            ):
                snap = tmp / label
                try:
                    if _sqlite_safe_copy(db_path, snap):
                        tar.add(snap, arcname=f"db/{label}")
                    elif label == "navidrome.db":
                        failed.append(f"{label}: file not found")
                except Exception as exc:
                    failed.append(f"{label}: {exc}")

            ti = tarfile.TarInfo(name="library-manifest.json")
            ti.size = len(manifest_bytes)
            tar.addfile(ti, io.BytesIO(manifest_bytes))

            for fn in ("docker-compose.yml", "Caddyfile"):
                p = Path("/stack-config") / fn
                if p.exists():
                    tar.add(p, arcname=f"config/{fn}")

    if failed:
        trigger_type = "incomplete"
    size = archive_path.stat().st_size
    conn = get_db()
    with conn:
        conn.execute(
            """
            INSERT INTO backup_runs (filename, bytes, trigger_type, songs_count, playlists_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (archive_name, size, trigger_type, summary.get("songs", 0), len(playlists), now_ts()),
        )
        # Counted per kind, so manual and pre-restore backups never push out the nightly ones.
        old_rows = conn.execute(
            "SELECT id, filename FROM backup_runs WHERE trigger_type = ? ORDER BY id DESC LIMIT -1 OFFSET ?",
            (trigger_type, KEEP_MAX),
        ).fetchall()
        for r in old_rows:
            fp = config.BACKUPS_DIR / r["filename"]
            if fp.exists():
                try:
                    fp.unlink()
                except OSError:
                    pass
            conn.execute("DELETE FROM backup_runs WHERE id = ?", (r["id"],))

    # Optional offsite sync (never fails the local backup)
    cfg = _load_offsite_cfg()
    offsite_notes: list[str] = []
    for label, fn in (
        ("GitHub", lambda: _sync_github_vault(manifest_bytes, playlists_bytes, cfg)),
        ("R2", lambda: _sync_r2_s3(archive_path, cfg)),
    ):
        try:
            msg = fn()
            if msg:
                offsite_notes.append(msg)
        except Exception as exc:
            offsite_notes.append(f"{label} error: {str(exc)[:140]}")

    if offsite_notes:
        status_str = f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} — " + " · ".join(offsite_notes)
        cfg["last_offsite_status"] = status_str
        _save_offsite_cfg(cfg)

    return {
        "ok": True,
        "filename": archive_name,
        "bytes": size,
        "songs_count": summary.get("songs", 0),
        "playlists_count": len(playlists),
        "offsite": offsite_notes,
    }, failed


def _daily_scheduler():
    while True:
        time.sleep(3600)
        try:
            now = datetime.now(timezone.utc)
            if now.hour == 3:
                conn = get_db()
                last = conn.execute(
                    "SELECT created_at FROM backup_runs WHERE trigger_type != 'incomplete' ORDER BY id DESC LIMIT 1"
                ).fetchone()
                if not last or (time.time() - float(last["created_at"])) > 18 * 3600:
                    create_backup(trigger_type="scheduled")
        except Exception:
            log.exception("scheduled backup")


def start_scheduler():
    global _scheduler_started
    if not _scheduler_started:
        _scheduler_started = True
        threading.Thread(target=_daily_scheduler, name="backup-scheduler", daemon=True).start()


@router.get("/offsite")
def get_offsite():
    cfg = _load_offsite_cfg()
    return {
        "github_repo": cfg.get("github_repo", "KNIGHTABDO/orfeo-vault"),
        "github_configured": bool(cfg.get("github_repo") and cfg.get("github_token")),
        "r2_endpoint": cfg.get("r2_endpoint", ""),
        "r2_bucket": cfg.get("r2_bucket", ""),
        "r2_configured": bool(
            cfg.get("r2_endpoint") and cfg.get("r2_bucket") and cfg.get("r2_access_key") and cfg.get("r2_secret_key")
        ),
        "last_offsite_status": cfg.get("last_offsite_status"),
    }


class OffsiteUpdateBody(BaseModel):
    github_repo: str | None = None
    github_token: str | None = None
    r2_endpoint: str | None = None
    r2_bucket: str | None = None
    r2_access_key: str | None = None
    r2_secret_key: str | None = None


@router.put("/offsite")
def put_offsite(body: OffsiteUpdateBody):
    cfg = _load_offsite_cfg()
    if body.github_repo is not None:
        cfg["github_repo"] = body.github_repo.strip()
    if body.github_token:
        cfg["github_token"] = body.github_token.strip()
    if body.r2_endpoint is not None:
        cfg["r2_endpoint"] = body.r2_endpoint.strip()
    if body.r2_bucket is not None:
        cfg["r2_bucket"] = body.r2_bucket.strip()
    if body.r2_access_key:
        cfg["r2_access_key"] = body.r2_access_key.strip()
    if body.r2_secret_key:
        cfg["r2_secret_key"] = body.r2_secret_key.strip()
    _save_offsite_cfg(cfg)
    return get_offsite()


@router.get("")
def list_backups():
    conn = get_db()
    rows = conn.execute("SELECT * FROM backup_runs ORDER BY id DESC LIMIT 30").fetchall()
    error = _error_file().read_text(encoding="utf-8") if _error_file().exists() else None
    return {"items": [dict(r) for r in rows], "last_error": error}


@router.post("/run")
def run_backup():
    return create_backup(trigger_type="manual")


@router.get("/{filename}/download")
def download_backup(filename: str):
    if "/" in filename or "\\" in filename or ".." in filename or not filename.endswith(".tar.gz"):
        raise HTTPException(status_code=400, detail="Invalid filename")
    path = config.BACKUPS_DIR / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Backup not found")
    return FileResponse(str(path), filename=filename, media_type="application/gzip")
