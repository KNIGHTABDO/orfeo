# Headless Kaggle GPU (`T4 x2`) Artwork Worker

Use your weekly **30h free Kaggle GPU quota** with zero open browser tabs!

## One-time setup
1. Download your API key from Kaggle → **Settings → Create New Token** (`~/.kaggle/kaggle.json`).
2. `pip install kaggle`
3. Copy `kernel-metadata.json.example` → `kernel-metadata.json` and replace `YOUR_KAGGLE_USERNAME`.
4. Add Kaggle Secret `ORFEO_RENDER_TOKEN` (from `/srv/orfeo/config/artwork/render-token` on your server) and optionally `ORFEO_FACTORY` (`https://music.84-235-234-104.sslip.io/artwork/v1`).

## Run a headless GPU render batch
```bash
kaggle kernels push -p server/orfeo-artwork/kaggle
```
The kernel pulls every waiting render task, renders in parallel on dual T4 GPUs with `h264_nvenc`, uploads `square.mp4`, `tall.mp4`, and `poster.jpg` back to your server, and shuts itself down cleanly 2 minutes after the queue empties!
