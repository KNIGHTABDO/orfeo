#!/usr/bin/env python3
"""Headless Kaggle GPU (T4 x2) batch analyzer for Orfeo AutoMix.

Downloads colab_worker.py-compatible batch endpoints from your Orfeo Cloud server
and blasts through hundreds of unanalysed tracks in minutes.

Set Kaggle Secret: AUTOMIX_BATCH_URL = https://music.84-235-234-104.sslip.io/automix/v1/batch/<token>
"""

import os
import subprocess
import sys
import urllib.request

BATCH_URL = os.environ.get("AUTOMIX_BATCH_URL", "").rstrip("/")
if not BATCH_URL:
    try:
        from kaggle_secrets import UserSecretsClient  # type: ignore

        BATCH_URL = UserSecretsClient().get_secret("AUTOMIX_BATCH_URL").rstrip("/")
    except Exception:
        pass

if not BATCH_URL:
    sys.exit("Set AUTOMIX_BATCH_URL in Kaggle Secrets or environment variables.")

# Fetch colab_worker.py directly from GitHub main and execute it against BATCH_URL
worker_url = "https://raw.githubusercontent.com/KNIGHTABDO/orfeo/main/server/automix/colab_worker.py"
worker_file = "/kaggle/working/automix_worker.py"
urllib.request.urlretrieve(worker_url, worker_file)
raise SystemExit(subprocess.call([sys.executable, worker_file, BATCH_URL]))
