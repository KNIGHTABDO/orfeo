import AVFoundation
import Foundation

/// Samples the deck independently of AVPlayer's clock, which stops on a stall.
@MainActor
final class PlaybackWatchdog {
    enum FailureKind: String {
        case network, expiredURL, decode, backupFailed, other
    }

    private struct Failure {
        let position: TimeInterval
        let message: String
        let kind: FailureKind
        /// The connection failed, not the song.
        let connectivity: Bool
    }

    private var loop: Task<Void, Never>?
    private var work: Task<Void, Never>?
    private var generation = 0
    private var entryID: UUID?
    private var longServerWait: TimeInterval?
    private var seekWait: (generation: Int, since: TimeInterval)?
    private var failure: Failure?
    private var attempts = 0
    private let youtubeRetryLimit = 2
    private let backoff: [TimeInterval] = [0.5, 1, 2, 4]
    private var sample: (time: TimeInterval, position: TimeInterval)?
    private var stalledFor: TimeInterval = 0
    private var progressingFor: TimeInterval = 0
    private var rung = 0
    private var retryProbeTime: TimeInterval?
    private var stalledNotification = false
    private var nextSourceCheck: TimeInterval?
    private var delayedPreparation: (id: UUID, until: TimeInterval)?
    private var handoffHistory: [UUID: [TimeInterval]] = [:]
    private var networkRetries = 0
    private var waitingForNetwork = false
    private var reportedWaiting = false

    private var now: TimeInterval { ProcessInfo.processInfo.systemUptime }
    var hasFailure: Bool { failure != nil }
    var hasActiveWork: Bool { work != nil }
    var isRecovering: Bool { hasFailure || nextSourceCheck != nil || work != nil }

    func start(engine: PlayerEngine) {
        loop = Task { [weak self, weak engine] in
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(1)) } catch { return }
                guard let self, let engine else { return }
                self.tick(engine)
            }
        }
    }

    func cancelWork() {
        generation &+= 1
        work?.cancel()
        work = nil
        sample = nil
        longServerWait = nil
        seekWait = nil
        progressingFor = 0
        waitingForNetwork = false
    }

    func itemChanged() {
        cancelWork()
        failure = nil
        nextSourceCheck = nil
        stalledNotification = false
    }

    func resetAccount() {
        itemChanged()
        entryID = nil
        attempts = 0
        resetStall()
        delayedPreparation = nil
        handoffHistory.removeAll()
    }

    func restart(_ id: UUID) {
        itemChanged()
        entryID = nil
        select(id)
    }

    func didActivate(_ id: UUID) {
        select(id)
        if rung == 4 { retryProbeTime = now + 8 }
    }

    func waitForSource(immediate: Bool) {
        nextSourceCheck = now + (immediate ? 0 : 20)
    }

    func connectivityChanged() {
        if nextSourceCheck != nil { nextSourceCheck = now }
        // The path changed: a retry sleeping out its delay starts over at once.
        if waitingForNetwork {
            cancelWork()
            networkRetries = 0
        }
    }

    func noteStall() { stalledNotification = true }

    func deferPreparation(_ id: UUID, untilNextSong: Bool = false) {
        delayedPreparation = (id, untilNextSong ? .infinity : now + 4)
    }

    func canPrepare(_ id: UUID) -> Bool {
        guard let delayedPreparation, delayedPreparation.id == id else { return true }
        return now >= delayedPreparation.until
    }

    func recordFailure(_ item: PreparedItem, position: TimeInterval, message: String,
                       kind: FailureKind, connectivity: Bool = false, engine: PlayerEngine) {
        select(item.entry.id)
        if let existing = failure, existing.kind != .other || kind == .other { return }
        let failure = Failure(position: position, message: message, kind: kind, connectivity: connectivity)
        self.failure = failure
        if canRecover(engine), work == nil {
            if !tryHandoff(item, engine: engine, reason: "item failed after a network or address change") {
                recoverFailure(failure, item: item, engine: engine)
            }
        }
    }

    /// Use the same generation and task slot as stall recovery. A failure delivered during the
    /// address lookup stays recorded until this reload succeeds or the normal failure ladder takes over.
    @discardableResult
    func tryHandoff(_ item: PreparedItem, engine: PlayerEngine, reason: String) -> Bool {
        guard work == nil, canRecover(engine), item === engine.tracked,
              item.resolved.kind == .streaming, !item.entry.song.isYouTube else { return false }
        let network = engine.services.networkChangeCount?()
        let base = engine.services.currentBaseURL?()
        guard network != item.networkChangeCount || base != item.preparedBaseURL || engine.sourceUsesOldAddress(item) else {
            return false
        }
        if let tried = item.handoffAttempt, tried.network == network, tried.base == base { return false }

        let entry = item.entry
        if let local = engine.resolve(entry.song), local.kind == .downloaded || local.kind == .cached {
            PlaybackLog.logger.info("Handoff retry for \(entry.song.title): switching to the local copy")
            engine.activate(entry: entry, resolved: local, autoplay: true, startAt: failure?.position ?? engine.elapsedNow())
            engine.checkNextPreparedAddress()
            return true
        }

        let time = now
        handoffHistory = handoffHistory.compactMapValues { attempts in
            let recent = attempts.filter { time - $0 < 60 }
            return recent.isEmpty ? nil : recent
        }
        let recent = handoffHistory[entry.id] ?? []
        guard recent.count < 2 else { return false }
        startWork(engine) { [weak self, weak item] engine, valid in
            guard let self, let item, valid(), engine.tracked === item else { return }
            self.handoffHistory[entry.id] = recent + [self.now]
            PlaybackLog.logger.info("Handoff retry \(recent.count + 1)/2 for \(entry.song.title): \(reason)")
            _ = await engine.services.reresolveAddress?()
            guard valid(), engine.tracked === item else { return }
            item.handoffAttempt = (network, engine.services.currentBaseURL?())
            guard let resolved = engine.resolve(entry.song),
                  resolved.kind != .streaming || engine.services.currentBaseURL?() != nil else { return }
            engine.activate(entry: entry, resolved: resolved, autoplay: true,
                            startAt: self.failure?.position ?? engine.elapsedNow())
            engine.checkNextPreparedAddress()
        }
        return true
    }

    private func select(_ id: UUID) {
        guard entryID != id else { return }
        entryID = id
        if delayedPreparation?.until == .infinity { delayedPreparation = nil }
        attempts = 0
        resetStall()
    }

    private func resetStall() {
        stalledFor = 0
        progressingFor = 0
        rung = 0
        retryProbeTime = nil
        stalledNotification = false
        networkRetries = 0
        reportedWaiting = false
    }

    private func canRecover(_ engine: PlayerEngine) -> Bool {
        engine.playbackAllowed && !engine.isScrubbing && engine.seekTarget == nil && !engine.isAwaitingAddress
            && engine.retempoJob == nil && (engine.mixTail?.finished ?? true)
            && (engine.mixSession.map { $0.phase != .scheduled && $0.phase != .mixing } ?? true)
    }

    private func tick(_ engine: PlayerEngine) {
        // A long recording can take longer to prepare than the ordinary stall
        // budget. Only extend the first server read, never an in-progress stall.
        if let item = engine.tracked, engine.playbackAllowed, !engine.isScrubbing,
           failure == nil, work == nil, item.youtubeLoader?.awaitingServerAudio == true,
           item.entry.song.durationSeconds >= LongTrackPositions.minimumDuration {
            let began = longServerWait ?? now
            longServerWait = began
            if now - began >= YTStream.serverTimeout {
                engine.finishFailedItem(item, position: engine.seekTarget ?? engine.elapsedNow(),
                                        message: "The audio server timed out.", permanent: false)
            }
            return
        } else if longServerWait != nil {
            longServerWait = nil
            sample = nil
            seekWait = nil
            stalledFor = 0
        }
        // A resume seek can be pending before AVPlayer has even loaded metadata.
        // Without a deadline it disables every other watchdog check indefinitely.
        if let item = engine.tracked, item.youtubeLoader != nil, engine.playbackAllowed,
           !engine.isScrubbing, engine.seekTarget != nil {
            if seekWait?.generation != engine.seekGeneration { seekWait = (engine.seekGeneration, now) }
            if let seekWait, now - seekWait.since >= 45 {
                engine.handleFailure(item, error: URLError(.timedOut))
            }
        } else {
            seekWait = nil
        }
        guard canRecover(engine) else {
            sample = nil
            progressingFor = 0
            return
        }
        if let delayedPreparation, now >= delayedPreparation.until {
            self.delayedPreparation = nil
            if engine.nextPrepared == nil, engine.tracked != nil, failure == nil {
                engine.prepareGaplessNext()
            }
        }
        guard work == nil else { return }
        guard let item = engine.tracked else {
            if let nextSourceCheck, now >= nextSourceCheck { retryUnavailableSource(engine) }
            return
        }
        select(item.entry.id)
        if let failure {
            if !tryHandoff(item, engine: engine, reason: "deferred item failure") {
                recoverFailure(failure, item: item, engine: engine)
            }
            return
        }
        if engine.isBuffering, let startedAt = item.bufferingStartedAt, now - startedAt > 6,
           tryHandoff(item, engine: engine, reason: "buffering stalled after a network or address change") { return }
        guard engine.player.currentItem == nil || engine.player.currentItem === item.item else { return }
        let position = engine.elapsedNow()
        let time = now
        let previous = sample
        sample = (time, position)
        guard let previous else { return }
        let delta = min(time - previous.time, 2)
        if position > previous.position + 0.05 {
            progressingFor += delta
            if progressingFor >= 5 {
                resetStall()
                attempts = 0
                engine.consecutiveFailures = 0
            }
            return
        }

        progressingFor = 0
        guard item.resolved.kind == .streaming || item.isRadio else { return }
        let starved = stalledNotification || engine.player.timeControlStatus != .playing || !item.item.isPlaybackLikelyToKeepUp
        // A deck can also report .playing with a frozen timebase.
        stalledFor += delta
        // The server prepares a cold file before answering its first range. Reloading
        // at 8s or 20s only repeats that request. Keep the overall 45s stall limit.
        if let loader = item.youtubeLoader, stalledFor >= 8, stalledFor < 45,
           loader.awaitingServerAudio || loader.resolvingSource { return }
        // A YouTube song that goes quiet means a bad network: it is waited for, never skipped. Only an audio server
        // that holds the request counts against the song, unless this ladder is what sent the song there.
        let waits = item.youtubeLoader.map {
            !$0.awaitingServerAudio || rung >= 3 || engine.services.isInternetOffline
        } ?? false
        // Once audible, keep what is buffered; a real error still reaches recordFailure.
        let keepsBuffer = waits && item.startedOnce
        if stalledFor >= 45, waits {
            stalledFor = 0
            rung = 0
            stalledNotification = false
            reportWaiting(item, engine: engine)
            if !engine.services.isInternetOffline {
                reload(item, engine: engine, position: position, fallback: false, waiting: true)
            }
        } else if stalledFor >= 45, rung < 4 || retryProbeTime.map({ time >= $0 }) == true {
            rung = 4
            retryProbeTime = nil
            engine.finishFailedItem(item, position: position, message: "The stream stopped responding.", permanent: false)
        } else if stalledFor >= 20, rung < 3, !keepsBuffer {
            rung = 3
            reload(item, engine: engine, position: position,
                   fallback: item.youtubeLoader?.playbackStream?.client != "server", waiting: waits)
        } else if stalledFor >= 8, rung < 2, !keepsBuffer {
            rung = 2
            reload(item, engine: engine, position: position, fallback: false, waiting: waits)
        } else if stalledFor >= 3, rung == 0 {
            rung = 1
            PlaybackLog.logger.info("Stalled stream: asking the deck to play again (buffering=\(starved))")
            engine.player.play()
        }
    }

    private func reportWaiting(_ item: PreparedItem, engine: PlayerEngine) {
        guard !reportedWaiting else { return }
        reportedWaiting = true
        engine.report("Waiting for the network to play “\(item.entry.song.title)”.")
    }

    private func recoverFailure(_ failure: Failure, item: PreparedItem, engine: PlayerEngine) {
        if failure.connectivity, item.youtubeLoader != nil {
            // No limit and no skip: the next song would meet the same network.
            if engine.services.isInternetOffline || networkRetries >= 2 { reportWaiting(item, engine: engine) }
            guard !engine.services.isInternetOffline else { return }
            let delay = min(Double(1 << min(networkRetries, 5)), 20)
            networkRetries += 1
            reload(item, engine: engine, position: failure.position, fallback: false, delay: delay, waiting: true)
            waitingForNetwork = true
            return
        }
        let limit = item.youtubeLoader == nil ? backoff.count : youtubeRetryLimit
        // The range loader already exhausted gateway retries, or the server
        // reported a preparation failure. A full reload repeats the same work.
        if failure.kind == .backupFailed || (failure.kind == .decode && item.youtubeLoader == nil) || attempts >= limit {
            engine.finishFailedItem(item, position: failure.position, message: failure.message,
                                    permanent: failure.kind == .decode)
            return
        }
        let delay = backoff[attempts]
        // A forced server attempt that failed must allow normal source selection again. The last attempt after a
        // refused link goes to the server: resolving YouTube again would only hand out another refused one.
        let lastRefused = failure.kind == .expiredURL && item.youtubeLoader != nil && attempts == limit - 1
        let retryServer = (lastRefused || (rung >= 3 && failure.kind != .expiredURL))
            && item.youtubeLoader?.playbackStream?.client != "server"
        reload(item, engine: engine, position: failure.position,
               fallback: retryServer, delay: delay,
               refreshAddress: failure.kind == .network || failure.kind == .expiredURL)
    }

    /// `waiting` retries for the network: it uses up none of the song's attempts.
    private func reload(_ item: PreparedItem, engine: PlayerEngine, position: TimeInterval,
                        fallback: Bool, delay: TimeInterval = 0, refreshAddress: Bool = false, waiting: Bool = false) {
        let entry = item.entry
        startWork(engine) { [weak self, weak item] engine, valid in
            if delay > 0 {
                do { try await Task.sleep(for: .seconds(delay)) } catch { return }
            }
            guard let self, let item, valid(), engine.tracked === item else { return }
            if !waiting, item.youtubeLoader != nil, self.attempts >= self.youtubeRetryLimit {
                engine.finishFailedItem(item, position: position, message: "The stream stopped responding.", permanent: false)
                return
            }
            if !waiting, delay > 0 || item.youtubeLoader != nil { self.attempts += 1 }
            if let id = entry.song.youTubeVideoId {
                // A network failure says nothing about the format: do not downgrade it.
                if !waiting, let failed = item.youtubeLoader?.playbackStream {
                    await YouTubeMusic.shared.prepareRetry(videoId: id, failed: failed)
                }
            } else if item.resolved.kind == .streaming, !engine.services.isInternetOffline {
                let addressChanged = engine.sourceUsesOldAddress(item)
                if engine.services.isOffline || addressChanged || (refreshAddress && self.attempts == 1)
                    || engine.services.networkChangeCount?() != item.networkChangeCount {
                    _ = await engine.services.reresolveAddress?()
                }
            }
            guard valid(), engine.tracked === item else { return }
            if item.resolved.kind == .cached { engine.streamCache.remove(songId: entry.song.id) }
            let resolved = item.isRadio ? item.resolved : engine.recoverySource(for: entry.song, fallback: fallback)
            guard let resolved, !item.isRadio || !engine.services.isInternetOffline else { return }
            PlaybackLog.logger.info("Reloading \(entry.song.title) at \(position)s (fallback=\(fallback))")
            engine.activate(entry: entry, resolved: resolved, autoplay: true, startAt: position)
        }
    }

    private func retryUnavailableSource(_ engine: PlayerEngine) {
        guard let entry = engine.currentEntry else { return }
        nextSourceCheck = now + 20
        if engine.services.isInternetOffline,
           engine.currentRadio != nil || !engine.order.contains(where: { engine.isPlayable($0.song) }) { return }
        startWork(engine) { engine, valid in
            if engine.currentRadio == nil, !entry.song.isYouTube, !engine.isPlayable(entry.song),
               !engine.services.isInternetOffline {
                _ = await engine.services.reresolveAddress?()
            }
            guard valid() else { return }
            engine.retryWaitingPlayback()
        }
    }

    private func startWork(_ engine: PlayerEngine,
                           operation: @escaping @MainActor (PlayerEngine, @MainActor () -> Bool) async -> Void) {
        guard work == nil else { return }
        let generation = self.generation
        let revision = engine.playbackLoadRevision
        let seek = engine.seekGeneration
        let account = AppModel.shared?.accountActivation
        let entry = engine.currentEntry?.id
        work = Task { [weak self, weak engine] in
            guard let self, let engine else { return }
            defer {
                if self.generation == generation { self.work = nil }
            }
            await operation(engine) {
                !Task.isCancelled && self.generation == generation && engine.playbackLoadRevision == revision
                    && engine.seekGeneration == seek && AppModel.shared?.accountActivation == account
                    && engine.currentEntry?.id == entry && self.canRecover(engine)
            }
        }
    }

    /// Errors that mean "no usable connection right now".
    static func isConnectivity(_ error: Error?) -> Bool {
        guard let error else { return false }
        let nsError = error as NSError
        if nsError.domain == NSURLErrorDomain {
            let offline: [URLError.Code] = [.timedOut, .cannotFindHost, .cannotConnectToHost, .networkConnectionLost,
                                            .dnsLookupFailed, .notConnectedToInternet, .internationalRoamingOff,
                                            .callIsActive, .dataNotAllowed, .secureConnectionFailed]
            return offline.contains(URLError.Code(rawValue: nsError.code))
        }
        return isConnectivity(nsError.userInfo[NSUnderlyingErrorKey] as? Error)
    }

    static func classify(_ error: Error?, httpStatus: Int?) -> FailureKind {
        if case .preparationFailed? = error as? YouTubeError { return .backupFailed }
        if case .http(let status)? = error as? YouTubeError, [403, 404, 410].contains(status) { return .expiredURL }
        if httpStatus == 403 || httpStatus == 404 || httpStatus == 410 { return .expiredURL }
        guard let error else { return .other }
        let nsError = error as NSError
        if nsError.domain == NSURLErrorDomain { return .network }
        if let underlying = nsError.userInfo[NSUnderlyingErrorKey] as? Error {
            let kind = classify(underlying, httpStatus: nil)
            if kind != .other { return kind }
        }
        guard nsError.domain == AVFoundationErrorDomain else { return .other }
        switch AVError.Code(rawValue: nsError.code) {
        case .decodeFailed, .decoderNotFound, .fileFormatNotRecognized, .formatUnsupported, .operationNotSupportedForAsset:
            return .decode
        default:
            return .other
        }
    }
}
