# Orfeo audit report (2026-12-25)

Audited code: main at `031c65e`, plus the live server. Four agents read the code, two rounds each; every Critical and High
bug was checked again by the lead. This repository is public, so security items are only named here; their details are in a
private file on the owner's PC.

## 1. In simple words

**How healthy is Orfeo?** Good. The app builds, its tests pass, playback, downloads, sync and the artwork factory work, and the
server is stable (no crashes since Dec 20). Nothing loses data in normal daily use. The weak spots are the edges: bad network,
two devices, two accounts, and Knight's tools, which sometimes say "done" when it is not.

**108 bugs:** 0 Critical, 8 High, 51 Medium, 49 Low. 102 are confirmed, 6 suspected.
Most are small fixes.

### The 20 worst problems
1. Knight can download a different song and save it under the name you asked for (A3-02).
2. After a call or Siri, Play can stay dead until you close the app (A1-01).
3. Your music and playlists existed only on the server's disk (A3-01). **Solved during the audit:** nightly copy to the private vault.
4. "Add to Navidrome" does not use the YouTube cookies you uploaded, so it can fail (A3-05).
5. Adding a song to a playlist made in the app creates a second playlist with the same name (A3-09).
6. With two devices, one can delete the other's Knight chats (A1-03).
7. With two server accounts, one account's backup can replace the settings and chats of the other (A1-02).
8. A security item about Knight on the server (A3-S1). The owner knows it and accepts it.
9. On bad network a YouTube song gives up and skips instead of waiting (A1-18).
10. The moving background redraws the screen 30 times a second on every page (A2-32).
11. Downloads redraw whole screens many times a second (A2-02).
12. A network drop marks Knight's answer as failed although it is still working (A3-07).
13. A failed step can show a green check (A3-04).
14. Knight miscounts and misnames songs in your library (A3-03).
15. Knight says you do not have a song that you have, for about 8% of your titles (A3-08).
16. Weekly, monthly and yearly Replay are always empty (A1-19).
17. New animated art does not show on a phone that already has a clip (A4-02).
18. Studio's "Sync Playlists & Plays" deletes and replaces playlists without asking (A3-10).
19. Widget and Siri "Play" do nothing, or start random songs, when the app was closed (A2-03).
20. Leaving the car keeps the music playing on the phone speaker (A1-07).

### What causes most of the lag
Nothing could be measured on a real iPhone, so this is from reading the code:
1. **The moving background** (A2-32): constant drawing on almost every screen while music plays.
2. **Downloads** (A2-02): up to 64 updates a second, and each redraws album pages, artist pages and the transfers sheet.
3. The full player with moving artwork plus lyrics: expected to be modest on a recent iPhone.

Database reads, images, sync and app start were checked and are not the problem at this library size.

### What causes most of the errors
YouTube refusing the server or the phone (A3-05, A1-17, A1-18), and code that treats "no answer yet" as "failed" or "done".

## 2. Root causes that explain many bugs

| Root cause | Bugs |
|---|---|
| "The network failed" is treated as "it is broken" or "there is nothing" | A1-14, A1-15, A1-17, A1-18, A3-07, A3-18, A4-07, A4-08 |
| Success is assumed, not checked | A3-02, A3-04, A3-11, A3-14, A4-04, A4-18, A4-21, A2-31 |
| Something is saved once and never checked again | A2-06, A4-02, A4-16, A4-20, A1-12, A2-11 |
| Settings, chats and secrets belong to the phone, but backups belong to an account, and nothing is merged | A1-02, A1-03, A1-04, A2-25 |
| Work that was cut off is not picked up after a restart | A1-06, A1-08, A2-03, A3-15, A3-16, A3-20, A3-21 |
| Song titles are compared too strictly or too loosely | A3-02, A3-03, A3-08, A3-12, A4-21 |
| Large observed state: one small change redraws everything | A2-02, A2-32 |
| The view is thrown away and built again, and its state with it | A2-01, A2-09 |
| Code that runs only on the server, or differs from main | A4-01, A4-05, A3-S4 |

## 3. What could not be tested, and why
- **Anything that needs a real iPhone or iPad:** heat, stutter, battery, real calls and Siri interruptions, car and headphones,
  background downloads, widgets, Live Activities, lock screen art, CarPlay in a car.
- **iPhone landscape:** the simulator never turned an iPhone, although the app allows it. The reason is not known.
- **Light appearance:** no screenshots exist; judged from code.
- **Two devices and two accounts:** proven with code and small probes, not with two real phones.
- **Studio past its login page** (the lead does not type passwords), and a real reboot of the server.
- **Wrong covers from the Apple mirror:** 20 of 55 albums were checked, 1 was wrong.
- The Claude backup of Knight in a real chat, and paid GPU machines.

## 4. Fix plan
The first plan was three agents. The owner then chose **two agents** plus a lead who reviews everything:

| | Files only this one edits | In this order |
|---|---|---|
| Agent A, the app | `Orfeo/App`, `Orfeo/Core` (not Discord), `Orfeo/UI`, `OrfeoUITests` | playback (A1-01, 18, 17, 07), backup (A1-02, 03, 04), lag (A2-32, 02), Knight's screens (A3-07, 11, 16), artwork in the app (A4-02, 07, 08, 21), then the rest |
| Agent B, server and extras | `server`, `project.yml`, workflows, CarPlay, Intents, widgets, Streamora, Duet, Discord | Knight's tools (A3-02, 05, 09, 08, 03, 04), security items, artwork factory (A4-17, 09, 01, 18, 21), Studio (A3-10, 06, 14, 15), CarPlay and widgets, then the rest |
| Lead | everything, after them | review, one full test, merge, server deploy, covers made again, release v3 |

## 5. Every bug
Severity is the final one after the cross-checks. Where an entry says something else about its rank, this list wins.

### Critical (0)

None.

### High (8)

#### A1-01 · Play button stays dead after an interruption that never sends "ended"
- Area: Playback and data · Severity: High · Status: CONFIRMED (code path; how often iOS skips "ended" is not measured)
- You would notice: after a call, Siri or another app takes audio, Play does nothing. Tapping another song does not start it either. Only closing the app helps.
- Cause: `isInterrupted` is set at Core/Playback/PlayerEngine+Playback.swift:669 and cleared only at :679 (the "ended" handler). `playbackAllowed` requires `!isInterrupted` (PlayerEngine.swift:231-233). `beginPlayback` (PlayerEngine.swift:237-245) resets `interruptionPreventsResume` but not `isInterrupted`.
- Evidence: `resume()` (PlayerEngine.swift:552) calls `beginPlayback()` then `guard playbackAllowed ... else { return }`. Apple does not promise that every interruption "began" gets an "ended".
- Probe (real `playbackAllowed`, `beginPlayback` and interruption handlers): after "began" with no "ended", three Play taps all give `playbackAllowed = false, isInterrupted = true`.
- Fix idea: clear `isInterrupted` on an explicit user Play or song tap.
- Size: small

#### A1-02 · With two server accounts, one account's backup overwrites settings and deletes Knight chats
- Area: Playback and data · Severity: High · Status: CONFIRMED (code path; needs a second account)
- You would notice: you add or switch to a second server. Your settings change and your Knight chats disappear. After switching back, the first account's backup is replaced too, so they are gone for good.
- Cause: settings, secrets and chat files are global for the device, but backups are per account. BackupSnapshot.swift:31-47 captures the global state. AccountBackupService.swift:156-162 applies the backup of a never-synced account without asking. BackupSnapshot.swift:52-74 removes keys and secrets, and :95-109 deletes chat files that are not in that backup. AccountBackupService.swift:168-172 then uploads the current global state to whichever account is active when it differs. Sign-in path: AppModel.swift:364-366.
- Evidence: `for file in existing where ... conversations[file.lastPathComponent] == nil { try fm.removeItem(at: file) }`.
- Also: a security weakness in the same area. Medium. Details in the private file.
- Fix idea: apply and upload only for one "primary" account, or keep settings and chats per account. Never delete local chats without a merge.
- Size: medium

#### A1-03 · Backup between two devices has no merge and can delete chats on both
- Area: Playback and data · Severity: High · Status: CONFIRMED (code path; needs two devices, for example iPhone and iPad)
- You would notice: a chat made on the iPad disappears after the iPhone syncs.
- Cause: AccountBackupService.swift:156-172. If both sides changed, the device keeps its own copy and uploads it over the server copy. The other device then has no unsynced change, so it applies that copy. BackupSnapshot.swift:101-103 deletes its chats that are missing from it.
- Evidence: log text in the code: "server and device both changed; keeping this device's settings". No per-chat or per-key merge exists.
- Probe (real `performSync` and `writeConversations`, two simulated devices): before, iPad has [first, made-on-ipad]. After the iPhone and then the iPad sync, both have [first, made-on-iphone]. The iPad chat is deleted.
- Fix idea: merge chats by file (newest wins, deletions recorded), and merge settings per key.
- Size: medium

#### A3-01 · Music, playlists and all server data exist only on the server's disk
- Area: Knight and server · Severity: High · Status: CONFIRMED (corrected in round 2; was Critical)
- You would notice: nothing, until the VM or its disk is lost. Then music, playlists, plays, ratings, Knight's memory, Studio data and config are gone.
- Cause: the nightly restic backup (`server/cloud/ops/orfeo-backup`) writes to `/var/backups/orfeo/repo` on the same disk. Studio vault backups are local too.
- Evidence: there is one off-machine copy: `~/orfeo-vault` on the server, a git repo pushed to a private GitHub repo. It holds the published animated covers and `iphone-recovery` (old iPhone data, including its playlists). It does **not** hold audio files, the Navidrome database (current playlists, plays, ratings), the brain or artwork databases, or config. It was pushed by hand (last commit Dec 23 17:22); no cron or timer updates it, so newer covers are missing. No sign that a restic restore was ever tried.
- Why High and not Critical: nothing loses data by itself, and the costly artwork has a copy. A disk or VM loss still loses the library and playlists.
- Fix idea: copy the restic repo to other storage, keep its key off the server, run one test restore, and schedule the vault push.
- Size: medium

#### A3-02 · A song that does not exist downloads some other audio under that name
- Area: Knight and server · Severity: High · Status: CONFIRMED
- You would notice: you ask for a song with a wrong title and get an unrelated track (or a 10 hour video) labelled with your title, and Knight may say it was added.
- Cause: `server/orfeo-brain/tools/music_ops.py:536-542` takes the best of 5 YouTube results with no minimum score and no check that the title matches; `ytsearch1:` is the fallback. No maximum duration.
- Evidence: chat "Green Submarine Accountant by Kevin MacLeod": `music.add` returned `ok` and saved a track that was really "Russian Dance". Knight noticed only because it checked by itself. Chat "Purple Tractor Lullaby": every candidate scored 0, the first was a 9 hour video, the download hit the 180 s timeout.
- Fix idea: require the title (or most of its words) in the candidate, cap the duration, otherwise answer "not found".
- Size: small

#### A3-05 · "Add to Navidrome" runs without the YouTube cookies
- Area: Knight and server · Severity: High · Status: CONFIRMED
- You would notice: "Add to Navidrome" fails with a YouTube sign-in message, even after you upload cookies in Studio.
- Cause: `server/automix/automix/youtube.py:251` calls `_run`, which passes no cookies and no token provider (`youtube.py:104-118`). Only `_studio_audio` (`youtube.py:136-156`) uses them.
- Evidence: the only import in the container log (Dec 22, `eCi7PCbu5rg`) failed with yt-dlp's "use --cookies" bot check.
- Fix idea: send admin imports through the same cookie and provider arguments, with a 600 s timeout.
- Size: small

#### A3-09 · "Add to playlist" on a playlist made in the app creates a second playlist
- Area: Knight and server · Severity: High · Status: CONFIRMED (code and database)
- You would notice: two playlists with the same name, the new one holding only the new song. Knight says it added it.
- Cause: `server/orfeo-brain/tools/music_ops.py:644-688` only reads `<name>.m3u8`. Playlists made through the app have no file (all 11 playlists have an empty path), so a new file with just the new track is written and Navidrome imports it as another playlist. `music.add --playlist` also returns early for a duplicate (`music_ops.py:718`) and does not touch the playlist.
- Evidence: `select path from playlist` is empty for every playlist. Adding to a playlist Knight itself made did work.
- Fix idea: use the Subsonic playlist API, or refuse when a same-name playlist exists without a file.
- Size: medium

#### A3-S1 · Security: Knight
- Area: Knight and server · Severity: High · Status: CONFIRMED
- Details in the private file.

### Medium (51)

#### A1-04 · Playing a long track uploads the whole backup every few seconds
- Area: Playback and data · Severity: Medium · Status: CONFIRMED (code path)
- You would notice: battery and data use while a track of 15 minutes or more plays. Sometimes the toast "Settings changed on two devices". It makes A1-03 much more likely.
- Cause: the position is saved every 10 s (PlayerEngine+Playback.swift:749) → PlayerEngine+Persistence.swift:51 → LongTrackPositions.swift:40-67 writes UserDefaults key `km.longTrackPositions`. The comment at the top of that file treats it as local, but BackupSnapshot.swift:11-19 excludes only prefix `KM` (case sensitive), so `km.` is synced. UserDefaults change → 4 s debounce → fingerprint differs → getPlaylists + updatePlaylist.
- Evidence: the live library has 11 songs longer than 30 minutes, so this path is used.
- Fix idea: add `km.longTrackPositions` to `excludedPrefixes`.
- Size: small

#### A1-05 · Deleted songs will stay in the app once more than 2% of files are "missing" on the server
- Area: Playback and data · Severity: Medium · Status: CONFIRMED (code and server data; threshold not reached yet)
- You would notice: songs you removed from the server stay in the library and fail when played.
- Cause: SyncEngine.swift:151-189 computes `expectedSongs` from the albums' `songCount`. Navidrome counts missing files in it, but search3 does not return them. `guardSweep` (SyncEngine.swift:286-291) then needs 98%, or it skips the song delete.
- Evidence: navidrome.db at first check: 424 present, 2 missing; at round 2: 425 present, 2 missing. One of the 2 is the lead's removed test song, so your real number is 1. `album.song_count` equals present + missing on the affected album (3 = 2 + 1). Navidrome keeps missing rows by default, so the number only grows. With about 425 present files, 8 missing still passes and 9 does not.
- Fix idea: take the expected total from a source that ignores missing files, or allow the sweep when two full passes return the same id set.
- Size: small

#### A1-06 · A sync that fails halfway leaves albums empty and playlists out of date
- Area: Playback and data · Severity: Medium · Status: CONFIRMED (code path)
- You would notice: a new album shows no songs (up to a day). A playlist that was only reordered or had songs swapped stays old until its next edit.
- Cause: the "what changed" marker is saved before the content. Albums: SyncEngine.swift:215-217 writes album rows, songs are fetched later at :245. Playlists: SyncEngine.swift:385 writes playlist rows, entries are fetched afterwards, and the stale test compares only `changed`, `songCount` and the entry count.
- Evidence: after a failed `getAlbum` / `getPlaylist` (network drop, app suspended), the next pass sees the stored row equal to the server and fetches nothing. Albums heal at the daily full pass (:80-81). Playlists have no forced refetch, and opening a playlist does not call `refreshPlaylist`.
- Fix idea: write the album or playlist row in the same transaction as its songs.
- Size: small

#### A1-07 · Unplugging CarPlay, USB audio, AirPlay or HDMI keeps playing on the phone speaker
- Area: Playback and data · Severity: Medium · Status: CONFIRMED (code path; may be on purpose)
- You would notice: you leave the car and the music continues out loud.
- Cause: AudioSessionController counts only headphones and Bluetooth ports as "headphones" (the routeChange observer, :44-46). PlayerEngine+Playback.swift:688-696 calls `resume()` for every other lost route.
- Evidence: `if !headphones || self.settings.keepPlayingOnHeadphoneDisconnect { if self.playbackAllowed { self.resume() } }`. The setting (default off) only protects headphones.
- Fix idea: pause on any lost external route (car audio, USB, AirPlay, HDMI too).
- Size: small

#### A1-17 · A refused YouTube HLS stream never tries the backup audio server
- Area: Playback and data · Severity: Medium · Status: CONFIRMED (probe; how often YouTube refuses HLS after the redirect is not measured)
- You would notice: a song that YouTube refuses fails three times and is skipped, although your server could have played it.
- Cause: after the redirect AVPlayer loads HLS itself, so a 403/410 arrives as an item failure. `recoverFailure` asks for the server only when `rung >= 3` (PlaybackWatchdog.swift:296). `rung` rises only in the stall ladder, so on a direct failure it stays 0. The limit of 2 attempts (:286-292) is then reached. `resolveStream` uses the server only if all player clients fail, and for HLS it checks only the master playlist (YouTubeHLS.swift:25-32), so it "succeeds" again. config/youtube.json has one player client.
- Evidence (probe): refused HLS, "failures = 3, reload fallback flags = [false, false]", then skipped.
- Note: if a small direct file exists (20 MB or less), the second retry tries it (YouTubeMusic.swift:776-785). If the failure is a silent stall instead, the 20 s step does use the server.
- Fix idea: on the last attempt after an expired or refused link, force `fallback: true`.
- Size: small

#### A1-18 · A short bad-network moment makes a YouTube song give up (skip or stop)
- Area: Playback and data · Severity: Medium · Status: CONFIRMED (probe; needs a connection that is up but not answering, on a device)
- You would notice: on weak signal the song stalls, then jumps to the next one, or stops with "Tap Retry". The buffered audio is thrown away. It does not resume when the signal returns.
- Cause: PlaybackWatchdog.swift:275-277 reloads after 8 s of stall, building a new item (the old buffer is dropped). For YouTube this counts as an attempt (:314) and the limit is 2 (:25, :289, :310). Network failures use the same limit, then PlayerEngine+Playback.swift:968-988 skips to the next song, or parks a tapped song with `userWantsPlaying = false` (:953-954), so nothing resumes by itself. The next songs meet the same network (up to 5 in a row).
- Evidence (probe, real watchdog): "first reload after 8.0 s of stall", then "gave up after 2 failed loads": auto-advanced song → skipped to the next; tapped song → parked, `userWantsPlaying = false`.
- Also: when the phone reports no network at all, the item is kept, but after 45 s of stall (:268-271) it is skipped or parked the same way. A library song in that state waits and retries by itself (`waitForPlayableSource`); a tapped YouTube song does not.
- Fix idea: treat network errors as "wait", not as a bad song. Do not reload while the current item still has a buffer and the network is failing. Resume when the path returns.
- Size: medium

#### A1-19 · Weekly, monthly and yearly Replay, and "Download Most Played", are always empty
- Area: Playback and data · Severity: Medium · Status: CONFIRMED (no caller in the whole repo)
- You would notice: Replay for this week, month or year says there is no listening history. "Download Most Played" says "No library plays in the last seven days". "On This Day" shows only albums added on this date.
- Cause: `LibraryRepository.markPlayed` (LibraryRepository.swift:412-427) is the only writer of the `playEvent` table. Nothing calls it. Readers: ReplayStats.swift:124-160, LibraryRepository+Discover.swift:131-150, UI/Library/DownloadMostPlayedButton.swift:28-36. It also means `playCount` and `played` are not updated locally.
- Evidence: a search for `markPlayed` and `playEvent` finds only the definition and the readers. All-time Replay still works because it uses the server's counts.
- Fix idea: call `markPlayed` when the Scrobbler submits a play.
- Size: small

#### A2-01 · Rotating a big iPhone (or resizing iPad) throws you out of the page you were on
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (code)
- You would notice: in Library > an artist or album, turn a Max iPhone sideways (or change iPad Split View). The app jumps to another tab root (the Albums grid, or the Library root). Scroll position and the open page are gone.
- Cause: Orfeo/UI/Shell/MainTabsView.swift:44-53 swaps `compactTabs` and `regularTabs` (two different view trees); :202-212 remaps `.library` -> `.section(.albums)` and `.section` -> `.library`. Each section has its own navigation path, nothing is moved across. project.yml:116-119 allows iPhone landscape and no code locks it (only the Streamora player sets its own mask, which also allows it).
- Evidence: `if ui.selectedTab == .library { ui.selectedTab = .section(.albums) }`.
- Round 2: CI never rotated an iPhone, so the iPhone half is from code only. A minimal-app probe to explain that is noted under Coverage.
- Fix idea: carry the current path to the new tab, or keep one tree for both size classes.
- Size: medium

#### A2-02 · Downloading many songs redraws whole screens several times a second
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (redraw chain), felt lag SUSPECTED
- You would notice: during a big download, album/artist pages and the Transfers sheet may stutter and the phone may warm up.
- Cause: `DownloadManager.statuses` is one observed dictionary with every downloaded song, finished ones too (Orfeo/Core/Downloads/DownloadManager.swift:39, :178). Progress is written up to 4 times a second per download, 16 at once (:31). Any view that reads any entry redraws on every write. Readers: UI/Shell/TransfersIndicator.swift:15,48,135-136 (filter + sort of all entries each time, on every tab), UI/Detail/AlbumDetailView.swift:251,320-376 (per-song lookups in body and toolbar), UI/Detail/ArtistDetailView.swift:302 with the sort at :76 and :224 (`ISO8601Format()` inside the sort comparator).
- Evidence: 16 downloads x 4/s = up to 64 invalidations a second; each pass is O(all downloads).
- Fix idea: one observable object per song status, or a separate small "active transfers" dictionary; move the release sort out of body.
- Size: medium
- To confirm the lag: Instruments on a device during a 200-song download.

#### A2-03 · "Resume", widget Play/Pause and Next do the wrong thing when Orfeo was not running
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (code)
- You would notice: Orfeo was closed. You press Play on the widget or Control Center: nothing happens. You say "Resume Orfeo": it starts 200 random songs and your saved queue is replaced.
- Cause: the saved queue is restored later, in a task (Orfeo/Core/Playback/PlayerEngine.swift:288-306). The intents do not wait for it. Orfeo/Intents/PlayIntents.swift:209 (`if app.player.order.isEmpty` -> random shuffle); Orfeo/Intents/AppPlaybackHandler.swift:37-53 (`togglePlayPause` on an empty queue; `resume()` returns at once, Orfeo/Core/Playback/PlayerEngine.swift:552-553). `prepareAppForPlayback` waits only for session and database (PlayIntents.swift:35-50), which are set at once.
- Evidence: Orfeo/App/AppActionRouter.swift does wait (`await app.player.queueRestoreTask?.value`) for its own "resume", so the need is known.
- Fix idea: await `queueRestoreTask` in the intent paths too.
- Size: small

#### A2-04 · CarPlay: "Up Next" and album/artist buttons do nothing when you are a few screens deep
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (code)
- You would notice: Library > Albums > an album > tap a song. On Now Playing, "Up Next" does nothing.
- Cause: Orfeo/CarPlay/CarPlayCoordinator.swift:39 `canPush` is `templates.count < 4`; that path already has 4 (tabs, Albums, album, Now Playing). Apple allows 5. `push` only logs a warning.
- Fix idea: allow pushes from Now Playing up to 5.
- Size: small

#### A2-05 · CarPlay "Recently Played" row shows grey squares, or old albums
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (code)
- You would notice: after the list refreshes, the cover row turns into placeholders. Or it never shows the newest played album while the car stays connected.
- Cause: Orfeo/CarPlay/CarPlayListenNowTab.swift:117 drops the return value of `loadCover`; a cached cover is only returned, the callback never runs (Orfeo/CarPlay/CarPlayArtwork.swift:83-85). Also Orfeo/CarPlay/CarPlayItemFactory.swift:154 compares image rows only by the fixed userInfo and title, so a new row with other albums counts as "equal" and is not applied.
- Fix idea: use the returned image; put the album ids in the row's userInfo.
- Size: small

#### A2-06 · Library search keeps old results for 10 minutes
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (code)
- You would notice: search a song, see "No Results", add it (Knight or import), search the same words: still "No Results". Same for favorite marks in the results.
- Cause: Orfeo/UI/Search/SearchSession.swift:77-86 returns the cached snapshot for library searches too; entries live 600 s (:194). Nothing clears the cache on sync or edits. `failure` is nil, so there is no retry button.
- Fix idea: cache only YouTube results (the local search is fast).
- Size: small

#### A2-07 · The Kick Live widget can never load anything
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (workflow + repo visibility)
- You would notice: the widget always says "Offline" and "Nobody's live right now".
- Cause: .github/workflows/ios.yml:45-49 writes the Kick client id and secret only when `github.event.repository.private`; the repo is public (`gh repo view` -> PUBLIC), so both are empty. KickLiveWidget/KickAPI.swift:106 then throws `missingCredentials` every time.
- Evidence: `KICK_CLIENT_ID: ${{ github.event.repository.private && secrets.KICK_CLIENT_ID || '' }}`.
- Fix idea: get the live list through the user's own server (keeps the secret off the phone), or remove the widget.
- Size: medium

#### A2-08 · The phone never auto-locks after you leave a paused movie for Orfeo
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (code)
- You would notice: you start a movie, switch to the music side, and the screen stays on until you lock it by hand. Battery drains.
- Cause: the native movie player turns off the auto-lock (Orfeo/Streamora/VlcEngine.swift:78, StreamoraPlayerViewController.swift:131) and turns it on again only when the player is closed (VlcEngine.swift:263, StreamoraPlayerViewController.swift:289). Switching sides only hides the movie window and pauses (Orfeo/Duet/DuetCoordinator.swift:216, DuetMedia.swift:105-109). Pause inside the movie side does not release it either.
- Fix idea: enable auto-lock on pause and when the movie window is hidden; disable it again on play.
- Size: small

#### A2-09 · "Duplicate Songs" forgets which copies you chose to keep
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (code)
- You would notice: you untick a few copies, open one album from the long-press menu (or visit another tab), come back: everything is ticked again. "Remove N" then moves copies you wanted to keep.
- Cause: Orfeo/UI/Settings/DuplicateSongsView.swift:58 `.task { await load() }` runs again each time the page reappears, and :102 resets `selected` to "all but the best". The files go to .trash, so they can be moved back.
- Fix idea: preselect only on the first load; later keep the user's set.
- Size: small

#### A2-10 · CarPlay Library > "Songs" lists only favourite songs
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (code)
- You would notice: in the car, Library > Songs shows only your loved songs, or nothing if you have none.
- Cause: Orfeo/CarPlay/CarPlayLibraryTab.swift:64 (row "Songs") opens :282-284, which loads `favoriteSongs()` and titles it "Songs".
- Fix idea: load all songs (capped to CarPlay limits), or rename the row to "Favorite Songs".
- Size: small

#### A2-12 · A rejected Discord token is retried forever
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (CI probe)
- You would notice: with a wrong or expired token the badge stays "Connecting…" or times out, and the app keeps reconnecting and sending the bad token again (battery, repeated failed logins to Discord).
- Cause: Orfeo/Core/Discord/DiscordGatewayClient.swift:162-170 looks for 4004 in the NSError. The close code is only in `task.closeCode`, which is never read; :172-175 reconnects with a backoff up to 30 s.
- Evidence: probe run 51804656907, local server closing with 4004: `domain: NSPOSIXErrorDomain code: 57 ... closeCode.rawValue: 4004 ... matches app check: false`.
- Fix idea: check `task.closeCode.rawValue == 4004`.
- Size: small

#### A2-13 · Security note (build and release)
- Area: Screens and speed · Severity: Medium · Status: SUSPECTED
- Details in the private file.

#### A2-14 · The queue buttons (Shuffle, Repeat, AutoMix) break letter by letter
- Area: Screens and speed · Severity: Medium · Status: CONFIRMED (screenshots)
- You would notice: on iPad mini in portrait the three buttons read vertically ("S h uf fl e"). On iPhone "AutoMix" reads "AutoMi" with "x" below.
- Cause: Orfeo/UI/Player/QueueView.swift:170-186 puts four chips in one row and :203-224 gives the titles no `lineLimit`, `minimumScaleFactor` or fallback.
- Evidence: `ipad-mini-land-queue-rotated.png` (portrait, run 51803356869); `iphone-queue.png` (run 51122151095).
- Fix idea: show icons only when the titles do not fit (`ViewThatFits`).
- Size: small

#### A2-32 · The animated background redraws the whole screen 30 times a second, on every screen
- Area: Screens and speed · Severity: Medium · Status: SUSPECTED (the redraw is certain from code; that the user feels it is not measured)
- You would notice: less smooth taps and animations, warmth and battery drain while music plays.
- Cause: Orfeo/UI/Background/LivingBackground.swift:56 runs a 30 fps `TimelineView` (36-point mesh, plus a full-screen blended grain layer, under glass bars). It is on by default for every screen (Orfeo/Core/Customization/LivingBackgroundSettings.swift:108,121). It pauses while paused, scrolling, in Low Power Mode or behind the full player (:89-92), but not behind sheets.
- Evidence: code. No timing exists: the debug CPU sampler's lines are not in the CI logs.
- To prove: on the real phone, compare with Settings > Background off (or Low Power Mode), or profile with Instruments.
- Fix idea: a lower frame rate or a still frame outside the player; pause it under sheets.
- Size: small

#### A3-03 · Knight gives wrong answers about songs in the library
- Area: Knight and server · Severity: Medium · Status: CONFIRMED
- You would notice: wrong counts and invented song lists.
- Cause: the tools have no song search. `server/orfeo-brain/tools/orfeo_tool.py:89-96` (`library.albums`) searches album name and album artist only, returns no song titles, and is accent sensitive.
- Evidence: Arabic question "how many songs do I have by Cheb Khaled": Knight listed album names (Sahra, Kenza, Khaled, "1,2,3 Soleils") as songs. The real songs Aïcha, Didi, El Harba Wine and Abdel Kader were not named. "How many songs by Damso": answered 9, the library has 11 (two are on other artists' albums).
- Fix idea: add `library.songs <query>` (title and track artist, accent folded) and tell Knight to use it.
- Size: small

#### A3-04 · A failed step shows as succeeded when the command ran a long time
- Area: Knight and server · Severity: Medium · Status: CONFIRMED (the lead's idea is true)
- You would notice: a green check on a download that failed.
- Cause: `server/orfeo-brain/orfeo_brain/agy.py:165-171` uses `_EXIT.match`, anchored at the start. agy puts `Duration: …` first on slower commands. `tests/test_fast_tools.py:286` only tests output without that line.
- Evidence: live run `sleep 20; exit 3` returned `"status": "completed", "output": "Duration: 20s\nCommand exited with code 3…"`. A real `music.add` that failed after 3 minutes was also `completed` (`Duration: 3m3s … code 1`). A quick failure was correctly `failed`.
- Fix idea: allow an optional `Duration:` line before the exit line; add that case to the test.
- Size: small

#### A3-06 · Studio file upload always fails
- Area: Knight and server · Severity: Medium · Status: CONFIRMED (mechanism reproduced; no upload was ever tried)
- You would notice: every upload in Studio gives an error, and the file stays in the data folder, filling the disk.
- Cause: `server/cloud/dashboard/backend/app/importer.py:230-254` writes a temp file under `/data/dashboard` then `os.replace` into `/music`. These are two separate bind mounts, so Linux raises "Invalid cross-device link".
- Evidence: both are separate mount points inside the running container. The same rename across two bind mounts of one disk, in a throwaway mount namespace, gave `Errno 18`.
- Fix idea: `shutil.move`, or write the temp file next to the target. Also refuse to overwrite an existing file (today's code would silently replace it).
- Size: small

#### A3-07 · One network drop marks Knight's answer as failed, although the server goes on
- Area: Knight and server · Severity: Medium · Status: CONFIRMED (code)
- You would notice: switching Wi-Fi/5G during a long add shows "Error". Songs still get added. Asking again can add twice. The "added songs" card never appears.
- Cause: `Orfeo/Core/Hermes/HermesService.swift:386-398` calls `markFailed` on any stream error in the foreground. No run status check, no reconnect. `HermesClient.swift:43,52` also limits a stream to 900 s while the server allows 1200 s.
- Evidence: `recoverPass` only looks at messages still "running" (`HermesService.swift:553-554`), so this message is never looked at again.
- Fix idea: on stream error keep "running" and use the existing recovery (status, then re-attach to events).
- Size: small

#### A3-08 · Duplicate check misses songs whose title has a prefix or suffix
- Area: Knight and server · Severity: Medium · Status: CONFIRMED
- You would notice: Knight says you do not have a song you have, and offers to add it again.
- Cause: `server/orfeo-brain/tools/music_ops.py:194-245` needs the whole normalized title to be equal for database rows. Titles like "Λ. Lové" or "Dreams - 2004 Remaster" never match. The disk check only looks one folder deep, so `Artist/Album/…` files are not seen.
- Evidence: French chat: "Lové de Damso n'est pas encore dans ta bibliothèque". It is there as "Λ. Lové". Round 2 chat: "No, \"Dreams\" by Fleetwood Mac isn't in your library. Want me to add it?" It is there as "Dreams - 2004 Remaster". The same check is false for "Macarena" (stored "Θ. Macarena").
- Fix idea: strip leading track labels and " - … Remaster" suffixes before comparing.
- Size: small

#### A3-10 · Studio "Sync Playlists & Plays" deletes and replaces your playlists, with no confirmation
- Area: Knight and server · Severity: Medium · Status: CONFIRMED (code)
- You would notice: songs you added to a restored playlist disappear after pressing the button again.
- Cause: `server/cloud/dashboard/backend/app/recovery.py:448-457` deletes any playlist with the same name and recreates it from the old iPhone database. `frontend/src/views/RecoveryView.tsx:76,132` has no confirm step. A failure between delete and create loses the playlist.
- Evidence: code path. A pre-restore vault backup exists, so recovery is manual.
- Fix idea: skip existing playlists (or only append missing songs) and ask first.
- Size: small

#### A3-11 · A cut stream is shown as a finished answer
- Area: Knight and server · Severity: Medium · Status: CONFIRMED (code)
- You would notice: half an answer, or an empty one, marked done with green checks (for example after a brain restart).
- Cause: `Orfeo/Core/Hermes/HermesClient.swift:219` and `325-327`: `[DONE]` or end of stream without `run.completed` yields `.completed`. After a restart the server replays no events, only `[DONE]`. The `run.cancelled` event (seen in brain.db) is not handled either, so a run stopped elsewhere is saved as "completed".
- Evidence: code path.
- Fix idea: without a terminal event, ask for the run status instead of assuming success.
- Size: small

#### A3-12 · Duplicate check also refuses songs you do not have
- Area: Knight and server · Severity: Medium · Status: CONFIRMED
- You would notice: "already in your library" for a different song or a different version.
- Cause: `music_ops.py:96-99` removes everything in brackets, so "(Part 2)" or "(Acoustic)" equals the original. `music_ops.py:207-208` matches the title as any part of a file name.
- Evidence: on the server, "Monkeys Spinning Monkeys (Part 2)" and "(Acoustic)" matched the original; the titles "Spinning" and "Monkeys" matched that file too.
- Fix idea: compare the whole title; keep "part N" and "acoustic" as version words.
- Size: small

#### A3-13 · Adding a song to an existing album replaces its cover
- Area: Knight and server · Severity: Medium · Status: CONFIRMED (code)
- You would notice: an album cover you had changes after Knight adds one track to it.
- Cause: `music_ops.py:795` moves the fetched art over `cover.jpg` without checking it exists. `music_ops.py:399` also falls back to the first iTunes result even if unrelated.
- Evidence: code path.
- Fix idea: write the cover only when the folder has none.
- Size: small

#### A3-14 · Studio backup can say OK while a database is missing from it
- Area: Knight and server · Severity: Medium · Status: CONFIRMED (code)
- You would notice: only at restore time.
- Cause: `backups.py` `create_backup` (from line 161) ignores a failed database copy, and `_daily_scheduler` (line 257) swallows every error. The 14-file limit counts manual and pre-restore backups too, so they push out nightly ones.
- Evidence: code path. The archives on the server were not opened.
- Fix idea: fail the backup when a database copy fails and show the last error.
- Size: small

#### A3-15 · Studio import jobs stay stuck after a restart
- Area: Knight and server · Severity: Medium · Status: CONFIRMED (code)
- You would notice: an import shows "running" for ever, or "queued" until you start another one.
- Cause: `importer.py:31-66` starts the worker only on enqueue or retry. `main.py:15-19` resumes recovery only, not the import queue.
- Evidence: code path (the queue is empty today).
- Fix idea: on startup set "running" back to "pending" and start the worker.
- Size: small

#### A3-16 · "Importing…" spins for ever after the app restarts
- Area: Knight and server · Severity: Medium · Status: CONFIRMED (code)
- You would notice: an added-song card that never ends and has no "Check again" button.
- Cause: `Orfeo/UI/Knight/KnightChatView.swift:470` shows "Check again" only when `importStatus` says "Not found yet". That value is kept in memory only; otherwise line 503 shows the spinner.
- Also: an unfinished watch is not resumed when the app is relaunched. `ArrivalWatcher.shared` (which registers the resume) is only created by the next add (`ArrivalWatcher.swift:30-36`, `HermesService.swift:660`), and only on foreground. `tasks/k1-import.md:20-21` asks for this.
- Evidence: code path.
- Fix idea: show "Check again" when no watcher is running; call `resumePendingWatches()` at launch.
- Size: small

#### A3-17 · Knight lists deleted songs as part of the library
- Area: Knight and server · Severity: Medium · Status: CONFIRMED (raised in round 2)
- You would notice: "what did I add?" and "newest albums" name albums you removed; totals are too high.
- Cause: `server/orfeo-brain/tools/orfeo_tool.py:64-96` reads the `album` table (`library.stats`, `library.recent`, `library.albums`) without checking that any file is left.
- Evidence: round 2 chat "which albums did I add in the last 2 days" answered "5 singles"; 4 of them had already been removed (my test files and the lead's).
- Fix idea: only albums with at least one non-missing track.
- Size: small

#### A3-20 · After a timeout, the whole request runs a second time
- Area: Knight and server · Severity: Medium · Status: CONFIRMED (round 2, local test with a fake driver)
- You would notice: songs or commands done twice, and a wait of up to twice the time limit.
- Cause: `server/orfeo-brain/orfeo_brain/runs.py:215-224` reruns as a new conversation when the failed turn had no text and no result, even if tools already ran.
- Evidence: fake driver that starts `music.add` then times out: called twice (`'conv-1'`, then `None`), two `tool.started` events, run failed.
- Fix idea: do not retry if any tool started, or on a timeout.
- Size: small

#### A3-S2 · Security: Knight
- Area: Knight and server · Severity: Medium · Status: CONFIRMED
- Details in the private file.

#### A3-S3 · Security: Knight server HTTP
- Area: Knight and server · Severity: Medium · Status: CONFIRMED
- Details in the private file.

#### A3-S5 · Security: Studio server containers
- Area: Knight and server · Severity: Medium · Status: CONFIRMED
- Details in the private file.

#### A4-01 · Env variables from compose beat settings saved in Studio after a restart
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED (round 2: planning today is NOT a bug, it was switched back on 2026-12-23)
- You would notice: you turn off auto-scan (or change the renderer, critic, battery pause) in Studio, and the next deploy or container restart silently turns it back. For auto-scan that spends AI quota you meant to keep.
- Cause: `server/orfeo-artwork/src/config.mjs` `config = { ...DEFAULTS, ...readFile(), ...fromEnv() }`; the server compose sets AUTOSCAN=true, RENDERER, COLAB_AUTO, CRITIC, PAUSE_ON_BATTERY. `updateConfig` only writes config.json.
- Evidence: code path. `nightPause` is not set by env, so a night-pause window survives a restart (the workaround, and why this is not High).
- Fix idea: saved settings win over compose defaults, or remove those variables from compose.
- Size: small

#### A4-02 · The app never picks up new art for an album it already has a clip for
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED (code; lowered in round 2: "Check for New Art", clearing the artwork cache in Storage, or an iOS cache purge refresh it)
- You would notice: after "Make New Art", "Redo" or "Use" on a Knight card, or a server re-render, the old clip keeps playing until you press "Check for New Art" or clear the cache. The settings screen says "It shows the next time this album plays", which is not true.
- Cause: `Orfeo/Core/Artwork/AnimatedArtworkStore.swift:82` returns the cached file before any check; no version, ETag or age is kept. `UI/Settings/AnimatedArtworkSettingsView.swift:97-107` (redo) and `UI/Knight/KnightArtworkCard.swift:153-178` (use, redo) never call `artwork.forget`. Only the "Check for New Art" button does (`AnimatedArtworkSettingsView.swift:113`).
- Evidence: the only callers of `forget` are that button. The factory sends `ETag` and `max-age=300`, the app never asks again. 81 albums were re-rendered as v2 on 2026-12-23; a device that already had v1 still shows v1.
- Fix idea: keep the published job/version in index.json and re-check it (cheap GET of the album) once a day and after redo/use.
- Size: medium

#### A4-03 · The tall stage picture and video layers can never be made on the server
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED (lowered in round 2: the job still publishes a usable, cropped tall clip)
- You would notice: every tall (full-screen / lock screen) clip is an extension or crop of the square, not its own composition. Plans that ask for video fall back to code.
- Cause: `src/pipeline.mjs:220-221` adds `STAGE_LAYER` (provider `aistudio-image`) unless `tallStage` is false. These providers start `kapi` at a laptop path that does not exist in the container (`src/config.mjs` `kapi`).
- Evidence: queue.db events: "tall stage plate failed, the tall output will be a crop" 408 times over 310 jobs, 2026-12-20 to 2026-12-25 (today included). "spawn .../kapi ENOENT" on image and video providers.
- Fix idea: set `ORFEO_ARTWORK_TALL_STAGE=false` or give the container a working image provider; do not list providers whose binary is missing.
- Size: small (to stop the failures), large (to make real tall art)

#### A4-04 · A small but valid clip is rejected, and the retries only re-read the same file
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED (job 327)
- You would notice: a simple or dark cover never gets its new art; the job ends "failed".
- Cause: `src/pipeline.mjs:321-322` treats square.mp4/tall.mp4 under 50,000 bytes (poster under 10,000) as missing. A retry resumes at `review` (`src/pipeline.mjs:155-156`), so nothing is rendered again.
- Evidence: job 327 (an album whose cover image is plain black) failed 3 times (2026-12-23 16:46-17:22) with "square.mp4 is missing or too small"; `v2/square.mp4` exists and is 49,269 bytes.
- Fix idea: check with ffprobe (streams, frames, duration), not size.
- Size: small

#### A4-05 · Two covers still serve the broken light sweep; the server lacks main's `iterRect`
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED
- You would notice: Damaged Thoughts (job 3) and Freestyle#2 (job 67) flash once per loop.
- Cause: main had lost the seamless lightSweep line (it existed only in the server's uncommitted `render/scene.html`) until this audit; the lead is putting it into main. These two jobs were rendered before 2026-12-23 and were not re-rendered.
- Evidence: mean band strength, first vs last frame: old main 0.167 → 0.000 (square) and 0.340 → 0.033 (tall); server line 0.000 → 0.000.
- Also: the server still lacks `iterRect` (in main). No task in the live queue uses `const [x,y,w,h] = h.rect()`, so 0 jobs hit; such a layer would fail until main is deployed.
- Fix idea: deploy main, re-render the 2 albums.
- Size: small

#### A4-06 · 47 published covers are the built-in generic template
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED
- You would notice: many albums have a plain, same-looking motion that has nothing to do with the cover. It is never made again.
- Cause: when the AI could not plan, `src/pipeline.mjs:196-210` uses `fallbackPlan` and publishes it like any other art. Quota errors now wait (`:199`), but other errors (broken CLI, code too long, "repeats another album") still fall back, and nothing marks these jobs for a later redo.
- Evidence: 47 of the albums' published jobs have a plan whose idea starts with "Fallback:" (copies from the light-sweep re-render included). Events on 2026-12-20: "Knight could not plan ... using the built-in plan" (AI limit 77 times, Claude fallback missing its config file 21 times).
- Fix idea: flag fallback jobs and re-plan them when the AI is available; show it in Studio.
- Size: medium

#### A4-07 · When the Apple art mirror is down, the app does not ask your own server at all
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED (code)
- You would notice: albums with no cached clip stay still, although your server has art for them.
- Cause: `Orfeo/Core/Artwork/AnimatedArtworkStore.swift:109-112`: a network error or 5xx from m8tec returns at once, before `OrfeoArtworkSource.fetch` (`:143`).
- Evidence: code path above. 313 of 368 checked albums have no Apple art, so the own server is the main source.
- Fix idea: on a transient m8tec result, still try the factory; just do not cache a miss.
- Size: small

#### A4-08 · A failed download is remembered as "no art" or is never retried
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED (code)
- You would notice: after a bad connection an album stays still for 6 hours, or has a square clip but never the full-screen (tall) one.
- Cause: (1) `AnimatedArtworkStore.swift:143-168`: an `OrfeoArtworkSource` `.failed` (server unreachable) falls through to the cover check, and a normal cover records a miss. (2) `OrfeoArtworkSource.swift:31-35` and `AnimatedArtworkStore.swift:120-130`: if square succeeds and tall fails, the entry is saved as found; `:82` then returns it for ever. (3) `HLSArtwork.swift:29-31`: any non-5xx error from m8tec, 429 too, counts as "no art".
- Fix idea: do not cache a miss after a `.failed`; remember that tall is missing because of an error and try it again.
- Size: small

#### A4-09 · On Windows, stopping vast/rent.py leaves the rented GPU running
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED (reproduced with the fake vast server)
- You would notice: money keeps being charged after you stopped the script (until the machine's own timer or idle exit).
- Cause: `server/orfeo-artwork/vast/rent.py` relies on a SIGTERM handler and `finally`. On Windows `send_signal(SIGTERM)` is TerminateProcess: no handler and no `finally` run. Closing the window or killing the task does the same. Ctrl+C in a console still works.
- Evidence: `python test/test_vast.py` here: `test_stopping_the_script` fails, `(1, {101: 1}) != (1, {})` (machine still rented). 7 other tests pass. Limits left: `onstart.sh` timer (up to 2 h by default) and the worker's idle exit (4 min without work).
- Fix idea: on Windows also handle SIGBREAK/console close (SetConsoleCtrlHandler), or run `rent.py stop` from a watchdog; say it in the README.
- Size: small

#### A4-16 · After an album cover is changed, new art is still made from the old cover
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED (code)
- You would notice: you fix a wrong cover, press "Make New Art", and get art of the old cover. Old art is also never remade by itself.
- Cause: `src/pipeline.mjs:180-181` copies the cover to `refs/cover.jpg` only when that file does not exist; `concept` and the render use this copy. Nothing compares it with the current cover.
- Evidence: code path above.
- Fix idea: copy again when the source cover's size or time changed (and for every new variant).
- Size: small

#### A4-17 · Laser and wave beams are thinner than one pixel on 14 published covers
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED
- You would notice: the main effect of the cover is missing. One cover (1,2,3 Soleils, job 245) is a completely still picture.
- Cause: `server/orfeo-artwork/render/scene.html:406` reads `params.width` as pixels at 1080 (default 3); `lineWidth` for waves (`:593`) too. The planner writes it as a fraction (0.008-0.028). `director/LAYERS.md` gives no unit for these two, and `src/planner.mjs` does not check it.
- Evidence: live plans of published jobs: 11 `lasers` with width 0.014-0.028 and 3 `waves` with width 0.008-0.017. Job 245: no pixel changes between frames except grain, in both sizes; seen on a contact sheet.
- Fix idea: treat width < 1 as a fraction of the frame width (or clamp to 2 px or more), say the unit in LAYERS.md, re-render the 14.
- Size: small

#### A4-18 · Nothing checks motion, loop or cover before publishing
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED
- You would notice: some covers jump when the loop restarts, or the real cover is buried under fog, shapes or glow.
- Cause: with `critic` off (live setting), `src/pipeline.mjs:318-330` only checks file size, length and a blank poster. The number checks in `src/critic.mjs` (`numberProblems`) run only inside the critic, though they cost no AI quota.
- Evidence (all 309 served covers measured): clear restart jump (last-to-first change above every normal step) in e.g. jobs 158, 160, 69, 56, 4, 217; 21 covers whose middle frame correlates below 0.6 with the real cover, e.g. 213 (cover under fog), 251 (giant digits over it), 26 (black cover turned red), 384 (artist smeared away). The six worst were checked by eye.
- Fix idea: always run `numberProblems` + seam check (no AI), and hold failures for review.
- Size: medium

#### A4-21 · Another artist's animated cover is accepted as the album's own
- Area: Animated artwork · Severity: Medium · Status: CONFIRMED (live lookup, 2026-12-25)
- You would notice: "Legends Never Die - Single" by League of Legends shows the animated cover of Juice WRLD's album "Legends Never Die". The server factory also believes Apple has art for it, so it never makes its own.
- Cause: the mirror matches loosely and replies with the `artist` and `album` it matched; both clients read only `url`/`url_tall`. App: `Orfeo/Core/Artwork/HLSArtwork.swift:35-39` (`Reply`). Server: `server/orfeo-artwork/src/m8tec.mjs:35`. The candidate "League of Legends" (split at the comma, trailing "- Single" removed) triggers it.
- Evidence: GET search artist=League of Legends, album=Legends Never Die returns artist "Juice WRLD". 1 wrong of the 20 Apple-art albums I checked; the other 19 matched. The other 35 were not checked (request budget).
- Fix idea: compare the returned artist (normalised, any shared artist name) before accepting; treat a mismatch as a miss. Clear that album's cached clip and `has_motion`.
- Size: small

### Low (49)

#### A1-08 · Saved queue is erased if the app goes to the background while it is still restoring
- Area: Playback and data · Severity: Low · Status: CONFIRMED (code path; short window at launch)
- You would notice: at the next launch the queue is empty.
- Cause: PlayerEngine+Persistence.swift:184 (`appDidEnterBackground` → `saveQueueNow`). During restore `order` is empty and `lastSavedQueueSignature` is nil, so :22-28 saves `nil` and removes the file. Restore then sets the signature from the snapshot (:70), so the file is not written again until the queue changes. The restore runs at PlayerEngine.swift:282-295. The account teardown path already guards this case; the background path does not.
- Fix idea: in `saveQueueNow`, return while the restore task is running and `order` is empty.
- Size: small

#### A1-09 · "Previous" (restart song) turns off the coming AutoMix transition
- Area: Playback and data · Severity: Low · Status: CONFIRMED (code path)
- You would notice: after restarting a song, it ends without a blend, sometimes with a gap.
- Cause: PlayerEngine.swift:656 calls `cancelMix(reprepare: false)`, then `seek(to: 0)`. `seek` only calls `prepareNext()` if `mixSession` still exists (:673-676), and it is now nil. In the preparing, ready or scheduled phases the gapless next item was already removed (PlayerEngine+AutoMix.swift:334-336), so nothing is prepared.
- Fix idea: in the restart branch of `previous()`, call `prepareNext()`.
- Size: small

#### A1-10 · "Previous" while offline can stop the current song
- Area: Playback and data · Severity: Low · Status: CONFIRMED (code path)
- You would notice: offline, you press Previous at the start of a song and no earlier song is available. Music stops.
- Cause: PlayerEngine.swift:662-665 loads backwards; when nothing is playable, `load` falls through to `stopPlayer()` (PlayerEngine+Playback.swift:208).
- Fix idea: find a playable earlier entry first; if none, restart the current song.
- Size: small

#### A1-11 · A heart or rating tapped during a sync can flip back
- Area: Playback and data · Severity: Low · Status: CONFIRMED (code path)
- You would notice: the heart on the player or lock screen reverts until the next sync.
- Cause: PlayerEngine.swift:731-748 → ServiceWiring.swift:144-148 → LibraryRepository.swift:497-504 writes the star without `beginStarMutation()`, so `syncStarred` (SyncEngine) does not see it. `setRating` (LibraryRepository.swift:507) has no guard at all.
- Fix idea: route the player's star through `setStarred`; guard ratings the same way.
- Size: small

#### A1-12 · A YouTube song you removed cannot be added to Navidrome again
- Area: Playback and data · Severity: Low · Status: CONFIRMED (code path)
- You would notice: you delete an imported song, add it again, the app says done, but nothing arrives.
- Cause: server/automix/automix/youtube.py:216-220 returns an existing job whose state is "done" without checking that the file is still there. Old jobs are only purged on a later import of another video, after 24 h.
- Fix idea: reuse a "done" job only if `job["path"]` still exists.
- Size: small

#### A1-13 · "Add to Navidrome" reports a failure while the server is still working
- Area: Playback and data · Severity: Low · Status: CONFIRMED (code path; only without Knight)
- You would notice: "The server is still downloading this song" as an error, then the song appears anyway.
- Cause: Core/YouTube/YouTubeImporter.swift:30-43 polls 120 × 2 s and returns `.failed`. The server allows 600 s (youtube.py:251). An `.unknown` result exists for this case.
- Fix idea: return `.unknown` when the job is still queued or downloading.
- Size: small

#### A1-14 · One network error means "no lyrics" until the app restarts
- Area: Playback and data · Severity: Low · Status: CONFIRMED (code path)
- You would notice: a YouTube song shows no lyrics even after the network is back.
- Cause: Core/YouTube/YouTubeLyrics.swift:11-27 caches the empty result also when the lookups failed.
- Fix idea: cache only when a lookup really answered.
- Size: small

#### A1-15 · Live radio has no stall recovery
- Area: Playback and data · Severity: Low · Status: SUSPECTED
- You would notice: the radio goes silent after a network change and stays silent.
- Cause: PlaybackWatchdog.swift:260 returns for every source that is not `.streaming`; radio is `.radio`. A real item failure is still handled, a silent stall is not.
- Would prove it: play radio on a device and switch Wi-Fi to cellular.
- Fix idea: apply the reload step to radio too.
- Size: small

#### A1-16 · A resumed background download may be rejected
- Area: Playback and data · Severity: Low · Status: SUSPECTED
- You would notice: a large download fails at the end with "Server returned status 206".
- Cause: Core/Downloads/DownloadSessionDelegate.swift:48 treats every status other than 200 as failure. iOS can continue a background download with a range request.
- Would prove it: interrupt a large background download on a device and log the final status.
- Fix idea: accept 206 when the finished file passes verification.
- Size: small

#### A1-20 · Sleep timer "End of Song" on live radio mutes it for good
- Area: Playback and data · Severity: Low · Status: CONFIRMED (code path)
- You would notice: the radio goes silent at once and never pauses.
- Cause: the menu offers "End of Song" for radio (PlayerTransportBar.swift:88, PlayerBottomBar.swift:125-128). Radio has duration 0, so `left` is 0 (SleepTimer.swift:79-80) and the fade factor becomes 0 (:84-85). A stream has no end.
- Fix idea: hide "End of Song" when duration is 0.
- Size: small

#### A1-21 · A new song radio can stop after its first song without saying why
- Area: Playback and data · Severity: Low · Status: CONFIRMED (code path)
- You would notice: you start a radio from a YouTube song, it plays that song and stops. Or you press Next quickly and the song just restarts paused.
- Cause: PlayerEngine+Station.swift:26-47 plays one song, then fetches the rest. On a YouTube failure or empty result nothing is reported (:41, `!song.isYouTube`). A new try happens only when the current song changes, which never happens with one song. `next()` before the songs arrive reaches `finishQueue()` (PlayerEngine.swift:632-634); the songs are appended afterwards.
- Fix idea: report the failure, retry once, and let Next wait for the pending refill.
- Size: small

#### A1-22 · A stream reload restarts the scrobble count
- Area: Playback and data · Severity: Low · Status: CONFIRMED (code path)
- You would notice: a play is missing from your history, or a long track is counted twice.
- Cause: every reload goes through `activate` → `scrobbler.end()` (PlayerEngine+Playback.swift:248) and `scrobbleBegun = false` (:312). `begin` then resets `played` and `submitted` (Scrobbler.swift:22-26). A song reloaded at 30% and again at 60% is never counted. A track of 8 minutes or more that reloads after being counted can be counted again.
- Fix idea: keep `played` and `submitted` when the same queue entry is reloaded.
- Size: small

#### A2-11 · The big cover in the player is blank until the moving cover draws
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (screenshots and code). Re-judged in round 2 (was Medium).
- You would notice: on an album with moving artwork the player shows only the background colour, then the video fades in. If the clip file is bad (A2-31), the picture never comes.
- Cause: when a clip exists, the still cover is removed: Orfeo/UI/Player/FullPlayerView.swift:228 (iPhone) and Orfeo/UI/Player/PlayerArtworkStage.swift:66-75 (iPad). Orfeo/UI/DesignSystem/AnimatedArtworkView.swift:94-99 keeps the video transparent until it is ready. There is no failure path.
- Why it never drew in CI: the "clip" was a web page, not a video (A2-31). It is not a simulator decoder problem.
- On a real iPhone (reasoned, not measured): with a good file, a short blank plus the 0.6 s fade each time a new album's clip starts. Not for ever. With a bad file, for ever.
- Evidence: screens artifact of run 51122151095 and run 51803356869: player, queue and lyrics show no cover; the same cover shows in the mini player. App logs: `no video track in ...-square.mp4`.
- Fix idea: always draw the still cover under the video, as `HeroArtworkView` already does.
- Size: small

#### A2-15 · Star rating in the player does not follow a rating made from the ••• menu
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: in the full player, pick "Rate > 4 stars" from the ••• menu. The stars do not change, and the menu has no checkmark, until the song changes.
- Cause: Orfeo/UI/Player/FullPlayerView.swift:120-122 sets `currentRating` only when the song id changes; Orfeo/UI/Detail/SongActionsMenu.swift:150 writes only the database. Favorite has a hook back to the player (PlayerEngine.swift:751), rating has none, so `player.currentSong.userRating` stays old (menu checkmark at SongActionsMenu.swift:153).
- Evidence: no `userRating` update anywhere in Core/Playback.
- Fix idea: add a rating-changed hook like `songStarChanged`.
- Size: small

#### A2-16 · Toasts stop working in a second iPad window
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: with two Orfeo windows on iPad, messages such as "Added to Queue" or errors from the second window may never show.
- Cause: Orfeo/UI/Shell/ToastWindow.swift:63-65 replaces `self.ui` with the new window's UIState but returns early because the toast window exists; its view still shows the first UIState. project.yml turns on multiple scenes.
- Fix idea: one toast window per scene, or one app-wide UIState.
- Size: small

#### A2-17 · Several buttons are smaller than 44 pt
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: mini player and row buttons are easy to miss.
- Cause: UI/Shell/MiniPlayerView.swift:124 (32x32), :162 (28x28); UI/DesignSystem/SongRow.swift:75 (32x40 ••• button); UI/Player/PlayerVolumeRow.swift:122 (28x32); also the 28-34 pt chips in UI/YouTube/YTDiscoverView.swift and the colour swatches in UI/Settings/Customize/CustomizeView.swift (34 pt, VoiceOver reads the hex code).
- Also from the accessibility trees (run 51803356869): the player's "Remaining Time" button is 33x14; the queue's "Reorder" is 50x16, "Clear" 33x16, "Save Queue as Playlist" 13x12.
- Fix idea: keep the icon size, add a 44x44 hit area (`frame` + `contentShape`).
- Size: small

#### A2-18 · Widgets show wrong progress
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: after you seek, the widget bar stays at the old place until the song or play state changes. The round lock screen gauge never moves. If Orfeo is killed while playing, the widget keeps saying "playing".
- Cause: Orfeo/Core/Support/WidgetBridge.swift:45 observes only song, isPlaying and duration (no seek); OrfeoWidgets/LockScreenWidgets.swift uses a fixed `elapsed / duration`; OrfeoWidgets/NowPlayingWidget.swift uses one entry with policy `.never`.
- Fix idea: update the snapshot after a seek; give the gauge a timer interval.
- Size: small

#### A2-19 · Dynamic Island never shows the recognized cover on SideStore installs
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: a music note instead of the cover in the recognition Live Activity.
- Cause: OrfeoWidgets/MusicRecognitionLiveActivity.swift:8 reads the fixed group id; the app writes the file into `OrfeoAppGroup.identifier`, which has the team suffix on SideStore (OrfeoWidgets/Shared/OrfeoAppGroup.swift, RecognitionActivityManager.swift).
- Fix idea: use `OrfeoAppGroup.identifier`.
- Size: small

#### A2-20 · "Shuffle Library" shortcut and control play only 200 songs
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: the text says it shuffles your entire library; after 200 songs it stops. If the app is not ready, the shortcut says nothing and does nothing.
- Cause: Orfeo/Intents/AppPlaybackHandler.swift:62 and PlayIntents.swift:211; failures are only logged (AppPlaybackHandler.swift shuffleLibrary / playFavorites).
- Fix idea: play the whole library shuffled; throw an error to the intent.
- Size: small

#### A2-21 · CarPlay "Up Next" list does not update
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: the list stays as it was when opened. If the queue is changed on the phone, tapping a row plays another song than the one shown.
- Cause: Orfeo/CarPlay/CarPlayNowPlaying.swift:64 builds the list once; rows capture absolute queue positions.
- Fix idea: rebuild on queue change and skip by entry id.
- Size: small

#### A2-22 · Tapping a streamer in the Kick widget just opens Orfeo
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code; relies on how iOS delivers widget links to the host app)
- You would notice: nothing opens kick.com.
- Cause: KickLiveWidget/KickLiveWidgetView.swift uses `Link`/`widgetURL` with https URLs; iOS hands them to the app, and the only handler (Orfeo/UI/DesignSystem/LibraryActivity.swift:38-40) drops every scheme but `knightmusic`.
- Fix idea: forward kick.com URLs with `openURL` in the app.
- Size: small

#### A2-23 · Server Status can show "Scanning…" forever
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: open the page while the server is scanning. The spinner stays and the scan buttons are gone, even after the scan ends (until you pull to refresh).
- Cause: Orfeo/UI/Settings/ServerStatusView.swift:183 sets `isScanning = s.scanning` but no loop polls it; only the button path (:191) polls.
- Fix idea: start the same polling when the page finds a running scan.
- Size: small

#### A2-24 · "Add All" / "Shuffle" on a long YouTube playlist is dropped if you leave the page
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: you tap Add All to Navidrome, go to another page while it is still loading the list: nothing is added and nothing says so.
- Cause: Orfeo/UI/YouTube/YTPlaylistView.swift:81 cancels the loading task in `.onDisappear`, and the action only runs after the last page (:75); the cancel path is silent.
- Fix idea: do not cancel when an action is waiting, or say it was cancelled.
- Size: small

#### A2-25 · Discord settings text says the token stays only on the phone; it is also in the server backup
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: nothing; the screen tells you something that is not true.
- Cause: Orfeo/UI/Settings/DiscordSettingsView.swift:118 says "saved exclusively to your device's encrypted Keychain". Orfeo/Core/Backup/BackupSnapshot.swift:8 puts it in the account backup (sealed), and backup is on by default (AccountBackupService.swift:59).
- Fix idea: correct the sentence.
- Size: small

#### A2-26 · In light appearance the AutoMix preview loses the second song
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: in light mode, Settings > Playback > "See How AutoMix Blends": the next song's curve, its legend name and the marker labels are white on a near-white card.
- Cause: Orfeo/UI/Player/AutoMixPreviewSheet.swift:260, :470, :479, :531-532 use `.white`; the card is `Theme.label.opacity(0.05)`.
- Fix idea: use `Theme.label`.
- Size: small

#### A2-27 · Some motion is stuck or ignores Reduce Motion
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: in Music Recognition, after "Try Again" the listening rings no longer pulse. With Reduce Motion on, the rings and the playing bars still move.
- Cause: Orfeo/UI/Recognition/MusicRecognitionSheet.swift:79 sets `isPulsing = true` once; the rings (:126-144) are recreated with it already true, so nothing animates. The same view and Orfeo/UI/DesignSystem/NowPlayingIndicator.swift:13 never read Reduce Motion.
- Fix idea: a phase animator owned by the listening view; respect Reduce Motion.
- Size: small

#### A2-28 · A stale favorite in the widget plays a different song
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: you tap a song in the Favorites widget that was since un-loved; the first favorite plays instead.
- Cause: Orfeo/Intents/AppPlaybackHandler.swift:97 `songs.firstIndex { $0.id == songId } ?? 0`.
- Fix idea: play that song by id, or do nothing and refresh the widget.
- Size: small

#### A2-29 · Storage page measures folders on the main thread
- Area: Screens and speed · Severity: Low · Status: SUSPECTED (a hitch needs a device and a big cache to measure)
- You would notice: a short freeze when opening Settings > Storage.
- Cause: Orfeo/UI/Settings/StorageView.swift:214-240 `refreshSizes` walks the animated artwork folder and builds a Nuke `DataCache` to read `totalSize`, all synchronously from the view.
- Fix idea: do it in a detached task.
- Size: small

#### A2-30 · VoiceOver finds extra buttons with no name in song and artist lists
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (accessibility trees)
- You would notice: swiping through Songs, Favorite Songs or Artists with VoiceOver, each row has a stop that only says "button".
- Cause: Songs rows: the artwork (48x48) is its own nameless button (Orfeo/UI/Library/SongsView.swift:89-91, the button trait is added to a row whose children are not combined). Artists rows: the hidden link under the row (Orfeo/UI/Library/ArtistsView.swift:122-126) shows as a nameless 7x12 button.
- Evidence: `ipad-mini-land-songs.ax.txt` (`button '' [299,230 48x48]`), `ipad-mini-land-artists.ax.txt` (`button '' [1103,371 7x12]`), run 51803356869.
- Fix idea: combine the row into one element; use a plain `NavigationLink` for artists.
- Size: small

#### A2-31 · A web page can be saved as an album's moving cover, and is kept for ever
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code, live request, app logs)
- You would notice: one album has no picture in the player, every time, until its moving artwork is cleared.
- Cause: Orfeo/Core/Artwork/OrfeoArtworkSource.swift:38-51 accepts any HTTP 200 as a clip. Orfeo/Core/Artwork/AnimatedArtworkStore.swift:45-50 trusts any file that exists. The other download path does check (`HLSArtwork.isPlayableVideo`).
- Evidence: on the public demo server `/artwork/<album>/square.mp4` answers 302 to `/app/`, which answers 200 `text/html`. The CI logs then show `no video track in ...-square.mp4` 32 to 38 times per job.
- How likely for the user: rare. Their server routes `/artwork/*` to the artwork service. It needs a proxy or a server without that route.
- Fix idea: run `isPlayableVideo` on this download too, and delete cached files that fail it.
- Size: small

#### A2-33 · The "small iPhone" UI audit job runs on the large iPhone Air
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (test bug)
- You would notice: small-screen layout problems are never photographed.
- Cause: .github/workflows/ui-audit.yml:49 matches `16e|17e|Air`, and :128 takes the last name in sorted order, which is "iPhone Air".
- Evidence: the job's accessibility trees are 420x912.
- Fix idea: match only `16e|17e`.
- Size: small

#### A2-34 · The white accent colour has an invisible "selected" mark
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (code)
- You would notice: after picking the almost-white swatch, the white ring and tick do not show. In light appearance the swatch itself is faint on the white card.
- Cause: Orfeo/UI/Settings/Customize/CustomizeView.swift:14 (`#E5E5EA`) and :121-123 (white ring and tick).
- Fix idea: dark ring and tick on light swatches.
- Size: small

#### A2-35 · The artist name on an album page is pushed to the left edge, with a stray arrow on the right
- Area: Screens and speed · Severity: Low · Status: CONFIRMED (screenshots and code)
- You would notice: title, year and buttons are centred, but the artist name sits at the left edge and a ">" sits at the far right.
- Cause: Orfeo/UI/Detail/AlbumDetailView.swift:169-174 puts a `NavigationLink` inside a `List` row, so the list draws it as a full-width row with a disclosure arrow.
- Evidence: run 51803356869, `album` on iPhone 17 Pro Max; also iPhone Air.
- Fix idea: use a Button that appends the route.
- Size: small

#### A3-18 · Recovery after background loses details
- Area: Knight and server · Severity: Low · Status: CONFIRMED (code)
- You would notice: tool steps vanish, a failed reply is blank, or a very old reply stays "running".
- Cause: `HermesService.swift:583-603`: steps come from the saved message, which was stored empty; a failed run has output `""`, so the text is empty; a 404 for a pruned run is retried for ever (`608-613`).
- Evidence: code path.
- Fix idea: replay events for finished runs too; show a default error text; treat 404 as failed.
- Size: small

#### A3-19 · Small issues
- Area: Knight and server · Severity: Low · Status: CONFIRMED (code or chats)
- You would notice / Cause:
  - Every add reply starts with "Adding it now / I'll let you know…" followed by the result, in one message (seen in all add chats).
  - Stop pressed before the server returns the run id shows "Stopped." but the run continues (`HermesService.swift:119-169`).
  - Two `knight-added` blocks: only the last is read, the first stays as raw text (`KnightAddedParser.swift:21-27`).
- Evidence: as listed.
- Fix idea: fix each where listed.
- Size: small

#### A3-21 · An unexpected error leaves a run "running" for ever
- Area: Knight and server · Severity: Low · Status: CONFIRMED (local test)
- You would notice: a chat that spins and never ends.
- Cause: `runs.py` `_work` has no catch-all. Any exception (an odd agy event, a locked database) kills the thread with the run still "running" and still in memory, so the app polls it until the service restarts.
- Evidence: fake driver raising `ValueError`: status stayed `running`, only `run.started`. Related, SUSPECTED: `agy.py` checks the 20 minute limit only when agy is silent, so a chatty hung process would hold the chat's lock and one of 6 slots.
- Fix idea: catch everything in `_work` and end the run as failed; check limits on every loop.
- Size: small

#### A3-22 · Deleting a chat from the list while Knight works locks Knight
- Area: Knight and server · Severity: Low · Status: CONFIRMED (code)
- You would notice: you cannot send anything in any chat and there is no Stop button; the deleted chat's job goes on.
- Cause: `UI/Knight/KnightView.swift:48,119,247,273,284` delete without `stopStreaming()`. The Stop button exists only in the running chat (`KnightChatView.swift:545-550`); Send is disabled while `isRunning` (`:39`). Only the chat screen's own delete stops the run (`:150`).
- Evidence: code path.
- Fix idea: stop the run in the store's delete.
- Size: small

#### A3-23 · Tool steps often say only "Using a tool"
- Area: Knight and server · Severity: Low · Status: CONFIRMED (brain.db events)
- You would notice: web searches and chained library commands have no useful label.
- Cause: agy's `search_web` does not match `web_search` in `ToolStepLabel.swift`; `agy.py` `tool_view` names a chained command after its first word with the `;` kept (`library.stats;`).
- Evidence: 10 `search_web` and 4 `library.stats;` steps in the kept runs.
- Fix idea: add `search_web`; strip punctuation from the name.
- Size: small

#### A3-S4 · Security: Server network and images
- Area: Knight and server · Severity: Low · Status: CONFIRMED
- Details in the private file.

#### A3-S6 · Security: AutoMix
- Area: Knight and server · Severity: Low · Status: CONFIRMED
- Details in the private file.

#### A4-10 · Choosing an older variant on a Knight artwork card looks like nothing happened
- Area: Animated artwork · Severity: Low · Status: CONFIRMED (code)
- You would notice: after "Use", the card still offers "Use" for the variant you just chose, and newer finished cards say "Ready, and in use".
- Cause: `UI/Knight/KnightArtworkCard.swift:27-29` compares the shown job with `album.job`, but the server sends the newest job there (`src/http.mjs` `albumJson`: `latest`), not the published one; `:120` prints "in use" for any published state.
- Fix idea: send the published job id in `albumJson` and compare with it.
- Size: small

#### A4-11 · Turning "Generated Artwork" off keeps the generated clips playing
- Area: Animated artwork · Severity: Low · Status: CONFIRMED (code)
- Cause: `AnimatedArtworkStore.swift:82` returns cached files whatever their `source`; the toggle only affects new fetches (`OrfeoArtworkSource.swift:20-27`).
- Fix idea: when off, ignore entries with source "orfeo".
- Size: small

#### A4-12 · The plan check accepts values the renderer cannot survive
- Area: Animated artwork · Severity: Low · Status: SUSPECTED
- You would notice: a job sits in rendering for a long time, then fails.
- Cause: `src/planner.mjs` passes shader `params` through without limits.
- Evidence: `normalizePlan` accepted `particles count 1e9`, `dancers count 1e9`, `waves count 1e8`. The scene loops over `count`. Not seen in the live queue. A render with such a plan would prove it.
- Fix idea: clamp numeric params per effect.
- Size: small

#### A4-13 · Security: generated drawing code
- Area: Animated artwork · Severity: Low · Status: details in the private file


#### A4-14 · Security: render pairing endpoint
- Area: Animated artwork · Severity: Low · Status: details in the private file


#### A4-15 · Privacy: personal data in a tracked server file
- Area: Animated artwork · Severity: Low · Status: details in the private file


#### A4-19 · Clips from the Oracle and PC native renderer have no colour tag
- Area: Animated artwork · Severity: Low · Status: CONFIRMED (files); the visible colour shift is expected, not seen on a device
- You would notice: slightly different colours from the real cover.
- Cause: `native/pixels.rs` converts with BT.601, but `native/common.mjs` (`encoder`, the `codec` path) writes no `-colorspace`. Players assume BT.709 for 1080p.
- Evidence: 32 of 309 served covers have no `color_space`/`color_range` in ffprobe; the others are tagged bt470bg/tv.
- Fix idea: add `-colorspace smpte170m -color_range tv` (or convert with BT.709 and tag it).
- Size: small

#### A4-20 · The animated artwork cache has no size limit
- Area: Animated artwork · Severity: Low · Status: CONFIRMED (code)
- You would notice: the app grows by about 17 MB for each album played on Wi-Fi (5 GB for the whole library) until you clear the cache by hand.
- Cause: `Core/Artwork/AnimatedArtworkStore.swift` has no eviction; only iOS cache purging or Settings › Storage clears it. `*.part.mp4` files left by a killed app are never removed (`init` only removes `*.lock.mp4`).
- Evidence: server clips: median square 7.7 MB + tall 8.9 MB, max 25 + 27 MB.
- Fix idea: size cap with least-recently-used removal; delete `*.part.mp4` at start.
- Size: small

#### A4-22 · A write error during a render upload crashes the whole factory
- Area: Animated artwork · Severity: Low · Status: CONFIRMED (mechanism reproduced; needs a disk-full or permission error)
- You would notice: the artwork service restarts while a worker uploads, again on each retry.
- Cause: `server/orfeo-artwork/src/remote.mjs:104` `fs.createWriteStream` has no `error` listener; `bin/orfeo-artwork.mjs` handles `unhandledRejection` only, so the stream's error event ends the process.
- Evidence: a local port of the upload loop writing to an unwritable path exits with code 1, "Unhandled 'error' event". The server disk is at 31 percent today.
- Fix idea: use `stream.promises.pipeline` with a size-limit transform, and remove the partial file on failure.
- Size: small

