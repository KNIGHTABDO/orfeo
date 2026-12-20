#!/usr/bin/env python3
"""Headless Kaggle GPU (T4 x2, 30h/wk free) render worker for Orfeo Animated Artwork.

Auto-detects GPU count via nvidia-smi and launches one Chrome pool per GPU
(6 parallel albums on dual T4), pulling tasks using the upgraded colab/worker.py.

Set Kaggle Secrets (Add-ons -> Secrets) or env vars:
  ORFEO_FACTORY       = https://music.84-235-234-104.sslip.io/artwork/v1
  ORFEO_RENDER_TOKEN  = <value of /srv/orfeo/config/artwork/render-token>
  ORFEO_PARALLEL      = optional override (default: 3 * detected GPU count)
  ORFEO_CAPTURE_MODE  = auto | canvas | cdp (default: auto)
"""

import glob
import os
import shutil
import subprocess
import sys
import urllib.request

FACTORY = os.environ.get("ORFEO_FACTORY", "https://music.84-235-234-104.sslip.io/artwork/v1").rstrip("/")
TOKEN = os.environ.get("ORFEO_RENDER_TOKEN", "")
CAPTURE_MODE = os.environ.get("ORFEO_CAPTURE_MODE", "auto")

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
    # Zero-UI fallback: read render-only token from an attached private Kaggle dataset.
    for p in sorted(glob.glob("/kaggle/input/*/render-token")):
        try:
            with open(p, encoding="utf-8") as f:
                cand = f.read().strip()
            if cand:
                TOKEN = cand
                print(f"Loaded render token from private dataset: {p}", flush=True)
                break
        except OSError:
            pass

if not TOKEN:
    sys.exit("Set ORFEO_RENDER_TOKEN in Kaggle Secrets, env vars, or attach a private dataset containing render-token.")

gpu_count = 0
if shutil.which("nvidia-smi"):
    probe = subprocess.run(
        ["nvidia-smi", "--query-gpu=index,name,memory.total", "--format=csv,noheader"],
        capture_output=True,
        text=True,
    )
    if probe.returncode == 0 and probe.stdout.strip():
        lines = [ln.strip() for ln in probe.stdout.splitlines() if ln.strip()]
        gpu_count = len(lines)
        print("Detected GPUs:", flush=True)
        for ln in lines:
            print(" ", ln, flush=True)

parallel = os.environ.get("ORFEO_PARALLEL") or str(3 * max(1, gpu_count))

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
    ORFEO_PARALLEL=str(parallel),
    ORFEO_CAPTURE_MODE=CAPTURE_MODE,
    ORFEO_WORK=work_dir,
    ORFEO_IDLE_EXIT_MIN="2",
    PYTHONUNBUFFERED="1",
)
print(
    f"Starting headless Kaggle render worker (gpus={gpu_count}, parallel={parallel}, capture={CAPTURE_MODE}) ...",
    flush=True,
)
raise SystemExit(subprocess.call([sys.executable, worker_path], env=env, cwd=work_dir))
