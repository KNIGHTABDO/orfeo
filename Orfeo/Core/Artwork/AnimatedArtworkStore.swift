import Foundation
import os

struct AnimatedArtworkRequest: Sendable {
    var albumId: String
    var artist: String?
    var album: String?
    var coverArt: String?
}

/// Disk index + download pipeline for animated artwork. Everything heavy happens here, off the main actor.
/// Files: Caches/AnimatedArtwork/<albumId>-square.mp4 / -tall.mp4, index.json (lookup results incl. misses).
/// A newer clip is written under a new name (`-square~2.mp4`) so a playing one is never overwritten; old
/// versions are removed at the next launch.
actor AnimatedArtworkStore {
    struct Entry: Codable {
        var found: Bool
        var square: Bool
        var tall: Bool
        var source: String?
        var checkedAt: Date
        var retryAfter: Date?
        // All optional: index.json files written by earlier builds don't have them.
        var version: Int?
        var etag: String?
        var validatedAt: Date?
        var tallPending: Bool?
        var eagerUntil: Date?
        var artistChecked: Bool?
        var lastUsed: Date?
        /// Every source really answered "none". Earlier builds also wrote a miss when a download broke off.
        var missConfirmed: Bool?
    }

    static let retryInterval: TimeInterval = 7 * 24 * 3600
    private static let sizeLimit: Int64 = 1_500_000_000
    private static let day: TimeInterval = 24 * 3600

    private let directory: URL
    private var index: [String: Entry] = [:]
    private var indexLoaded = false
    private var inflight: [String: Task<AnimatedArtwork?, Never>] = [:]
    private var revisiting: Set<String> = []
    private var playable: Set<String> = []
    private let log = Logger(subsystem: "com.knightabdo.knightmusic", category: "animated-artwork")

    init() {
        let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        directory = caches.appendingPathComponent("AnimatedArtwork", isDirectory: true)
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        // Earlier builds re-muxed every clip into *.lock.mp4; those files are no longer used.
        let files = (try? FileManager.default.contentsOfDirectory(atPath: directory.path)) ?? []
        for name in files where name.hasSuffix(".lock.mp4") {
            try? FileManager.default.removeItem(at: directory.appendingPathComponent(name))
        }
    }

    // MARK: Public

    /// Files already on disk; no network, no Wi-Fi requirement.
    func cached(albumId: String) -> AnimatedArtwork? {
        loadIndexIfNeeded()
        if let entry = index[albumId] {
            guard entry.found else { return nil }
            if entry.source == "orfeo", !OrfeoArtworkSource.isEnabled { return nil }
        }
        let square = fileURL(albumId, "square"), tall = fileURL(albumId, "tall")
        let hasSquare = FileManager.default.fileExists(atPath: square.path)
        let hasTall = FileManager.default.fileExists(atPath: tall.path)
        guard hasSquare || hasTall else { return nil }
        if var entry = index[albumId], Date().timeIntervalSince(entry.lastUsed ?? .distantPast) > Self.day {
            entry.lastUsed = Date()
            record(albumId, entry)
        }
        if hasSquare { return AnimatedArtwork(squareVideoURL: square, tallVideoURL: hasTall ? tall : nil) }
        return AnimatedArtwork(squareVideoURL: tall, tallVideoURL: tall) // aspect-fill crops tall to square
    }

    /// The clip for one lock-screen slot (`tall` = 3:4, else 1:1): the downloaded file when it already has that
    /// shape, otherwise a centre-cropped copy made once and kept next to it.
    func lockClip(albumId: String, tall: Bool) async -> URL? {
        guard cached(albumId: albumId) != nil else { return nil }
        let square = fileURL(albumId, "square"), tallFile = fileURL(albumId, "tall")
        let candidates = tall ? [tallFile, square] : [square, tallFile]
        guard let source = candidates.first(where: { FileManager.default.fileExists(atPath: $0.path) }) else { return nil }
        return await LockScreenClip.clip(from: source, aspect: tall ? 3.0 / 4.0 : 1.0,
                                         cropURL: lockFileURL(albumId, tall ? "tall" : "square"))
    }

    /// Crops are derived from the downloaded clips, so any new download invalidates both.
    private func removeCrops(_ albumId: String) {
        for variant in ["square", "tall"] {
            try? FileManager.default.removeItem(at: lockFileURL(albumId, variant))
        }
    }

    func delete(albumId: String) {
        loadIndexIfNeeded()
        index.removeValue(forKey: albumId)
        saveIndex()
        let safe = safeAlbumId(albumId)
        for file in files() where Self.parse(file.lastPathComponent)?.album == safe {
            try? FileManager.default.removeItem(at: file)
        }
    }

    func resolve(_ request: AnimatedArtworkRequest, allowDownload: Bool) async -> AnimatedArtwork? {
        if var hit = cached(albumId: request.albumId) {
            // Once per launch: earlier builds could save a web page as a clip and keep it for good.
            if !playable.contains(request.albumId) {
                if await HLSArtwork.isPlayableVideo(hit.squareVideoURL) {
                    playable.insert(request.albumId)
                } else {
                    delete(albumId: request.albumId)
                    return await resolve(request, allowDownload: allowDownload)
                }
                hit = cached(albumId: request.albumId) ?? hit
            }
            if allowDownload { revisit(request) }
            return hit
        }
        if let entry = index[request.albumId] {
            if !entry.found, entry.missConfirmed == true, let retry = entry.retryAfter, retry > Date() {
                guard allowDownload, await isNewlyPublished(request.albumId, entry) else { return nil }
            }
            // Switched off, not gone: looking again would replace the entry.
            if entry.found, entry.source == "orfeo", !OrfeoArtworkSource.isEnabled { return nil }
        }
        guard allowDownload else { return nil }
        if let running = inflight[request.albumId] { return await running.value }
        let task = Task { await self.fetch(request) }
        inflight[request.albumId] = task
        let result = await task.value
        inflight[request.albumId] = nil
        return result
    }

    /// A new song's art is often made minutes after its first play: one small question to the server, at most every
    /// ten minutes, between the full lookups.
    private func isNewlyPublished(_ albumId: String, _ entry: Entry) async -> Bool {
        guard OrfeoArtworkSource.isActive,
              Date().timeIntervalSince(entry.validatedAt ?? entry.checkedAt) > 600 else { return false }
        markValidated(albumId)
        if case .published = await OrfeoArtworkSource.probe(albumId: albumId) { return true }
        return false
    }

    /// New art was ordered or chosen: look at once, and keep looking often for an hour while it is being made.
    func refresh(albumId: String, allowDownload: Bool) async {
        loadIndexIfNeeded()
        guard var entry = index[albumId] else { return }
        guard entry.found else {
            index.removeValue(forKey: albumId)
            saveIndex()
            return
        }
        entry.eagerUntil = Date().addingTimeInterval(3600)
        entry.validatedAt = .distantPast
        record(albumId, entry)
        if allowDownload, entry.source != "m8tec" { await revalidate(albumId) }
    }

    // MARK: Re-checking cached clips

    /// Cheap looks at a clip that is already on disk; the caller keeps playing it meanwhile.
    private func revisit(_ r: AnimatedArtworkRequest) {
        guard let entry = index[r.albumId], entry.found, !revisiting.contains(r.albumId) else { return }
        let now = Date()
        let age = now.timeIntervalSince(entry.validatedAt ?? entry.checkedAt)
        let work: @Sendable () async -> Void
        if entry.source == "m8tec", entry.artistChecked != true {
            guard entry.validatedAt == nil || age > 3600 else { return }
            work = { await self.verifyArtist(r) }
        } else if entry.tallPending == true, age > 3600 {
            work = { await self.retryTall(r) }
        } else if entry.source != "m8tec", OrfeoArtworkSource.isActive,
                  age > ((entry.eagerUntil ?? .distantPast) > now ? 300 : Self.day) {
            work = { await self.revalidate(r.albumId) }
        } else {
            return
        }
        revisiting.insert(r.albumId)
        Task {
            await work()
            self.revisiting.remove(r.albumId)
        }
    }

    private func markValidated(_ albumId: String) {
        guard var entry = index[albumId] else { return }
        entry.validatedAt = Date()
        record(albumId, entry)
    }

    /// Replaces the clip when the factory published another one.
    private func revalidate(_ albumId: String) async {
        markValidated(albumId)
        guard case .published(let etag, let length) = await OrfeoArtworkSource.probe(albumId: albumId),
              var entry = index[albumId], entry.found else { return }
        let size = (try? fileURL(albumId, "square").resourceValues(forKeys: [.fileSizeKey]))?.fileSize
        // Entries from earlier builds have no ETag: the same size means the same clip.
        let unchanged = entry.etag.map { $0 == etag } ?? (size.map { Int64($0) == length } ?? false)
        if unchanged {
            if entry.etag != etag {
                entry.etag = etag
                record(albumId, entry)
            }
            return
        }
        let version = (entry.version ?? 0) + 1
        guard case .published(let tall, let tallFailed, let newTag) = await OrfeoArtworkSource.fetch(
                albumId: albumId, square: fileURL(albumId, "square", version: version),
                tall: fileURL(albumId, "tall", version: version)),
              var current = index[albumId], current.version == entry.version else { return }
        current.version = version
        current.source = "orfeo"
        current.square = true
        current.tall = tall
        current.tallPending = tallFailed
        current.etag = newTag
        current.checkedAt = Date()
        record(albumId, current)
        announce(albumId)
    }

    private func retryTall(_ r: AnimatedArtworkRequest) async {
        markValidated(r.albumId)
        guard let entry = index[r.albumId] else { return }
        let destination = fileURL(r.albumId, "tall")
        var got = false, gone = false
        if entry.source == "m8tec" {
            switch await appleSearch(r) {
            case .found(_, let tall):
                if let tall { got = await download(master: tall, to: destination) } else { gone = true }
            case .miss, .otherArtist: gone = true
            case .transient: break
            }
        } else {
            switch await OrfeoArtworkSource.download(albumId: r.albumId, file: "tall.mp4", to: destination) {
            case .saved: got = true
            case .none: gone = true
            case .failed: break
            }
        }
        guard got || gone, var current = index[r.albumId], current.version == entry.version else { return }
        current.tallPending = false
        current.tall = got
        record(r.albumId, current)
        if got {
            removeCrops(r.albumId)
            announce(r.albumId)
        }
    }

    /// Clips cached before the artist was checked may belong to someone else's album.
    private func verifyArtist(_ r: AnimatedArtworkRequest) async {
        markValidated(r.albumId)
        let outcome = await appleSearch(r)
        guard var entry = index[r.albumId] else { return }
        switch outcome {
        case .found, .miss:
            entry.artistChecked = true
            record(r.albumId, entry)
        case .otherArtist:
            removeCrops(r.albumId)
            record(r.albumId, Entry(found: false, square: false, tall: false, source: nil, checkedAt: Date(),
                                    version: (entry.version ?? 0) + 1))
            _ = await fetch(r)
        case .transient:
            break
        }
    }

    private func announce(_ albumId: String) {
        NotificationCenter.default.post(name: .animatedArtworkDidBecomeReady, object: nil, userInfo: ["albumId": albumId])
    }

    // MARK: Fetch

    private func appleSearch(_ r: AnimatedArtworkRequest) async -> HLSArtwork.SearchOutcome {
        guard let artist = r.artist, let album = r.album, !artist.isEmpty, !album.isEmpty else { return .miss }
        let cleaned = HLSArtwork.cleanAlbumName(album)
        var wrongArtist = false
        for candidate in HLSArtwork.artistCandidates(artist) {
            let outcome = await HLSArtwork.search(artist: candidate, album: cleaned, expecting: artist)
            switch outcome {
            case .miss: continue
            case .otherArtist: wrongArtist = true
            case .found, .transient: return outcome
            }
        }
        return wrongArtist ? .otherArtist : .miss
    }

    private func fetch(_ r: AnimatedArtworkRequest) async -> AnimatedArtwork? {
        // A lookup that could not be made leaves no miss behind, but the other sources are still asked.
        var uncertain = false
        // The server first: it only makes art for albums Apple has none for, or when the user asked for it.
        switch await OrfeoArtworkSource.fetch(
            albumId: r.albumId, square: fileURL(r.albumId, "square"), tall: fileURL(r.albumId, "tall")) {
        case .published(let tall, let tallFailed, let etag):
            if !tall { try? FileManager.default.removeItem(at: fileURL(r.albumId, "tall")) }
            removeCrops(r.albumId)
            record(r.albumId, Entry(found: true, square: true, tall: tall, source: "orfeo", checkedAt: Date(),
                                    etag: etag, tallPending: tallFailed))
            announce(r.albumId)
            trim()
            return cached(albumId: r.albumId)
        case .failed:
            uncertain = true
        case .none:
            break
        }

        switch await appleSearch(r) {
        case .transient:
            log.info("m8tec lookup transient failure for \(r.albumId, privacy: .public)")
            uncertain = true
        case .found(let m8Square, let m8Tall):
            let sqDest = fileURL(r.albumId, "square")
            let tlDest = fileURL(r.albumId, "tall")
            async let sq = download(master: m8Square, to: sqDest)
            async let tl = download(master: m8Tall, to: tlDest)
            let (gotSquare, gotTall) = await (sq, tl)
            if !gotSquare {
                try? FileManager.default.removeItem(at: fileURL(r.albumId, "square"))
                try? FileManager.default.removeItem(at: lockFileURL(r.albumId, "square"))
            }
            if !gotTall {
                try? FileManager.default.removeItem(at: fileURL(r.albumId, "tall"))
                try? FileManager.default.removeItem(at: lockFileURL(r.albumId, "tall"))
            }
            if gotSquare || gotTall {
                removeCrops(r.albumId)
                record(r.albumId, Entry(found: true, square: gotSquare, tall: gotTall, source: "m8tec", checkedAt: Date(),
                                        tallPending: m8Tall != nil && !gotTall, artistChecked: true))
                announce(r.albumId)
                trim()
                return cached(albumId: r.albumId)
            }
            return nil // download problem: retry next time instead of caching a miss
        case .miss, .otherArtist:
            break
        }

        switch await convertAnimatedCover(r) {
        case .converted:
            try? FileManager.default.removeItem(at: fileURL(r.albumId, "tall"))
            try? FileManager.default.removeItem(at: lockFileURL(r.albumId, "tall"))
            removeCrops(r.albumId)
            record(r.albumId, Entry(found: true, square: true, tall: false, source: "cover", checkedAt: Date()))
            announce(r.albumId)
            trim()
            return cached(albumId: r.albumId)
        case .notAnimated:
            guard !uncertain else { return nil }
            delete(albumId: r.albumId)
            record(r.albumId, Entry(found: false, square: false, tall: false, source: nil, checkedAt: Date(),
                                    retryAfter: Date().addingTimeInterval(
                                        OrfeoArtworkSource.isActive ? OrfeoArtworkSource.retryInterval : Self.retryInterval),
                                    missConfirmed: true))
            return nil
        case .failed:
            return nil
        }
    }

    private func download(master: URL?, to destination: URL) async -> Bool {
        guard let master else { return false }
        do {
            try await HLSArtwork.downloadMP4(master: master, to: destination)
            return true
        } catch {
            log.error("animated download failed: \(error.localizedDescription, privacy: .public)")
            return false
        }
    }

    private enum CoverOutcome { case converted, notAnimated, failed }

    /// Fallback: the album's original cover may itself be an animated WebP/GIF.
    private func convertAnimatedCover(_ r: AnimatedArtworkRequest) async -> CoverOutcome {
        guard let coverArt = r.coverArt, !coverArt.isEmpty,
              let url = ArtworkLoader.shared.coverArtURL(id: coverArt, size: nil) else { return .failed }
        do {
            let (data, resp) = try await URLSession.shared.data(for: URLRequest(url: url, timeoutInterval: 30))
            if let http = resp as? HTTPURLResponse, http.statusCode != 200 { return .failed }
            guard AnimatedImageConverter.isAnimated(data) else { return .notAnimated }
            let part = directory.appendingPathComponent(UUID().uuidString + ".part.mp4")
            guard try await AnimatedImageConverter.convert(data: data, to: part) else { return .notAnimated }
            let destination = fileURL(r.albumId, "square")
            try? FileManager.default.removeItem(at: destination)
            try? FileManager.default.removeItem(at: lockFileURL(r.albumId, "square"))
            try FileManager.default.moveItem(at: part, to: destination)
            return .converted
        } catch {
            log.error("cover conversion failed: \(error.localizedDescription, privacy: .public)")
            return .failed
        }
    }

    // MARK: Files

    private func fileURL(_ albumId: String, _ variant: String, version: Int? = nil) -> URL {
        directory.appendingPathComponent(fileStem(albumId, variant, version: version) + ".mp4")
    }

    private func lockFileURL(_ albumId: String, _ variant: String) -> URL {
        directory.appendingPathComponent(fileStem(albumId, variant) + ".crop.mp4")
    }

    private func fileStem(_ albumId: String, _ variant: String, version: Int? = nil) -> String {
        let number = version ?? index[albumId]?.version ?? 0
        let suffix = number > 0 ? "~\(number)" : ""
        return "\(safeAlbumId(albumId))-\(variant)\(suffix)"
    }

    private func safeAlbumId(_ albumId: String) -> String {
        String(albumId.map { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" ? $0 : "_" })
    }

    private static func parse(_ name: String) -> (album: String, version: Int)? {
        var stem = name
        if stem.hasSuffix(".crop.mp4") {
            stem.removeLast(9)
        } else if stem.hasSuffix(".mp4") {
            stem.removeLast(4)
        } else {
            return nil
        }
        var version = 0
        if let mark = stem.lastIndex(of: "~") {
            version = Int(stem[stem.index(after: mark)...]) ?? 0
            stem = String(stem[..<mark])
        }
        for variant in ["-square", "-tall"] where stem.hasSuffix(variant) {
            return (String(stem.dropLast(variant.count)), version)
        }
        return nil
    }

    private func files() -> [URL] {
        (try? FileManager.default.contentsOfDirectory(
            at: directory, includingPropertiesForKeys: [.fileSizeKey, .contentModificationDateKey])) ?? []
    }

    /// Once per launch: what a killed app left half-written, and versions replaced since.
    private func removeLeftovers() {
        let entries = Dictionary(index.map { (safeAlbumId($0.key), $0.value) }, uniquingKeysWith: { first, _ in first })
        for file in files() {
            let name = file.lastPathComponent
            var stale = name.hasSuffix(".part.mp4")
            if !stale, let parsed = Self.parse(name), let entry = entries[parsed.album] {
                stale = !entry.found || (entry.version ?? 0) != parsed.version
            }
            if stale { try? FileManager.default.removeItem(at: file) }
        }
    }

    /// Keeps the cache under its size limit, dropping the albums unused the longest.
    private func trim() {
        var albums: [String: (bytes: Int64, used: Date, files: [URL])] = [:]
        for file in files() {
            guard let parsed = Self.parse(file.lastPathComponent) else { continue }
            let values = try? file.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey])
            var album = albums[parsed.album] ?? (0, .distantPast, [])
            album.bytes += Int64(values?.fileSize ?? 0)
            album.used = max(album.used, values?.contentModificationDate ?? .distantPast)
            album.files.append(file)
            albums[parsed.album] = album
        }
        var total = albums.values.reduce(Int64(0)) { $0 + $1.bytes }
        guard total > Self.sizeLimit else { return }
        for (key, entry) in index {
            guard let used = entry.lastUsed else { continue }
            let safe = safeAlbumId(key)
            if let album = albums[safe] { albums[safe]?.used = max(album.used, used) }
        }
        // Never what was used in the last hour: it may be on screen.
        let recent = Date().addingTimeInterval(-3600)
        for (safe, album) in albums.sorted(by: { $0.value.used < $1.value.used }) where album.used < recent {
            guard total > Self.sizeLimit * 4 / 5 else { break }
            for file in album.files { try? FileManager.default.removeItem(at: file) }
            total -= album.bytes
            for key in index.keys.filter({ safeAlbumId($0) == safe }) { index.removeValue(forKey: key) }
        }
        saveIndex()
    }

    // MARK: Index persistence

    private var indexURL: URL { directory.appendingPathComponent("index.json") }

    private func loadIndexIfNeeded() {
        guard !indexLoaded else { return }
        indexLoaded = true
        if let data = try? Data(contentsOf: indexURL) {
            index = (try? JSONDecoder().decode([String: Entry].self, from: data)) ?? [:]
        }
        removeLeftovers()
        trim()
    }

    private func record(_ albumId: String, _ entry: Entry) {
        loadIndexIfNeeded()
        var entry = entry
        // The version names the files on disk: a new record must not forget it.
        entry.version = entry.version ?? index[albumId]?.version
        index[albumId] = entry
        saveIndex()
    }

    private func saveIndex() {
        do {
            let data = try JSONEncoder().encode(index)
            try data.write(to: indexURL, options: .atomic)
        } catch {
            log.error("index write failed: \(error.localizedDescription, privacy: .public)")
        }
    }
}
