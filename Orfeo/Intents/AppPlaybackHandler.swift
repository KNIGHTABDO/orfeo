import Foundation
import GRDB

@MainActor
final class AppPlaybackHandler: IntentPlaybackHandling {
    private weak var app: AppModel?

    init(app: AppModel) {
        self.app = app
    }

    private var activeApp: AppModel? {
        app ?? AppModel.shared
    }

    private func waitForReady() async -> (AppModel, LibraryDatabase)? {
        guard let app = activeApp else { return nil }
        app.startIfNeeded()
        for _ in 0..<50 where app.session != .ready || app.database == nil {
            if case .loggedOut = app.session, app.accounts.active == nil { return nil }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        guard app.session == .ready, let db = app.database else { return nil }
        await app.player.queueRestoreTask?.value
        return (app, db)
    }

    private func readyApp() async throws -> (AppModel, LibraryDatabase) {
        guard let ready = await waitForReady() else {
            Log.app.error("Playback intent failed: app not ready or not signed in")
            throw IntentPlaybackError.appNotReady
        }
        return ready
    }

    /// The player once its saved queue is back: a cold launch restores it a moment after the database opens.
    private func restoredPlayer() async -> PlayerEngine? {
        _ = await waitForReady()
        return activeApp?.player
    }

    func playPause() async {
        await restoredPlayer()?.togglePlayPause()
    }

    func nextTrack() async {
        await restoredPlayer()?.next()
    }

    func previousTrack() async {
        await restoredPlayer()?.previous()
    }

    func shuffleLibrary() async throws {
        let (app, db) = try await readyApp()
        let songs = try await db.pool.read { db in
            try Song.fetchAll(db, sql: "SELECT * FROM song")
        }
        guard !songs.isEmpty else { throw IntentPlaybackError.emptyLibrary }
        app.player.play(songs, shuffle: true)
    }

    func playFavorites() async throws {
        let (app, db) = try await readyApp()
        let songs = try await db.pool.read { db in
            try LibraryQueries.favoriteSongs(db)
        }
        guard !songs.isEmpty else { throw IntentPlaybackError.noFavorites }
        app.player.play(songs, shuffle: true)
    }

    func playFavorites(startingAt songId: String) async throws {
        let (app, db) = try await readyApp()
        let songs = try await db.pool.read { db in
            try LibraryQueries.favoriteSongs(db)
        }
        if let index = songs.firstIndex(where: { $0.id == songId }) {
            app.player.play(songs, startAt: index, shuffle: false)
            return
        }
        // The widget is older than the list: the tapped song, never another one.
        let tapped = try await db.pool.read { db in
            try LibraryQueries.songs(db, ids: [songId])
        }
        guard !tapped.isEmpty else { throw IntentPlaybackError.songGone }
        app.player.play(tapped, startAt: 0, shuffle: false)
    }
}
