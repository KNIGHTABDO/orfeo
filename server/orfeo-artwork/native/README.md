# Astra local artwork renderer

Render an Orfeo task folder on a laptop or run one pull worker. This is an optional, self-contained package alongside the artwork factory. It leaves the factory's renderer setting unchanged.

## Build and run

Run these commands in `server/orfeo-artwork/native`. Use Node 22.18+ or 24.2+, stable Rust with the platform linker, FFmpeg with libx264, and FFprobe. Install Chrome or set `CHROME` to a local Chromium executable for comparisons, custom JS or media layers. Run the browser as an ordinary user with sandbox support. Install matching fonts on the render host, especially Arial or a metric-compatible substitute.

```sh
npm ci --ignore-scripts
npm run build
npm test
node cli.mjs render ../bench/tasks/010 out/010
node cli.mjs batch ../bench/tasks out
```

On PowerShell use `npm.cmd` if script execution is disabled. Install and build on each target machine. The lockfile includes native packages for Windows x64, glibc Linux x64 and glibc Linux ARM64. Rust builds a host-optimized DLL or shared object under `.work` and runs its tests. Only Windows x64 was exercised here. Keep the sibling `render/scene.html` from the same revision. Bench inputs are local fixtures excluded from Git.

Each directory supplies `task.json` in the format produced by `src/remote.mjs`, plus `cover.jpg` and any named media. Batch processes numbered folders sequentially and reports failures with a nonzero exit. Output goes to `out/<id>` by default. A successful render replaces `square.mp4`, `tall.mp4` and `poster.jpg`. The poster comes from square frame zero. Frame count is round(loop × fps), sampled at i / fps without a duplicate endpoint. The supplied loops have six distinct durations.

The renderer lowers its scheduling priority. On a 12-thread PC it uses two drawing workers per size, with one frame buffer per worker. Below six logical processors it runs sizes serially with one drawing worker. On a two-core host x264 uses one thread. Windows probes Intel Quick Sync, other hosts default to CPU. Set `ORFEO_CODEC=cpu` to force x264 or `ORFEO_CODEC=qsv` to require Quick Sync. Each stream is silent H.264 High, 4:2:0, faststart. The native path uses QSV global quality 15 or x264 veryfast CRF 17. Check available disk space before a full batch.

## Worker

Supply the factory URL ending in `/artwork/v1` and set `ORFEO_RENDER_TOKEN` or `ORFEO_RENDER_TOKEN_FILE`. An explicit file path takes precedence. Never put the actual token on the command line.

```sh
node cli.mjs worker https://factory.example/artwork/v1 ./private-token-file --once
```

Omit `--once` to poll until stopped. HTTPS is required except for loopback tests. The worker holds a single claim, downloads assets into a temporary folder, posts progress every 30 seconds, uploads raw files, then sends the completion status. Lease rejection cancels rendering. The factory manages retries. An interrupted claim can expire. Only use trusted factories and plans. The checked-in scene is authoritative, so update the worker checkout when the factory changes effects.

## How it works

The Node controller shares the trusted scene's JavaScript effect functions, RNG, masks, coordinates and timing. The compositor uses native Skia through Rust N-API bindings. It caches static plates and protected regions, skips covered backgrounds, and batches expensive lighting passes. Rust converts opaque RGBA to limited-range BT.601 NV12 with 2×2 chroma averaging. Buffers transfer between workers and the ordered FFmpeg pipe with backpressure. The native video path avoids browser captures, base64 and intermediate JPEG compression.

83 of 88 jobs use this path. Tasks 001–004 and 022 contain custom JavaScript. Those whole jobs run the original scene in sandboxed Chrome using JPEG quality 92 and x264 fast CRF 20. Image and video layers also route to Chrome. Unknown effects fail. Task-supplied code never runs in Node.

## Measurements on this PC

Windows 11, i5-13420H, Intel UHD, Node 26.15, FFmpeg 9.1. Wall seconds per complete cover, both 1080×1080 and 1080×1440 at 30 fps plus the poster, one run per row. The Chrome baseline uses the current scene, two concurrent pages, four-frame JPEG batches and x264 fast CRF 20 with two threads per size. Times include browser startup or QSV probing, rendering, encoding and closing files. No downloads or uploads. Background load affects timings.

| Task | Chrome seconds | Native QSV seconds | Square video SSIM | Tall video SSIM |
|---|---:|---:|---:|---:|
| 010 MONTAGEM COMA | 32.57 | 8.90 | 0.984101 | 0.986218 |
| 012 Chammak Challo | 44.19 | 8.87 | 0.982297 | 0.985127 |
| 005 See Me | 97.82 | 28.83 | 0.981454 | 0.982987 |
| Mean time | **58.19** | **15.53** | | |

The ratio of the totals was **3.75×**. Additional full renders took 8.58 s for 021, 10.18 s for 037, 15.97 s for 007, 22.25 s for 001 via Chrome fallback and 7.88 s for 010 via CPU x264. The original Chrome baseline on 005 overlapped a short low-priority profiling run. The full queue was sampled for visual checks. It was not timed end to end.

## Reproduce and inspect

```sh
node bench.mjs chrome 010 012 005
node bench.mjs native 010 012 005
node verify.mjs 010 012 005
node compare.mjs
node compare.mjs 007 008 034 005 010 012
node compare.mjs --effects
```

The benchmark stores videos under `.work/{chrome,native}/<id>`. Verification checks dimensions, frame count, rate, codec, pixel format and MP4 box order, then measures FFmpeg SSIM over all decoded frames after range normalization. The old JPEG pipe can signal full range on this FFmpeg build. The production Chrome fallback explicitly converts to limited range.

Comparison writes side-by-side JPEGs under `.work/proof` with Chrome left and native right. Scores use uncompressed 8×8 luma SSIM before JPEG export. The queue check takes frame floor(0.43 × frame count) in both sizes. The 166 native samples averaged **0.99552**, with a minimum of **0.97163** on 007 square. All ten custom samples executed in Chrome and are excluded from that average. Explicit IDs add frame zero and the last frame. The isolated check takes the first occurrence of each built-in on its original square cover with keep regions removed. It uses an active strike for lightning and frame zero for glitch. See [sample measurements](measurements.csv) for individual scores. Set `TEST_CHROME=1` when running `npm test` to include a complete custom-layer encode. The HTTP tests use a temporary loopback server.

### Visible differences

- All 30 isolated built-ins showed some pixel differences, including cover decoding and resampling. Motion, parameter values, blend operations, text strings and seeds come from the shared effects. Existing abrupt resets in a plan are preserved.
- Ink, smoke and fog use a third-size field for screen or multiply. Gradients can differ in density and rounding. Multiply ink on 007 had the largest isolated difference.
- Neon trails, lasers, stars, lightning, floor tiles, glowing flock and dancers, equalizer, outlined waves and scrolling text group the glow before compositing the sharp shapes. Halos can differ in color and intensity where shapes overlap. Fonts, text metrics, anti-aliasing, filters, feathered mask edges and glitch color transforms also depend on Skia and the host.
- The custom path retains Chrome drawing. Video encoding and chroma conversion add differences across both paths. Playback was checked by decoding with FFmpeg. No physical iPhone or Linux host was tested.
