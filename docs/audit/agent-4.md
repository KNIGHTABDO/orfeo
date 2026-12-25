# Audit agent 4: animated artwork end to end

## Coverage

Read in full: the audit rules and repo docs; `server/orfeo-artwork`: `src/*.mjs`, `src/providers`, `src/render`, `agy.mjs`, `bin`, `render/scene.html` (a few middle drawing functions only skimmed), `colab` (worker, notebook), `kaggle`, `vast`, `deploy`, `Worker.Dockerfile`, `native` (common, chrome, worker, cli, native, build, frames, bench, verify), `director` (STYLE, LAYERS), `training/EXPERIMENT_LOG.md`; the artwork parts of `server/cloud` (compose, Dockerfile, Caddyfile, Studio backups and engines); app: all of `Core/Artwork`, `AnimatedArtworkView`, `ArtworkView`, `ArtworkPrefetch`, `PlayerArtworkStage`, `AnimatedArtworkSettingsView`, `KnightArtworkCard`, `KnightArtworkParser`, `ArtworkFactoryClient`, `SubsonicClient+Artwork`, the artwork parts of `FullPlayerView`, `PlayerBackgroundView`, `NowPlayingCenter`, `CarPlayArtwork`, `StorageView`.

Skimmed or not read: `native/{glow,scene,compare,test}.mjs` (development tools, partly read), most `training/*` scripts and `RUN3_ADVICE_ASTRA.md`, `director/bar`, the Node test files (run, not read line by line).

Done on the live server (read only): queue counts and events, Oracle render journal, all 309 served covers measured with ffmpeg (codec, size, fps, faststart, black, frozen, seam, jumps, tall edges, likeness to the cover, missing files, orphans) and the worst ones looked at. My temporary files in server `/tmp` were removed.

Tests run here: Node 32 of 33 pass (the failing one uses shell-script fakes, so Windows only), `test_worker.py` 7/7, `test_vast.py` 7/8 (A4-09).

Not tested: nothing on a real iPhone/iPad or CI (no Swift probe run); app bugs are proven from code. Colab, Kaggle and vast.ai were not started. Wrong-album matches on m8tec were not queried.

## Numbers from the live queue (2026-12-25)

- Jobs: 390 published (309 albums), 4 failed, 1 parked in `retry_later`. Failed/parked: 3 x "no cover image" (2026-12-20, jobs 20, 24, 63), job 99 the same (parked to year 2100), job 327 (A4-04).
- Render tasks: 415 done, 1 failed (job 57, negative arc radius, 2026-12-20, guarded since).
- Oracle worker: 10 renders (avg 187 s, max 482 s), no errors in its journal. GPU: 237 (avg 31 s). PC: 169 (avg 73 s, max 665 s). No sign of a lease expiring under a working worker.

## Bugs

### A4-01 · Live factory is not paused: it is planning new albums with AI today
- Severity / Status: High · CONFIRMED (seen 2026-12-25)
- You would notice: the AI quota is used although planning was meant to be paused. A pause set in the service can also come back on by itself after a restart.
- Cause: `server/orfeo-artwork/src/config.mjs` `config = { ...DEFAULTS, ...readFile(), ...fromEnv() }`: env variables win over saved settings. The server compose sets `ORFEO_ARTWORK_AUTOSCAN=true` (also RENDERER, COLAB_AUTO, CRITIC, PAUSE_ON_BATTERY). `updateConfig` only writes config.json, so `PUT /settings {autoscan:false}` or a renderer change is undone on the next container restart.
- Evidence: the training log records a pause on 2026-12-20 (`nightPause` 00:00-24:00, `autoscan` false). The live config.json (last written 2026-12-23 16:42 UTC) has `autoscan: true`, `nightPause: false`. I cannot tell who changed it. On 2026-12-25 the watcher queued new albums (jobs 394, 395, 396 from 14:16 UTC) and agy planned them (4 plan events that day); 394 and 395 were published. The `autoscan` half of the pause could not have survived the container restart of 2026-12-21 anyway, because of the env variable.
- Fix idea: saved settings win over compose defaults (or remove AUTOSCAN from compose); add one explicit "planning paused" switch. Someone must decide now whether to pause the live factory (I did not touch it).
- Size: small

### A4-02 · The app never picks up new art for an album it already has a clip for
- Severity / Status: High · CONFIRMED (code)
- You would notice: after "Make New Art", "Redo" or "Use" on a Knight card, or a server re-render, the old clip keeps playing for ever. The settings screen says "It shows the next time this album plays", which is not true.
- Cause: `Orfeo/Core/Artwork/AnimatedArtworkStore.swift:82` returns the cached file before any check; no version, ETag or age is kept. `UI/Settings/AnimatedArtworkSettingsView.swift:97-107` (redo) and `UI/Knight/KnightArtworkCard.swift:153-178` (use, redo) never call `artwork.forget`. Only the "Check for New Art" button does (`AnimatedArtworkSettingsView.swift:113`).
- Evidence: the only callers of `forget` are that button. The factory sends `ETag` and `max-age=300`, the app never asks again. 81 albums were re-rendered as v2 on 2026-12-23; a device that already had v1 still shows v1.
- Fix idea: keep the published job/version in index.json and re-check it (cheap GET of the album) once a day and after redo/use.
- Size: medium

### A4-03 · The tall stage picture and video layers can never be made on the server
- Severity / Status: High · CONFIRMED
- You would notice: every tall (full-screen / lock screen) clip is an extension or crop of the square, not its own composition. Plans that ask for video fall back to code.
- Cause: `src/pipeline.mjs:220-221` adds `STAGE_LAYER` (provider `aistudio-image`) unless `tallStage` is false. These providers start `kapi` at a laptop path that does not exist in the container (`src/config.mjs` `kapi`).
- Evidence: queue.db events: "tall stage plate failed, the tall output will be a crop" 408 times over 310 jobs, 2026-12-20 to 2026-12-25 (today included). "spawn .../kapi ENOENT" on image and video providers.
- Fix idea: set `ORFEO_ARTWORK_TALL_STAGE=false` or give the container a working image provider; do not list providers whose binary is missing.
- Size: small (to stop the failures), large (to make real tall art)

### A4-04 · A small but valid clip is rejected, and the retries only re-read the same file
- Severity / Status: Medium · CONFIRMED (job 327)
- You would notice: a simple or dark cover never gets its new art; the job ends "failed".
- Cause: `src/pipeline.mjs:321-322` treats square.mp4/tall.mp4 under 50,000 bytes (poster under 10,000) as missing. A retry resumes at `review` (`src/pipeline.mjs:155-156`), so nothing is rendered again.
- Evidence: job 327 (an album whose cover image is plain black) failed 3 times (2026-12-23 16:46-17:22) with "square.mp4 is missing or too small"; `v2/square.mp4` exists and is 49,269 bytes.
- Fix idea: check with ffprobe (streams, frames, duration), not size.
- Size: small

### A4-05 · main has the broken light sweep; only the server's uncommitted scene.html has the seamless one
- Severity / Status: Medium · CONFIRMED
- You would notice: covers with a light sweep flash once per loop (the light jumps away at the restart). The next server deploy from main brings this back.
- Cause: `server/orfeo-artwork/render/scene.html` (lightSweep, "const x = -W + k * 3 * W"): at k=0 the band is still on the canvas, at k→1 it is gone. The live server file has `x = (2 * k - 1) * (W * W + H * H) / W`, which starts and ends fully off screen. That line was never committed. (The task note had this the other way round.)
- Evidence: computed mean band strength, first frame vs last frame: main 0.167 → 0.000 (square) and 0.340 → 0.033 (tall); server 0.000 → 0.000. 84 covers published before 2026-12-23 used lightSweep; 81 were re-rendered as v2 with the server file. Jobs 3 and 67 (Damaged Thoughts, Freestyle#2) still serve the old render.
- The other difference, `iterRect` (in main, missing on the server): no render task in the live queue uses `const [x,y,w,h] = h.rect()`, so it has hit 0 jobs. A new plan using it would fail its layer until main is deployed.
- Fix idea: copy the server's lightSweep line into main before any deploy; then re-render the 2 albums.
- Size: small

### A4-06 · 47 published covers are the built-in generic template
- Severity / Status: Medium · CONFIRMED
- You would notice: many albums have a plain, same-looking motion that has nothing to do with the cover. It is never made again.
- Cause: when the AI could not plan, `src/pipeline.mjs:196-210` uses `fallbackPlan` and publishes it like any other art. Quota errors now wait (`:199`), but other errors (broken CLI, code too long, "repeats another album") still fall back, and nothing marks these jobs for a later redo.
- Evidence: 47 of the albums' published jobs have a plan whose idea starts with "Fallback:" (copies from the light-sweep re-render included). Events on 2026-12-20: "Knight could not plan ... using the built-in plan" (AI limit 77 times, Claude fallback missing its config file 21 times).
- Fix idea: flag fallback jobs and re-plan them when the AI is available; show it in Studio.
- Size: medium

### A4-07 · When the Apple art mirror is down, the app does not ask your own server at all
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: albums with no cached clip stay still, although your server has art for them.
- Cause: `Orfeo/Core/Artwork/AnimatedArtworkStore.swift:109-112`: a network error or 5xx from m8tec returns at once, before `OrfeoArtworkSource.fetch` (`:143`).
- Evidence: code path above. 313 of 368 checked albums have no Apple art, so the own server is the main source.
- Fix idea: on a transient m8tec result, still try the factory; just do not cache a miss.
- Size: small

### A4-08 · A failed download is remembered as "no art" or is never retried
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: after a bad connection an album stays still for 6 hours, or has a square clip but never the full-screen (tall) one.
- Cause: (1) `AnimatedArtworkStore.swift:143-168`: an `OrfeoArtworkSource` `.failed` (server unreachable) falls through to the cover check, and a normal cover records a miss. (2) `OrfeoArtworkSource.swift:31-35` and `AnimatedArtworkStore.swift:120-130`: if square succeeds and tall fails, the entry is saved as found; `:82` then returns it for ever. (3) `HLSArtwork.swift:29-31`: any non-5xx error from m8tec, 429 too, counts as "no art".
- Fix idea: do not cache a miss after a `.failed`; remember that tall is missing because of an error and try it again.
- Size: small

### A4-09 · On Windows, stopping vast/rent.py leaves the rented GPU running
- Severity / Status: Medium · CONFIRMED (reproduced with the fake vast server)
- You would notice: money keeps being charged after you stopped the script (until the machine's own timer or idle exit).
- Cause: `server/orfeo-artwork/vast/rent.py` relies on a SIGTERM handler and `finally`. On Windows `send_signal(SIGTERM)` is TerminateProcess: no handler and no `finally` run. Closing the window or killing the task does the same. Ctrl+C in a console still works.
- Evidence: `python test/test_vast.py` here: `test_stopping_the_script` fails, `(1, {101: 1}) != (1, {})` (machine still rented). 7 other tests pass. Limits left: `onstart.sh` timer (up to 2 h by default) and the worker's idle exit (4 min without work).
- Fix idea: on Windows also handle SIGBREAK/console close (SetConsoleCtrlHandler), or run `rent.py stop` from a watchdog; say it in the README.
- Size: small

### A4-16 · After an album cover is changed, new art is still made from the old cover
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: you fix a wrong cover, press "Make New Art", and get art of the old cover. Old art is also never remade by itself.
- Cause: `src/pipeline.mjs:180-181` copies the cover to `refs/cover.jpg` only when that file does not exist; `concept` and the render use this copy. Nothing compares it with the current cover.
- Evidence: code path above.
- Fix idea: copy again when the source cover's size or time changed (and for every new variant).
- Size: small

### A4-17 · Laser and wave beams are thinner than one pixel on 14 published covers
- Severity / Status: Medium · CONFIRMED
- You would notice: the main effect of the cover is missing. One cover (1,2,3 Soleils, job 245) is a completely still picture.
- Cause: `server/orfeo-artwork/render/scene.html:406` reads `params.width` as pixels at 1080 (default 3); `lineWidth` for waves (`:593`) too. The planner writes it as a fraction (0.008-0.028). `director/LAYERS.md` gives no unit for these two, and `src/planner.mjs` does not check it.
- Evidence: live plans of published jobs: 11 `lasers` with width 0.014-0.028 and 3 `waves` with width 0.008-0.017. Job 245: no pixel changes between frames except grain, in both sizes; seen on a contact sheet.
- Fix idea: treat width < 1 as a fraction of the frame width (or clamp to 2 px or more), say the unit in LAYERS.md, re-render the 14.
- Size: small

### A4-18 · Nothing checks motion, loop or cover before publishing
- Severity / Status: Medium · CONFIRMED
- You would notice: some covers jump when the loop restarts, or the real cover is buried under fog, shapes or glow.
- Cause: with `critic` off (live setting), `src/pipeline.mjs:318-330` only checks file size, length and a blank poster. The number checks in `src/critic.mjs` (`numberProblems`) run only inside the critic, though they cost no AI quota.
- Evidence (all 309 served covers measured): clear restart jump (last-to-first change above every normal step) in e.g. jobs 158, 160, 69, 56, 4, 217; 21 covers whose middle frame correlates below 0.6 with the real cover, e.g. 213 (cover under fog), 251 (giant digits over it), 26 (black cover turned red), 384 (artist smeared away). The six worst were checked by eye.
- Fix idea: always run `numberProblems` + seam check (no AI), and hold failures for review.
- Size: medium

### A4-10 · Choosing an older variant on a Knight artwork card looks like nothing happened
- Severity / Status: Low · CONFIRMED (code)
- You would notice: after "Use", the card still offers "Use" for the variant you just chose, and newer finished cards say "Ready, and in use".
- Cause: `UI/Knight/KnightArtworkCard.swift:27-29` compares the shown job with `album.job`, but the server sends the newest job there (`src/http.mjs` `albumJson`: `latest`), not the published one; `:120` prints "in use" for any published state.
- Fix idea: send the published job id in `albumJson` and compare with it.
- Size: small

### A4-11 · Turning "Generated Artwork" off keeps the generated clips playing
- Severity / Status: Low · CONFIRMED (code)
- Cause: `AnimatedArtworkStore.swift:82` returns cached files whatever their `source`; the toggle only affects new fetches (`OrfeoArtworkSource.swift:20-27`).
- Fix idea: when off, ignore entries with source "orfeo".
- Size: small

### A4-12 · The plan check accepts values the renderer cannot survive
- Severity / Status: Low · SUSPECTED
- You would notice: a job sits in rendering for a long time, then fails.
- Cause: `src/planner.mjs` passes shader `params` through without limits.
- Evidence: `normalizePlan` accepted `particles count 1e9`, `dancers count 1e9`, `waves count 1e8`. The scene loops over `count`. Not seen in the live queue. A render with such a plan would prove it.
- Fix idea: clamp numeric params per effect.
- Size: small

### A4-13 · Security: generated drawing code
- Severity / Status: Low · details in the private file

### A4-14 · Security: render pairing endpoint
- Severity / Status: Low · details in the private file

### A4-15 · Privacy: personal data in a tracked server file
- Severity / Status: Low · details in the private file

### A4-19 · Clips from the Oracle and PC native renderer have no colour tag
- Severity / Status: Low · CONFIRMED (files); the visible colour shift is expected, not seen on a device
- You would notice: slightly different colours from the real cover.
- Cause: `native/pixels.rs` converts with BT.601, but `native/common.mjs` (`encoder`, the `codec` path) writes no `-colorspace`. Players assume BT.709 for 1080p.
- Evidence: 32 of 309 served covers have no `color_space`/`color_range` in ffprobe; the others are tagged bt470bg/tv.
- Fix idea: add `-colorspace smpte170m -color_range tv` (or convert with BT.709 and tag it).
- Size: small

### A4-20 · The animated artwork cache has no size limit
- Severity / Status: Low · CONFIRMED (code)
- You would notice: the app grows by about 17 MB for each album played on Wi-Fi (5 GB for the whole library) until you clear the cache by hand.
- Cause: `Core/Artwork/AnimatedArtworkStore.swift` has no eviction; only iOS cache purging or Settings › Storage clears it. `*.part.mp4` files left by a killed app are never removed (`init` only removes `*.lock.mp4`).
- Evidence: server clips: median square 7.7 MB + tall 8.9 MB, max 25 + 27 MB.
- Fix idea: size cap with least-recently-used removal; delete `*.part.mp4` at start.
- Size: small

## Older notes

- handoff-phase3 "new art shows only after Check for New Art or the 6 h re-check": still there, and worse: a cached clip is never re-checked (A4-02).
- handoff-phase4 "seam false alarm": fixed (`critic.mjs` compares with the 90th percentile step). But the critic is off, so no check runs (A4-18).
- phase4-colab-render "a lost Colab goes back to the queue": fixed (lease and time cap in `db.mjs expireRenderTasks`).
- handoff-phase6 "demo clip cannot be decoded in CI": not checked.
- PERF doc "30/30 tests pass": now 32/33 on Windows (test uses shell scripts).
- PLAN doc lookup order (m8tec, own server, animated webp): matches the code.
- EXPERIMENT_LOG "h.rect() TypeError" and "sync scene.html to the VM": main has `iterRect`, the VM does not; 0 live jobs hit (see A4-05). The pause it records was lifted (A4-01).
- f1-lockscreen-art: items 2-4 are in the code. Item 1 (re-mux fragmented MP4) was replaced by using the file as it is; whether the lock screen animates m8tec files needs a device.
- luna ART-01 (cache keys not per account): still there, low risk with one server. ART-02: `HeroArtworkView` still assigns after `await` without a cancel check (`AnimatedArtworkView.swift:45-48`). ART-03 (id to file name): still there, not reachable with Navidrome ids. ART-04 (429 = "no art"): still there (A4-08). ART-05 (no size/frame limits in download and convert): still there. ART-06 (lock-screen file can be deleted under the system): still there. ART-07 (palette cache): not rechecked.

## Seen in other areas

- CI does not run the artwork server tests (`.github/workflows` has no reference to them).
- Studio backup archive holds `queue.db` but not the published clips; the restic backup of `/srv/orfeo` does include them.
- Studio's artwork settings switch is affected by A4-01 (env beats saved values).
- The server copy of `server/orfeo-artwork` differs from main (README, scene.html, config.mjs, tests; no `vast/`, `native/`, Oracle deploy files).
- 1 album (job 395, published today) is already marked missing in Navidrome.

## Checked and fine

- All 309 served albums: square, tall and poster exist; H.264 High yuv420p; 1080x1080 / 1080x1440; 30 fps; 6-10 s; faststart; no audio track.
- No stale reference cover among published albums; no `.remote-*` leftovers; every album folder and version folder has a job.
- The same album is not rendered twice by accident (extra renders are critic tries or the light-sweep v2 batch).
- Tall versions have no flat black bars by construction (black areas seen come from black covers).
- Knight's artwork tool authenticates (brain wrapper exports the token file and URL).
- Caddy does not expose settings, jobs, director, events, plan or pairing approval.
- Looping player: `AVPlayerLooper`, muted, paused off screen / in background / with Reduce Motion; the player uses one decoder per clip.
- Oracle deploy files on the server match the repo.
