"""Scoped container management, host metrics, and SSE log streaming via docker-socket-proxy."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import AsyncGenerator

import httpx
import psutil
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from . import config
from .auth import require_auth

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_auth)])


def _dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return total


@router.get("/metrics")
def get_metrics():
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    du = shutil.disk_usage(str(config.MUSIC_DIR) if config.MUSIC_DIR.exists() else "/")
    load1, load5, load15 = psutil.getloadavg()
    music_bytes = _dir_size(config.MUSIC_DIR)
    artwork_bytes = _dir_size(config.MUSIC_DIR / ".orfeo-artwork")
    trash_bytes = _dir_size(config.MUSIC_DIR / ".trash")
    db_bytes = (
        _dir_size(config.NAVIDROME_DB.parent)
        + _dir_size(config.AUTOMIX_DATA)
        + _dir_size(config.ARTWORK_DB.parent)
        + _dir_size(config.BACKUPS_DIR)
    )
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.1),
        "cpu_count": psutil.cpu_count() or 1,
        "load": [round(load1, 2), round(load5, 2), round(load15, 2)],
        "ram_used": int(vm.used),
        "ram_total": int(vm.total),
        "ram_percent": vm.percent,
        "swap_used": int(sw.used),
        "swap_total": int(sw.total),
        "disk_used": int(du.used),
        "disk_total": int(du.total),
        "disk_free": int(du.free),
        "storage_breakdown": {
            "music": max(0, music_bytes - artwork_bytes - trash_bytes),
            "artwork": artwork_bytes,
            "trash": trash_bytes,
            "data_and_backups": db_bytes,
        },
    }


@router.get("/containers")
async def list_containers():
    url = f"{config.DOCKER_PROXY_URL}/containers/json?all=1"
    items: list[dict] = []
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            raw = resp.json()
    except Exception as exc:
        return {"items": [], "error": str(exc)}

    by_name = {}
    for c in raw:
        names = [n.lstrip("/") for n in (c.get("Names") or [])]
        for n in names:
            if n in config.ALLOWLISTED_CONTAINERS:
                by_name[n] = c

    for name in config.ALLOWLISTED_CONTAINERS:
        c = by_name.get(name)
        if c:
            items.append(
                {
                    "name": name,
                    "state": c.get("State", "unknown"),
                    "status": c.get("Status", ""),
                    "image": c.get("Image", ""),
                }
            )
        else:
            items.append({"name": name, "state": "missing", "status": "Not found", "image": ""})
    return {"items": items}


@router.post("/containers/{name}/restart")
async def restart_container(name: str):
    if name not in config.ALLOWLISTED_CONTAINERS:
        raise HTTPException(status_code=403, detail="Container not allowlisted")
    url = f"{config.DOCKER_PROXY_URL}/containers/{name}/restart?t=10"
    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(url)
            if resp.status_code >= 400:
                raise HTTPException(status_code=resp.status_code, detail=resp.text[:300])
        return {"ok": True, "container": name}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


def _strip_docker_mux(chunk: bytes) -> str:
    """Handle both multiplexed (8-byte header) and raw Docker log streams cleanly."""
    out: list[bytes] = []
    pos = 0
    n = len(chunk)
    while pos < n:
        if pos + 8 <= n and chunk[pos] in (0, 1, 2) and chunk[pos + 1 : pos + 4] == b"\x00\x00\x00":
            size = int.from_bytes(chunk[pos + 4 : pos + 8], "big")
            if pos + 8 + size <= n:
                out.append(chunk[pos + 8 : pos + 8 + size])
                pos += 8 + size
                continue
        out.append(chunk[pos:])
        break
    return b"".join(out).decode("utf-8", errors="replace")


@router.get("/containers/{name}/logs")
async def tail_logs(name: str, tail: int = 120):
    if name not in config.ALLOWLISTED_CONTAINERS:
        raise HTTPException(status_code=403, detail="Container not allowlisted")
    tail = max(10, min(tail, 500))
    url = f"{config.DOCKER_PROXY_URL}/containers/{name}/logs?stdout=1&stderr=1&tail={tail}&timestamps=1"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(url)
        if resp.status_code >= 400:
            raise HTTPException(status_code=resp.status_code, detail=resp.text[:300])
        text = _strip_docker_mux(resp.content)
        return {"container": name, "lines": text.splitlines()}


@router.get("/containers/{name}/logs/stream")
async def stream_logs(name: str):
    if name not in config.ALLOWLISTED_CONTAINERS:
        raise HTTPException(status_code=403, detail="Container not allowlisted")
    url = f"{config.DOCKER_PROXY_URL}/containers/{name}/logs?stdout=1&stderr=1&follow=1&tail=80&timestamps=1"

    async def gen() -> AsyncGenerator[str, None]:
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                async with client.stream("GET", url) as resp:
                    async for raw in resp.aiter_bytes():
                        text = _strip_docker_mux(raw)
                        for line in text.splitlines():
                            yield f"data: {json.dumps({'line': line})}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")
