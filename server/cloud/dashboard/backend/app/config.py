"""Central environment configuration for Orfeo Studio backend."""

from __future__ import annotations

import os
import secrets
from pathlib import Path


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


MUSIC_DOMAIN = _env("MUSIC_DOMAIN", "music.localhost")
STUDIO_DOMAIN = _env("STUDIO_DOMAIN", "studio.localhost")

NAVIDROME_URL = _env("NAVIDROME_URL", "http://navidrome:4533").rstrip("/")
NAVIDROME_ADMIN_USER = _env("NAVIDROME_ADMIN_USER", "knight")
NAVIDROME_ADMIN_PASS = _env("NAVIDROME_ADMIN_PASS", "")
NAVIDROME_DB = Path(_env("NAVIDROME_DB", "/data/navidrome/navidrome.db"))

AUTOMIX_URL = _env("AUTOMIX_URL", "http://orfeo-automix:4534").rstrip("/")
AUTOMIX_DATA = Path(_env("AUTOMIX_DATA", "/data/automix"))
AUTOMIX_DB = Path(_env("AUTOMIX_DB", "/data/automix/analysis.db"))
AUTOMIX_BATCH_TOKEN = _env("AUTOMIX_BATCH_TOKEN", "")

ARTWORK_URL = _env("ARTWORK_URL", "http://orfeo-artwork:4535").rstrip("/")
ARTWORK_DB = Path(_env("ARTWORK_DB", "/data/artwork/queue.db"))
ARTWORK_CONFIG_DIR = Path(_env("ARTWORK_CONFIG_DIR", "/config/artwork"))

DASHBOARD_PASSWORD = _env("DASHBOARD_PASSWORD", "")
DASHBOARD_SECRET_KEY = _env("DASHBOARD_SECRET_KEY", "") or secrets.token_hex(32)
DASHBOARD_DATA = Path(_env("DASHBOARD_DATA", "/data/dashboard"))
DASHBOARD_DB = DASHBOARD_DATA / "dashboard.db"
RECOVERY_DIR = DASHBOARD_DATA / "recovery"
BACKUPS_DIR = DASHBOARD_DATA / "backups"
COOKIES_PATH = DASHBOARD_DATA / "cookies.txt"

MUSIC_DIR = Path(_env("MUSIC_DIR", "/music"))
BGUTIL_URL = _env("BGUTIL_URL", "http://bgutil-pot:4416").rstrip("/")
DOCKER_PROXY_URL = _env("DOCKER_PROXY_URL", "http://docker-socket-proxy:2375").rstrip("/")
STATIC_DIR = Path("/app/static")

ALLOWLISTED_CONTAINERS = (
    "navidrome",
    "orfeo-automix",
    "orfeo-artwork",
    "bgutil-pot",
    "caddy",
)

for d in (DASHBOARD_DATA, RECOVERY_DIR, BACKUPS_DIR):
    d.mkdir(parents=True, exist_ok=True)
