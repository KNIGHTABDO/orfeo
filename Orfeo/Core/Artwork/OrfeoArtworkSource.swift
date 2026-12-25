import Foundation
import os

/// Third animated-artwork source, after Apple's motion art (m8tec): clips the laptop's orfeo-artwork factory made.
/// Off with the `generatedArtworkEnabled` setting (default on).
enum OrfeoArtworkSource {
    static let enabledKey = "generatedArtworkEnabled"
    /// A miss is looked at again sooner than the usual 7 days, because the factory may publish art any time.
    static let retryInterval: TimeInterval = 6 * 3600

    enum Outcome { case published(tall: Bool, tallFailed: Bool, etag: String?), none, failed }
    enum FileOutcome { case saved(etag: String?), none, failed }
    enum Probe { case published(etag: String?, length: Int64), unavailable }

    private static let client = OSAllocatedUnfairLock<SubsonicClient?>(initialState: nil)

    /// Called by ServiceWiring whenever the session (server) changes.
    static func configure(client newClient: SubsonicClient?) {
        client.withLock { $0 = newClient }
    }

    static var isEnabled: Bool { UserDefaults.standard.object(forKey: enabledKey) as? Bool ?? true }

    static var isActive: Bool { isEnabled && client.withLock { $0 } != nil }

    /// Downloads the published square (and, when there is one, tall) clip into the store's files.
    static func fetch(albumId: String, square: URL, tall: URL) async -> Outcome {
        switch await download(albumId: albumId, file: "square.mp4", to: square) {
        case .none: return .none
        case .failed: return .failed
        case .saved(let etag):
            switch await download(albumId: albumId, file: "tall.mp4", to: tall) {
            case .saved: return .published(tall: true, tallFailed: false, etag: etag)
            case .none: return .published(tall: false, tallFailed: false, etag: etag)
            case .failed: return .published(tall: false, tallFailed: true, etag: etag)
            }
        }
    }

    /// Asks which square clip is published now, without downloading it.
    static func probe(albumId: String) async -> Probe {
        guard isActive, let url = client.withLock({ $0 })?.artworkFileURL(albumId: albumId, file: "square.mp4") else {
            return .unavailable
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
        request.httpMethod = "HEAD"
        do {
            let (_, response) = try await URLSession.shared.data(for: request)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200,
                  http.mimeType?.lowercased().hasPrefix("video/") == true else { return .unavailable }
            return .published(etag: http.value(forHTTPHeaderField: "ETag"), length: http.expectedContentLength)
        } catch {
            Log.info("generated artwork unreachable: \(error.localizedDescription)", .artwork)
            return .unavailable
        }
    }

    static func download(albumId: String, file: String, to destination: URL) async -> FileOutcome {
        guard isActive, let url = client.withLock({ $0 })?.artworkFileURL(albumId: albumId, file: file) else {
            return .none
        }
        do {
            let request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 60)
            let (temp, response) = try await ResumingDownload.file(for: request)
            defer { try? FileManager.default.removeItem(at: temp) }
            let http = response as? HTTPURLResponse
            let code = http?.statusCode ?? 0
            if code == 404 { return .none }
            guard ResumingDownload.isComplete(response) else {
                Log.warning("generated artwork: HTTP \(code)", .artwork)
                return .failed
            }
            // A proxy without this route answers 200 with a web page.
            let part = destination.deletingLastPathComponent().appendingPathComponent(UUID().uuidString + ".part.mp4")
            try FileManager.default.moveItem(at: temp, to: part)
            guard await HLSArtwork.isPlayableVideo(part) else {
                try? FileManager.default.removeItem(at: part)
                Log.warning("generated artwork: not a video", .artwork)
                return .failed
            }
            try? FileManager.default.removeItem(at: destination)
            try FileManager.default.moveItem(at: part, to: destination)
            return .saved(etag: http?.value(forHTTPHeaderField: "ETag"))
        } catch {
            // The factory lives on a laptop that is often asleep; that is normal, not an error for the user.
            Log.info("generated artwork unreachable: \(error.localizedDescription)", .artwork)
            return .failed
        }
    }
}
