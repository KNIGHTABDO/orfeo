# Orfeo Animated Artwork — Headless Kaggle `GPU T4 x2` Worker

Run Orfeo's multi-GPU animated artwork renderer headless on Kaggle's free **30h/week `GPU T4 x2`** quota — no open browser tab required.

## What changed (v2 Dual-GPU Worker)
- Auto-detects both T4 GPUs via `nvidia-smi` and launches **one Chrome pool per GPU**.
- Auto-sizes concurrency to `3 × GPU count` (**6 parallel albums** on `T4 x2`).
- Renders `square.mp4` (`1080×1080`) and `tall.mp4` (`1080×1440`) **simultaneously** in parallel tabs.
- Pipelines JPEG frames over a bounded `asyncio.Queue` into `h264_nvenc -preset p2 -tune hq -gpu <idx>`.
- Auto-benchmarks batched `canvas.toDataURL` (`window.__frameBatch`) vs fast CDP `Page.captureScreenshot` (`optimizeForSpeed: true`) on startup.
- ETag-caches `scene.html` and downloads/uploads task files concurrently.

## One-time setup
1. On Kaggle (`kaggle.com/settings`), create an API token and save `kaggle.json` to `~/.kaggle/kaggle.json`.
2. In your Kaggle notebook/script **Add-ons → Secrets**, add:
   - `ORFEO_RENDER_TOKEN`: value of `/srv/orfeo/config/artwork/render-token` on `orfeo-cloud`
   - `ORFEO_FACTORY` *(optional)*: `https://music.84-235-234-104.sslip.io/artwork/v1`

## 1-command launch
```bash
python server/orfeo-artwork/kaggle/push_kaggle.py --id <your-kaggle-username>/orfeo-artwork-gpu --watch
```

Check supported options with `--help` or preview the generated `kernel-metadata.json` with `--dry-run`.
The worker exits cleanly (`code 0`) once the factory queue stays empty for 2 minutes so it never wastes your weekly GPU quota.
