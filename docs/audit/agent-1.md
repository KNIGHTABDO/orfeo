# Audit, agent 1: playback and data

Code audited: main at 031c65e (the later commit only changes the status file).
No Swift compiler and no device here. "CONFIRMED" for a Swift bug means the code path was followed line by line.
Round 2 added a CI probe that runs real source slices on Linux (2 runs, branch `probe/agent-1`, deleted after; run ids 51805313315 and 51805517278).
No app or server code, config or data on main was changed.

## Coverage

Read in full:
- Orfeo/Core/Playback (21), Core/YouTube (16), Core/AutoMix (5), Core/Downloads (5), Core/Library (15), Core/API (10), Core/Backup (5), Core/Support (6).
- Orfeo/App/ServiceWiring.swift and AppModel (the parts that wire the above).
- server/automix/automix: youtube.py, service.py, planner.py, songs.py, playlists.py. config/youtube.json.
- scripts/tests (all) and .github/workflows/playback-tests.yml.

Skimmed only:
- service.py lines 1-36 (preview).
- Older notes: notes/audit, perf-audit, codex-v19, plan-youtube.md, PLAN-PERF, tasks/o1..o5, parts of depp-research. Only some of their findings were rechecked.

Round 2 also read: the YouTube playback path again line by line, the official-player offer (PlayerScrubberView), and the server logs of the last 120 h (caddy, navidrome, automix; look only, query strings removed).

Not tested:
- Nothing was run on a device. Real interruption, route-change and background URLSession behaviour is not tested.
- UI code outside my folders was only searched or read in small parts.
- Resolving a YouTube song while the app is in the background with no audio playing (for example "next" from the lock screen): no background task is held around it. Whether iOS suspends the app there needs a device.

## Bugs

### A1-01 · Play button stays dead after an interruption that never sends "ended"
- Severity / Status: High · CONFIRMED (code path; how often iOS skips "ended" is not measured)
- You would notice: after a call, Siri or another app takes audio, Play does nothing. Tapping another song does not start it either. Only closing the app helps.
- Cause: `isInterrupted` is set at Core/Playback/PlayerEngine+Playback.swift:669 and cleared only at :679 (the "ended" handler). `playbackAllowed` requires `!isInterrupted` (PlayerEngine.swift:231-233). `beginPlayback` (PlayerEngine.swift:237-245) resets `interruptionPreventsResume` but not `isInterrupted`.
- Evidence: `resume()` (PlayerEngine.swift:552) calls `beginPlayback()` then `guard playbackAllowed ... else { return }`. Apple does not promise that every interruption "began" gets an "ended".
- Probe (real `playbackAllowed`, `beginPlayback` and interruption handlers): after "began" with no "ended", three Play taps all give `playbackAllowed = false, isInterrupted = true`.
- Fix idea: clear `isInterrupted` on an explicit user Play or song tap.
- Size: small

### A1-02 · With two server accounts, one account's backup overwrites settings and deletes Knight chats
- Severity / Status: High · CONFIRMED (code path; needs a second account)
- You would notice: you add or switch to a second server. Your settings change and your Knight chats disappear. After switching back, the first account's backup is replaced too, so they are gone for good.
- Cause: settings, secrets and chat files are global for the device, but backups are per account. BackupSnapshot.swift:31-47 captures the global state. AccountBackupService.swift:156-162 applies the backup of a never-synced account without asking. BackupSnapshot.swift:52-74 removes keys and secrets, and :95-109 deletes chat files that are not in that backup. AccountBackupService.swift:168-172 then uploads the current global state to whichever account is active when it differs. Sign-in path: AppModel.swift:364-366.
- Evidence: `for file in existing where ... conversations[file.lastPathComponent] == nil { try fm.removeItem(at: file) }`.
- Also: a security weakness in the same area. Medium. Details in the private file.
- Fix idea: apply and upload only for one "primary" account, or keep settings and chats per account. Never delete local chats without a merge.
- Size: medium

### A1-03 · Backup between two devices has no merge and can delete chats on both
- Severity / Status: High · CONFIRMED (code path; needs two devices, for example iPhone and iPad)
- You would notice: a chat made on the iPad disappears after the iPhone syncs.
- Cause: AccountBackupService.swift:156-172. If both sides changed, the device keeps its own copy and uploads it over the server copy. The other device then has no unsynced change, so it applies that copy. BackupSnapshot.swift:101-103 deletes its chats that are missing from it.
- Evidence: log text in the code: "server and device both changed; keeping this device's settings". No per-chat or per-key merge exists.
- Probe (real `performSync` and `writeConversations`, two simulated devices): before, iPad has [first, made-on-ipad]. After the iPhone and then the iPad sync, both have [first, made-on-iphone]. The iPad chat is deleted.
- Fix idea: merge chats by file (newest wins, deletions recorded), and merge settings per key.
- Size: medium

### A1-18 · A short bad-network moment makes a YouTube song give up (skip or stop)
- Severity / Status: High · CONFIRMED (probe; needs a connection that is up but not answering, on a device)
- You would notice: on weak signal the song stalls, then jumps to the next one, or stops with "Tap Retry". The buffered audio is thrown away. It does not resume when the signal returns.
- Cause: PlaybackWatchdog.swift:275-277 reloads after 8 s of stall, building a new item (the old buffer is dropped). For YouTube this counts as an attempt (:314) and the limit is 2 (:25, :289, :310). Network failures use the same limit, then PlayerEngine+Playback.swift:968-988 skips to the next song, or parks a tapped song with `userWantsPlaying = false` (:953-954), so nothing resumes by itself. The next songs meet the same network (up to 5 in a row).
- Evidence (probe, real watchdog): "first reload after 8.0 s of stall", then "gave up after 2 failed loads": auto-advanced song → skipped to the next; tapped song → parked, `userWantsPlaying = false`.
- Also: when the phone reports no network at all, the item is kept, but after 45 s of stall (:268-271) it is skipped or parked the same way. A library song in that state waits and retries by itself (`waitForPlayableSource`); a tapped YouTube song does not.
- Fix idea: treat network errors as "wait", not as a bad song. Do not reload while the current item still has a buffer and the network is failing. Resume when the path returns.
- Size: medium

### A1-04 · Playing a long track uploads the whole backup every few seconds
- Severity / Status: Medium · CONFIRMED (code path)
- You would notice: battery and data use while a track of 15 minutes or more plays. Sometimes the toast "Settings changed on two devices". It makes A1-03 much more likely.
- Cause: the position is saved every 10 s (PlayerEngine+Playback.swift:749) → PlayerEngine+Persistence.swift:51 → LongTrackPositions.swift:40-67 writes UserDefaults key `km.longTrackPositions`. The comment at the top of that file treats it as local, but BackupSnapshot.swift:11-19 excludes only prefix `KM` (case sensitive), so `km.` is synced. UserDefaults change → 4 s debounce → fingerprint differs → getPlaylists + updatePlaylist.
- Evidence: the live library has 11 songs longer than 30 minutes, so this path is used.
- Fix idea: add `km.longTrackPositions` to `excludedPrefixes`.
- Size: small

### A1-05 · Deleted songs will stay in the app once more than 2% of files are "missing" on the server
- Severity / Status: Medium · CONFIRMED (code and server data; threshold not reached yet)
- You would notice: songs you removed from the server stay in the library and fail when played.
- Cause: SyncEngine.swift:151-189 computes `expectedSongs` from the albums' `songCount`. Navidrome counts missing files in it, but search3 does not return them. `guardSweep` (SyncEngine.swift:286-291) then needs 98%, or it skips the song delete.
- Evidence: navidrome.db at first check: 424 present, 2 missing; at round 2: 425 present, 2 missing. One of the 2 is the lead's removed test song, so your real number is 1. `album.song_count` equals present + missing on the affected album (3 = 2 + 1). Navidrome keeps missing rows by default, so the number only grows. With about 425 present files, 8 missing still passes and 9 does not.
- Fix idea: take the expected total from a source that ignores missing files, or allow the sweep when two full passes return the same id set.
- Size: small

### A1-06 · A sync that fails halfway leaves albums empty and playlists out of date
- Severity / Status: Medium · CONFIRMED (code path)
- You would notice: a new album shows no songs (up to a day). A playlist that was only reordered or had songs swapped stays old until its next edit.
- Cause: the "what changed" marker is saved before the content. Albums: SyncEngine.swift:215-217 writes album rows, songs are fetched later at :245. Playlists: SyncEngine.swift:385 writes playlist rows, entries are fetched afterwards, and the stale test compares only `changed`, `songCount` and the entry count.
- Evidence: after a failed `getAlbum` / `getPlaylist` (network drop, app suspended), the next pass sees the stored row equal to the server and fetches nothing. Albums heal at the daily full pass (:80-81). Playlists have no forced refetch, and opening a playlist does not call `refreshPlaylist`.
- Fix idea: write the album or playlist row in the same transaction as its songs.
- Size: small

### A1-07 · Unplugging CarPlay, USB audio, AirPlay or HDMI keeps playing on the phone speaker
- Severity / Status: Medium · CONFIRMED (code path; may be on purpose)
- You would notice: you leave the car and the music continues out loud.
- Cause: AudioSessionController counts only headphones and Bluetooth ports as "headphones" (the routeChange observer, :44-46). PlayerEngine+Playback.swift:688-696 calls `resume()` for every other lost route.
- Evidence: `if !headphones || self.settings.keepPlayingOnHeadphoneDisconnect { if self.playbackAllowed { self.resume() } }`. The setting (default off) only protects headphones.
- Fix idea: pause on any lost external route (car audio, USB, AirPlay, HDMI too).
- Size: small

### A1-17 · A refused YouTube HLS stream never tries the backup audio server
- Severity / Status: Medium · CONFIRMED (probe; how often YouTube refuses HLS after the redirect is not measured)
- You would notice: a song that YouTube refuses fails three times and is skipped, although your server could have played it.
- Cause: after the redirect AVPlayer loads HLS itself, so a 403/410 arrives as an item failure. `recoverFailure` asks for the server only when `rung >= 3` (PlaybackWatchdog.swift:296). `rung` rises only in the stall ladder, so on a direct failure it stays 0. The limit of 2 attempts (:286-292) is then reached. `resolveStream` uses the server only if all player clients fail, and for HLS it checks only the master playlist (YouTubeHLS.swift:25-32), so it "succeeds" again. config/youtube.json has one player client.
- Evidence (probe): refused HLS, "failures = 3, reload fallback flags = [false, false]", then skipped.
- Note: if a small direct file exists (20 MB or less), the second retry tries it (YouTubeMusic.swift:776-785). If the failure is a silent stall instead, the 20 s step does use the server.
- Fix idea: on the last attempt after an expired or refused link, force `fallback: true`.
- Size: small

### A1-19 · Weekly, monthly and yearly Replay, and "Download Most Played", are always empty
- Severity / Status: Medium · CONFIRMED (no caller in the whole repo)
- You would notice: Replay for this week, month or year says there is no listening history. "Download Most Played" says "No library plays in the last seven days". "On This Day" shows only albums added on this date.
- Cause: `LibraryRepository.markPlayed` (LibraryRepository.swift:412-427) is the only writer of the `playEvent` table. Nothing calls it. Readers: ReplayStats.swift:124-160, LibraryRepository+Discover.swift:131-150, UI/Library/DownloadMostPlayedButton.swift:28-36. It also means `playCount` and `played` are not updated locally.
- Evidence: a search for `markPlayed` and `playEvent` finds only the definition and the readers. All-time Replay still works because it uses the server's counts.
- Fix idea: call `markPlayed` when the Scrobbler submits a play.
- Size: small

### A1-08 · Saved queue is erased if the app goes to the background while it is still restoring
- Severity / Status: Low · CONFIRMED (code path; short window at launch)
- You would notice: at the next launch the queue is empty.
- Cause: PlayerEngine+Persistence.swift:184 (`appDidEnterBackground` → `saveQueueNow`). During restore `order` is empty and `lastSavedQueueSignature` is nil, so :22-28 saves `nil` and removes the file. Restore then sets the signature from the snapshot (:70), so the file is not written again until the queue changes. The restore runs at PlayerEngine.swift:282-295. The account teardown path already guards this case; the background path does not.
- Fix idea: in `saveQueueNow`, return while the restore task is running and `order` is empty.
- Size: small

### A1-09 · "Previous" (restart song) turns off the coming AutoMix transition
- Severity / Status: Low · CONFIRMED (code path)
- You would notice: after restarting a song, it ends without a blend, sometimes with a gap.
- Cause: PlayerEngine.swift:656 calls `cancelMix(reprepare: false)`, then `seek(to: 0)`. `seek` only calls `prepareNext()` if `mixSession` still exists (:673-676), and it is now nil. In the preparing, ready or scheduled phases the gapless next item was already removed (PlayerEngine+AutoMix.swift:334-336), so nothing is prepared.
- Fix idea: in the restart branch of `previous()`, call `prepareNext()`.
- Size: small

### A1-10 · "Previous" while offline can stop the current song
- Severity / Status: Low · CONFIRMED (code path)
- You would notice: offline, you press Previous at the start of a song and no earlier song is available. Music stops.
- Cause: PlayerEngine.swift:662-665 loads backwards; when nothing is playable, `load` falls through to `stopPlayer()` (PlayerEngine+Playback.swift:208).
- Fix idea: find a playable earlier entry first; if none, restart the current song.
- Size: small

### A1-11 · A heart or rating tapped during a sync can flip back
- Severity / Status: Low · CONFIRMED (code path)
- You would notice: the heart on the player or lock screen reverts until the next sync.
- Cause: PlayerEngine.swift:731-748 → ServiceWiring.swift:144-148 → LibraryRepository.swift:497-504 writes the star without `beginStarMutation()`, so `syncStarred` (SyncEngine) does not see it. `setRating` (LibraryRepository.swift:507) has no guard at all.
- Fix idea: route the player's star through `setStarred`; guard ratings the same way.
- Size: small

### A1-12 · A YouTube song you removed cannot be added to Navidrome again
- Severity / Status: Low · CONFIRMED (code path)
- You would notice: you delete an imported song, add it again, the app says done, but nothing arrives.
- Cause: server/automix/automix/youtube.py:216-220 returns an existing job whose state is "done" without checking that the file is still there. Old jobs are only purged on a later import of another video, after 24 h.
- Fix idea: reuse a "done" job only if `job["path"]` still exists.
- Size: small

### A1-13 · "Add to Navidrome" reports a failure while the server is still working
- Severity / Status: Low · CONFIRMED (code path; only without Knight)
- You would notice: "The server is still downloading this song" as an error, then the song appears anyway.
- Cause: Core/YouTube/YouTubeImporter.swift:30-43 polls 120 × 2 s and returns `.failed`. The server allows 600 s (youtube.py:251). An `.unknown` result exists for this case.
- Fix idea: return `.unknown` when the job is still queued or downloading.
- Size: small

### A1-14 · One network error means "no lyrics" until the app restarts
- Severity / Status: Low · CONFIRMED (code path)
- You would notice: a YouTube song shows no lyrics even after the network is back.
- Cause: Core/YouTube/YouTubeLyrics.swift:11-27 caches the empty result also when the lookups failed.
- Fix idea: cache only when a lookup really answered.
- Size: small

### A1-15 · Live radio has no stall recovery
- Severity / Status: Low · SUSPECTED
- You would notice: the radio goes silent after a network change and stays silent.
- Cause: PlaybackWatchdog.swift:260 returns for every source that is not `.streaming`; radio is `.radio`. A real item failure is still handled, a silent stall is not.
- Would prove it: play radio on a device and switch Wi-Fi to cellular.
- Fix idea: apply the reload step to radio too.
- Size: small

### A1-16 · A resumed background download may be rejected
- Severity / Status: Low · SUSPECTED
- You would notice: a large download fails at the end with "Server returned status 206".
- Cause: Core/Downloads/DownloadSessionDelegate.swift:48 treats every status other than 200 as failure. iOS can continue a background download with a range request.
- Would prove it: interrupt a large background download on a device and log the final status.
- Fix idea: accept 206 when the finished file passes verification.
- Size: small

### A1-20 · Sleep timer "End of Song" on live radio mutes it for good
- Severity / Status: Low · CONFIRMED (code path)
- You would notice: the radio goes silent at once and never pauses.
- Cause: the menu offers "End of Song" for radio (PlayerTransportBar.swift:88, PlayerBottomBar.swift:125-128). Radio has duration 0, so `left` is 0 (SleepTimer.swift:79-80) and the fade factor becomes 0 (:84-85). A stream has no end.
- Fix idea: hide "End of Song" when duration is 0.
- Size: small

### A1-21 · A new song radio can stop after its first song without saying why
- Severity / Status: Low · CONFIRMED (code path)
- You would notice: you start a radio from a YouTube song, it plays that song and stops. Or you press Next quickly and the song just restarts paused.
- Cause: PlayerEngine+Station.swift:26-47 plays one song, then fetches the rest. On a YouTube failure or empty result nothing is reported (:41, `!song.isYouTube`). A new try happens only when the current song changes, which never happens with one song. `next()` before the songs arrive reaches `finishQueue()` (PlayerEngine.swift:632-634); the songs are appended afterwards.
- Fix idea: report the failure, retry once, and let Next wait for the pending refill.
- Size: small

### A1-22 · A stream reload restarts the scrobble count
- Severity / Status: Low · CONFIRMED (code path)
- You would notice: a play is missing from your history, or a long track is counted twice.
- Cause: every reload goes through `activate` → `scrobbler.end()` (PlayerEngine+Playback.swift:248) and `scrobbleBegun = false` (:312). `begin` then resets `played` and `submitted` (Scrobbler.swift:22-26). A song reloaded at 30% and again at 60% is never counted. A track of 8 minutes or more that reloads after being counted can be counted again.
- Fix idea: keep `played` and `submitted` when the same queue entry is reloaded.
- Size: small

## YouTube playback walk (round 2)

| Scenario | Outcome |
|---|---|
| Link expires mid-song or during a long pause | HLS: AVPlayer fails or stalls, the watchdog resolves a new link and resumes at the position. Works, with a few seconds of silence. Direct link with one client: a 403 bans the client for 30 s (YouTubeMusic.swift:633-649), so the loader falls to the server copy, which fails as "representation changed" and reloads on the server audio. Recovers slowly. |
| Network drops at 50% and returns | A1-18. A drop shorter than about 8 s is covered by the buffer. |
| HLS refused (403/410) after redirect | A1-17. |
| "YouTube player" offer after 4 s buffering | Fine. It pauses the queue, shows the official player, and closes when playback resumes or the song changes. |
| Next is YouTube, current is library, and the reverse | Fine. The successor is preloaded; a failed preload is removed and retried when it becomes current. |
| Radio continuation: empty, duplicate, error | Duplicates are filtered by id and by title and artist. Empty or error: A1-21. |
| Server fallback slow or 5xx | 502/503/504 from a proxy: two quick retries. A JSON 502 from the server: no retry, clear message. Cold audio took 10-11 s to first byte in the logs. The app gives up at 45 s for songs under 15 minutes. |
| Seek in a long video | Fine by code: HLS seeks natively; a stuck seek has a 45 s limit. |
| Background during resolution | Not testable here (see Coverage). |
| YouTube and AutoMix | Fine: never mixed, with a note. |
| YouTube and stream cache / offline | Never cached. Playable offline only if downloaded. |

## Server logs, last 120 h

- `yt/audio` (the server fallback): 54 answers 502 and 76 answers 206, on 20-22 Dec. The short 502 bodies match the server's "requires a new Studio session" reply, which is cached for 120 s (youtube.py, `denied_until`), so app retries failed instantly. One video was asked 13 times in 70 s, another 8 times in 36 s. A cookie fix (99af56b, 25 Dec) came later. No `yt/audio` request since, so the fix is not proven by traffic.
- Cold successful `yt/audio`: first 64 KB after 8-11 s (the server downloads the whole file first). This is the slow start when direct playback fails.
- One "add to Navidrome" failed on 22 Dec with a YouTube sign-in error.
- `rest/stream` with no status and `getCoverArt` 499 are cancelled requests, not failures.
- automix logs no requests, so its 502 causes are only visible through the response size.

## Data races, crashes, performance, interactions

- `@unchecked Sendable` (PlaybackServices, PlayQueueStore, StreamCache, RangeTransfer, ResourceLoader, MixAutomation, DownloadSessionDelegate, LibraryDatabase, LogBuffer, ArtworkBridge): state is behind a lock or a serial queue, or only touched on the main actor.
- `nonisolated(unsafe)` and `try!`: constant regexes only. No `as!`. No force unwraps found in my folders.
- Continuations (StreamCache, YouTube stream waiters, RangeTransfer, LiveQuery): each resumes once, including cancel before registration.
- KVO and notification callbacks hop to the main actor or use the main queue.
- Audio tap: no locks that wait on the real-time thread; retain and release are paired.
- Index use on `order` is guarded or follows a non-empty check.
- Build warnings: ServiceWiring.swift:157 (closure not marked @Sendable), LibraryRepository.swift:934 (value array captured), DownloadManager.swift:884 (useless `await`). No bug from any of them.
- Per tick: 4 Hz time observer updates the position only; Now Playing is written on changes; the queue position is saved every 10 s off the main thread; UserDefaults is written per tick only for long tracks (A1-04). Queue of 400+: availability checks are dictionary lookups. Backup capture still reads all chat files on the main actor after UserDefaults changes.
- Fine: shuffle on/off mid-song; repeat one and AutoMix; sleep timer and AutoMix; removing or moving the preloaded next song; the same song twice in the queue; account switch while playing; ReplayGain and equalizer after the deck switch (the equalizer's local-files-only limit is stated in the app).
- Scrobble thresholds: half of a track of 30 s or more, or 240 s. Songs under 30 s are never counted (the usual rule). See A1-22.

## Older notes (my area, spot checks)

Fixed:
- Failed queue entries never retried → cleared on Play and on direct selection (PlayerEngine.swift:559, PlayerEngine+Playback.swift:200).
- `next()` erased the long-track position → no longer zeroes the time first (PlayerEngine.swift:644).
- Server queue offer wrong with YouTube songs → same filter on both sides (PlayerEngine+Persistence.swift:159-165).
- One bad pending scrobble blocked all → code 70 rows are dropped (Scrobbler.swift:78-80). Other permanent error codes would still block.
- New audio device forced playback during a call → guarded by `playbackAllowed` (PlayerEngine+Playback.swift:697-699).
- Sleep timer "end of song" with repeat one → keeps the song.
- Removing an account left its downloads → `downloads.purge` (AppModel.swift:409).
- One bad download receipt blocked everything → dropped and logged (TransferReceipt.swift:68-75).
- No free-space check → capacity is read (DownloadManager.swift:952) and storage errors are permanent.
- Opus downloads always failed → unplayable formats are transcoded (DownloadManager.swift:316-318, 935).
- Downloads not restarted when the server returned → AppModel.swift:47, :271.
- Lock screen "Next" stale after network or settings change → `remote?.refresh()` in those handlers.
- Wi-Fi to Wi-Fi change not seen → the signature includes interfaces and gateways (NetworkMonitor.swift:202-207).

More, fixed:
- AutoMix hand-off over a running tail, and a session stuck with no timebase (PlayerEngine+AutoMix.swift:455, :514).
- Station refill cleared a newer task; empty mini player after restore; no feedback on cold-launch Play; background task ended twice.
- LiveQuery stale value; SyncStatus written by the old account; playlist add reported as failed; playlist remove with stale indexes; account switch half state; top songs never retried; forced sync flag lost.
- Downloads on hotspot or Low Data Mode (DownloadManager.swift:686-687); removed songs re-downloaded by auto-download (opt-out list).
- depp-research: account-owned downloads and cache, queue restore integrity, delayed server queue (LD-01/02, F1, F2).

Still there:
- "AutoMix pauses on AirPlay" uses a video flag, so audio AirPlay is probably not caught (needs a device).
- Lock-screen seek hold uses exact seeks every 350 ms; Now Playing default rate is always 1.0. Small.
- The saved queue keeps old star and rating values until the queue changes. Small.
- Background download events: the system completion handler is called before the finished files are processed (DownloadSessionDelegate.swift:111-113). Receipts protect the data.
- depp-research LP-01 (shuffle off restores the old order) is a product choice. Server and Duet items there were not rechecked.
- Backup for a second account overwrites settings, and apply deletes keys (A1-02, A1-03).
- Download resume data is not used, so a failed large download starts again from zero. This is a missing improvement, not counted as a bug.

## Seen in other areas
- Security: one low item about defaults shipped in the app sources. Details in the private file.
- Server agent: navidrome.db has 2 "missing" media files, one of them the lead's test song (see A1-05).
- Artwork agent: the app asks for animated artwork of `yt:` album ids and gets 404. Harmless, but wasted requests.
- Server agent: navidrome answered 429 to some getCoverArt requests from a client that is not the app.

## Checked and fine
- `next()` during an AutoMix blend or before it; hand-off and tail restore volume and rate.
- Queue edits keep the current index right; duplicate entry ids are prevented.
- StreamCache: token and generation guards, status and type checks before a file is kept.
- Download receipts and reattach after relaunch; account-switch guards.
- Watchdog backoff is bounded; station refill is cancelled on change.
- SubsonicClient retries only safe calls and uses POST for large ones.
- YouTube stream and range-transfer continuations resume once; the resource loader has a generation guard; temp files are cleaned.
- Server: cached audio is published atomically; playlist rewrite is atomic with an owner check; song delete is a reversible move with an admin check.
- Playback probes in scripts/tests cut real source files into stubs, so they test shipped code. Latest run on main passed. The two Swift smoke files are not run by any workflow.

## Cross-check of agent 2

Checked at the end of round 2: agent-2.md (217 lines) had no Critical or High bugs, only Medium and Low. There was nothing to try to disprove. Its Medium and Low bugs were not re-checked.
