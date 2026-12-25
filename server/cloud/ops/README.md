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

## Off-site copy: `orfeo-vault-push`

Runs every night at 04:30 UTC, after the local restic backup, and pushes to the private GitHub repo `orfeo-vault`:
music, published covers, playlists and plays as JSON, and once a week the databases and settings, encrypted with the
restic key. It never deletes anything from the vault. The key is also kept off the server, on the owner's PC.

Open the encrypted part: `openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:<key file> -in state/orfeo-state.tar.zst.enc | tar --zstd -xf -`

Install: copy the script to `/usr/local/sbin/` (mode 750), the two units to `/etc/systemd/system/`, then
`systemctl enable --now orfeo-vault-push.timer`. GitHub refuses files over 100 MB; larger ones are skipped and named in the log.
