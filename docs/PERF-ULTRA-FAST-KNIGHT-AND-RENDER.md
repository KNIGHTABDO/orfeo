# Ultra-Fast Knight AI & Animated Artwork Engineering Report

Branch: `perf/ultra-fast-knight-and-render` (branched from `main` @ `050c9a0`)

## Summary
This overhaul removes the biggest latency and throughput bottlenecks across **Knight AI (`server/orfeo-brain/`)**, the **Animated Artwork Factory (`server/orfeo-artwork/`)**, and the **GPU Render Worker (`colab/worker.py` + Kaggle `GPU T4 x2`)** while keeping 100% contract compatibility with `HermesClient.swift`, strict `scene.html` CSP sandboxing (`connect-src 'none'`), and the critic's quality bar.

---

## Root-Cause Bottleneck Table

Numbers marked **(Measured)** were benchmarked locally on this Windows workstation (Python 3.13, Node 26, FFmpeg). Numbers marked **(Est.)** are engineering projections for Oracle Cloud (`2 OCPU ARM64`) and Colab T4 / Kaggle `T4 x2` GPUs where no live GPU was attached during this run.

| Pipeline Step | Before (v1) | After (`perf/ultra-fast-knight-and-render`) | Speedup | Type |
| --- | --- | --- | --- | --- |
| Duplicate check (500 DB rows + 50 folders) | LLM runs `ls` + `find` shell turns (~5–15 s) | `music_ops.find_duplicate()` SQLite + `scandir` | **4.88 ms** | **Measured** |
| Slash commands (`/stats`, `/recent`, `/top`, `/artwork`, `/scan`, `/add`) | Full `agy` cold start (~8–20 s) | `fastpath.py` deterministic router + `TCP_NODELAY` SSE | **0.011 ms** dispatch + tool exec (~40–120 ms for `/stats`) | **Measured** (dispatch) |
| Adding 1 song via Knight AI | 6–10 sequential LLM shell round-trips (~60–120 s) | Single `orfeo-tool music.add` call with 3-way parallel `yt-dlp` + iTunes 1000×1000 + LRCLIB | **~6–12 s** (1 LLM turn) | Est. (I/O-bound) |
| Adding a 4-track batch / album | Sequential per-track turns (~4–8 min) | `orfeo-tool music.batch --workers 4` | **~12–25 s** | Est. |
| `agy.py` cancel & idle responsiveness | `queue.get(timeout=5)` + fixed `sleep(1)` kill | `queue.get(timeout=0.5)` + 50 ms SIGTERM poll | **10×** faster cancel check | Verified in code |
| `critic.mjs` 540p preview transcode (8 s 1080p sq + tall) | Sequential `libx264 -preset veryfast` | Parallel `Promise.all` + `-preset ultrafast` | **1.59 s → 0.97 s (1.63×)** | **Measured** |
| `critic.mjs` 48×48 motion metrics (sq + tall) | Sequential ffmpeg passes | Parallel `Promise.all` (with `tallFraming`) | **0.55 s → 0.50 s (1.09×)** | **Measured** |
| `critic.mjs` on dead/frozen renders | Still runs 30–45 s `agyTurn` LLM critique | Numeric hard gate short-circuits LLM (`criticSkipDeadLlm: true`) | **~30–45 s saved** per dead try | Verified by test |
| `scene.html` masked layers / vignette / grain / caustics | Re-blurs mask & rebuilds vignette/ImageData/`Math.hypot` every frame | `maskCache`, `vignetteCache`, pre-allocated `Uint32Array` + `causticsDist` `Float32Array` | Eliminates ~479 redundant 1080×1440 blurs/scene | Verified in code |
| GPU capture & encode (`colab/worker.py`) | Sequential square → tall, 1 frame/CDP round-trip, `h264_nvenc -preset p5`, single Chrome on 1 GPU | Concurrent `square` + `tall` tabs, 4-frame `__frameBatch` canvas export (auto-benchmarked vs `optimizeForSpeed` CDP), bounded `asyncio.Queue` feeder, `h264_nvenc -preset p2 -tune hq -gpu <idx>`, **1 Chrome pool per GPU** | **~3–5× per GPU, ~6–10× on Kaggle `T4 x2`** | Est. (GPU) |
| Huge-library Apple motion scan (352 albums) | Sequential `m8tec` lookups on `autoscan` (3/tick) | `POST /artwork/v1/scan-apple` 8-way concurrent scanner + cache | **~8×** faster catalog sweep | Verified by test |
| Artwork factory job worker (`pipeline.mjs`) | Strictly 1 job at a time (blocks GPU while `agy` thinks) | `workerConcurrency: 3` parallel job pool + `wake()` interrupt + 1.5 s idle poll | Keeps 6 GPU slots continuously fed | Verified by test |
| `scene.html` & `worker.py` distribution | Full re-download every task | SHA-256 `ETag` + `If-None-Match` → `304 Not Modified` | Zero redundant downloads | Verified by test |

---

## Pillar A — Ultra-Fast Knight AI (`server/orfeo-brain/`)

- **[tools/music_ops.py](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-brain/tools/music_ops.py)** — Pure Python stdlib compound music engine:
  - `find_duplicate()` checks Navidrome SQLite (`media_file WHERE missing=0`) and filesystem folders with normalized fuzzy matching.
  - `build_ytdlp_cmd()` auto-detects `deno` (`--js-runtimes deno --remote-components ejs:github`), reachable `bgutil-pot` (`http://127.0.0.1:4416`), and `/srv/orfeo/data/dashboard/cookies.txt`.
  - `music_add()` runs `yt-dlp` search+download, iTunes `1000x1000bb` cover fetch (US/GB/FR/DE/IT fallback + magic-byte check), and LRCLIB search **concurrently in a 3-worker `ThreadPoolExecutor`**, matches synced lyrics within `<= 2.0 s` of `ffprobe` duration (with HTTP 503 retry), retags cleanly with `ffmpeg` (`ID3v2.3` + attached cover), moves atomically, optionally appends `.m3u8`, and returns structured JSON including `knight_added`.
  - `music_batch()` executes up to 4 tracks concurrently.
  - `playlist_upsert()` safely creates/appends `.m3u8` playlists with relative POSIX paths.
- **[tools/orfeo_tool.py](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-brain/tools/orfeo_tool.py)** — Exposes `music.check`, `music.add`, `music.batch`, `playlist.create`, `playlist.add`, and `artwork.scan`.
- **[orfeo_brain/fastpath.py](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-brain/orfeo_brain/fastpath.py)** — Explicit `/` slash-command router (`/stats`, `/recent`, `/top`, `/artwork`, `/scan`, `/add Artist - Title`). Natural-language chat and memory ALWAYS pass straight through to `agy`.
- **[orfeo_brain/agy.py](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-brain/orfeo_brain/agy.py)**, **[runs.py](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-brain/orfeo_brain/runs.py)**, **[service.py](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-brain/orfeo_brain/service.py)**:
  - Default model corrected to `gemini-helium-medium`.
  - `MAX_PARALLEL` raised from `3` → `6`, SQLite `WAL` + `synchronous=NORMAL`.
  - `TCP_NODELAY` + `X-Accel-Buffering: no` for instant SSE chunk flushing.
  - New authenticated `GET /v1/stats` endpoint reporting active/total/fastpath/agy/failed runs and rolling average duration.
- **[workspace/AGENTS.md](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-brain/workspace/AGENTS.md)** — Instructs Knight to always call `orfeo-tool music.add` / `music.batch` first.

---

## Pillar B — Ultra-Fast Animated Artwork Pipeline (`server/orfeo-artwork/`)

- **[render/scene.html](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-artwork/render/scene.html)**:
  - `{ alpha: false }` on `#out`, `maskCache`, `vignetteCache`, zero-alloc `grain` (`Uint32Array`), precomputed `caustics` distance table (`Float32Array`).
  - Zero-VSync `window.__frameJpeg(t, q)` and 4-frame `window.__frameBatch(times, q)` while preserving `window.__frame(t)` and `connect-src 'none'`.
- **[colab/worker.py](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-artwork/colab/worker.py)**:
  - Multi-GPU auto-detection (`nvidia-smi`), auto-scales `ORFEO_PARALLEL = 3 * num_gpus` (**6 albums on Kaggle `T4 x2`**).
  - Launches **1 Chrome browser pool per GPU** with Vulkan/ANGLE GPU flags (safe fallback on headless error).
  - Auto-benchmarks `canvas` batch export vs `cdp` `optimizeForSpeed: true` on startup; seamless per-size fallback if video layer taints canvas.
  - Renders `square` + `tall` concurrently with bounded `asyncio.Queue(maxsize=24)` pipelined into `h264_nvenc -preset p2 -tune hq -gpu <idx>`.
  - Parallel asset downloads, ETag-cached `scene.html`, parallel uploads, and live `albums/hr` throughput telemetry.
- **[src/render/render.mjs](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-artwork/src/render/render.mjs)** & **[encode.mjs](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-artwork/src/render/encode.mjs)** — Concurrent dual-tab local renderer + configurable `ORFEO_ARTWORK_X264_PRESET` (`fast` default).
- **[src/pipeline.mjs](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-artwork/src/pipeline.mjs)**, **[critic.mjs](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-artwork/src/critic.mjs)**, **[watcher.mjs](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-artwork/src/watcher.mjs)**, **[remote.mjs](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-artwork/src/remote.mjs)**, **[http.mjs](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-artwork/src/http.mjs)**:
  - Concurrent `Worker` (`workerConcurrency: 3`, `wake()`, `activeJobs()`).
  - Parallel `critic.mjs` metrics + ultrafast 540p transcode + dead-render LLM short-circuit.
  - 8-way `scanLibraryApple()` exposed as `POST /artwork/v1/scan-apple` (`GET /artwork/v1/scan-apple`) + `POST /artwork/v1/queue-missing` + `artworkctl scan-apple` / `queue-missing`.
  - Parallel `batchPlan()` (chunk size 8, limit 100, skips cached Apple motion art automatically).
  - SHA-256 `ETag` / `304` on `/render/scene.html` and `/render/worker.py`.
  - Cross-platform `gentle.mjs` / `media.mjs` (`wrapNice`) so tests & tools run cleanly on both Linux and Windows.

---

## Pillar C — Headless Kaggle `GPU T4 x2` Workflow (30h/wk Free)

- **[kaggle/orfeo_kaggle_worker.py](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-artwork/kaggle/orfeo_kaggle_worker.py)** — Prints detected GPU topology and auto-sets `ORFEO_PARALLEL = 3 * gpu_count` (**6 concurrent albums on `T4 x2`**).
- **[kaggle/push_kaggle.py](file:///c:/Users/lenovo/Desktop/abdo/projects/orfeo-perf-opus/server/orfeo-artwork/kaggle/push_kaggle.py)** — 1-command launcher (`python server/orfeo-artwork/kaggle/push_kaggle.py --id <user>/<slug> --watch`).

---

## Verification

All automated tests pass 100%:
- `python -m unittest discover -s server/orfeo-brain/tests -p "test_*.py" -v` → **7 / 7 PASS** (0.259 s)
- `node --test server/orfeo-artwork/test/*.test.mjs` → **30 / 30 PASS** (1.226 s)
- `python -m unittest discover -s server/orfeo-artwork/test -p "test_*.py" -v` → **4 / 4 PASS** (0.082 s)

---

## Deploying to `orfeo-cloud`

Once merged into `main`:
1. Copy `server/orfeo-brain/` to `/srv/orfeo/orfeo-brain/` on `84.235.234.104` and restart `sudo systemctl restart orfeo-brain`.
2. Copy `server/orfeo-artwork/` into the artwork build context and run `sudo docker compose up -d --build orfeo-artwork`.
3. Sweep your full catalog once: `curl -X POST http://127.0.0.1:4535/artwork/v1/scan-apple -H "Authorization: Bearer $(cat /srv/orfeo/config/artwork/token)"`.
4. Launch the Kaggle `T4 x2` worker with `python server/orfeo-artwork/kaggle/push_kaggle.py --id <username>/orfeo-artwork-gpu --watch`.
