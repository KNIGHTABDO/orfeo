#!/bin/bash
# Runs inside the rented vast.ai machine. Two ways to stop paying, so one failure can't leave it on: the end of
# this script and a timer started first. Both destroy the machine with the key vast.ai gives each instance.
exec > >(tee -a /var/log/orfeo.log) 2>&1
destroy() {
  echo "ORFEO: destroying this machine ($1)"
  for _ in 1 2 3 4 5; do
    python3 - <<'PY' && break
import os, urllib.request
urllib.request.urlopen(urllib.request.Request(
    f"https://console.vast.ai/api/v0/instances/{os.environ['CONTAINER_ID']}/", method='DELETE', data=b'{}',
    headers={'Authorization': 'Bearer ' + os.environ['CONTAINER_API_KEY'], 'Content-Type': 'application/json'}), timeout=30)
PY
    sleep 10
  done
}
(sleep "$ORFEO_MAX_SECONDS"; destroy "time limit") &
trap 'destroy "finished"' EXIT
export DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1
apt-get -qq update && apt-get -qq install -y python3-pip ffmpeg curl ca-certificates libvulkan1 libegl1 libgl1 fonts-noto-core fonts-noto-color-emoji >/dev/null
nvidia-smi --query-gpu=name,driver_version --format=csv,noheader
mkdir -p "$ORFEO_WORK"
curl -fsS --retry 5 "$ORFEO_FACTORY/render/worker.py" -o /root/worker.py || exit 1
# No token here: the worker prints a pairing code in the log and the owner approves it on the server.
python3 /root/worker.py
echo "ORFEO: worker ended with $?"
