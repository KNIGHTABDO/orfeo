# Fixes: agent A (app core and screens)

Nothing here has been compiled or run: there is no Swift compiler on this PC. CI is the first build.

## Playback and data
- A1-01 fixed: Core/Playback/PlayerEngine.swift. Device: Play after a call or Siri.
- A1-02, A1-03 fixed: Core/Backup/* (BackupMerge.swift, DeletedChats.swift are new), KnightConversationStore.swift, BackupSection. Device: two devices, two accounts, restore of an existing backup. A chat deleted by an older app version no longer disappears elsewhere (nothing is removed without a recorded deletion).
- A1-04 fixed: Core/Backup/BackupSnapshot.swift.
- A1-05 fixed: Core/Library/SyncEngine.swift (two full passes with the same song ids allow the sweep, so removal can take two days).
- A1-06 fixed: SyncEngine.swift.
- A1-07 fixed: AudioSessionController.swift, PlayerEngine+Playback.swift, PlaybackSettingsView.swift. Device: leave the car, AirPlay, unplug.
- A1-08 to A1-11, A1-19, A1-21, A1-22 fixed: PlayerEngine*.swift, Scrobbler.swift, ServiceWiring.swift, LibraryRepository.swift.
- A1-12 not done: server.
- A1-13, A1-14, A1-16, A1-20 fixed: YouTubeImporter, YouTubeLyrics, DownloadSessionDelegate, transport bars and SleepTimer. A1-16 was only suspected: check a resumed large download.
- A1-15, A1-17, A1-18 fixed: PlaybackWatchdog.swift, YouTubeMusic.swift. Device: weak or lost network on a YouTube song.

## Screens and speed
- A2-01, 02, 06, 09, 11, 14, 15, 16, 17, 23, 24, 26, 27, 29, 30, 31, 32, 34, 35 fixed. Device: rotation with a page open (01), heat and smoothness while downloading and playing (02, 32), two iPad windows (16), touch targets (17).
- A2-32: the grain is now normally composited at low opacity instead of an overlay blend: compare the look.
- A2-03, A2-08, A2-25: nothing needed in agent A's files (Intents, Streamora and Discord settings belong to agent B).

## Knight
- A3-07, 11, 16, 18, 22 fixed; app parts of A3-19 (Stop before the run id, two added blocks) and A3-23 fixed: Core/Hermes/*, KnightChatView.swift, ServiceWiring.swift.
- ArrivalWatcher.swift and NavidromeImportCenter.swift were not changed.

## Animated artwork
- A4-02, 07, 08, 11, 20, 21 fixed: Core/Artwork/*. New clips get new file names (`~2`), old ones are removed at the next launch; the cache is capped at 1.5 GB (least recently used first).
- A4-10 fixed: ArtworkFactoryClient.swift, KnightArtworkCard.swift. Uses `publishedJobId` (server side on fix/server); an older factory behaves as before.

## Needs the other side
- A4-21: server/orfeo-artwork/src/m8tec.mjs must compare the `artist` the mirror returns with the album's (any shared name; a mismatch is a miss) and clear `has_motion` for albums already marked by a wrong match.
