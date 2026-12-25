# Agent 2: screens and speed

## Coverage
Read in full: Orfeo/App; Orfeo/UI: Shell, DesignSystem, Background, Home, Detail, Library, Onboarding, Intro, Interaction, Player, Search, Recognition, Settings (with Customize), YouTube; Orfeo/CarPlay; OrfeoWidgets; KickLiveWidget; OrfeoBroadcast; Orfeo/Intents; Core/Recognition, Core/Discord, Core/Notifications, Core/Theme, Core/Customization; Orfeo/Streamora; Orfeo/Duet; project.yml and entitlements. UI/Knight belongs to Agent 3.
Read in part: Core/Artwork/ArtworkLoader and Core/Support/WidgetBridge (main paths); other Core code only where a screen calls it.
Screens looked at: the `screens` artifact of run 51122151095 (commit 2fa52e2, iPhone and iPad, dark). The only UI changes since then are a few lines in SearchView and KnightChatView.
UI audit run 51803356869 (current commit): looked at iPad mini landscape (with its portrait rotation shots), iPad Pro 13 portrait, the "small iPhone landscape" job (iPhone Air, A2-33) and the iPhone 17 Pro Max landscape job, plus accessibility tree issues. "Unlabeled button" entries for ••• menus are false alarms (the labelled button wraps them).
Never finished or not looked at: iPad mini portrait, iPad Air 11 (both), iPad Pro 13 landscape, small iPhone portrait, iPhone 17 Pro (both). The Max portrait job was not opened: the Max landscape job already shows the portrait screens.
Landscape: no iPhone layout was seen in landscape, and the iPad Pro 13 never rotated either. The test logs show the harness set the device orientation, but the interface never changed; on iPad mini it did. The app declares landscape (project.yml:116-125) and has no orientation lock that applies to the main window. The harness does nothing device-specific. The cause (simulator or app) is not established.
No light-mode screenshots. No real device: heat, hitches, CarPlay, widgets, Live Activity, shake and the movie player were judged from code.

## Bugs

### A2-01 · Rotating a big iPhone (or resizing iPad) throws you out of the page you were on
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: in Library > an artist or album, turn a Max iPhone sideways (or change iPad Split View). The app jumps to another tab root (the Albums grid, or the Library root). Scroll position and the open page are gone.
- Cause: Orfeo/UI/Shell/MainTabsView.swift:44-53 swaps `compactTabs` and `regularTabs` (two different view trees); :202-212 remaps `.library` -> `.section(.albums)` and `.section` -> `.library`. Each section has its own navigation path, nothing is moved across. project.yml:116-119 allows iPhone landscape and no code locks it (only the Streamora player sets its own mask, which also allows it).
- Evidence: `if ui.selectedTab == .library { ui.selectedTab = .section(.albums) }`.
- Round 2: CI never rotated an iPhone, so the iPhone half is from code only. A minimal-app probe to explain that is noted under Coverage.
- Fix idea: carry the current path to the new tab, or keep one tree for both size classes.
- Size: medium

### A2-02 · Downloading many songs redraws whole screens several times a second
- Severity / Status: Medium · CONFIRMED (redraw chain), felt lag SUSPECTED
- You would notice: during a big download, album/artist pages and the Transfers sheet may stutter and the phone may warm up.
- Cause: `DownloadManager.statuses` is one observed dictionary with every downloaded song, finished ones too (Orfeo/Core/Downloads/DownloadManager.swift:39, :178). Progress is written up to 4 times a second per download, 16 at once (:31). Any view that reads any entry redraws on every write. Readers: UI/Shell/TransfersIndicator.swift:15,48,135-136 (filter + sort of all entries each time, on every tab), UI/Detail/AlbumDetailView.swift:251,320-376 (per-song lookups in body and toolbar), UI/Detail/ArtistDetailView.swift:302 with the sort at :76 and :224 (`ISO8601Format()` inside the sort comparator).
- Evidence: 16 downloads x 4/s = up to 64 invalidations a second; each pass is O(all downloads).
- Fix idea: one observable object per song status, or a separate small "active transfers" dictionary; move the release sort out of body.
- Size: medium
- To confirm the lag: Instruments on a device during a 200-song download.

### A2-03 · "Resume", widget Play/Pause and Next do the wrong thing when Orfeo was not running
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: Orfeo was closed. You press Play on the widget or Control Center: nothing happens. You say "Resume Orfeo": it starts 200 random songs and your saved queue is replaced.
- Cause: the saved queue is restored later, in a task (Orfeo/Core/Playback/PlayerEngine.swift:288-306). The intents do not wait for it. Orfeo/Intents/PlayIntents.swift:209 (`if app.player.order.isEmpty` -> random shuffle); Orfeo/Intents/AppPlaybackHandler.swift:37-53 (`togglePlayPause` on an empty queue; `resume()` returns at once, Orfeo/Core/Playback/PlayerEngine.swift:552-553). `prepareAppForPlayback` waits only for session and database (PlayIntents.swift:35-50), which are set at once.
- Evidence: Orfeo/App/AppActionRouter.swift does wait (`await app.player.queueRestoreTask?.value`) for its own "resume", so the need is known.
- Fix idea: await `queueRestoreTask` in the intent paths too.
- Size: small

### A2-04 · CarPlay: "Up Next" and album/artist buttons do nothing when you are a few screens deep
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: Library > Albums > an album > tap a song. On Now Playing, "Up Next" does nothing.
- Cause: Orfeo/CarPlay/CarPlayCoordinator.swift:39 `canPush` is `templates.count < 4`; that path already has 4 (tabs, Albums, album, Now Playing). Apple allows 5. `push` only logs a warning.
- Fix idea: allow pushes from Now Playing up to 5.
- Size: small

### A2-05 · CarPlay "Recently Played" row shows grey squares, or old albums
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: after the list refreshes, the cover row turns into placeholders. Or it never shows the newest played album while the car stays connected.
- Cause: Orfeo/CarPlay/CarPlayListenNowTab.swift:117 drops the return value of `loadCover`; a cached cover is only returned, the callback never runs (Orfeo/CarPlay/CarPlayArtwork.swift:83-85). Also Orfeo/CarPlay/CarPlayItemFactory.swift:154 compares image rows only by the fixed userInfo and title, so a new row with other albums counts as "equal" and is not applied.
- Fix idea: use the returned image; put the album ids in the row's userInfo.
- Size: small

### A2-06 · Library search keeps old results for 10 minutes
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: search a song, see "No Results", add it (Knight or import), search the same words: still "No Results". Same for favorite marks in the results.
- Cause: Orfeo/UI/Search/SearchSession.swift:77-86 returns the cached snapshot for library searches too; entries live 600 s (:194). Nothing clears the cache on sync or edits. `failure` is nil, so there is no retry button.
- Fix idea: cache only YouTube results (the local search is fast).
- Size: small

### A2-07 · The Kick Live widget can never load anything
- Severity / Status: Medium · CONFIRMED (workflow + repo visibility)
- You would notice: the widget always says "Offline" and "Nobody's live right now".
- Cause: .github/workflows/ios.yml:45-49 writes the Kick client id and secret only when `github.event.repository.private`; the repo is public (`gh repo view` -> PUBLIC), so both are empty. KickLiveWidget/KickAPI.swift:106 then throws `missingCredentials` every time.
- Evidence: `KICK_CLIENT_ID: ${{ github.event.repository.private && secrets.KICK_CLIENT_ID || '' }}`.
- Fix idea: get the live list through the user's own server (keeps the secret off the phone), or remove the widget.
- Size: medium

### A2-08 · The phone never auto-locks after you leave a paused movie for Orfeo
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: you start a movie, switch to the music side, and the screen stays on until you lock it by hand. Battery drains.
- Cause: the native movie player turns off the auto-lock (Orfeo/Streamora/VlcEngine.swift:78, StreamoraPlayerViewController.swift:131) and turns it on again only when the player is closed (VlcEngine.swift:263, StreamoraPlayerViewController.swift:289). Switching sides only hides the movie window and pauses (Orfeo/Duet/DuetCoordinator.swift:216, DuetMedia.swift:105-109). Pause inside the movie side does not release it either.
- Fix idea: enable auto-lock on pause and when the movie window is hidden; disable it again on play.
- Size: small

### A2-09 · "Duplicate Songs" forgets which copies you chose to keep
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: you untick a few copies, open one album from the long-press menu (or visit another tab), come back: everything is ticked again. "Remove N" then moves copies you wanted to keep.
- Cause: Orfeo/UI/Settings/DuplicateSongsView.swift:58 `.task { await load() }` runs again each time the page reappears, and :102 resets `selected` to "all but the best". The files go to .trash, so they can be moved back.
- Fix idea: preselect only on the first load; later keep the user's set.
- Size: small

### A2-10 · CarPlay Library > "Songs" lists only favourite songs
- Severity / Status: Medium · CONFIRMED (code)
- You would notice: in the car, Library > Songs shows only your loved songs, or nothing if you have none.
- Cause: Orfeo/CarPlay/CarPlayLibraryTab.swift:64 (row "Songs") opens :282-284, which loads `favoriteSongs()` and titles it "Songs".
- Fix idea: load all songs (capped to CarPlay limits), or rename the row to "Favorite Songs".
- Size: small

### A2-11 · The big cover in the player is blank until the moving cover draws
- Severity / Status: Low · CONFIRMED (screenshots and code). Re-judged in round 2 (was Medium).
- You would notice: on an album with moving artwork the player shows only the background colour, then the video fades in. If the clip file is bad (A2-31), the picture never comes.
- Cause: when a clip exists, the still cover is removed: Orfeo/UI/Player/FullPlayerView.swift:228 (iPhone) and Orfeo/UI/Player/PlayerArtworkStage.swift:66-75 (iPad). Orfeo/UI/DesignSystem/AnimatedArtworkView.swift:94-99 keeps the video transparent until it is ready. There is no failure path.
- Why it never drew in CI: the "clip" was a web page, not a video (A2-31). It is not a simulator decoder problem.
- On a real iPhone (reasoned, not measured): with a good file, a short blank plus the 0.6 s fade each time a new album's clip starts. Not for ever. With a bad file, for ever.
- Evidence: screens artifact of run 51122151095 and run 51803356869: player, queue and lyrics show no cover; the same cover shows in the mini player. App logs: `no video track in ...-square.mp4`.
- Fix idea: always draw the still cover under the video, as `HeroArtworkView` already does.
- Size: small

### A2-12 · A rejected Discord token is retried forever
- Severity / Status: Medium · CONFIRMED (CI probe)
- You would notice: with a wrong or expired token the badge stays "Connecting…" or times out, and the app keeps reconnecting and sending the bad token again (battery, repeated failed logins to Discord).
- Cause: Orfeo/Core/Discord/DiscordGatewayClient.swift:162-170 looks for 4004 in the NSError. The close code is only in `task.closeCode`, which is never read; :172-175 reconnects with a backoff up to 30 s.
- Evidence: probe run 51804656907, local server closing with 4004: `domain: NSPOSIXErrorDomain code: 57 ... closeCode.rawValue: 4004 ... matches app check: false`.
- Fix idea: check `task.closeCode.rawValue == 4004`.
- Size: small

### A2-13 · Security note (build and release)
- Severity / Status: Medium · SUSPECTED
- Details in the private file.

### A2-14 · The queue buttons (Shuffle, Repeat, AutoMix) break letter by letter
- Severity / Status: Medium · CONFIRMED (screenshots)
- You would notice: on iPad mini in portrait the three buttons read vertically ("S h uf fl e"). On iPhone "AutoMix" reads "AutoMi" with "x" below.
- Cause: Orfeo/UI/Player/QueueView.swift:170-186 puts four chips in one row and :203-224 gives the titles no `lineLimit`, `minimumScaleFactor` or fallback.
- Evidence: `ipad-mini-land-queue-rotated.png` (portrait, run 51803356869); `iphone-queue.png` (run 51122151095).
- Fix idea: show icons only when the titles do not fit (`ViewThatFits`).
- Size: small

### A2-32 · The animated background redraws the whole screen 30 times a second, on every screen
- Severity / Status: Medium · SUSPECTED (the redraw is certain from code; that the user feels it is not measured)
- You would notice: less smooth taps and animations, warmth and battery drain while music plays.
- Cause: Orfeo/UI/Background/LivingBackground.swift:56 runs a 30 fps `TimelineView` (36-point mesh, plus a full-screen blended grain layer, under glass bars). It is on by default for every screen (Orfeo/Core/Customization/LivingBackgroundSettings.swift:108,121). It pauses while paused, scrolling, in Low Power Mode or behind the full player (:89-92), but not behind sheets.
- Evidence: code. No timing exists: the debug CPU sampler's lines are not in the CI logs.
- To prove: on the real phone, compare with Settings > Background off (or Low Power Mode), or profile with Instruments.
- Fix idea: a lower frame rate or a still frame outside the player; pause it under sheets.
- Size: small

### A2-15 · Star rating in the player does not follow a rating made from the ••• menu
- Severity / Status: Low · CONFIRMED (code)
- You would notice: in the full player, pick "Rate > 4 stars" from the ••• menu. The stars do not change, and the menu has no checkmark, until the song changes.
- Cause: Orfeo/UI/Player/FullPlayerView.swift:120-122 sets `currentRating` only when the song id changes; Orfeo/UI/Detail/SongActionsMenu.swift:150 writes only the database. Favorite has a hook back to the player (PlayerEngine.swift:751), rating has none, so `player.currentSong.userRating` stays old (menu checkmark at SongActionsMenu.swift:153).
- Evidence: no `userRating` update anywhere in Core/Playback.
- Fix idea: add a rating-changed hook like `songStarChanged`.
- Size: small

### A2-16 · Toasts stop working in a second iPad window
- Severity / Status: Low · CONFIRMED (code)
- You would notice: with two Orfeo windows on iPad, messages such as "Added to Queue" or errors from the second window may never show.
- Cause: Orfeo/UI/Shell/ToastWindow.swift:63-65 replaces `self.ui` with the new window's UIState but returns early because the toast window exists; its view still shows the first UIState. project.yml turns on multiple scenes.
- Fix idea: one toast window per scene, or one app-wide UIState.
- Size: small

### A2-17 · Several buttons are smaller than 44 pt
- Severity / Status: Low · CONFIRMED (code)
- You would notice: mini player and row buttons are easy to miss.
- Cause: UI/Shell/MiniPlayerView.swift:124 (32x32), :162 (28x28); UI/DesignSystem/SongRow.swift:75 (32x40 ••• button); UI/Player/PlayerVolumeRow.swift:122 (28x32); also the 28-34 pt chips in UI/YouTube/YTDiscoverView.swift and the colour swatches in UI/Settings/Customize/CustomizeView.swift (34 pt, VoiceOver reads the hex code).
- Also from the accessibility trees (run 51803356869): the player's "Remaining Time" button is 33x14; the queue's "Reorder" is 50x16, "Clear" 33x16, "Save Queue as Playlist" 13x12.
- Fix idea: keep the icon size, add a 44x44 hit area (`frame` + `contentShape`).
- Size: small

### A2-18 · Widgets show wrong progress
- Severity / Status: Low · CONFIRMED (code)
- You would notice: after you seek, the widget bar stays at the old place until the song or play state changes. The round lock screen gauge never moves. If Orfeo is killed while playing, the widget keeps saying "playing".
- Cause: Orfeo/Core/Support/WidgetBridge.swift:45 observes only song, isPlaying and duration (no seek); OrfeoWidgets/LockScreenWidgets.swift uses a fixed `elapsed / duration`; OrfeoWidgets/NowPlayingWidget.swift uses one entry with policy `.never`.
- Fix idea: update the snapshot after a seek; give the gauge a timer interval.
- Size: small

### A2-19 · Dynamic Island never shows the recognized cover on SideStore installs
- Severity / Status: Low · CONFIRMED (code)
- You would notice: a music note instead of the cover in the recognition Live Activity.
- Cause: OrfeoWidgets/MusicRecognitionLiveActivity.swift:8 reads the fixed group id; the app writes the file into `OrfeoAppGroup.identifier`, which has the team suffix on SideStore (OrfeoWidgets/Shared/OrfeoAppGroup.swift, RecognitionActivityManager.swift).
- Fix idea: use `OrfeoAppGroup.identifier`.
- Size: small

### A2-20 · "Shuffle Library" shortcut and control play only 200 songs
- Severity / Status: Low · CONFIRMED (code)
- You would notice: the text says it shuffles your entire library; after 200 songs it stops. If the app is not ready, the shortcut says nothing and does nothing.
- Cause: Orfeo/Intents/AppPlaybackHandler.swift:62 and PlayIntents.swift:211; failures are only logged (AppPlaybackHandler.swift shuffleLibrary / playFavorites).
- Fix idea: play the whole library shuffled; throw an error to the intent.
- Size: small

### A2-21 · CarPlay "Up Next" list does not update
- Severity / Status: Low · CONFIRMED (code)
- You would notice: the list stays as it was when opened. If the queue is changed on the phone, tapping a row plays another song than the one shown.
- Cause: Orfeo/CarPlay/CarPlayNowPlaying.swift:64 builds the list once; rows capture absolute queue positions.
- Fix idea: rebuild on queue change and skip by entry id.
- Size: small

### A2-22 · Tapping a streamer in the Kick widget just opens Orfeo
- Severity / Status: Low · CONFIRMED (code; relies on how iOS delivers widget links to the host app)
- You would notice: nothing opens kick.com.
- Cause: KickLiveWidget/KickLiveWidgetView.swift uses `Link`/`widgetURL` with https URLs; iOS hands them to the app, and the only handler (Orfeo/UI/DesignSystem/LibraryActivity.swift:38-40) drops every scheme but `knightmusic`.
- Fix idea: forward kick.com URLs with `openURL` in the app.
- Size: small

### A2-23 · Server Status can show "Scanning…" forever
- Severity / Status: Low · CONFIRMED (code)
- You would notice: open the page while the server is scanning. The spinner stays and the scan buttons are gone, even after the scan ends (until you pull to refresh).
- Cause: Orfeo/UI/Settings/ServerStatusView.swift:183 sets `isScanning = s.scanning` but no loop polls it; only the button path (:191) polls.
- Fix idea: start the same polling when the page finds a running scan.
- Size: small

### A2-24 · "Add All" / "Shuffle" on a long YouTube playlist is dropped if you leave the page
- Severity / Status: Low · CONFIRMED (code)
- You would notice: you tap Add All to Navidrome, go to another page while it is still loading the list: nothing is added and nothing says so.
- Cause: Orfeo/UI/YouTube/YTPlaylistView.swift:81 cancels the loading task in `.onDisappear`, and the action only runs after the last page (:75); the cancel path is silent.
- Fix idea: do not cancel when an action is waiting, or say it was cancelled.
- Size: small

### A2-25 · Discord settings text says the token stays only on the phone; it is also in the server backup
- Severity / Status: Low · CONFIRMED (code)
- You would notice: nothing; the screen tells you something that is not true.
- Cause: Orfeo/UI/Settings/DiscordSettingsView.swift:118 says "saved exclusively to your device's encrypted Keychain". Orfeo/Core/Backup/BackupSnapshot.swift:8 puts it in the account backup (sealed), and backup is on by default (AccountBackupService.swift:59).
- Fix idea: correct the sentence.
- Size: small

### A2-26 · In light appearance the AutoMix preview loses the second song
- Severity / Status: Low · CONFIRMED (code)
- You would notice: in light mode, Settings > Playback > "See How AutoMix Blends": the next song's curve, its legend name and the marker labels are white on a near-white card.
- Cause: Orfeo/UI/Player/AutoMixPreviewSheet.swift:260, :470, :479, :531-532 use `.white`; the card is `Theme.label.opacity(0.05)`.
- Fix idea: use `Theme.label`.
- Size: small

### A2-27 · Some motion is stuck or ignores Reduce Motion
- Severity / Status: Low · CONFIRMED (code)
- You would notice: in Music Recognition, after "Try Again" the listening rings no longer pulse. With Reduce Motion on, the rings and the playing bars still move.
- Cause: Orfeo/UI/Recognition/MusicRecognitionSheet.swift:79 sets `isPulsing = true` once; the rings (:126-144) are recreated with it already true, so nothing animates. The same view and Orfeo/UI/DesignSystem/NowPlayingIndicator.swift:13 never read Reduce Motion.
- Fix idea: a phase animator owned by the listening view; respect Reduce Motion.
- Size: small

### A2-28 · A stale favorite in the widget plays a different song
- Severity / Status: Low · CONFIRMED (code)
- You would notice: you tap a song in the Favorites widget that was since un-loved; the first favorite plays instead.
- Cause: Orfeo/Intents/AppPlaybackHandler.swift:97 `songs.firstIndex { $0.id == songId } ?? 0`.
- Fix idea: play that song by id, or do nothing and refresh the widget.
- Size: small

### A2-29 · Storage page measures folders on the main thread
- Severity / Status: Low · SUSPECTED (a hitch needs a device and a big cache to measure)
- You would notice: a short freeze when opening Settings > Storage.
- Cause: Orfeo/UI/Settings/StorageView.swift:214-240 `refreshSizes` walks the animated artwork folder and builds a Nuke `DataCache` to read `totalSize`, all synchronously from the view.
- Fix idea: do it in a detached task.
- Size: small

### A2-30 · VoiceOver finds extra buttons with no name in song and artist lists
- Severity / Status: Low · CONFIRMED (accessibility trees)
- You would notice: swiping through Songs, Favorite Songs or Artists with VoiceOver, each row has a stop that only says "button".
- Cause: Songs rows: the artwork (48x48) is its own nameless button (Orfeo/UI/Library/SongsView.swift:89-91, the button trait is added to a row whose children are not combined). Artists rows: the hidden link under the row (Orfeo/UI/Library/ArtistsView.swift:122-126) shows as a nameless 7x12 button.
- Evidence: `ipad-mini-land-songs.ax.txt` (`button '' [299,230 48x48]`), `ipad-mini-land-artists.ax.txt` (`button '' [1103,371 7x12]`), run 51803356869.
- Fix idea: combine the row into one element; use a plain `NavigationLink` for artists.
- Size: small

### A2-31 · A web page can be saved as an album's moving cover, and is kept for ever
- Severity / Status: Low · CONFIRMED (code, live request, app logs)
- You would notice: one album has no picture in the player, every time, until its moving artwork is cleared.
- Cause: Orfeo/Core/Artwork/OrfeoArtworkSource.swift:38-51 accepts any HTTP 200 as a clip. Orfeo/Core/Artwork/AnimatedArtworkStore.swift:45-50 trusts any file that exists. The other download path does check (`HLSArtwork.isPlayableVideo`).
- Evidence: on the public demo server `/artwork/<album>/square.mp4` answers 302 to `/app/`, which answers 200 `text/html`. The CI logs then show `no video track in ...-square.mp4` 32 to 38 times per job.
- How likely for the user: rare. Their server routes `/artwork/*` to the artwork service. It needs a proxy or a server without that route.
- Fix idea: run `isPlayableVideo` on this download too, and delete cached files that fail it.
- Size: small

### A2-33 · The "small iPhone" UI audit job runs on the large iPhone Air
- Severity / Status: Low · CONFIRMED (test bug)
- You would notice: small-screen layout problems are never photographed.
- Cause: .github/workflows/ui-audit.yml:49 matches `16e|17e|Air`, and :128 takes the last name in sorted order, which is "iPhone Air".
- Evidence: the job's accessibility trees are 420x912.
- Fix idea: match only `16e|17e`.
- Size: small

### A2-34 · The white accent colour has an invisible "selected" mark
- Severity / Status: Low · CONFIRMED (code)
- You would notice: after picking the almost-white swatch, the white ring and tick do not show. In light appearance the swatch itself is faint on the white card.
- Cause: Orfeo/UI/Settings/Customize/CustomizeView.swift:14 (`#E5E5EA`) and :121-123 (white ring and tick).
- Fix idea: dark ring and tick on light swatches.
- Size: small

### A2-35 · The artist name on an album page is pushed to the left edge, with a stray arrow on the right
- Severity / Status: Low · CONFIRMED (screenshots and code)
- You would notice: title, year and buttons are centred, but the artist name sits at the left edge and a ">" sits at the far right.
- Cause: Orfeo/UI/Detail/AlbumDetailView.swift:169-174 puts a `NavigationLink` inside a `List` row, so the list draws it as a full-width row with a disclosure arrow.
- Evidence: run 51803356869, `album` on iPhone 17 Pro Max; also iPhone Air.
- Fix idea: use a Button that appends the route.
- Size: small

## What most likely causes the lag
Ranked by likely effect with 424 songs, about 309 albums and 11 playlists. Nothing here was measured on a real device; "reasoned" means from code.
1. The animated background (A2-32). Constant work on almost every screen while music plays. Reasoned. Test: turn it off in Settings and compare.
2. Downloads running (A2-02). Progress updates redraw whole screens several times a second. The redraw chain is confirmed from code; the felt lag is reasoned. Only while downloading.
3. Full player with moving artwork: video decoding, plus lyrics or visual effects at 20 to 30 fps. Reasoned; expected to be modest on a recent iPhone.
4. Storage page (A2-29): folder sizes measured on the main thread. One screen only. Reasoned.

Checked and negligible at this size:
- Database reads for screens run off the main thread (LiveQuery). Home's many queries are small here.
- The 0.25 s playback tick only redraws the scrubber, lyrics and AutoMix preview.
- Images are downsampled into fixed size buckets; no oversized decoding found.
- Launch: the database, keychain and saved queue are read on the main thread, but all are small. No launch hang in the logs.
- Sync is off the main thread. CI logs show 1.5 to 2.9 s against the demo server ("library unchanged").
- The sleep timer, AutoMix and Streamora timers are short-lived or cheap.
Not examined for speed: Knight screens (Agent 3) and on-device AutoMix audio work.

## Cross-check of agent 3
Code read and read-only looks only. No Knight chat was run and nothing on the server was written.

| Bug | Verdict | Why |
|---|---|---|
| A3-01 server data only on one disk | Holds (High) | server/cloud/ops/orfeo-backup: the restic repo is under /var/backups on the same disk. No off-site step in the script; only the backup and render timers exist. The git bundle from this audit saves code, not data. |
| A3-02 wrong audio for a song | Holds (High) | tools/music_ops.py:299-340 has no minimum score. A title match adds 15, "official audio" 30, "topic" 25, so a different song can beat the right one, not only for made-up titles. No duration limit without a target. |
| A3-03 wrong answers about the library | Lower to Medium | No song search in tools/orfeo_tool.py, true. But library.album lists tracks and workspace/AGENTS.md:14 allows checking on disk, so it can answer. Wrong information, nothing damaged. |
| A3-04 failed step shown as succeeded | Lower to Medium | orfeo_brain/agy.py step_status uses a match anchored at the start: true. It affects the step's colour; the text answer was truthful in the author's runs. |
| A3-05 Add to Navidrome without cookies | Holds (High) | The app posts to yt/import (Orfeo/Core/YouTube/YouTubeImporter.swift:16). youtube.py `_run` passes no cookies and no token provider address; the container has no yt-dlp config file. How often YouTube demands sign-in there rests on little data. |
| A3-06 Studio upload fails | Holds; lower to Medium | Still `os.replace` in the running container. /music and /data/dashboard are separate mounts. Secondary feature; other ways to add music work. |
| A3-07 network drop marks answer failed | Holds; lower to Medium | HermesService.swift catch path marks it failed unless backgrounded; recovery (:553) only looks at "running". The foreground-return reconnect does not cover it. Needs a network drop during a run, in the foreground. |
| A3-08 duplicate check misses titles | Holds; lower to Medium | Read-only count: 35 of 424 songs have such a prefix or version suffix (about 8%). The disk fallback looks one folder deep while 423 of 424 files are deeper, so it hardly ever helps. |
| A3-09 second playlist created | Holds (High) | music_ops.py playlist_upsert only reads `<name>.m3u8`. Hits every "add to <app playlist>" request, but only those. |
| A3-10 Studio sync replaces playlists | Holds; lower to Medium | recovery.py:429-458 deletes same-name playlists; the button calls it with no confirm. It is a deliberate press in a one-time recovery tool, with a vault backup. |

Security items: A3-S1 holds; A3-S2 lower; A3-S3 holds, lower; A3-S5 holds, lower. Details in the private file.

## Older notes
Checked against the current code (only items that touch this area).
- notes/audit/F, "Add to Playlist" menu reads an unobserved query: fixed (SongActionsMenu.swift:104).
- F, selection bar too wide: fixed (SongSelection.swift:104 is now a horizontal ScrollView). Album download ring label: fixed (AlbumDetailView.swift:372). Accented letters under "#": fixed (LibraryComponents.swift:38). Artists search flashing: fixed (ArtistsView.swift:18, debounced). Playlist detail empty flash: fixed (PlaylistDetailView.swift:40). Search chip selected trait: fixed.
- F, no Dynamic Type: still there (289 uses of `.system(size:)` under Orfeo/UI).
- F, rows that only use `onTapGesture` (no button trait for VoiceOver): still there (RadioStationsView.swift:65, SongsView.swift:91, SongListView.swift:79, also ServersView rows).
- F, per-row playlist queries: still there, negligible with the current library.
- notes/audit/G, server delete without confirmation, last address delete, login sheet not closing, stuck scrubber, lyrics cancel guard, hidden controls tappable, VoiceOver auto-hide, sleep preset mismatch, cache limit mismatch, AutoMix duplicate-id crash, player toggle states, Discord write per keystroke: fixed.
- G, CarPlay observation loops on disconnect: fixed (CarPlayCoordinator.swift:142).
- G, CarPlay "Recently Played" never refreshes: still there (A2-05). CarPlay "Songs" = favourites: still there (A2-10). StorageView main-thread work: still there (A2-29). Duplicate Songs selection reset: still there (A2-09).
- notes/audit/D, numeric traps, classic player remote controls, HTTP error overwritten, focus blip between episodes, stage reused across windows, inspectable web view: fixed. Engine ticking while hidden: still there (VlcEngine timer, battery, minor).
- depp-research/luna-widgets-carplay: tabs not stopped on account change: fixed (CarPlayCoordinator.swift:113). CarPlay play actions do not re-check the account after awaits: still there (:209-220), only matters if the account changes within that moment. Stale favorite fallback: still there (A2-28). Widget snapshot on logout: fixed (WidgetBridge.swift:249); no account id in the snapshot: still there, low risk. Single-slot recognition mailbox: still there, rare. DU-08 (scene ownership): fixed.
- notes/carplay/r4 "in-car Siri" items are missing features; its audio-session and locked-phone items belong to the playback area.
- docs/PLAN-SHAZAM-*: the recognition features in the plans exist in the app.

## Seen in other areas
- .github/workflows/ios.yml: see A2-07.
- UI audit harness (OrfeoUITests/ScreenAuditTests.swift): in run 51803356869 the iPhone landscape job captured portrait screens, so it does not test landscape.

## Checked and fine
- App action requests survive a cold launch (AppActionRouter keeps the request).
- Player time ticks only redraw the scrubber and lyrics tracker, not the whole player or mini player.
- Artwork is requested in size buckets and cached.
- Live server: no playlist holds a `yt:` id or a missing track (read-only SQL, 2026-12-25).
- PlaylistsView loads each playlist's songs for its covers; with the live library (11 playlists, 233 entries) the cost is negligible.
- Duplicate Songs grouping runs on the main thread; with 425 songs on the server this is negligible.
- DuetSettings.intermission is unused but no screen shows a switch for it.
