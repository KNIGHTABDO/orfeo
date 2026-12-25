# Audit agent 3: Knight and the live server (2026-12-25)

## Coverage

Read in full:
- `Orfeo/Core/Hermes` (10 files), `Orfeo/UI/Knight` (4 files).
- Import path in `Orfeo/Core/YouTube` (NavidromeImportCenter, YouTubeImporter, YouTubeAudioDownloader, PendingImportsFile, ImportedSongMatcher, YouTubeLibraryIndex).
- `server/orfeo-brain` (package, tools, workspace briefs, deploy, README), `server/automix` (all), `server/cloud` (compose, Caddyfile, docker, ops, dashboard backend and frontend code), artwork `auth.mjs` and `http.mjs` (for exposed routes).

Skimmed or not read: dashboard `styles.css` and icon (looks only). `artwork_stub.py` (first part; opt-in test stub, not running). Brain tests (only the step status test). Old specs `tasks/h*`, `tasks/k*`, `gemini-server-integrations.md`, the alive-artwork plan (searched; the lead corrections were read).

Live server, look only: containers, units, timers, logs, disk, memory, backups, ports, TLS routes, Studio and brain databases.

Live Knight chats: 22, sessions `audit-a3*`, plus one stopped run.

Round 2 also checked: app handling of every event type in brain.db, failure paths of `runs.py` (local fake driver), Studio calls against routes, AutoMix logs and growth, the older task notes. No songs added in round 2.

Not tested: a real reboot (units are enabled), a real backup restore, the Studio web pages in a browser, the app on a device, the Claude fallback (it is signed in), YouTube playback.

Test data: I added "Monkeys Spinning Monkeys" and "Sneaky Snitch" (Kevin MacLeod) and the playlist "audit-a3 mix". I removed those 5 files after comparing a before and after file list. Nothing else changed in the music folder. Knight itself added and removed one more test file (see A3-02).
**Left over, please delete in the app: the playlist "audit-a3 mix"** (it has no file any more, but Navidrome keeps it). Navidrome also keeps "missing" rows for the test songs, and the artwork factory made covers for the two test albums.

Past runs (brain.db keeps 7 days): 13 runs, 11 completed, 2 failed (both were install self-tests with both accounts unavailable). 9 answered by agy, 2 by Claude. No timeout. Several real `music.add` failures (cookies); Knight's answer told the truth each time. In one of them the step was stored as "completed" (server code was older then).

## Bugs

### A3-01 · Music, playlists and all server data exist only on the server's disk
- Severity / Status: High · CONFIRMED (corrected in round 2; was Critical)
- You would notice: nothing, until the VM or its disk is lost. Then music, playlists, plays, ratings, Knight's memory, Studio data and config are gone.
- Cause: the nightly restic backup (`server/cloud/ops/orfeo-backup`) writes to `/var/backups/orfeo/repo` on the same disk. Studio vault backups are local too.
- Evidence: there is one off-machine copy: `~/orfeo-vault` on the server, a git repo pushed to a private GitHub repo. It holds the published animated covers and `iphone-recovery` (old iPhone data, including its playlists). It does **not** hold audio files, the Navidrome database (current playlists, plays, ratings), the brain or artwork databases, or config. It was pushed by hand (last commit Dec 23 17:22); no cron or timer updates it, so newer covers are missing. No sign that a restic restore was ever tried.
- Why High and not Critical: nothing loses data by itself, and the costly artwork has a copy. A disk or VM loss still loses the library and playlists.
- Fix idea: copy the restic repo to other storage, keep its key off the server, run one test restore, and schedule the vault push.
- Size: medium

### A3-02 · A song that does not exist downloads some other audio under that name
- Severity / Status: High · CONFIRMED
- You would notice: you ask for a song with a wrong title and get an unrelated track (or a 10 hour video) labelled with your title, and Knight may say it was added.
- Cause: `server/orfeo-brain/tools/music_ops.py:536-542` takes the best of 5 YouTube results with no minimum score and no check that the title matches; `ytsearch1:` is the fallback. No maximum duration.
- Evidence: chat "Green Submarine Accountant by Kevin MacLeod": `music.add` returned `ok` and saved a track that was really "Russian Dance". Knight noticed only because it checked by itself. Chat "Purple Tractor Lullaby": every candidate scored 0, the first was a 9 hour video, the download hit the 180 s timeout.
- Fix idea: require the title (or most of its words) in the candidate, cap the duration, otherwise answer "not found".
- Size: small

### A3-03 · Knight gives wrong answers about songs in the library
- Severity / Status: High · CONFIRMED
- You would notice: wrong counts and invented song lists.
- Cause: the tools have no song search. `server/orfeo-brain/tools/orfeo_tool.py:89-96` (`library.albums`) searches album name and album artist only, returns no song titles, and is accent sensitive.
- Evidence: Arabic question "how many songs do I have by Cheb Khaled": Knight listed album names (Sahra, Kenza, Khaled, "1,2,3 Soleils") as songs. The real songs Aïcha, Didi, El Harba Wine and Abdel Kader were not named. "How many songs by Damso": answered 9, the library has 11 (two are on other artists' albums).
- Fix idea: add `library.songs <query>` (title and track artist, accent folded) and tell Knight to use it.
- Size: small

### A3-04 · A failed step shows as succeeded when the command ran a long time
- Severity / Status: High · CONFIRMED (the lead's idea is true)
- You would notice: a green check on a download that failed.
- Cause: `server/orfeo-brain/orfeo_brain/agy.py:165-171` uses `_EXIT.match`, anchored at the start. agy puts `Duration: …` first on slower commands. `tests/test_fast_tools.py:286` only tests output without that line.
- Evidence: live run `sleep 20; exit 3` returned `"status": "completed", "output": "Duration: 20s\nCommand exited with code 3…"`. A real `music.add` that failed after 3 minutes was also `completed` (`Duration: 3m3s … code 1`). A quick failure was correctly `failed`.
- Fix idea: allow an optional `Duration:` line before the exit line; add that case to the test.
- Size: small

### A3-05 · "Add to Navidrome" runs without the YouTube cookies
- Severity / Status: High · CONFIRMED
- You would notice: "Add to Navidrome" fails with a YouTube sign-in message, even after you upload cookies in Studio.
- Cause: `server/automix/automix/youtube.py:251` calls `_run`, which passes no cookies and no token provider (`youtube.py:104-118`). Only `_studio_audio` (`youtube.py:136-156`) uses them.
- Evidence: the only import in the container log (Dec 22, `eCi7PCbu5rg`) failed with yt-dlp's "use --cookies" bot check.
- Fix idea: send admin imports through the same cookie and provider arguments, with a 600 s timeout.
- Size: small

### A3-06 · Studio file upload always fails
- Severity / Status: High · CONFIRMED (mechanism reproduced; no upload was ever tried)
- You would notice: every upload in Studio gives an error, and the file stays in the data folder, filling the disk.
- Cause: `server/cloud/dashboard/backend/app/importer.py:230-254` writes a temp file under `/data/dashboard` then `os.replace` into `/music`. These are two separate bind mounts, so Linux raises "Invalid cross-device link".
- Evidence: both are separate mount points inside the running container. The same rename across two bind mounts of one disk, in a throwaway mount namespace, gave `Errno 18`.
- Fix idea: `shutil.move`, or write the temp file next to the target. Also refuse to overwrite an existing file (today's code would silently replace it).
- Size: small

### A3-07 · One network drop marks Knight's answer as failed, although the server goes on
- Severity / Status: High · CONFIRMED (code)
- You would notice: switching Wi-Fi/5G during a long add shows "Error". Songs still get added. Asking again can add twice. The "added songs" card never appears.
- Cause: `Orfeo/Core/Hermes/HermesService.swift:386-398` calls `markFailed` on any stream error in the foreground. No run status check, no reconnect. `HermesClient.swift:43,52` also limits a stream to 900 s while the server allows 1200 s.
- Evidence: `recoverPass` only looks at messages still "running" (`HermesService.swift:553-554`), so this message is never looked at again.
- Fix idea: on stream error keep "running" and use the existing recovery (status, then re-attach to events).
- Size: small

### A3-08 · Duplicate check misses songs whose title has a prefix or suffix
- Severity / Status: High · CONFIRMED
- You would notice: Knight says you do not have a song you have, and offers to add it again.
- Cause: `server/orfeo-brain/tools/music_ops.py:194-245` needs the whole normalized title to be equal for database rows. Titles like "Λ. Lové" or "Dreams - 2004 Remaster" never match. The disk check only looks one folder deep, so `Artist/Album/…` files are not seen.
- Evidence: French chat: "Lové de Damso n'est pas encore dans ta bibliothèque". It is there as "Λ. Lové". Round 2 chat: "No, \"Dreams\" by Fleetwood Mac isn't in your library. Want me to add it?" It is there as "Dreams - 2004 Remaster". The same check is false for "Macarena" (stored "Θ. Macarena").
- Fix idea: strip leading track labels and " - … Remaster" suffixes before comparing.
- Size: small

### A3-09 · "Add to playlist" on a playlist made in the app creates a second playlist
- Severity / Status: High · CONFIRMED (code and database)
- You would notice: two playlists with the same name, the new one holding only the new song. Knight says it added it.
- Cause: `server/orfeo-brain/tools/music_ops.py:644-688` only reads `<name>.m3u8`. Playlists made through the app have no file (all 11 playlists have an empty path), so a new file with just the new track is written and Navidrome imports it as another playlist. `music.add --playlist` also returns early for a duplicate (`music_ops.py:718`) and does not touch the playlist.
- Evidence: `select path from playlist` is empty for every playlist. Adding to a playlist Knight itself made did work.
- Fix idea: use the Subsonic playlist API, or refuse when a same-name playlist exists without a file.
- Size: medium

### A3-10 · Studio "Sync Playlists & Plays" deletes and replaces your playlists, with no confirmation
- Severity / Status: High · CONFIRMED (code)
- You would notice: songs you added to a restored playlist disappear after pressing the button again.
- Cause: `server/cloud/dashboard/backend/app/recovery.py:448-457` deletes any playlist with the same name and recreates it from the old iPhone database. `frontend/src/views/RecoveryView.tsx:76,132` has no confirm step. A failure between delete and create loses the playlist.
- Evidence: code path. A pre-restore vault backup exists, so recovery is manual.
- Fix idea: skip existing playlists (or only append missing songs) and ask first.
- Size: small

### A3-11 · A cut stream is shown as a finished answer
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: half an answer, or an empty one, marked done with green checks (for example after a brain restart).
- Cause: `Orfeo/Core/Hermes/HermesClient.swift:219` and `325-327`: `[DONE]` or end of stream without `run.completed` yields `.completed`. After a restart the server replays no events, only `[DONE]`. The `run.cancelled` event (seen in brain.db) is not handled either, so a run stopped elsewhere is saved as "completed".
- Evidence: code path.
- Fix idea: without a terminal event, ask for the run status instead of assuming success.
- Size: small

### A3-12 · Duplicate check also refuses songs you do not have
- Severity / Status: Medium · CONFIRMED
- You would notice: "already in your library" for a different song or a different version.
- Cause: `music_ops.py:96-99` removes everything in brackets, so "(Part 2)" or "(Acoustic)" equals the original. `music_ops.py:207-208` matches the title as any part of a file name.
- Evidence: on the server, "Monkeys Spinning Monkeys (Part 2)" and "(Acoustic)" matched the original; the titles "Spinning" and "Monkeys" matched that file too.
- Fix idea: compare the whole title; keep "part N" and "acoustic" as version words.
- Size: small

### A3-13 · Adding a song to an existing album replaces its cover
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: an album cover you had changes after Knight adds one track to it.
- Cause: `music_ops.py:795` moves the fetched art over `cover.jpg` without checking it exists. `music_ops.py:399` also falls back to the first iTunes result even if unrelated.
- Evidence: code path.
- Fix idea: write the cover only when the folder has none.
- Size: small

### A3-14 · Studio backup can say OK while a database is missing from it
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: only at restore time.
- Cause: `backups.py` `create_backup` (from line 161) ignores a failed database copy, and `_daily_scheduler` (line 257) swallows every error. The 14-file limit counts manual and pre-restore backups too, so they push out nightly ones.
- Evidence: code path. The archives on the server were not opened.
- Fix idea: fail the backup when a database copy fails and show the last error.
- Size: small

### A3-15 · Studio import jobs stay stuck after a restart
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: an import shows "running" for ever, or "queued" until you start another one.
- Cause: `importer.py:31-66` starts the worker only on enqueue or retry. `main.py:15-19` resumes recovery only, not the import queue.
- Evidence: code path (the queue is empty today).
- Fix idea: on startup set "running" back to "pending" and start the worker.
- Size: small

### A3-16 · "Importing…" spins for ever after the app restarts
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: an added-song card that never ends and has no "Check again" button.
- Cause: `Orfeo/UI/Knight/KnightChatView.swift:470` shows "Check again" only when `importStatus` says "Not found yet". That value is kept in memory only; otherwise line 503 shows the spinner.
- Also: an unfinished watch is not resumed when the app is relaunched. `ArrivalWatcher.shared` (which registers the resume) is only created by the next add (`ArrivalWatcher.swift:30-36`, `HermesService.swift:660`), and only on foreground. `tasks/k1-import.md:20-21` asks for this.
- Evidence: code path.
- Fix idea: show "Check again" when no watcher is running; call `resumePendingWatches()` at launch.
- Size: small

### A3-17 · Knight lists deleted songs as part of the library
- Severity / Status: Medium · CONFIRMED (raised in round 2)
- You would notice: "what did I add?" and "newest albums" name albums you removed; totals are too high.
- Cause: `server/orfeo-brain/tools/orfeo_tool.py:64-96` reads the `album` table (`library.stats`, `library.recent`, `library.albums`) without checking that any file is left.
- Evidence: round 2 chat "which albums did I add in the last 2 days" answered "5 singles"; 4 of them had already been removed (my test files and the lead's).
- Fix idea: only albums with at least one non-missing track.
- Size: small

### A3-18 · Recovery after background loses details
- Severity / Status: Low · CONFIRMED (code)
- You would notice: tool steps vanish, a failed reply is blank, or a very old reply stays "running".
- Cause: `HermesService.swift:583-603`: steps come from the saved message, which was stored empty; a failed run has output `""`, so the text is empty; a 404 for a pruned run is retried for ever (`608-613`).
- Evidence: code path.
- Fix idea: replay events for finished runs too; show a default error text; treat 404 as failed.
- Size: small

### A3-19 · Small issues
- Severity / Status: Low · CONFIRMED (code or chats)
- You would notice / Cause:
  - Every add reply starts with "Adding it now / I'll let you know…" followed by the result, in one message (seen in all add chats).
  - Stop pressed before the server returns the run id shows "Stopped." but the run continues (`HermesService.swift:119-169`).
  - Two `knight-added` blocks: only the last is read, the first stays as raw text (`KnightAddedParser.swift:21-27`).
  - Add to Navidrome: a "done" job is returned again even if the file was deleted (`youtube.py:216-220`); the app stops waiting at about 240 s while the server allows 600 s (`YouTubeImporter.swift:30-43`).
- Evidence: as listed.
- Fix idea: fix each where listed.
- Size: small

### A3-20 · After a timeout, the whole request runs a second time
- Severity / Status: Medium · CONFIRMED (round 2, local test with a fake driver)
- You would notice: songs or commands done twice, and a wait of up to twice the time limit.
- Cause: `server/orfeo-brain/orfeo_brain/runs.py:215-224` reruns as a new conversation when the failed turn had no text and no result, even if tools already ran.
- Evidence: fake driver that starts `music.add` then times out: called twice (`'conv-1'`, then `None`), two `tool.started` events, run failed.
- Fix idea: do not retry if any tool started, or on a timeout.
- Size: small

### A3-21 · An unexpected error leaves a run "running" for ever
- Severity / Status: Low · CONFIRMED (local test)
- You would notice: a chat that spins and never ends.
- Cause: `runs.py` `_work` has no catch-all. Any exception (an odd agy event, a locked database) kills the thread with the run still "running" and still in memory, so the app polls it until the service restarts.
- Evidence: fake driver raising `ValueError`: status stayed `running`, only `run.started`. Related, SUSPECTED: `agy.py` checks the 20 minute limit only when agy is silent, so a chatty hung process would hold the chat's lock and one of 6 slots.
- Fix idea: catch everything in `_work` and end the run as failed; check limits on every loop.
- Size: small

### A3-22 · Deleting a chat from the list while Knight works locks Knight
- Severity / Status: Low · CONFIRMED (code)
- You would notice: you cannot send anything in any chat and there is no Stop button; the deleted chat's job goes on.
- Cause: `UI/Knight/KnightView.swift:48,119,247,273,284` delete without `stopStreaming()`. The Stop button exists only in the running chat (`KnightChatView.swift:545-550`); Send is disabled while `isRunning` (`:39`). Only the chat screen's own delete stops the run (`:150`).
- Evidence: code path.
- Fix idea: stop the run in the store's delete.
- Size: small

### A3-23 · Tool steps often say only "Using a tool"
- Severity / Status: Low · CONFIRMED (brain.db events)
- You would notice: web searches and chained library commands have no useful label.
- Cause: agy's `search_web` does not match `web_search` in `ToolStepLabel.swift`; `agy.py` `tool_view` names a chained command after its first word with the `;` kept (`library.stats;`).
- Evidence: 10 `search_web` and 4 `library.stats;` steps in the kept runs.
- Fix idea: add `search_web`; strip punctuation from the name.
- Size: small

### Security findings (details in the private file)
- A3-S1 · Knight · Critical · details in the private file.
- A3-S2 · Knight · High · details in the private file.
- A3-S3 · Knight server HTTP · High · details in the private file.
- A3-S4 · Server network and images · Low · details in the private file.
- A3-S5 · Studio server containers · High · details in the private file.
- A3-S6 · AutoMix · Low · details in the private file.

## Older notes
- INT-01 (failed run saved as completed): fixed for `run.failed`; the end-of-stream case remains (A3-11).
- HERM-01 (background suspension): recovery exists now; gaps in A3-18.
- SRV-01 (no top-level error handler in AutoMix GET): still there.
- DOS-01: a 30 s socket timeout exists now; a negative Content-Length is still not rejected on some POSTs (signed-in callers only).
- DAT-01 (trash without rescan): harmless in practice; Navidrome marked removed files within 45 s.
- CONC-01: still one new thread per imported video, no limit.
- handoff-phase2 (brain on the laptop, stub factory): out of date.
- `tasks/k1`, `k2`: relaunch resume of arrival watches is not met (A3-16); the run recovery they ask for exists. `h1` (old Hermes contract), `h2`, `k3`, `k4`: replaced by later code or outside this area; no new Knight bug from them.
- SEC-02 (external analysis checks only version and beats) and SEC-03 (plain token comparison): still there.
- INT-02: the app still does a full forced refresh every 5 s while it waits for an added song.
- NET-01, INT-03, INT-04, REC-01, OPS-01 to OPS-04: not my area or not rechecked.

## Seen in other areas
- AI artwork planning is running (the lead confirms it is no longer meant to be paused): new albums (including my two test songs) got a "Knight's plan" job from the watcher, which uses the Gemini quota.
- Artwork log for a new job: an image provider fails with "file not found" for its `kapi` program, and the tall layer falls back to a crop.
- AutoMix image on the server is hand built and differs from its Dockerfile (already in `server/cloud/ops/README.md`).

## Checked and fine
- Exact and respelled duplicates ("Mónkeys … (Remastered 2011)", "kevin mc leod") were refused correctly.
- Batch of two (one already there) reported correctly; the `knight-added` block matched the files.
- Create playlist and add to it worked and appeared in Navidrome.
- Most played and newest answers matched the database (except A3-17).
- Ambiguous title: Knight asked. Unknown question and "play on my phone": honest.
- Two messages at once in one session ran in order and kept memory.
- Stop killed the running command; the run ended "cancelled".
- Nightly restic backup runs, checks itself, and takes consistent database copies of music, data, config and brain.
- Containers: no restarts or OOM since Dec 20; disk 31% used. Brain, backup, render and session units are enabled.
- Round 2: Studio frontend calls match the backend routes, methods and field names; its error text is passed through. The AutoMix log has no planning failure since Dec 20, all 427 analysis rows are "ok", the YouTube cache is 30 MB, memory about 950 MB.
- Round 2: long tool output is cut to 2000 characters by the brain; chats are saved as JSON with unicode intact; a run killed with the app is recovered from the saved run id.
- Uploaded cookies are copied privately before yt-dlp uses them. No leftover download folders or processes.
- Artwork and AutoMix public routes asked for sign-in.

## Cross-check of agent 4
Checked against the file as it was in round 2 (three High bugs, no Critical).

- **A4-01: mechanism holds, lower to Low or Medium.** Env does win (`config.mjs:98`), compose sets `ORFEO_ARTWORK_AUTOSCAN=true`, the container has it, and `config.json` has `autoscan: true`, `nightPause: false`. But its premise "planning should be paused" is out of date: the lead says it is no longer paused. What remains: turning autoscan or the renderer off in settings is undone by a container restart. `nightPause` is not in the env, so a night pause does survive a restart.
- **A4-02: holds, lower to Medium.** `cached()` returns the file with no age or version check, and `forget` has one caller. "For ever" is too strong: there are workarounds, "Check for New Art" and Storage's clear artwork cache (`StorageView.swift:244-256`), and iOS may purge Caches.
- **A4-03: holds, lower to Medium.** queue.db: 393 stage plate layers, all `failed`, none done; 409 "tall stage plate failed" events from Dec 20 to Dec 25; `kapi` is not in the container. Video layers do finish, but as code (98 `video` layers, provider `code`). The job still publishes a tall clip (a crop), so it is lower quality, not a broken feature. I did not look at published clips made before the move to the server.

