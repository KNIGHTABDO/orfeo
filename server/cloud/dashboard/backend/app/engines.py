"""Proxy controls for AutoMix (analysis, Shazam, Colab batch token) and Artwork Factory."""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import config, navidrome_client
from .auth import require_auth

router = APIRouter(prefix="/api/engines", tags=["engines"], dependencies=[Depends(require_auth)])


def _artwork_headers() -> dict[str, str]:
    tok_file = config.ARTWORK_CONFIG_DIR / "token"
    if tok_file.exists():
        tok = tok_file.read_text(encoding="utf-8").strip()
        if tok:
            return {"Authorization": f"Bearer {tok}"}
    return {}


@router.get("/automix")
async def automix_status():
    res: dict[str, Any] = {"online": False, "status": None, "shazam_ready": False, "batch_token": None}
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            h = await client.get(f"{config.AUTOMIX_URL}/automix/v1/health")
            res["online"] = h.status_code == 200
            if res["online"]:
                st = await client.get(
                    f"{config.AUTOMIX_URL}/automix/v1/status",
                    params=navidrome_client.subsonic_params(),
                )
                if st.status_code == 200:
                    res["status"] = st.json()
            sh = await client.head(f"{config.AUTOMIX_URL}/automix/v1/recognize")
            res["shazam_ready"] = sh.status_code == 200
    except Exception as exc:
        res["error"] = str(exc)

    tok_file = config.AUTOMIX_DATA / "batch_token"
    if tok_file.exists():
        res["batch_token"] = tok_file.read_text(encoding="utf-8").strip()
    res["colab_endpoint"] = (
        f"https://{config.MUSIC_DOMAIN}/automix/v1/batch/{res['batch_token']}"
        if res["batch_token"]
        else None
    )
    return res


@router.post("/automix/batch-token")
def rotate_batch_token():
    config.AUTOMIX_DATA.mkdir(parents=True, exist_ok=True)
    tok = secrets.token_hex(24)
    tok_file = config.AUTOMIX_DATA / "batch_token"
    tok_file.write_text(tok + "\n", encoding="utf-8")
    tok_file.chmod(0o600)
    return {
        "ok": True,
        "batch_token": tok,
        "colab_endpoint": f"https://{config.MUSIC_DOMAIN}/automix/v1/batch/{tok}",
    }


@router.get("/artwork")
async def artwork_status():
    res: dict[str, Any] = {"online": False, "status": None, "settings": None, "jobs": []}
    headers = _artwork_headers()
    try:
        async with httpx.AsyncClient(timeout=8.0, headers=headers) as client:
            h = await client.get(f"{config.ARTWORK_URL}/artwork/v1/health")
            res["online"] = h.status_code == 200
            if res["online"]:
                st = await client.get(f"{config.ARTWORK_URL}/artwork/v1/status")
                if st.status_code == 200:
                    res["status"] = st.json()
                se = await client.get(f"{config.ARTWORK_URL}/artwork/v1/settings")
                if se.status_code == 200:
                    res["settings"] = se.json()
                jb = await client.get(f"{config.ARTWORK_URL}/artwork/v1/jobs?limit=30")
                if jb.status_code == 200:
                    data = jb.json()
                    res["jobs"] = data.get("jobs", data) if isinstance(data, dict) else data
                pr = await client.get(f"{config.ARTWORK_URL}/artwork/v1/render/pair")
                if pr.status_code == 200:
                    res["pairing"] = pr.json()
    except Exception as exc:
        res["error"] = str(exc)
    return res


class ArtworkSettingsBody(BaseModel):
    updates: dict[str, Any]


@router.put("/artwork/settings")
async def update_artwork_settings(body: ArtworkSettingsBody):
    headers = _artwork_headers()
    async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
        resp = await client.put(f"{config.ARTWORK_URL}/artwork/v1/settings", json=body.updates)
        if resp.status_code >= 400:
            raise HTTPException(status_code=resp.status_code, detail=resp.text[:300])
        return resp.json()


class PairApproveBody(BaseModel):
    code: str


@router.post("/artwork/pair-approve")
async def approve_pair(body: PairApproveBody):
    headers = _artwork_headers()
    async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
        resp = await client.post(
            f"{config.ARTWORK_URL}/artwork/v1/render/pair/approve",
            params={"code": body.code.strip()},
        )
        if resp.status_code >= 400:
            raise HTTPException(status_code=resp.status_code, detail=resp.text[:300])
        return resp.json()
