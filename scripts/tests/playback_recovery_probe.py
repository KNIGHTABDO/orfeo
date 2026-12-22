"""Exercise production queue matching and playback handoff on a Linux Swift toolchain."""

from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
PLAYBACK = ROOT / "Orfeo/Core/Playback"

FIXTURE = r'''
import Foundation

struct Song: Codable, Sendable {
    var title: String
    var isYouTube = false
    var durationSeconds: Double = 180
    var id: String { title }
    var youTubeVideoId: String? { isYouTube ? id : nil }
}
enum RepeatMode: String, Codable, Sendable { case off, all, one }
struct QueueEntry {
    let id: UUID
    init(song: Song) { self.init(song: song, id: UUID()) }
    init(song: Song, id: UUID) { self.song = song; self.id = id }
    let song: Song
}
enum SourceKind { case streaming, downloaded, cached }
enum YouTubeError: Error { case http(Int), preparationFailed(String) }
let AVFoundationErrorDomain = "AV"
enum AVError {
    enum Code: Int { case decodeFailed, decoderNotFound, fileFormatNotRecognized, formatUnsupported, operationNotSupportedForAsset }
}
enum LongTrackPositions { static let minimumDuration: Double = 900 }
struct YTStream {
    static let serverTimeout: Double = 120
    var client: String
}
actor YouTubeMusic {
    static let shared = YouTubeMusic()
    func prepareRetry(videoId: String, failed: YTStream) {}
}
final class Deck {
    enum Status { case playing, paused }
    var currentItem: Deck?, incoming: Deck?
    enum ItemStatus { case ready, failed }
    var status = ItemStatus.ready
    func currentTime() -> (seconds: Double, valid: Bool) { (0, true) }
    func endOfSongReached() {}
    var isPlaybackLikelyToKeepUp = false
    var timeControlStatus = Status.playing
    var playbackStream: YTStream?
    var resolvingSource = false, awaitingServerAudio = false
    var finished = true
    enum Phase { case scheduled, mixing }
    var phase = Phase.scheduled
    func play() {}
    func cancelActivation() {}
    func remove(songId: String) {}
    func end() {}
    func refresh() {}
    func updatePlayback(elapsed: Double, rate: Double, state: Status) {}
}
struct ResolvedSource { let kind: SourceKind = .streaming }
final class PreparedItem {
    let entry: QueueEntry
    let resolved = ResolvedSource()
    var networkChangeCount: Int?
    var preparedBaseURL: URL?
    var handoffAttempt: (network: Int?, base: URL?)?
    var bufferingStartedAt: Double?
    let item = Deck()
    var youtubeLoader: Deck? { entry.song.isYouTube ? item : nil }
    let isRadio = false
    var startedOnce = false
    init(_ song: Song) { entry = QueueEntry(song: song) }
}
struct TestServices {
    var isOffline = false, isInternetOffline = false
    var reresolveAddress: (() async -> URL?)?
    let currentBaseURL: (() -> URL?)? = { URL(string: "http://127.0.0.1:4533") }
    let networkChangeCount: (() -> Int)? = nil
}
struct PlaybackLog {
    static let logger = PlaybackLog()
    func info(_ message: String) {}
    func warning(_ message: String) {}
    func error(_ message: String) {}
}
@MainActor final class AppModel {
    static let shared: AppModel? = AppModel()
    var accountActivation = 0
}
actor ResolverGate {
    private var hasEntered = false
    private var entered: CheckedContinuation<Void, Never>?
    private var waiting: CheckedContinuation<Void, Never>?

    func resolve() async -> URL? {
        await withCheckedContinuation { continuation in
            waiting = continuation
            hasEntered = true
            entered?.resume()
            entered = nil
        }
        return URL(string: "http://127.0.0.1:4533")
    }

    func waitUntilCalled() async {
        if !hasEntered { await withCheckedContinuation { entered = $0 } }
    }

    func unblock() {
        waiting?.resume()
        waiting = nil
    }
}

@MainActor final class PlayerEngine {
    var tracked: PreparedItem?
    var nextPrepared: PreparedItem?
    var playbackAllowed: Bool { userWantsPlaying }
    var currentEntry: QueueEntry? { tracked?.entry }
    var isScrubbing = false, isAwaitingAddress = false, isBuffering = false
    var retempoJob: Deck?, mixTail: Deck?, mixSession: Deck?, currentRadio: Deck?, remote: Deck?
    var seekGeneration = 0, playbackLoadRevision = 0, consecutiveFailures = 0
    var currentIndex = 0, currentTime = 0.0, bufferedFraction = 0.0
    var pendingStartup: Int?
    var selectedYouTubeEntryID: UUID?, retryEntryID: UUID?
    var order = [QueueEntry](), failedEntryIds = Set<UUID>()
    var repeatMode = RepeatMode.off
    var loaded: Int?, message: String?
    let player = Deck(), streamCache = Deck(), audioSession = Deck(), nowPlaying = Deck(), scrobbler = Deck()
    let watchdog = PlaybackWatchdog()
    func sourceUsesOldAddress(_ item: PreparedItem) -> Bool { true }
    func handleFailure(_ item: PreparedItem, error: Error) { seekTarget = nil; message = "timeout" }
    func isPlayable(_ song: Song) -> Bool { true }
    func recoverySource(for song: Song, fallback: Bool) -> ResolvedSource? { resolve(song) }
    func retryWaitingPlayback() {}
    func waitForPlayableSource(immediate: Bool) {}
    func load(index: Int, autoplay: Bool, silent: Bool = false) { loaded = index }
    func report(_ text: String) { message = text }
    func stopPlayer() { tracked = nil; watchdog.itemChanged() }
    func saveQueueSoon() {}
    func prepareGaplessNext() {}
    func releaseStartupWork() {}
    var userWantsPlaying = true
    var seekTarget: TimeInterval?
    var services = TestServices()
    var endOfSongArmed = false
    let sleepTimer = Deck()
    func settleAutoMix(keepIncoming: Bool) {}
    func cancelMix(reprepare: Bool) {}
    func finishQueue() { loaded = -1 }
    func handleFailure(_ item: PreparedItem) { message = "unexpected end" }
    private(set) var activation: (title: String, autoplay: Bool, time: TimeInterval)?

    func elapsedNow() -> TimeInterval { 30 }
    func resolve(_ song: Song) -> ResolvedSource? { ResolvedSource() }
    func checkNextPreparedAddress() {}
    func activate(entry: QueueEntry, resolved: ResolvedSource, autoplay: Bool, startAt: TimeInterval) {
        watchdog.itemChanged()
        activation = (entry.song.title, autoplay, startAt)
    }
'''

RUNNER = r'''
}

@main struct PlaybackProbe {
    @MainActor static func main() async {
        let revision = UUID(), first = UUID(), duplicate = UUID()
        let song = Song(title: "The same song")
        let queue = SavedQueue(songs: [song, song], repeatMode: .off, shuffle: false,
                               revision: revision, entryIDs: [first, duplicate])
        let position = SavedPosition(currentIndex: 0, position: 123, savedAt: Date(),
                                     queueRevision: revision, entryID: duplicate)
        precondition(queue.positionIndex(position) == 1)
        var replacement = queue
        replacement.revision = UUID()
        precondition(replacement.positionIndex(position) == nil)

        for scenario in ["success", "skip", "clear", "change account", "pause and seek"] {
            let engine = PlayerEngine()
            let startingItem = PreparedItem(Song(title: "A"))
            engine.tracked = startingItem
            let resolver = ResolverGate()
            engine.services.reresolveAddress = { await resolver.resolve() }
            precondition(engine.watchdog.tryHandoff(startingItem, engine: engine, reason: "fixture"))
            await resolver.waitUntilCalled()
            if scenario == "pause and seek" { engine.userWantsPlaying = false }
            if scenario == "skip" { engine.tracked = PreparedItem(Song(title: "B")) }
            if scenario == "clear" { engine.tracked = nil }
            if scenario == "change account" { AppModel.shared?.accountActivation += 1 }
            if scenario == "pause and seek" { engine.seekTarget = 78 }
            await resolver.unblock()
            while engine.watchdog.hasActiveWork { await Task.yield() }
            if scenario == "success" {
                precondition(engine.activation?.title == "A" && engine.activation?.time == 30)
            } else {
                precondition(engine.activation == nil)
            }
        }
        let cold = PlayerEngine()
        let long = PreparedItem(Song(title: "Long", isYouTube: true, durationSeconds: 5459))
        cold.tracked = long
        cold.order = [long.entry]
        cold.selectForPlayback(long.entry)
        long.item.awaitingServerAudio = true
        cold.seekTarget = 3
        for t in 0...80 {
            cold.watchdog.now = Double(t)
            cold.watchdog.tick(cold)
            precondition(cold.message == nil && cold.activation == nil && cold.seekTarget == 3)
        }
        long.item.awaitingServerAudio = false
        cold.seekTarget = nil
        cold.watchdog.tick(cold)
        precondition(cold.message == nil && !cold.watchdog.hasActiveWork)
        long.item.awaitingServerAudio = true
        for t in 81...201 {
            cold.watchdog.now = Double(t)
            cold.watchdog.tick(cold)
        }
        precondition(cold.retryEntryID == long.entry.id && !cold.userWantsPlaying)

        let backup = PlayerEngine()
        let failed = PreparedItem(Song(title: "backup", isYouTube: true))
        backup.order = [failed.entry, long.entry]
        backup.tracked = failed
        backup.selectForPlayback(failed.entry)
        let kind = PlaybackWatchdog.classify(YouTubeError.preparationFailed("failed"), httpStatus: nil)
        precondition(kind == .backupFailed)
        backup.watchdog.recordFailure(failed, position: 3, message: "failed", kind: kind, engine: backup)
        precondition(!backup.watchdog.hasActiveWork && backup.retryEntryID == failed.entry.id)
        precondition(backup.currentTime == 3 && backup.loaded == nil && backup.activation == nil)

        let a = PreparedItem(Song(title: "A", isYouTube: true))
        let b = PreparedItem(Song(title: "B", isYouTube: true))
        let engine = PlayerEngine()
        engine.order = [a.entry, b.entry]
        engine.tracked = a
        engine.selectForPlayback(a.entry)
        precondition(engine.loadCandidates(start: 0, autoplay: true, scanBackward: false) == [0])
        precondition(engine.loadCandidates(start: 0, autoplay: false, scanBackward: false) == [0, 1])
        engine.advanceAfterEnd()
        precondition(engine.loaded == nil && engine.message == "unexpected end")
        a.startedOnce = true
        engine.advanceAfterEnd()
        precondition(engine.loaded == 1 && engine.selectedYouTubeEntryID == nil)
        engine.message = nil
        engine.loaded = nil
        a.startedOnce = false
        engine.selectForPlayback(a.entry)
        let w = engine.watchdog
        precondition(PlaybackWatchdog.classify(YouTubeError.http(404), httpStatus: nil) == .expiredURL)
        precondition(PlaybackWatchdog.classify(nil, httpStatus: 404) == .expiredURL)
        w.deferPreparation(b.entry.id, untilNextSong: true)
        precondition(!w.canPrepare(b.entry.id) && engine.naturalNextIndex() == 1)
        engine.repeatMode = .one
        precondition(engine.naturalNextIndex() == 0)
        engine.repeatMode = .off
        w.recordFailure(a, position: 0, message: "expired", kind: .expiredURL, engine: engine)
        engine.tracked = b
        engine.selectForPlayback(b.entry)
        engine.finishFailedItem(a, position: 0, message: "stale", permanent: false)
        precondition(engine.message == nil && engine.tracked === b && w.canPrepare(b.entry.id))

        engine.tracked = a
        engine.selectForPlayback(a.entry)
        for _ in 0..<3 {
            w.recordFailure(a, position: 0, message: "404", kind: .expiredURL, engine: engine)
            while w.hasActiveWork { await Task.yield() }
        }
        precondition(engine.activation?.title == "A" && engine.loaded == nil)
        precondition(!engine.userWantsPlaying && engine.retryEntryID == a.entry.id)
        precondition(engine.message?.contains("404") == true && !w.isRecovering)
        engine.selectForPlayback(a.entry)
        engine.userWantsPlaying = true
        engine.tracked = a
        a.item.awaitingServerAudio = true
        for second in 0...44 {
            w.now = Double(second)
            w.tick(engine)
            precondition(!w.hasActiveWork && engine.retryEntryID == nil)
        }
        w.now = 45
        w.tick(engine)
        precondition(engine.retryEntryID == a.entry.id && engine.loaded == nil)
        engine.selectForPlayback(a.entry)
        engine.userWantsPlaying = true
        engine.tracked = a
        engine.seekTarget = 10
        w.tick(engine)
        w.now += 46
        w.tick(engine)
        precondition(engine.message == "timeout")
        engine.tracked = b
        engine.order = [b.entry, a.entry]
        engine.finishFailedItem(b, position: 0, message: "automatic", permanent: false)
        precondition(engine.loaded == 1)
        print("Queue identity, delayed handoffs, selection, retry, preload, stall and seek checks passed")
    }
}
'''


def main():
    source = (PLAYBACK / "PlayerEngine+Playback.swift").read_text()
    engine = (PLAYBACK / "PlayerEngine.swift").read_text()
    watchdog = (PLAYBACK / "PlaybackWatchdog.swift").read_text().replace("import AVFoundation", "")
    watchdog = watchdog.replace("private func tick(", "func tick(").replace(
        "private var now: TimeInterval { ProcessInfo.processInfo.systemUptime }", "var now: TimeInterval = 0")
    methods = engine[engine.index("    func selectForPlayback"):engine.index("    var currentRadio:")]
    methods += source[source.index("    func nextExplicitIndex"):source.index("    // MARK: Loading")]
    methods += source[source.index("    func advanceAfterEnd"):source.index("    // MARK: Cache feeding")]
    methods += source[source.index("    private func parkYouTubeFailure"):source.rindex("}")]
    with tempfile.TemporaryDirectory(prefix="duet-playback-check-") as folder:
        fixture = Path(folder) / "PlaybackProbe.swift"
        binary = Path(folder) / "playback-probe"
        fixture.write_text(FIXTURE + methods + RUNNER + watchdog)
        subprocess.run(
            ["swiftc", "-parse-as-library", str(PLAYBACK / "PlayQueueStore.swift"), str(fixture), "-o", str(binary)],
            check=True,
            timeout=120,
        )
        subprocess.run([str(binary)], check=True, timeout=30)


if __name__ == "__main__":
    main()
