"""Orfeo Studio Cloud Management Dashboard — FastAPI entry point."""

from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import auth, backups, config, docker_ops, engines, importer, navidrome_client, recovery
from .db import init_db

app = FastAPI(title="Orfeo Studio", docs_url=None, redoc_url=None, openapi_url=None)


@app.on_event("startup")
def on_startup():
    init_db()
    backups.start_scheduler()
    recovery.resume_after_restart()
    importer.resume_after_restart()


@app.get("/api/health")
def health():
    return {"ok": True, "service": "orfeo-studio"}


@app.get("/api/overview", dependencies=[Depends(auth.require_auth)])
async def overview():
    scan = {"scanning": False, "count": 0}
    nd_ok = False
    try:
        ping = await navidrome_client.subsonic_call("ping", timeout=5.0)
        nd_ok = ping.get("status") == "ok"
        if nd_ok:
            sc = await navidrome_client.subsonic_call("getScanStatus", timeout=5.0)
            scan = sc.get("scanStatus", scan)
    except Exception:
        pass
    recovery.load_manifest_into_db()
    return {
        "music_url": f"https://{config.MUSIC_DOMAIN}",
        "studio_url": f"https://{config.STUDIO_DOMAIN}",
        "navidrome_user": config.NAVIDROME_ADMIN_USER,
        "navidrome_online": nd_ok,
        "scan": scan,
        "library": navidrome_client.library_summary(),
    }


@app.post("/api/library/scan", dependencies=[Depends(auth.require_auth)])
async def trigger_scan(full: bool = False):
    try:
        res = await navidrome_client.subsonic_call("startScan", {"fullScan": "true" if full else "false"}, timeout=10.0)
        return {"ok": True, "scan": res.get("scanStatus", {})}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/library/songs", dependencies=[Depends(auth.require_auth)])
def get_songs(q: str = "", fmt: str = "", limit: int = 120, offset: int = 0):
    return navidrome_client.query_songs(search=q, fmt=fmt, limit=max(1, min(limit, 500)), offset=max(0, offset))


@app.get("/api/library/playlists", dependencies=[Depends(auth.require_auth)])
def get_playlists():
    return {"items": navidrome_client.query_playlists()}


app.include_router(auth.router)
app.include_router(docker_ops.router)
app.include_router(importer.router)
app.include_router(recovery.router)
app.include_router(engines.router)
app.include_router(backups.router)

if config.STATIC_DIR.exists():
    assets = config.STATIC_DIR / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")


@app.get("/{full_path:path}")
def spa_fallback(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found")
    candidate = config.STATIC_DIR / full_path
    if full_path and candidate.is_file() and str(candidate.resolve()).startswith(str(config.STATIC_DIR.resolve())):
        return FileResponse(str(candidate))
    index = config.STATIC_DIR / "index.html"
    if index.is_file():
        return FileResponse(str(index))
    return {"ok": True, "message": "Orfeo Studio API running"}
