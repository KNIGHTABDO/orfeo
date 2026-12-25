import Foundation

/// Downloads a clip over a weak connection: when it breaks off, it continues where it stopped instead of starting over.
enum ResumingDownload {
    /// The caller owns the returned file.
    static func file(for request: URLRequest, attempts: Int = 5) async throws -> (URL, URLResponse) {
        var resumeData: Data?
        var attempt = 1
        var fromScratch = 0
        while true {
            do {
                if let data = resumeData {
                    resumeData = nil    // used once: if it is refused, the next attempt starts over
                    return try await URLSession.shared.download(resumeFrom: data)
                }
                return try await URLSession.shared.download(for: request)
            } catch {
                guard let failure = error as? URLError, failure.code != .cancelled, attempt < attempts else { throw error }
                resumeData = failure.downloadTaskResumeData
                if resumeData == nil {
                    // Nothing arrived: the server is probably away, and the other sources are waiting.
                    fromScratch += 1
                    if fromScratch > 1 { throw error }
                }
                Log.info("clip download broke off (\(failure.code.rawValue)), \(resumeData == nil ? "again" : "continuing")", .artwork)
                try await Task.sleep(for: .seconds(2 * attempt))
                attempt += 1
            }
        }
    }

    /// A resumed download ends with 206, with the whole file on disk.
    static func isComplete(_ response: URLResponse) -> Bool {
        [200, 206].contains((response as? HTTPURLResponse)?.statusCode ?? 0)
    }
}
