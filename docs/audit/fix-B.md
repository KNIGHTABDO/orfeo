# Fixes, agent B (branch `fix/server`): server and extras

Nothing was pushed or deployed, the live server was not touched, and no Swift was compiled (there is no compiler on
this PC): the first CI run is the first compile of the Swift changes.

## Knight and its tools
| ID | State | Files / note |
|---|---|---|
| A3-02 | fixed | `tools/song_match.py`, `tools/music_ops.py`: title words and length must fit, else "not found" with candidates |
| A3-03 | fixed | `tools/orfeo_tool.py` (`library.songs`, accent-folded search), `workspace/AGENTS.md` |
| A3-04 | fixed | `orfeo_brain/agy.py` |
| A3-08, A3-12 | fixed | one matcher in `tools/song_match.py`; table tests in `tests/test_song_match.py` |
| A3-09 | fixed | `tools/navidrome_playlists.py`; needs the sign-in described under Deploy |
| A3-13 | fixed | `tools/music_ops.py` |
| A3-17 | fixed | `tools/orfeo_tool.py` |
| A3-19 | server parts fixed | `AGENTS.md`, AutoMix re-add; Stop-before-run-id and the two-blocks parser are app items |
| A3-20, A3-21 | fixed | `orfeo_brain/runs.py`, `agy.py` |
| A3-23 | fixed | `orfeo_brain/agy.py` (sends `web_search`, so the app needs no change) |
| A3-S1 | decided | Knight keeps full rights |
| A3-S2 | rule only | `workspace/AGENTS.md` |
| A3-S3 | fixed | `orfeo_brain/service.py` |

## AutoMix, Studio, compose
| ID | State | Files / note |
|---|---|---|
| A3-05, A1-12 | fixed | `server/automix/automix/youtube.py` |
| A3-S6 | code part fixed | `service.py` (link lives 7 days), dashboard `auth.py` (logout signs out). The token file is removed by the lead |
| A3-06 | fixed | `importer.py`; never overwrites an existing file |
| A3-10 | fixed | `recovery.py`, `RecoveryView.tsx`: asks first, adds missing songs only, never deletes |
| A3-14 | fixed | `backups.py`, `BackupsView.tsx`: a failed database copy fails the backup and is shown |
| A3-15 | fixed | `importer.py`, `main.py` |
| A3-S5 | fixed | `docker-compose.yml`: the socket proxy is on its own internal network with the dashboard. `POST=1` stays: the proxy refuses every POST without it, restart included. Test a restart from Studio |
| A3-S4 | **not changed** | Image versions behind `:latest` cannot be known from here; Caddy reaches Knight through `host.docker.internal`, so the bind address may be needed. Pin from `docker inspect` on the server |

## Artwork factory
| ID | State | Files / note |
|---|---|---|
| A4-01 | fixed | `config.mjs`: settings saved in `config.json` beat env |
| A4-03 | fixed | no stage plate and no listed provider without the `kapi` program |
| A4-04 | fixed | ffprobe instead of file size; a broken render is rendered again |
| A4-05 | deploy only | main already has the light sweep and `iterRect`; re-render jobs of the 2 albums |
| A4-06 | fixed | `plan.fallback` mark; `artworkctl replan-fallbacks` (old jobs found by "Fallback:"). Replans never fall back |
| A4-09 | fixed | signals, console close, and a heartbeat: see below. `test_stopping_the_script` still fails on Windows by design of the test (it uses TerminateProcess, which runs no code); the heartbeat covers that case |
| A4-10 | server side fixed | `albumJson.publishedJobId` (see "Needs the other side") |
| A4-12, A4-13 | fixed | `planner.mjs`, `scene.html`, render browsers get no network |
| A4-14 | fixed | 2 codes per address, address shown to the owner |
| A4-15 | fixed | empty default; the address stays in git history |
| A4-16 | fixed | the reference cover is remade when the source file changes |
| A4-17 | fixed | width below 1 = fraction of frame width, at least 2 px; `LAYERS.md` |
| A4-18 | fixed | number and seam checks always run; a failing cover is "held for review", the old one stays |
| A4-19 | fixed | `native/common.mjs` |
| A4-21 | fixed | `m8tec.mjs`: the answer must name one of the album's artists |
| A4-22 | fixed | `remote.mjs` |

## Around the app (Swift, not compiled)
| ID | State | Check on a device |
|---|---|---|
| A2-03 | fixed | app closed, then widget Play and Siri "Resume": the saved queue plays |
| A2-04 | fixed | CarPlay: Up Next and album from Now Playing after browsing 4 deep |
| A2-05, A2-10, A2-21 | fixed | CarPlay cover row, Songs, Up Next after a queue change |
| A2-07, A2-22, A2-13 | fixed | Kick widget removed (target, sources, workflow steps and secrets, README). No other Kick feature exists in the app |
| A2-08 | fixed | pause a movie, switch to Orfeo: the phone locks |
| A2-12 | fixed | wrong Discord token shows the error and stops |
| A2-18 | fixed | widget after a seek; lock screen ring moves; app killed: widget shows stopped after the song ends |
| A2-19, A2-20, A2-25, A2-28, A2-33 | fixed | |

A2-13 also: the Actions secrets `KICK_CLIENT_ID` / `KICK_CLIENT_SECRET` and the old release files are for the lead/user.

## Needs the other side (agent A)
- A4-10: `Orfeo/UI/Knight/KnightArtworkCard.swift`: decode `publishedJobId` (optional) from the album answer and
  compare the shown job with it, not with `album.job` (which is the newest). "in use" only for that one.
- A4-02 and the app items of A3-07, 11, 16, 18, 19, 22 are yours.

## Review these first
1. `tools/song_match.py`: how strict "the same song" is (false "not found" or missed duplicates).
2. `pipeline.mjs` `numberCheck`: the critic's own thresholds now gate every publish. Calm covers can be held,
   including re-renders of A4-06 and A4-17. See them with `artworkctl jobs review`; `artworkctl review <job> ok`
   publishes one.
3. `vast/rent.py` + `colab/worker.py` heartbeat: tested only with fakes. Watch the first real rental.
4. `docker-compose.yml` network change, and backups now failing loudly when a database copy fails.
5. CarPlay `push` from the fifth level (pops to root and re-pushes; async CarPlay calls).

Known limit: under Repeat One the widget shows no run-out stop, and its ring stays at the last written position.

## Tests (Windows PC)
- Knight: 22 run, 1 fails (`test_each_download_gets_its_own_cookies`, file mode, Windows only), 8 skipped (POSIX).
- Artwork: Node 32/33 (`limit.test.mjs` uses shell-script fakes, Windows only), worker 8/8, vast 7/8 (see A4-09).
- Dashboard: not run (`fastapi` is not installed; frontend not type-checked). Python files parse.
- AutoMix has no tests. Swift: not compiled.

## Deploy
1. **Knight**: copy `server/orfeo-brain` (with the two new files in `tools/` and `workspace/AGENTS.md`) to
   `/srv/orfeo/orfeo-brain/app`, restart `orfeo-brain.service`. Playlists need a Navidrome sign-in: `MUSIC_DOMAIN`,
   `NAVIDROME_ADMIN_USER`, `NAVIDROME_ADMIN_PASS` readable by the service user in
   `/srv/orfeo/app/server/cloud/.env` (other path: `ORFEO_STACK_ENV`), or `ORFEO_NAVIDROME_URL` / `_USER` /
   `_PASSWORD` in the brain's env. Try "add to playlist" once.
2. **AutoMix**: the live image is the hand-made `orfeo-automix:session-v1`: rebuild it with the new `youtube.py` and
   `service.py`, restart `orfeo-automix`.
3. **Studio**: rebuild `orfeo-dashboard` (backend and frontend). The override file mounts `importer.py` over the
   image: update that server copy too. `docker compose up -d` recreates the proxy and dashboard on the new
   `docker-api` network. Then: restart a container from Studio, make a backup.
4. **Artwork factory** (before renting): look at `/srv/orfeo/config/artwork/config.json` first, saved values now win
   over compose. If the default Google account mattered, set `googleAccounts` there. Rebuild and restart
   `orfeo-artwork`. It serves `worker.py`, `scene.html` and `/render/beat`, so deploy before running `rent.py`
   (it warns if the heartbeat is refused). Rebuild `orfeo-render:arm` for the colour tag; the update of the mounted
   `scene.html` comes with the app copy.
5. After deploy: `artworkctl replan-fallbacks` (critic off), re-render the 14 thin-beam covers and the 2 of A4-05
   (`artworkctl redo <albumId>`), and for A4-21 clear the album's `has_motion` row in `queue.db`
   (`UPDATE albums SET checked_at=0, has_motion=0 WHERE album_id=...`) with the factory stopped.

Saved `queue.db`, `brain.db` and `dashboard.db` need no migration (no schema change).
