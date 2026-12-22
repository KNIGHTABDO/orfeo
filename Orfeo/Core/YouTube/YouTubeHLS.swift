import Foundation

/// YouTube's own HLS audio for a recording. AVPlayer has to read a whole fragmented direct file before it plays one
/// (580 MB for a ten hour recitation), and YouTube refuses direct links past their first MiB in some visitor sessions.
/// The HLS audio starts at once at any length and keeps working there; live streams have nothing else.
/// `YouTubeResourceLoader` redirects AVPlayer to the audio playlist, which it then plays by itself.
enum YouTubeHLS {
    struct Rendition: Equatable {
        let url: URL
        let itag: Int
        let isDefault: Bool
    }

    /// AAC-LC first, then the smaller HE-AAC rendition.
    static let itags = [234, 233]

    private static let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.timeoutIntervalForRequest = 15
        return URLSession(configuration: configuration)
    }()

    /// The recording's audio playlist. A rendition that just failed is only used when there is no other.
    static func stream(manifest: URL, client: String, userAgent: String?, avoiding failedTag: Int?) async throws -> YTStream {
        let choices = renditions(in: try await text(manifest, userAgent: userAgent))
        guard let choice = choices.first(where: { $0.itag != failedTag }) ?? choices.first else {
            throw YouTubeError.invalidResponse
        }
        return YTStream(url: choice.url, userAgent: userAgent, contentLength: nil, client: client,
                        expires: expiry(of: choice.url), chunkSize: 0, itag: choice.itag, playlist: true)
    }

    /// Audio renditions of a master playlist, best first. A dubbed upload lists every language; the default one wins.
    static func renditions(in master: String) -> [Rendition] {
        let found = master.split(whereSeparator: \.isNewline).compactMap { line -> Rendition? in
            guard line.hasPrefix("#EXT-X-MEDIA:") else { return nil }
            let values = attributes(String(line.dropFirst("#EXT-X-MEDIA:".count)))
            guard values["TYPE"] == "AUDIO", let itag = values["GROUP-ID"].flatMap({ Int($0) }),
                  let url = values["URI"].flatMap({ URL(string: $0) }), ["https", "http"].contains(url.scheme),
                  url.host != nil else { return nil }
            return Rendition(url: url, itag: itag, isDefault: values["DEFAULT"] == "YES")
        }
        func rank(_ rendition: Rendition) -> Int {
            (itags.firstIndex(of: rendition.itag) ?? itags.count) * 2 + (rendition.isDefault ? 0 : 1)
        }
        var seen = Set<Int>()
        return found.enumerated()
            .sorted { (rank($0.element), $0.offset) < (rank($1.element), $1.offset) }
            .map(\.element)
            .filter { seen.insert($0.itag).inserted }
    }

    /// Playlist links carry their expiry as a path component: `/expire/1797978869/`.
    static func expiry(of url: URL) -> Date {
        let parts = url.pathComponents
        guard let index = parts.firstIndex(of: "expire"), index + 1 < parts.count,
              let seconds = TimeInterval(parts[index + 1]) else { return Date().addingTimeInterval(5 * 3600) }
        return Date(timeIntervalSince1970: seconds)
    }

    /// `KEY=value,KEY="quoted, value"`
    private static func attributes(_ list: String) -> [String: String] {
        guard let pattern = try? NSRegularExpression(pattern: #"([A-Z0-9-]+)=(?:"([^"]*)"|([^,]*))"#) else { return [:] }
        var out: [String: String] = [:]
        for match in pattern.matches(in: list, range: NSRange(list.startIndex..., in: list)) {
            guard let key = Range(match.range(at: 1), in: list),
                  let value = Range(match.range(at: 2), in: list) ?? Range(match.range(at: 3), in: list) else { continue }
            out[String(list[key])] = String(list[value])
        }
        return out
    }

    private static func text(_ url: URL, userAgent: String?) async throws -> String {
        var request = URLRequest(url: url)
        if let userAgent { request.setValue(userAgent, forHTTPHeaderField: "User-Agent") }
        let (data, response) = try await session.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200 else { throw YouTubeError.http(status) }
        guard let body = String(data: data, encoding: .utf8), body.hasPrefix("#EXTM3U") else {
            throw YouTubeError.invalidResponse
        }
        return body
    }
}
