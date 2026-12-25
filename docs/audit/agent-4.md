# Audit agent 4: animated artwork end to end

## Coverage

Read in full: the audit rules and repo docs; `server/orfeo-artwork`: `src/*.mjs`, `src/providers`, `src/render`, `agy.mjs`, `bin`, `render/scene.html` (a few middle drawing functions only skimmed), `colab` (worker, notebook), `kaggle`, `vast`, `deploy`, `Worker.Dockerfile`, `native` (common, chrome, worker, cli, native, build, frames, bench, verify), `director` (STYLE, LAYERS), `training/EXPERIMENT_LOG.md`; the artwork parts of `server/cloud` (compose, Dockerfile, Caddyfile, Studio backups and engines); app: all of `Core/Artwork`, `AnimatedArtworkView`, `ArtworkView`, `ArtworkPrefetch`, `PlayerArtworkStage`, `AnimatedArtworkSettingsView`, `KnightArtworkCard`, `KnightArtworkParser`, `ArtworkFactoryClient`, `SubsonicClient+Artwork`, the artwork parts of `FullPlayerView`, `PlayerBackgroundView`, `NowPlayingCenter`, `CarPlayArtwork`, `StorageView`.

Skimmed or not read: `native/{glow,scene,compare,test}.mjs` (development tools, partly read), most `training/*` scripts and `RUN3_ADVICE_ASTRA.md`, `director/bar`, the Node test files (run, not read line by line).

Done on the live server (read only): queue counts and events, Oracle render journal, all 309 served covers measured with ffmpeg (codec, size, fps, faststart, black, frozen, seam, jumps, tall edges, likeness to the cover, missing files, orphans) and the worst ones looked at. My temporary files in server `/tmp` were removed.

Tests run here: Node 32 of 33 pass (the failing one uses shell-script fakes, so Windows only), `test_worker.py` 7/7, `test_vast.py` 7/8 (A4-09).

Not tested: nothing on a real iPhone/iPad or CI (no Swift probe run); app bugs are proven from code. Colab, Kaggle and vast.ai were not started. Round 2 queried m8tec for wrong-album matches (20 of the 55 Apple-art albums).

## Numbers from the live queue (2026-12-25)

- Jobs: 390 published (309 albums), 4 failed, 1 parked in `retry_later`. Failed/parked: 3 x "no cover image" (2026-12-20, jobs 20, 24, 63), job 99 the same (parked to year 2100), job 327 (A4-04).
- Render tasks: 415 done, 1 failed (job 57, negative arc radius, 2026-12-20, guarded since).
- Oracle worker: 10 renders (avg 187 s, max 482 s), no errors in its journal. GPU: 237 (avg 31 s). PC: 169 (avg 73 s, max 665 s). No sign of a lease expiring under a working worker.

## Bugs

### A4-01 · Env variables from compose beat settings saved in Studio after a restart
- Severity / Status: Medium · CONFIRMED (round 2: planning today is NOT a bug, it was switched back on 2026-12-23)
- You would notice: you turn off auto-scan (or change the renderer, critic, battery pause) in Studio, and the next deploy or container restart silently turns it back. For auto-scan that spends AI quota you meant to keep.
- Cause: `server/orfeo-artwork/src/config.mjs` `config = { ...DEFAULTS, ...readFile(), ...fromEnv() }`; the server compose sets AUTOSCAN=true, RENDERER, COLAB_AUTO, CRITIC, PAUSE_ON_BATTERY. `updateConfig` only writes config.json.
- Evidence: code path. `nightPause` is not set by env, so a night-pause window survives a restart (the workaround, and why this is not High).
- Fix idea: saved settings win over compose defaults, or remove those variables from compose.
- Size: small

### A4-02 · The app never picks up new art for an album it already has a clip for
- Severity / Status: Medium · CONFIRMED (code; lowered in round 2: "Check for New Art", clearing the artwork cache in Storage, or an iOS cache purge refresh it)
- You would notice: after "Make New Art", "Redo" or "Use" on a Knight card, or a server re-render, the old clip keeps playing until you press "Check for New Art" or clear the cache. The settings screen says "It shows the next time this album plays", which is not true.
- Cause: `Orfeo/Core/Artwork/AnimatedArtworkStore.swift:82` returns the cached file before any check; no version, ETag or age is kept. `UI/Settings/AnimatedArtworkSettingsView.swift:97-107` (redo) and `UI/Knight/KnightArtworkCard.swift:153-178` (use, redo) never call `artwork.forget`. Only the "Check for New Art" button does (`AnimatedArtworkSettingsView.swift:113`).
- Evidence: the only callers of `forget` are that button. The factory sends `ETag` and `max-age=300`, the app never asks again. 81 albums were re-rendered as v2 on 2026-12-23; a device that already had v1 still shows v1.
- Fix idea: keep the published job/version in index.json and re-check it (cheap GET of the album) once a day and after redo/use.
- Size: medium

### A4-03 · The tall stage picture and video layers can never be made on the server
- Severity / Status: Medium · CONFIRMED (lowered in round 2: the job still publishes a usable, cropped tall clip)
- You would notice: every tall (full-screen / lock screen) clip is an extension or crop of the square, not its own composition. Plans that ask for video fall back to code.
- Cause: `src/pipeline.mjs:220-221` adds `STAGE_LAYER` (provider `aistudio-image`) unless `tallStage` is false. These providers start `kapi` at a laptop path that does not exist in the container (`src/config.mjs` `kapi`).
- Evidence: queue.db events: "tall stage plate failed, the tall output will be a crop" 408 times over 310 jobs, 2026-12-20 to 2026-12-25 (today included). "spawn .../kapi ENOENT" on image and video providers.
- Fix idea: set `ORFEO_ARTWORK_TALL_STAGE=false` or give the container a working image provider; do not list providers whose binary is missing.
- Size: small (to stop the failures), large (to make real tall art)

### A4-21 · Another artist's animated cover is accepted as the album's own
- Severity / Status: Medium · CONFIRMED (live lookup, 2026-12-25)
- You would notice: "Legends Never Die - Single" by League of Legends shows the animated cover of Juice WRLD's album "Legends Never Die". The server factory also believes Apple has art for it, so it never makes its own.
- Cause: the mirror matches loosely and replies with the `artist` and `album` it matched; both clients read only `url`/`url_tall`. App: `Orfeo/Core/Artwork/HLSArtwork.swift:35-39` (`Reply`). Server: `server/orfeo-artwork/src/m8tec.mjs:35`. The candidate "League of Legends" (split at the comma, trailing "- Single" removed) triggers it.
- Evidence: GET search artist=League of Legends, album=Legends Never Die returns artist "Juice WRLD". 1 wrong of the 20 Apple-art albums I checked; the other 19 matched. The other 35 were not checked (request budget).
- Fix idea: compare the returned artist (normalised, any shared artist name) before accepting; treat a mismatch as a miss. Clear that album's cached clip and `has_motion`.
- Size: small

### A4-04 · A small but valid clip is rejected, and the retries only re-read the same file
- Severity / Status: Medium · CONFIRMED (job 327)
- You would notice: a simple or dark cover never gets its new art; the job ends "failed".
- Cause: `src/pipeline.mjs:321-322` treats square.mp4/tall.mp4 under 50,000 bytes (poster under 10,000) as missing. A retry resumes at `review` (`src/pipeline.mjs:155-156`), so nothing is rendered again.
- Evidence: job 327 (an album whose cover image is plain black) failed 3 times (2026-12-23 16:46-17:22) with "square.mp4 is missing or too small"; `v2/square.mp4` exists and is 49,269 bytes.
- Fix idea: check with ffprobe (streams, frames, duration), not size.
- Size: small

### A4-05 · Two covers still serve the broken light sweep; the server lacks main's `iterRect`
- Severity / Status: Medium · CONFIRMED
- You would notice: Damaged Thoughts (job 3) and Freestyle#2 (job 67) flash once per loop.
- Cause: main had lost the seamless lightSweep line (it existed only in the server's uncommitted `render/scene.html`) until this audit; the lead is putting it into main. These two jobs were rendered before 2026-12-23 and were not re-rendered.
- Evidence: mean band strength, first vs last frame: old main 0.167 → 0.000 (square) and 0.340 → 0.033 (tall); server line 0.000 → 0.000.
- Also: the server still lacks `iterRect` (in main). No task in the live queue uses `const [x,y,w,h] = h.rect()`, so 0 jobs hit; such a layer would fail until main is deployed.
- Fix idea: deploy main, re-render the 2 albums.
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

### A4-22 · A write error during a render upload crashes the whole factory
- Severity / Status: Low · CONFIRMED (mechanism reproduced; needs a disk-full or permission error)
- You would notice: the artwork service restarts while a worker uploads, again on each retry.
- Cause: `server/orfeo-artwork/src/remote.mjs:104` `fs.createWriteStream` has no `error` listener; `bin/orfeo-artwork.mjs` handles `unhandledRejection` only, so the stream's error event ends the process.
- Evidence: a local port of the upload loop writing to an unwritable path exits with code 1, "Unhandled 'error' event". The server disk is at 31 percent today.
- Fix idea: use `stream.promises.pipeline` with a size-limit transform, and remove the partial file on failure.
- Size: small

## Older notes

- handoff-phase3 "new art shows only after Check for New Art or the 6 h re-check": still there, and worse: a cached clip is never re-checked (A4-02).
- handoff-phase4 "seam false alarm": fixed (`critic.mjs` compares with the 90th percentile step). But the critic is off, so no check runs (A4-18).
- phase4-colab-render "a lost Colab goes back to the queue": fixed (lease and time cap in `db.mjs expireRenderTasks`).
- handoff-phase6 "demo clip cannot be decoded in CI": not checked.
- PERF doc "30/30 tests pass": now 32/33 on Windows (test uses shell scripts).
- PLAN doc lookup order (m8tec, own server, animated webp): matches the code.
- EXPERIMENT_LOG "h.rect() TypeError" and "sync scene.html to the VM": main has `iterRect`, the VM does not; 0 live jobs hit (see A4-05). The pause it records was lifted deliberately on 2026-12-23.
- f1-lockscreen-art: items 2-4 are in the code. Item 1 (re-mux fragmented MP4) was replaced by using the file as it is; whether the lock screen animates m8tec files needs a device.
- luna ART-01 (cache keys not per account): still there, low risk with one server. ART-02: `HeroArtworkView` still assigns after `await` without a cancel check (`AnimatedArtworkView.swift:45-48`); not filed, because its one caller (the album header) only changes song within one album, so I see no visible effect. ART-03 (id to file name): still there, not reachable with Navidrome ids. ART-04 (429 = "no art"): still there (A4-08). ART-05 (no size/frame limits in download and convert): still there. ART-06 (lock-screen file can be deleted under the system): the path still exists (`delete`/`removeCrops` in `AnimatedArtworkStore.swift`); not filed, a re-download publishes a new artwork ID and the worst case is a static cover for a moment. ART-07 (palette cache): not rechecked.

## Seen in other areas

- CI does not run the artwork server tests (`.github/workflows` has no reference to them).
- Studio backup archive holds `queue.db` but not the published clips; the restic backup of `/srv/orfeo` does include them.
- Studio's artwork settings switch is affected by A4-01 (env beats saved values after a restart).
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

## Round 2 checks (no new bug unless listed above)

- App: the only animated-artwork views are the album header, full player (stage or background, never both), its background and the Knight card. Mini player, grids and CarPlay use static covers, so there is no grid decoder pile-up. Full player and background clear the previous album's clip and check cancellation after the lookup. Lock-screen handlers are nonisolated, return values (no completion to call twice) and render the preview up front.
- Not testable without a device: whether the album header keeps decoding under the full-screen player, return from background, whether the lock screen animates. `AnimatedArtworkService.prefetch` starts one download per album with no concurrency limit.
- Queue: restart voids job leases (`bin/orfeo-artwork.mjs:16`) and jobs resume at their step; render tasks expire and requeue; claiming is a conditional UPDATE, so two workers cannot claim one task. An upload that started before its lease expired can still write the shared `.remote-*` file (checked only at request start); narrow window, not filed. A retagged or deleted album keeps its old art and a new album id would be planned again (job 395); not filed.
- training/: `baseline.py` and `remote_pack.py` reach the server over SSH only to run a tokenizer under `nice`; I found no write to the live factory. The Colab, Kaggle and vast workers use the render API only.
- m8tec: library has 367 albums, 55 with Apple art. Slash-joined artists still matched. Mix suffixes such as "- Radio Edit" stay in the cleaned title, which may cause misses; not proven.

## Cross-check of agent 1

- A1-01 · HOLDS (High). `isInterrupted` is written only at `PlayerEngine+Playback.swift:669` and `:679`; `beginPlayback` (`PlayerEngine.swift:237-244`) does not reset it, so `resume()` returns at `:561`. No foreground or media-reset path clears it. Apple does not promise an "ended" after every "began". How often that happens is unmeasured; force-quitting recovers.
- A1-02 · HOLDS (High), with a precondition the entry should state: the second account must already have a backup. Without one, nothing is deleted (`AccountBackupService.swift:156` needs `remote`). With one: apply at `:157-160` removes chats (`BackupSnapshot.swift` `writeConversations`), and switching back uploads over account 1 at `:168-172`.
- A1-03 · HOLDS (High). No merge at `AccountBackupService.swift:156-172`, and `KnightConversationStore` has no other sync. It needs a second device with a local change not yet synced when it first reads the newer backup.
- A1-18 · LOWER to Medium. The path holds (a tapped song is parked with `userWantsPlaying = false`, `PlayerEngine+Playback.swift:953-954`), but "a short moment" is too strong: 8 s is only the first reload. Giving up takes about 45 s of stall (`PlaybackWatchdog.swift:263-271`) or repeated hard load errors after the loader's own retries (`YouTubeResourceLoader.swift` `fetch`), and "Tap Retry" recovers.
- A1-17 · HOLDS (Medium). `prepareRetry` (`YouTubeMusic.swift:618-630`) only skips a rendition or tries a small direct file, never the server; `PlaybackWatchdog.swift:296` needs `rung >= 3` and also excludes `expiredURL`. Frequency of refused HLS is unmeasured.
- A1-19 · HOLDS (Medium). `markPlayed` has no caller and no other code or SQL trigger writes `playEvent`.
