import Foundation

enum YouTubeError: LocalizedError {
    case disabled(String?)
    case unavailable(String)
    case http(Int)
    case preparationFailed(String)
    case invalidResponse
    case unsupportedRangeResponse
    case representationChanged

    var errorDescription: String? {
        switch self {
        case .disabled(let message): message ?? "YouTube Music is turned off for now."
        case .unavailable(let reason): reason
        case .http(let code): "YouTube Music answered with HTTP \(code)."
        case .preparationFailed(let message): message
        case .invalidResponse: "YouTube Music sent something unexpected."
        case .unsupportedRangeResponse: "The YouTube audio server did not honor a byte-range request. Retry playback."
        case .representationChanged: "The YouTube audio changed while recovering. Retry playback."
        }
    }
}

/// User-initiated playback through the official visible player.
struct YouTubePlayerLink: Identifiable {
    let id: UUID
    let embed: URL
    let music: URL

    init?(entryID: UUID, videoID: String, position: TimeInterval) {
        guard videoID.utf8.count == 11,
              videoID.utf8.allSatisfy({ (65...90).contains($0) || (97...122).contains($0)
                  || (48...57).contains($0) || $0 == 45 || $0 == 95 }) else { return nil }
        let seconds = Int(position.isFinite ? min(max(position, 0), Double(Int32.max)) : 0)
        guard let embed = URL(string: "https://www.youtube.com/embed/\(videoID)?playsinline=1&start=\(seconds)"),
              let music = URL(string: "https://music.youtube.com/watch?v=\(videoID)") else { return nil }
        self.id = entryID
        self.embed = embed
        self.music = music
    }
}

/// A direct audio URL minted by one InnerTube client. Media requests must send the same user agent.
struct YTStream: Sendable {
    static let serverTimeout: TimeInterval = 120
    var url: URL
    var userAgent: String?
    var contentLength: Int64?
    var client: String
    var expires: Date
    /// YouTube's media servers cap one request; bigger reads are split into ranges of this size.
    var chunkSize: Int64
    var itag: Int? = nil
    /// `url` is an HLS audio playlist, not a file that can be read in ranges.
    var playlist = false

    func request(range: ClosedRange<Int64>?) -> URLRequest {
        // A cold server cache may need to fill before it can serve a range.
        var request = URLRequest(url: url, timeoutInterval: client == "server" ? Self.serverTimeout : 30)
        request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        if let userAgent { request.setValue(userAgent, forHTTPHeaderField: "User-Agent") }
        if let range { request.setValue("bytes=\(range.lowerBound)-\(range.upperBound)", forHTTPHeaderField: "Range") }
        return request
    }
}

/// The first bytes of a stream, fetched while checking that its URL works. AVPlayer's first reads are answered
/// from memory, so a song starts without another round trip to googlevideo.
struct YTHead: Sendable {
    let url: URL
    let data: Data
    let entityTag: String?
    let total: Int64

    static func verified(url: URL, chunk: YouTubeRangeTransfer.Chunk) throws -> YTHead {
        // A successful HTTP response can still be an error document.
        guard chunk.data.count >= 12, chunk.data.dropFirst(4).prefix(4).elementsEqual("ftyp".utf8) else {
            throw YouTubeError.invalidResponse
        }
        return YTHead(url: url, data: chunk.data, entityTag: chunk.entityTag, total: chunk.total)
    }
}

/// Try alternate AAC encodings advertised for the same playable upload. A failed
/// preferred URL must not discard the other formats in the player response.
struct VerifiedStream: Sendable {
    let stream: YTStream
    /// nil for HLS: AVPlayer loads that itself.
    let head: YTHead?

    /// In some visitor sessions YouTube serves a direct link only up to here and answers 403 for the rest.
    private static let enforcedOffset: Int64 = 1 << 20

    /// The first bytes alone don't prove a link plays: also read just past the enforced offset.
    private static func checkBeyondEnforcedOffset(_ stream: YTStream, total: Int64?) async throws {
        guard let total, total > enforcedOffset + 2 else { return }
        let start = min(total - 2, enforcedOffset + (512 << 10))
        _ = try await YouTubeRangeTransfer.shared.fetch(stream, range: start...(start + 1), strict: true, allowCapped: true)
    }

    static func firstPlayable(_ streams: [YTStream], avoiding failedTag: Int?) async throws -> VerifiedStream {
        var seen = Set<URL>()
        var choices = streams.filter { seen.insert($0.url).inserted }
        if let failedTag {
            choices = choices.filter { $0.itag != failedTag } + choices.filter { $0.itag == failedTag }
        }
        var lastError: Error = YouTubeError.invalidResponse
        let candidates = choices.prefix(3)
        for (index, candidate) in candidates.enumerated() {
            var stream = candidate
            try Task.checkCancellation()
            do {
                // Don't spend the player's deadline retrying a bad link while another
                // encoding of this same upload is available.
                let transfer = YouTubeRangeTransfer.shared
                let advertised = stream.contentLength
                let checked = stream
                async let beyond: Void = checkBeyondEnforcedOffset(checked, total: advertised)
                let chunk: YouTubeRangeTransfer.Chunk
                if index + 1 < candidates.count {
                    chunk = try await transfer.fetch(stream, range: 0...32767, strict: true, allowCapped: true)
                } else {
                    chunk = try await transfer.playbackChunk(stream, range: 0...32767)
                }
                let head = try YTHead.verified(url: stream.url, chunk: chunk)
                stream.contentLength = head.total
                try await beyond
                if advertised == nil { try await checkBeyondEnforcedOffset(stream, total: head.total) }
                return VerifiedStream(stream: stream, head: head)
            } catch {
                try Task.checkCancellation()
                if case .http(let status)? = error as? YouTubeError, status == 401 || status == 403 { throw error }
                lastError = error
            }
        }
        throw lastError
    }
}

/// YouTube Music over InnerTube: catalog (WEB_REMIX) and audio streams (player clients from `YouTubeConfig`).
/// A visitor session (cookies + visitorData, like a fresh browser) keeps the player API from asking to sign in.
actor YouTubeMusic {
    static let shared = YouTubeMusic()

    typealias JSON = [String: Any]

    private let session: URLSession
    private var visitorData: String?
    private var visitorFetched: Date = .distantPast
    private var visitorTask: Task<String?, Never>?
    private var streams: [String: YTStream] = [:]
    private var rejected: [String: [String: Date]] = [:]
    private struct Resolution {
        let id: UUID
        let task: Task<Void, Never>
        var waiters: [UUID: CheckedContinuation<YTStream, Error>]
    }

    private var resolving: [String: Resolution] = [:]
    private var feedCache: [String: (feed: YTDiscoverFeed, fetchedAt: Date)] = [:]
    private var moodSectionsCache: (sections: [YTMoodGenreSection], fetchedAt: Date)? = nil
    /// Persisted so the first song after a launch asks the client that worked last time instead of walking
    /// the configured order through clients that currently fail.
    private var lastGoodClient: String? {
        didSet {
            if lastGoodClient != oldValue { UserDefaults.standard.set(lastGoodClient, forKey: Self.lastGoodClientKey) }
        }
    }
    private var heads: [String: YTHead] = [:]
    private var headOrder: [String] = []
    private var store: YouTubeConfigStore { .shared }
    private static let lastGoodClientKey = "youtube.lastGoodClient"
    private var failedFormats: [String: (tag: Int, until: Date)] = [:]
    private var playlistFailedAt: [String: Date] = [:]
    private static let maxHeads = 8

    private init() {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpCookieAcceptPolicy = .always
        configuration.timeoutIntervalForRequest = 20
        session = URLSession(configuration: configuration)
        lastGoodClient = UserDefaults.standard.string(forKey: Self.lastGoodClientKey)
    }

    private var didScheduleWarmUp = false

    func scheduleWarmUp() {
        guard !didScheduleWarmUp else { return }
        didScheduleWarmUp = true
        Task(priority: .utility) {
            await warmUp()
        }
    }

    /// Start the visitor session before the first YouTube song is played, so that play is one API call.
    func warmUp() async {
        let config = await store.current()
        guard !config.disabled else { return }
        _ = await visitor()
    }

    /// Resolve a song that is about to play (its stream and first bytes). Failures only cost the head start:
    /// playing the song resolves again and reports the error then.
    func prefetch(videoId: String) async {
        do {
            _ = try await stream(videoId: videoId)
            try Task.checkCancellation()
        } catch {
            if !Task.isCancelled {
                Log.playback.info("YouTube \(videoId): prefetch failed: \(error.localizedDescription)")
            }
        }
    }

    /// The prefetched first bytes of `videoId`, if they came from this exact stream URL.
    func head(videoId: String, url: URL) -> YTHead? {
        guard let head = heads[videoId], head.url == url else { return nil }
        return head
    }

    private func storeHead(_ head: YTHead, videoId: String) {
        heads[videoId] = head
        headOrder.removeAll { $0 == videoId }
        headOrder.append(videoId)
        while headOrder.count > Self.maxHeads { heads[headOrder.removeFirst()] = nil }
    }

    // MARK: Catalog

    func search(_ query: String) async throws -> YTSearchResults {
        YouTubeParser.mixedSearch(try await call("search", ["query": query]))
    }

    func searchCategory(_ category: YTSearchCategory, query: String, continuation: String? = nil) async throws -> YTSearchPage {
        let config = await store.current()
        if config.disabled { throw YouTubeError.disabled(config.message) }
        guard let params = config.searchParams[category.rawValue] else { throw YouTubeError.invalidResponse }
        let response = try await call("search", ["query": query, "params": params], continuation: continuation)
        return YouTubeParser.searchPage(response, continuing: continuation != nil)
    }

    func searchSongs(_ query: String) async throws -> [YTSong] {
        let page = try await searchCategory(.songs, query: query)
        return page.items.compactMap { if case .song(let song) = $0 { return song }; return nil }
    }

    func suggestions(_ query: String) async throws -> [String] {
        YouTubeParser.suggestions(try await call("music/get_search_suggestions", ["input": query]))
    }

    func album(_ browseId: String) async throws -> YTAlbumPage {
        guard let page = YouTubeParser.album(try await browse(browseId), browseId: browseId) else {
            throw YouTubeError.invalidResponse
        }
        return page
    }

    func artist(_ browseId: String) async throws -> YTArtistPage {
        guard var page = YouTubeParser.artist(try await browse(browseId), browseId: browseId) else {
            throw YouTubeError.invalidResponse
        }
        // Artist pages list plays instead of lengths; the "Top songs" playlist behind the header has them.
        if page.topSongs.contains(where: { $0.duration == nil }), let more = page.topSongsMore,
           let full = try? await songs(more) {
            let lengths = Dictionary(full.compactMap { s in s.duration.map { (s.videoId, $0) } }, uniquingKeysWith: { a, _ in a })
            for i in page.topSongs.indices where page.topSongs[i].duration == nil {
                page.topSongs[i].duration = lengths[page.topSongs[i].videoId]
            }
        }
        return page
    }

    func playlist(_ browseId: String) async throws -> YTPlaylistPage {
        let id = browseId.hasPrefix("VL") || browseId.hasPrefix("MPRE") || browseId.hasPrefix("FE") ? browseId : "VL" + browseId
        guard let page = YouTubeParser.playlist(try await browse(id), browseId: browseId) else {
            throw YouTubeError.invalidResponse
        }
        return page
    }

    func continuePlaylist(token: String) async throws -> (songs: [YTSong], continuation: String?) {
        YouTubeParser.continuationSongs(
            try await call("browse", ["continuation": token], continuation: token)
        )
    }

    func grid(_ target: YTBrowseTarget) async throws -> YTBrowseGrid {
        YouTubeParser.grid(try await browse(target.browseId, params: target.params))
    }

    /// Songs behind a "Top songs ›" link (a playlist).
    func songs(_ target: YTBrowseTarget) async throws -> [YTSong] {
        let root = try await browse(target.browseId, params: target.params)
        return YouTubeParser.items(in: root).compactMap { if case .song(let s) = $0 { return s } else { return nil } }
    }

    /// YouTube Music's endless radio for a song (the seed first).
    func radio(videoId: String) async throws -> [YTSong] {
        let root = try await call("next", ["videoId": videoId, "playlistId": "RDAMVM" + videoId, "isAudioOnly": true,
                                           "enablePersistentPlaylistPanel": true, "tunerSettingValue": "AUTOMIX_SETTING_NORMAL"])
        return YouTubeParser.radio(root)
    }

    /// Songs in the style of `song`, without other versions of it. See `YouTubeRadioSeed` for why this is not
    /// simply `radio(videoId:)`.
    func similarSongs(to song: Song) async throws -> [YTSong] {
        guard let videoId = song.youTubeVideoId else { return [] }
        let direct = try await radio(videoId: videoId)
        let seed = direct.first { $0.videoId == videoId }
        let title = seed?.title ?? song.title
        let artist = seed?.artistLine ?? song.artist ?? ""
        var picks = direct
        var sameSongTitles = [title]
        var officialId: String?
        if seed?.isVideo ?? true || direct.count <= YouTubeRadioSeed.unrelatedLimit {
            do {
                let results = try await searchSongs(YouTubeRadioSeed.query(title: title, artist: artist))
                let match = YouTubeRadioSeed.official(title: title, artist: artist, in: results)
                if let match, match.song.videoId != videoId {
                    picks = try await radio(videoId: match.song.videoId)
                }
                if let match, match.isSameSong {
                    sameSongTitles.append(match.song.title)
                    officialId = match.song.videoId
                }
                if picks.count <= YouTubeRadioSeed.unrelatedLimit {
                    let name = match?.song.artistLine ?? ""
                    let related = name.isEmpty ? results : try await searchSongs(name)
                    if !related.isEmpty { picks = related }
                }
            } catch {
                try Task.checkCancellation()
                Log.playback.error("YouTube \(videoId): official song lookup failed: \(error.localizedDescription)")
                picks = direct
            }
        }
        return picks.filter { pick in
            pick.videoId != videoId && pick.videoId != officialId
                && !sameSongTitles.contains { YouTubeRadioSeed.isSameSong(pick.title, as: $0) }
        }
    }

    /// Plain lyrics from YouTube Music's Lyrics tab (unsynced).
    func lyrics(videoId: String) async throws -> String? {
        let next = try await call("next", ["videoId": videoId, "isAudioOnly": true])
        guard let id = YouTubeParser.lyricsBrowseId(next) else { return nil }
        return YouTubeParser.lyricsText(try await browse(id))
    }

    // MARK: Discovery & Browse (BitChord-aligned)

    private static let cacheTTL: TimeInterval = 600

    func home(params: String? = nil, forceRefresh: Bool = false) async throws -> YTDiscoverFeed {
        let key = "home:\(params ?? "")"
        if !forceRefresh, let cached = feedCache[key], Date().timeIntervalSince(cached.fetchedAt) < Self.cacheTTL {
            return cached.feed
        }
        let root = try await browse("FEmusic_home", params: params)
        let feed = YouTubeParser.discoverFeed(root)
        feedCache[key] = (feed, Date())
        return feed
    }

    func continueHome(token: String) async throws -> (shelves: [YTShelf], continuation: String?) {
        let root = try await call("browse", ["continuation": token], continuation: token)
        return YouTubeParser.discoverContinuation(root)
    }

    func explore(forceRefresh: Bool = false) async throws -> YTDiscoverFeed {
        let key = "explore"
        if !forceRefresh, let cached = feedCache[key], Date().timeIntervalSince(cached.fetchedAt) < Self.cacheTTL {
            return cached.feed
        }
        let root = try await browse("FEmusic_explore")
        let feed = YouTubeParser.discoverFeed(root)
        feedCache[key] = (feed, Date())
        return feed
    }

    func newReleases(forceRefresh: Bool = false) async throws -> YTDiscoverFeed {
        let key = "new_releases"
        if !forceRefresh, let cached = feedCache[key], Date().timeIntervalSince(cached.fetchedAt) < Self.cacheTTL {
            return cached.feed
        }
        let root = try await browse("FEmusic_new_releases")
        let feed = YouTubeParser.discoverFeed(root)
        feedCache[key] = (feed, Date())
        return feed
    }

    func charts(forceRefresh: Bool = false) async throws -> YTDiscoverFeed {
        let key = "charts"
        if !forceRefresh, let cached = feedCache[key], Date().timeIntervalSince(cached.fetchedAt) < Self.cacheTTL {
            return cached.feed
        }
        let root = try await browse("FEmusic_charts")
        let feed = YouTubeParser.discoverFeed(root)
        feedCache[key] = (feed, Date())
        return feed
    }

    func moodsAndGenres(forceRefresh: Bool = false) async throws -> [YTMoodGenreSection] {
        if !forceRefresh, let cached = moodSectionsCache, Date().timeIntervalSince(cached.fetchedAt) < Self.cacheTTL {
            return cached.sections
        }
        let root = try await browse("FEmusic_moods_and_genres")
        let sections = YouTubeParser.moodAndGenres(root)
        moodSectionsCache = (sections, Date())
        return sections
    }

    func category(_ target: YTBrowseTarget, forceRefresh: Bool = false) async throws -> YTDiscoverFeed {
        let key = "cat:\(target.browseId):\(target.params ?? "")"
        if !forceRefresh, let cached = feedCache[key], Date().timeIntervalSince(cached.fetchedAt) < Self.cacheTTL {
            return cached.feed
        }
        let root = try await browse(target.browseId, params: target.params)
        let feed = YouTubeParser.discoverFeed(root)
        feedCache[key] = (feed, Date())
        return feed
    }

    private func browse(_ browseId: String, params: String? = nil) async throws -> JSON {
        var body: JSON = ["browseId": browseId]
        if let params { body["params"] = params }
        return try await call("browse", body)
    }

    private func call(_ endpoint: String, _ body: JSON, continuation: String? = nil) async throws -> JSON {
        let config = await store.current()
        if config.disabled { throw YouTubeError.disabled(config.message) }
        let client = config.music
        // The first search can run while the optional visitor session warms up.
        let visitor: String?
        if endpoint == "search", continuation == nil, visitorData == nil {
            Task { _ = await self.visitor() }
            visitor = nil
        } else {
            visitor = await self.visitor()
        }
        try Task.checkCancellation()
        var payload = body
        payload["context"] = client.context(visitorData: visitor)
        do {
            return try await post(endpoint, payload, client: client, visitor: visitor, continuation: continuation)
        } catch YouTubeError.http(let code) where code == 400 || code == 403 {
            try Task.checkCancellation()
            if endpoint == "search", visitor == nil, let freshVisitor = await self.visitor() {
                try Task.checkCancellation()
                payload["context"] = client.context(visitorData: freshVisitor)
                return try await post(endpoint, payload, client: client, visitor: freshVisitor, continuation: continuation)
            }
            // Usually an outdated client version: pick up a fix and try once more.
            guard await store.refreshAfterFailure() else { throw YouTubeError.http(code) }
            let fresh = await store.config.music
            payload["context"] = fresh.context(visitorData: visitor)
            return try await post(endpoint, payload, client: fresh, visitor: visitor, continuation: continuation)
        }
    }

    private func post(_ endpoint: String, _ payload: JSON, client: YouTubeClientProfile, visitor: String?,
                      timeout: TimeInterval = 20, continuation: String? = nil) async throws -> JSON {
        var components = URLComponents()
        components.scheme = "https"
        components.host = client.host
        components.path = "/youtubei/v1/" + endpoint
        components.queryItems = [URLQueryItem(name: "prettyPrint", value: "false")]
        if let continuation {
            let token = continuation.removingPercentEncoding ?? continuation
            components.queryItems?.append(URLQueryItem(name: "ctoken", value: token))
            components.queryItems?.append(URLQueryItem(name: "continuation", value: token))
            components.percentEncodedQuery = components.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        }
        guard let url = components.url else { throw YouTubeError.invalidResponse }
        var request = URLRequest(url: url, timeoutInterval: timeout)
        request.httpMethod = "POST"
        request.httpBody = try JSONSerialization.data(withJSONObject: payload)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(client.userAgent.isEmpty ? YouTubeConfig.webUserAgent : client.userAgent, forHTTPHeaderField: "User-Agent")
        request.setValue(String(client.id), forHTTPHeaderField: "X-YouTube-Client-Name")
        request.setValue(client.version, forHTTPHeaderField: "X-YouTube-Client-Version")
        let origin = client.host == "music.youtube.com" ? "https://music.youtube.com" : "https://www.youtube.com"
        request.setValue(origin, forHTTPHeaderField: "Origin")
        request.setValue(origin + "/", forHTTPHeaderField: "Referer")
        if let visitor { request.setValue(visitor, forHTTPHeaderField: "X-Goog-Visitor-Id") }
        let (data, response) = try await session.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200 else { throw YouTubeError.http(status) }
        guard let json = try JSONSerialization.jsonObject(with: data) as? JSON else { throw YouTubeError.invalidResponse }
        return json
    }

    // MARK: Visitor session

    private func visitor(forceNew: Bool = false) async -> String? {
        if !forceNew, let visitorData, Date().timeIntervalSince(visitorFetched) < 6 * 3600 { return visitorData }
        if let visitorTask { return await visitorTask.value }
        let session = session
        let task = Task<String?, Never> { await Self.fetchVisitor(session: session) }
        visitorTask = task
        let value = await task.value
        visitorTask = nil
        if let value {
            visitorData = value
            visitorFetched = Date()
        }
        return value ?? visitorData
    }

    private static func fetchVisitor(session: URLSession) async -> String? {
        for page in ["https://www.youtube.com/sw.js_data", "https://www.youtube.com/embed/jNQXAC9IVRw"] {
            guard let url = URL(string: page) else { continue }
            var request = URLRequest(url: url, timeoutInterval: 2)
            request.setValue(YouTubeConfig.webUserAgent, forHTTPHeaderField: "User-Agent")
            request.setValue("PREF=hl=en&tz=UTC; SOCS=CAI", forHTTPHeaderField: "Cookie")
            do {
                let (data, _) = try await session.data(for: request)
                guard let text = String(data: data, encoding: .utf8) else { continue }
                if let match = firstMatch(#""(?:VISITOR_DATA|visitorData)":"([^"]+)""#, in: text) { return match }
                // sw.js_data is ")]}'" + a nested JSON array; the visitor id is its first "Cg…" string.
                if let match = firstMatch(#""(Cg[A-Za-z0-9_%-]{20,}={0,2})""#, in: text) { return match }
            } catch {
                Log.api.warning("YouTube visitor session from \(url.path) failed: \(error.localizedDescription)")
            }
        }
        return nil
    }

    private static func firstMatch(_ pattern: String, in text: String) -> String? {
        guard let re = try? NSRegularExpression(pattern: pattern),
              let m = re.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)),
              let r = Range(m.range(at: 1), in: text) else { return nil }
        return String(text[r])
    }

    // MARK: Streams

    /// The recording's HLS audio, or a direct link once the origin has served its first range.
    func stream(videoId: String) async throws -> YTStream {
        try Task.checkCancellation()
        if let cached = streams[videoId] {
            if cached.expires > Date().addingTimeInterval(300) { return cached }
            invalidate(videoId: videoId)
        }
        let waiter = UUID()
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                if Task.isCancelled {
                    continuation.resume(throwing: CancellationError())
                } else if resolving[videoId] != nil {
                    resolving[videoId]?.waiters[waiter] = continuation
                } else {
                    let id = UUID()
                    let task = Task {
                        let result: Result<YTStream, Error>
                        do { result = .success(try await resolveStream(videoId)) }
                        catch { result = .failure(error) }
                        finishResolution(videoId: videoId, id: id, result: result)
                    }
                    resolving[videoId] = Resolution(id: id, task: task, waiters: [waiter: continuation])
                }
            }
        } onCancel: {
            Task { await self.cancelWaiter(videoId: videoId, waiter: waiter) }
        }
    }

    private func cancelWaiter(videoId: String, waiter: UUID) {
        guard var resolution = resolving[videoId], let continuation = resolution.waiters.removeValue(forKey: waiter) else {
            return
        }
        if resolution.waiters.isEmpty {
            resolving[videoId] = nil
            resolution.task.cancel()
        } else {
            resolving[videoId] = resolution
        }
        continuation.resume(throwing: CancellationError())
    }

    private func finishResolution(videoId: String, id: UUID, result: Result<YTStream, Error>) {
        guard let resolution = resolving[videoId], resolution.id == id else { return }
        resolving[videoId] = nil
        if case .success(let stream) = result, stream.client != "server" {
            trimStreams()
            streams[videoId] = stream
        }
        for continuation in resolution.waiters.values { continuation.resume(with: result) }
    }

    private func trimStreams() {
        let now = Date()
        failedFormats = failedFormats.filter { $0.value.until > now }
        playlistFailedAt = playlistFailedAt.filter { $0.value > now.addingTimeInterval(-60) }
        let live = streams.filter { $0.value.expires > now }
        let removed = Set(streams.keys).subtracting(
            live.sorted { $0.value.expires > $1.value.expires }.prefix(199).map(\.key))
        for id in removed { invalidate(videoId: id) }
        rejected = rejected.compactMapValues { clients in
            let recent = clients.filter { $0.value > now }
            return recent.isEmpty ? nil : recent
        }
    }

    func invalidate(videoId: String) {
        streams[videoId] = nil
        heads[videoId] = nil
        headOrder.removeAll { $0 == videoId }
    }

    func invalidate(videoId: String, matchingURL: URL) {
        guard streams[videoId]?.url == matchingURL else { return }
        invalidate(videoId: videoId)
    }

    func prepareRetry(videoId: String, failed: YTStream) {
        // A parallel range renewal may already have verified a replacement.
        if let current = streams[videoId], current.url != failed.url { return }
        // An expired link says nothing about its encoding, and one HLS failure is usually the network:
        // dropping to the smaller rendition right away would cost quality for the rest of a long recording.
        let now = Date()
        let firstPlaylistFailure = failed.playlist && (playlistFailedAt[videoId] ?? .distantPast) < now.addingTimeInterval(-60)
        if failed.playlist { playlistFailedAt[videoId] = now }
        if let tag = failed.itag, failed.expires > now, !firstPlaylistFailure {
            failedFormats[videoId] = (tag, Date().addingTimeInterval(60))
        }
        invalidate(videoId: videoId, matchingURL: failed.url)
    }

    func reject(videoId: String, stream: YTStream) {
        guard streams[videoId]?.url == stream.url else { return }
        rejected[videoId, default: [:]][stream.client] = Date().addingTimeInterval(30)
        invalidate(videoId: videoId)
    }

    func renew(videoId: String, expired: YTStream, status: Int) async throws -> YTStream {
        if let cached = streams[videoId], cached.url != expired.url { return cached }
        if status == 403 {
            reject(videoId: videoId, stream: expired)
        } else if streams[videoId]?.url == expired.url {
            invalidate(videoId: videoId)
        }
        let replacement = try await stream(videoId: videoId)
        if replacement.url != expired.url { return replacement }
        reject(videoId: videoId, stream: replacement)
        return try await stream(videoId: videoId)
    }

    private func resolveStream(_ videoId: String) async throws -> YTStream {
        let config = await store.current()
        if config.disabled { throw YouTubeError.disabled(config.message) }
        // A cold player request can get LOGIN_REQUIRED before session warm-up completes.
        // Pass the joined task's result directly, even if its owner hasn't cached it yet.
        let sessionVisitor = await visitor()
        try Task.checkCancellation()
        var reasons: [String] = []
        var answered = false, offline = false
        if let stream = await tryClients(videoId, config: config, visitor: sessionVisitor, reasons: &reasons,
                                         answered: &answered, offline: &offline) { return stream }
        try Task.checkCancellation()
        if let stream = await serverStream(videoId: videoId) {
            Task { _ = await store.refreshAfterFailure() }
            Log.playback.info("YouTube \(videoId): using the AutoMix server (\(reasons.joined(separator: "; ")))")
            return stream
        }
        let refreshed = await store.refreshAfterFailure()
        if reasons.contains(where: { $0.contains("LOGIN_REQUIRED") }) {
            let freshVisitor = await visitor(forceNew: true)
            if let stream = await tryClients(videoId, config: await store.config, visitor: freshVisitor, reasons: &reasons,
                                             answered: &answered, offline: &offline) { return stream }
        } else if refreshed, let stream = await tryClients(videoId, config: await store.config, visitor: sessionVisitor,
                                                           reasons: &reasons, answered: &answered, offline: &offline) {
            return stream
        }
        // Nobody could be reached: that is the network, not the song.
        if offline, !answered { throw URLError(.notConnectedToInternet) }
        // Reasons read "client: reason"; the client only matters in the log.
        let reason = reasons.last.map { $0.split(separator: ":", maxSplits: 1).last.map(String.init) ?? $0 }
        throw YouTubeError.unavailable(reason?.trimmingCharacters(in: .whitespaces)
                                       ?? "YouTube Music has no playable audio for this song.")
    }

    func serverStream(videoId: String) async -> YTStream? {
        guard let url = await store.server("yt/audio/\(videoId)") else { return nil }
        return YTStream(url: url, userAgent: nil, contentLength: nil, client: "server",
                        expires: .distantFuture, chunkSize: 2 << 20)
    }

    private enum Candidate: Sendable {
        case stream(VerifiedStream)
        case failed(String, offline: Bool)
    }

    /// The request never got an answer (as opposed to YouTube saying no).
    private static func isUnreachable(_ error: Error) -> Bool {
        guard let code = (error as? URLError)?.code else { return false }
        return [.timedOut, .cannotFindHost, .cannotConnectToHost, .networkConnectionLost, .dnsLookupFailed,
                .notConnectedToInternet, .internationalRoamingOff, .dataNotAllowed, .secureConnectionFailed].contains(code)
    }

    private func tryClients(_ videoId: String, config: YouTubeConfig, visitor: String?, reasons: inout [String],
                            answered: inout Bool, offline: inout Bool) async -> YTStream? {
        var order = config.playerOrder
        if let lastGoodClient, let index = order.firstIndex(of: lastGoodClient) {
            order.remove(at: index)
            order.insert(lastGoodClient, at: 0)
        }
        let now = Date()
        let clients = order.compactMap { key -> (String, YouTubeClientProfile)? in
            guard (rejected[videoId]?[key] ?? .distantPast) <= now, let profile = config.client(key) else { return nil }
            return (key, profile)
        }
        let preferred = lastGoodClient
        for start in stride(from: 0, to: clients.count, by: 3) {
            if Task.isCancelled { return nil }
            let batch = clients[start ..< min(start + 3, clients.count)]
            let winner = await withTaskGroup(of: Candidate.self) { group -> (VerifiedStream?, [String], [Bool]) in
                for (key, profile) in batch {
                    group.addTask {
                        do {
                            if let preferred, key != preferred, batch.first?.0 == preferred {
                                try await Task.sleep(for: .milliseconds(80))
                            }
                            return .stream(try await self.timedPlayer(videoId, key: key, client: profile, visitor: visitor))
                        } catch {
                            return .failed("\(key): \(error.localizedDescription)",
                                           offline: Self.isUnreachable(error))
                        }
                    }
                }
                var failures: [String] = []
                var unreachable: [Bool] = []
                var longFile: VerifiedStream?
                for await candidate in group {
                    switch candidate {
                    case .stream(let stream):
                        // A long direct file takes minutes to start: give the other clients the chance to offer HLS.
                        if !stream.stream.playlist, (stream.stream.contentLength ?? 0) > Self.practicalFileLength {
                            longFile = longFile ?? stream
                            continue
                        }
                        group.cancelAll()
                        return (stream, failures, unreachable)
                    case .failed(let reason, let network):
                        failures.append(reason)
                        unreachable.append(network)
                    }
                }
                return (longFile, failures, unreachable)
            }
            reasons.append(contentsOf: winner.1)
            if winner.2.contains(true) { offline = true }
            if winner.2.contains(false) { answered = true }
            if let winner = winner.0, !Task.isCancelled {
                lastGoodClient = winner.stream.client
                if let head = winner.head { storeHead(head, videoId: videoId) }
                return winner.stream
            }
        }
        return nil
    }

    private func timedPlayer(_ videoId: String, key: String, client: YouTubeClientProfile,
                             visitor: String?) async throws -> VerifiedStream {
        let recent = failedFormats[videoId]
        let avoid = (recent?.until ?? .distantPast) > Date() ? recent?.tag : nil
        return try await withThrowingTaskGroup(of: VerifiedStream.self) { group in
            group.addTask {
                let source = try await self.player(videoId, key: key, client: client, visitor: visitor)
                return try await self.verify(source, videoId: videoId, key: key, client: client, avoiding: avoid)
            }
            group.addTask {
                try await Task.sleep(for: .seconds(10))
                throw URLError(.timedOut)
            }
            defer { group.cancelAll() }
            guard let stream = try await group.next() else { throw CancellationError() }
            return stream
        }
    }

    /// What one player response offers: the HLS manifest of the recording, and direct AAC files.
    private struct PlayerSource: Sendable {
        let direct: [YTStream]
        let manifest: URL?
    }

    /// AVPlayer reads a direct file to its end before playing it, so past this size (about 20 minutes) one is a last resort.
    private static let practicalFileLength: Int64 = 20 << 20

    /// HLS first. A direct file stands in when there is no manifest, or when the HLS audio just failed and the file is small.
    private func verify(_ source: PlayerSource, videoId: String, key: String, client: YouTubeClientProfile,
                        avoiding failedTag: Int?) async throws -> VerifiedStream {
        guard let manifest = source.manifest else {
            return try await VerifiedStream.firstPlayable(source.direct, avoiding: failedTag)
        }
        let small = source.direct.filter { ($0.contentLength ?? .max) <= Self.practicalFileLength }
        if let failedTag, YouTubeHLS.itags.contains(failedTag), !small.isEmpty {
            do {
                return try await VerifiedStream.firstPlayable(small, avoiding: nil)
            } catch {
                try Task.checkCancellation()
                Log.playback.info("YouTube \(videoId): direct audio refused (\(error.localizedDescription)), using HLS")
            }
        }
        do {
            let userAgent = client.userAgent.isEmpty ? nil : client.userAgent
            let stream = try await YouTubeHLS.stream(manifest: manifest, client: key, userAgent: userAgent, avoiding: failedTag)
            return VerifiedStream(stream: stream, head: nil)
        } catch {
            try Task.checkCancellation()
            guard !source.direct.isEmpty else { throw error }
            Log.playback.info("YouTube \(videoId): no HLS audio (\(error.localizedDescription)), using a direct link")
            return try await VerifiedStream.firstPlayable(source.direct, avoiding: failedTag)
        }
    }

    private func player(_ videoId: String, key: String, client: YouTubeClientProfile, visitor: String?) async throws -> PlayerSource {
        var payload: JSON = ["videoId": videoId, "contentCheckOk": true, "racyCheckOk": true]
        payload["context"] = client.context(visitorData: visitor)
        let root = try await post("player", payload, client: client, visitor: visitor, timeout: 8)
        let status = YouTubeParser.dig(root, "playabilityStatus", "status") as? String ?? "?"
        guard status == "OK" else {
            let reason = YouTubeParser.dig(root, "playabilityStatus", "reason") as? String ?? status
            throw YouTubeError.unavailable(status == "LOGIN_REQUIRED" ? "\(status): \(reason)" : reason)
        }
        if let returned = YouTubeParser.dig(root, "videoDetails", "videoId") as? String, returned != videoId {
            throw YouTubeError.invalidResponse
        }
        let manifest = (YouTubeParser.dig(root, "streamingData", "hlsManifestUrl") as? String)
            .flatMap { URL(string: $0) }.flatMap { $0.scheme == "https" ? $0 : nil }
        let direct: [YTStream]
        do { direct = try audioStreams(root, key: key, client: client) }
        catch { if manifest == nil { throw error }; direct = [] }
        return PlayerSource(direct: direct, manifest: manifest)
    }

    private func audioStreams(_ root: JSON, key: String, client: YouTubeClientProfile) throws -> [YTStream] {
        let formats = YouTubeParser.dig(root, "streamingData", "adaptiveFormats") as? [JSON] ?? []
        let all = formats.filter { ($0["mimeType"] as? String)?.hasPrefix("audio/mp4") == true && $0["url"] != nil }
        // The same itag can also be listed for dubbed languages and as a volume-compressed copy.
        let original = all.filter {
            YouTubeParser.dig($0, "audioTrack", "audioIsDefault") as? Bool != false && $0["isDrc"] as? Bool != true
        }
        let audio = original.isEmpty ? all : original
        let ranked = [140, 139].compactMap { itag in audio.first { $0["itag"] as? Int == itag } } + audio
        let small = key == "android_vr" || key == "tv"
        let streams = ranked.compactMap { format -> YTStream? in
            guard let string = format["url"] as? String,
                  let url = URL(string: string), url.scheme == "https", url.host != nil else { return nil }
            let length = (format["contentLength"] as? String).flatMap { Int64($0) }.flatMap { $0 > 0 ? $0 : nil }
            let expire = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?
                .first { $0.name == "expire" }?.value.flatMap { TimeInterval($0) }
            return YTStream(url: url, userAgent: client.userAgent.isEmpty ? nil : client.userAgent,
                            contentLength: length, client: key,
                            expires: expire.map { Date(timeIntervalSince1970: $0) } ?? Date().addingTimeInterval(5 * 3600),
                            chunkSize: small ? 512 << 10 : 2 << 20, itag: format["itag"] as? Int)
        }
        guard !streams.isEmpty else {
            let hasOpus = formats.contains {
                guard let mime = $0["mimeType"] as? String, mime.hasPrefix("audio/webm"), mime.contains("opus"),
                      let value = $0["url"] as? String else { return false }
                return URL(string: value)?.scheme == "https"
            }
            throw YouTubeError.unavailable(hasOpus ? "direct Opus audio requires server conversion" : "no direct AAC audio")
        }
        return streams
    }
}
