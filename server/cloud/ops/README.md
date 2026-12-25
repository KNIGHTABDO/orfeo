# What the live server runs beyond the rest of this repo

Copied from the Oracle server on 2026-12-25 so nothing lives only there. These are records, not an installer.

| File | Lives on the server at |
|---|---|
| `docker-compose.override.yml` | `/srv/orfeo/app/server/cloud/` |
| `orfeo-backup`, `orfeo-session-sync` | `/usr/local/sbin/` |
| `*.service`, `*.timer`, `*.path` | `/etc/systemd/system/` |

The render timer is in `server/orfeo-artwork/deploy/`; its scripts run from `/opt/orfeo-render/`.

AutoMix runs a hand-made image, `orfeo-automix:session-v1`: `cloud-orfeo-automix:latest` plus `/usr/local/bin/deno` and
the `youtube.py` and `service.py` now in `server/automix/automix`. `docker/automix.Dockerfile` does not install Deno, so
rebuilding from it alone does not give the same image.
