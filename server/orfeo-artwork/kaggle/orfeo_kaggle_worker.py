#!/usr/bin/env python3
"""Headless Kaggle GPU (T4 x2, 30h/wk free) render worker for Orfeo Animated Artwork.

Runs the exact same factory pull protocol as colab/worker.py without needing a browser tab open.
Set Kaggle Secrets (Add-ons -> Secrets) or env vars:
  ORFEO_FACTORY       = https://music.84-235-234-104.sslip.io/artwork/v1
  ORFEO_RENDER_TOKEN  = <value of /srv/orfeo/config/artwork/render-token>
  ORFEO_PARALLEL      = 4   (dual T4 handles 4 albums smoothly)
"""

import os
import subprocess
import sys
import urllib.request

FACTORY = os.environ.get("ORFEO_FACTORY", "https://music.84-235-234-104.sslip.io/artwork/v1").rstrip("/")
TOKEN = os.environ.get("ORFEO_RENDER_TOKEN", "")
PARALLEL = os.environ.get("ORFEO_PARALLEL", "4")

if not TOKEN:
    try:
        from kaggle_secrets import UserSecretsClient  # type: ignore

        usc = UserSecretsClient()
        TOKEN = usc.get_secret("ORFEO_RENDER_TOKEN")
        try:
            FACTORY = usc.get_secret("ORFEO_FACTORY").rstrip("/")
        except Exception:
            pass
    except Exception:
        pass

if not TOKEN:
    sys.exit("Set ORFEO_RENDER_TOKEN in Kaggle Secrets or environment variables.")

work_dir = "/kaggle/working/orfeo-render"
os.makedirs(work_dir, exist_ok=True)
worker_path = os.path.join(work_dir, "worker.py")

print(f"Downloading latest worker from {FACTORY}/render/worker.py ...", flush=True)
req = urllib.request.Request(f"{FACTORY}/render/worker.py", headers={"Authorization": f"Bearer {TOKEN}"})
with urllib.request.urlopen(req, timeout=60) as resp, open(worker_path, "wb") as f:
    f.write(resp.read())

env = dict(
    os.environ,
    ORFEO_FACTORY=FACTORY,
    ORFEO_RENDER_TOKEN=TOKEN,
    ORFEO_PARALLEL=str(PARALLEL),
    ORFEO_WORK=work_dir,
    ORFEO_IDLE_EXIT_MIN="2",
    PYTHONUNBUFFERED="1",
)
print(f"Starting headless Kaggle render worker (parallel={PARALLEL}) ...", flush=True)
raise SystemExit(subprocess.call([sys.executable, worker_path], env=env, cwd=work_dir))
