#!/usr/bin/env python3
"""1-command launcher to push the Orfeo Animated Artwork worker to Kaggle GPU T4 x2.

Usage:
  python push_kaggle.py --id <username>/<kernel-slug> [--title "Orfeo Artwork GPU"] [--watch]

Requires `kaggle` CLI installed and authenticated (~/.kaggle/kaggle.json), with
`ORFEO_RENDER_TOKEN` (and optionally `ORFEO_FACTORY`) configured in Kaggle Secrets.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKER_SCRIPT = HERE / "orfeo_kaggle_worker.py"


def check_kaggle_cli() -> str:
    exe = shutil.which("kaggle")
    if not exe:
        fallback = Path.home() / ".local" / "bin" / ("kaggle.exe" if os.name == "nt" else "kaggle")
        if fallback.is_file():
            exe = str(fallback)
    if not exe:
        sys.exit("kaggle CLI not found. Install with: uv tool install --with six kaggle")
    cfg_dir = Path(os.environ.get("KAGGLE_CONFIG_DIR", Path.home() / ".kaggle"))
    has_creds = (
        (cfg_dir / "access_token").is_file()
        or (cfg_dir / "kaggle.json").is_file()
        or bool(os.environ.get("KAGGLE_API_TOKEN"))
        or bool(os.environ.get("KAGGLE_USERNAME") and os.environ.get("KAGGLE_KEY"))
    )
    if not has_creds:
        sys.exit(f"Kaggle credentials not found in {cfg_dir}. Save access_token or kaggle.json from kaggle.com/settings.")
    return exe


def build_metadata(kernel_id: str, title: str, private: bool = True, secret_dataset: str | None = None) -> dict:
    return {
        "id": kernel_id,
        "title": title,
        "code_file": "orfeo_kaggle_worker.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": private,
        "enable_gpu": True,
        "enable_internet": True,
        "accelerator": "nvidiaTeslaT4",
        "dataset_sources": [secret_dataset] if secret_dataset else [],
        "competition_sources": [],
        "kernel_sources": [],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Push Orfeo dual-T4 render worker to Kaggle.")
    ap.add_argument("--id", required=True, help="Kaggle kernel ID: <username>/<slug>")
    ap.add_argument("--title", default="Orfeo Artwork GPU Worker", help="Kernel title")
    ap.add_argument("--secret-dataset", default=None, help="Private Kaggle dataset (<user>/<slug>) holding render-token")
    ap.add_argument("--public", action="store_true", help="Make kernel public (default: private)")
    ap.add_argument("--watch", action="store_true", help="Poll kernel status until complete")
    ap.add_argument("--dry-run", action="store_true", help="Write metadata & exit without pushing")
    args = ap.parse_args(argv)

    if "/" not in args.id:
        sys.exit("--id must be <username>/<slug>")

    meta = build_metadata(args.id, args.title, private=not args.public, secret_dataset=args.secret_dataset)
    if args.dry_run:
        print(json.dumps(meta, indent=2))
        return 0

    kaggle_exe = check_kaggle_cli()
    tmp_dir = tempfile.mkdtemp(prefix="orfeo-kaggle-push-")
    try:
        shutil.copyfile(WORKER_SCRIPT, os.path.join(tmp_dir, "orfeo_kaggle_worker.py"))
        Path(tmp_dir, "kernel-metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        print(f"Pushing {args.id} (GPU T4 x2, internet on) ...", flush=True)
        push = subprocess.run([kaggle_exe, "kernels", "push", "-p", tmp_dir], text=True)
        if push.returncode != 0:
            return push.returncode

        if args.watch:
            print("Watching kernel status (Ctrl+C to stop watching; kernel keeps running) ...", flush=True)
            while True:
                st = subprocess.run([kaggle_exe, "kernels", "status", args.id], capture_output=True, text=True)
                line = (st.stdout or st.stderr or "").strip()
                print(time.strftime("%H:%M:%S"), line, flush=True)
                low = line.lower()
                if any(s in low for s in ("complete", "error", "cancel")):
                    break
                time.sleep(20)
        return 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
