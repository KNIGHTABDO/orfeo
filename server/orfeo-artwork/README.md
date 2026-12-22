# orfeo-artwork: the artwork factory

Makes animated album covers in the background and serves them to the Orfeo app.
Node 22.13+, no npm packages (uses `node:sqlite` and `node:http`). Needs `ffmpeg`. Knight's director and critic use
the `agy` CLI; video and still layers use Brave and the `kapi` CLI.

API contract: [`docs/artwork-api.md`](../../docs/artwork-api.md).

## Run
```sh
deploy/install.sh            # systemd user service on port 4535
deploy/install.sh --funnel   # also expose /artwork on the Tailscale Funnel host (443)
node bin/artworkctl.mjs status
node bin/artworkctl.mjs queue <albumId> --note "make it rainy"
npm test                     # unit tests (test/*.test.mjs)
```
It can also run as a container: `server/cloud/docker-compose.yml`.

## How a job flows
`new → concept → layers → compositing → review → published`
- **concept**: Knight writes the plan himself (`src/director.mjs`, briefed by [`director/STYLE.md`](director/STYLE.md)
  and [`director/LAYERS.md`](director/LAYERS.md)); a plan can also be handed in (`PUT /jobs/<id>/plan`), and the
  built-in plan is the fallback.
- **layers**: each layer walks the provider ladder until one works:
  video `gemini-app → aistudio-video → flow → code`, stills `aistudio-image → chatgpt (if on) → code`.
  Provider errors are sorted into classes (`src/classify.mjs`): quota means cool the account down, policy means rewrite
  the prompt without names or quotes, blocked means the provider is down for 30 days, and so on.
- **compositing**: `render/scene.html` is played frame by frame and encoded to `square.mp4` (1080²), `tall.mp4`
  (1080×1440) and `poster.jpg`. With `renderer: colab` (the default) a remote GPU worker does this, on Colab
  (`colab/`) or Kaggle ([`kaggle/`](kaggle/README.md)); `renderer: local` uses our own headless Brave (port 9444).
- **review**: size, length and brightness checks, and Knight as critic (a low score sends the render back), then
  publish (or wait for `POST /jobs/<id>/review` when `autoPublish` is off).
- Failures go to `retry_later` (5, 30, 120 min) and become `failed` after 3 tries. A crash or restart loses nothing:
  leases are released and the job resumes at the step it was on.

Output: `~/Music/.orfeo-artwork/<albumId>/v<n>/…`. Queue DB and logs: `~/.local/share/orfeo-artwork/`. The default
paths (Navidrome database, `kapi`, `agy`) are the author's; override them as described below.

## Defaults (decisions made while the user was away)
| Setting | Default | Why |
|---|---|---|
| `autoscan` | off | The backlog scan spends free quota on its own; turn it on after the showcase is OK'd. |
| `autoPublish` | on | Publish once the checks and the critic pass. |
| `renderer` | `colab` | Rendering happens on a remote GPU, not on the server. |
| `director` / `critic` | on / on (pass score 7 of 10) | Knight plans each album and watches each render. |
| `workerConcurrency` | 3 | Jobs in planning, layers or review at once. |
| `maxTabs` | 3 (max 4) | Browser tabs we may hold at once. |
| `planWaitMinutes` | 30 | Only `source: knight` jobs wait for Knight's plan; others start right away. |
| `pauseOnBattery` / `cpuPausePercent` | on / 80 | No new steps on battery or when the CPU is busy for a minute. |
| `nightPause` | off | Available (01:00–07:00) if the fan bothers anyone. |
| `flowMaxCreditsPerLayer` | 10 | Flow costs credits: every Flow call carries `max_credits`, never auto-retried. |
| `flowDailyCreditCap` | 0 (no cap) | The user asked for no daily cap. |
| `chatgpt` | off | Experimental image rung; on only after it is proven. |
| `renderFps` / `renderSeconds` | 30 / 8 | With a video layer, the loop follows the video (3–12 s). |
| `browserIdleMinutes` | 10 | Stops the kapi Brave after this long idle, only if we started it. |
| Apple motion art | skip | Albums with m8tec motion art or an animated cover file are marked `apple` and left alone. |

Change at runtime: `node bin/artworkctl.mjs settings autoscan=true` (saved to `~/.config/orfeo-artwork/config.json`).
Any setting can also come from the environment: `ORFEO_ARTWORK_<SNAKE_CASE>`, e.g. `ORFEO_ARTWORK_PORT=4599`.

## Files
- `bin/orfeo-artwork.mjs` service entry · `bin/artworkctl.mjs` CLI
- `src/db.mjs` queue · `src/pipeline.mjs` worker and steps · `src/http.mjs` API and file server
- `src/providers/*` ladder rungs · `src/health.mjs` provider and account health · `src/gentle.mjs` pause rules
- `src/director.mjs` + `director/` Knight's briefs · `src/critic.mjs` the critic
- `src/render/*` + `render/scene.html` the renderer · `src/remote.mjs`, `src/colab.mjs` remote render tasks
- `src/watcher.mjs` backlog and new-album scan · `src/m8tec.mjs` Apple motion art lookup
