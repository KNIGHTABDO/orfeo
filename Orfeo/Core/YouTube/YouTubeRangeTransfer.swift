import Foundation

/// Collects one bounded byte range, dropping the prefix when an origin ignores Range.
final class YouTubeRangeTransfer: @unchecked Sendable {
    static let shared = YouTubeRangeTransfer()

    struct Chunk: Sendable {
        let data: Data
        let total: Int64
        let entityTag: String?
    }

    private final class Read {
        let range: ClosedRange<Int64>
        let allowCapped: Bool
        let server: Bool
        var readingError = false
        let strict: Bool
        let expectedTotal: Int64?
        let onData: (@Sendable (Int64, Chunk) -> Void)?
        let continuation: CheckedContinuation<Chunk, Error>
        var data = Data()
        var position: Int64 = 0
        var end: Int64 = 0
        var total: Int64 = 0
        var tag: String?

        init(range: ClosedRange<Int64>, server: Bool, allowCapped: Bool, strict: Bool, expectedTotal: Int64?,
             onData: (@Sendable (Int64, Chunk) -> Void)?, continuation: CheckedContinuation<Chunk, Error>) {
            self.range = range
            self.allowCapped = allowCapped
            self.server = server
            self.strict = strict
            self.expectedTotal = expectedTotal
            self.onData = onData
            self.continuation = continuation
        }
    }

    private let lock = NSLock()
    private var reads: [Int: Read] = [:]
    private let session: URLSession

    private init() {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        session = URLSession(configuration: config, delegate: Self.delegate, delegateQueue: nil)
    }

    private static let delegate = Forwarder()
    private final class Forwarder: NSObject, URLSessionDataDelegate, @unchecked Sendable {
        func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                        completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
            completionHandler(YouTubeRangeTransfer.shared.accept(dataTask, response) ? .allow : .cancel)
        }

        func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
            YouTubeRangeTransfer.shared.receive(dataTask, data)
        }

        func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
            YouTubeRangeTransfer.shared.complete(task, error)
        }
    }

    /// A gateway error arrives before any bytes of this response are delivered.
    /// Retry only this range so AVPlayer keeps its buffer, position and other reads.
    func playbackChunk(_ stream: YTStream, range: ClosedRange<Int64>,
                       onData: (@Sendable (Int64, Chunk) -> Void)? = nil) async throws -> Chunk {
        var retries = 0
        while true {
            try Task.checkCancellation()
            do {
                return try await fetch(stream, range: range, strict: true, allowCapped: true, onData: onData)
            } catch YouTubeError.http(let status) where [502, 503, 504].contains(status) && retries < 2 {
                retries += 1
                try await Task.sleep(for: .milliseconds(retries == 1 ? 400 : 1200))
            }
        }
    }

    func fetch(_ stream: YTStream, range: ClosedRange<Int64>, strict: Bool = false, allowCapped: Bool = false,
               onData: (@Sendable (Int64, Chunk) -> Void)? = nil) async throws -> Chunk {
        guard range.lowerBound >= 0, range.upperBound < Int64.max,
              range.upperBound - range.lowerBound < (2 << 20) else { throw YouTubeError.invalidResponse }
        let task = session.dataTask(with: stream.request(range: range))
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                lock.lock()
                if Task.isCancelled {
                    lock.unlock()
                    continuation.resume(throwing: CancellationError())
                    return
                }
                reads[task.taskIdentifier] = Read(range: range, server: stream.client == "server",
                                                  allowCapped: allowCapped, strict: strict, expectedTotal: stream.contentLength,
                                                  onData: onData, continuation: continuation)
                task.resume()
                lock.unlock()
            }
        } onCancel: {
            self.complete(task, CancellationError())
            task.cancel()
        }
    }

    private func accept(_ task: URLSessionDataTask, _ response: URLResponse) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard let read = reads[task.taskIdentifier] else { return false }
        do {
            guard let http = response as? HTTPURLResponse else { throw YouTubeError.invalidResponse }
            let status = http.statusCode
            // AutoMix returns a small JSON error after it has tried preparing the
            // file. Distinguish this from an intermediary's transient gateway error.
            if read.server, status == 502, http.mimeType == "application/json",
               http.expectedContentLength <= 4096 {
                read.readingError = true
                return true
            }
            guard status == 206 || status == 200 else { throw YouTubeError.http(status) }
            guard http.value(forHTTPHeaderField: "Content-Encoding").map({ $0.lowercased() == "identity" }) ?? true,
                  http.mimeType?.hasPrefix("text/") != true else { throw YouTubeError.invalidResponse }
            if status == 206 {
                guard let (start, end, total) = YouTubeResourceLoader.contentRange(http.value(forHTTPHeaderField: "Content-Range")),
                      start == read.range.lowerBound, end <= read.range.upperBound,
                      read.allowCapped || end == min(total - 1, read.range.upperBound),
                      http.expectedContentLength < 0 || http.expectedContentLength == end - start + 1 else {
                    throw YouTubeError.invalidResponse
                }
                // Playback can continue at the next byte of a capped response.
                // Downloads require the complete requested range.
                read.end = end + 1
                read.position = start
                read.total = total
            } else {
                let total = http.expectedContentLength < 0 ? (read.expectedTotal ?? 0) : http.expectedContentLength
                guard !read.strict, total > read.range.lowerBound else {
                    throw YouTubeError.unsupportedRangeResponse
                }
                read.total = total
                read.end = min(total - 1, read.range.upperBound) + 1
            }
            guard read.expectedTotal == nil || read.total == read.expectedTotal else {
                throw YouTubeError.representationChanged
            }
            read.tag = http.value(forHTTPHeaderField: "ETag")
            return true
        } catch {
            reads[task.taskIdentifier] = nil
            read.continuation.resume(throwing: error)
            return false
        }
    }

    private func receive(_ task: URLSessionDataTask, _ data: Data) {
        lock.lock()
        guard let read = reads[task.taskIdentifier] else { lock.unlock(); return }
        if read.readingError {
            if data.count > 4096 - read.data.count {
                reads[task.taskIdentifier] = nil
                lock.unlock()
                task.cancel()
                read.continuation.resume(throwing: YouTubeError.http(502))
            } else {
                read.data.append(data)
                lock.unlock()
            }
            return
        }
        let start = max(read.position, read.range.lowerBound)
        let stop = min(read.end, read.position + Int64(data.count))
        if start < stop {
            let lo = data.startIndex + Int(start - read.position)
            let hi = data.startIndex + Int(stop - read.position)
            if let onData = read.onData {
                let piece = data.subdata(in: lo..<hi)
                read.data.append(piece)
                onData(start, Chunk(data: piece, total: read.total, entityTag: read.tag))
            } else {
                read.data.append(contentsOf: data[lo..<hi])
            }
        }
        read.position += Int64(data.count)
        guard read.position >= read.end else { lock.unlock(); return }
        reads[task.taskIdentifier] = nil
        lock.unlock()
        task.cancel()
        read.continuation.resume(returning: Chunk(data: read.data, total: read.total, entityTag: read.tag))
    }

    private func complete(_ task: URLSessionTask, _ error: Error?) {
        lock.lock()
        let read = reads.removeValue(forKey: task.taskIdentifier)
        lock.unlock()
        guard let read else { return }
        if let error {
            read.continuation.resume(throwing: error)
        } else if read.readingError {
            read.continuation.resume(throwing: Self.preparationError(read.data))
        } else {
            read.continuation.resume(throwing: URLError(.networkConnectionLost))
        }
    }

    private static func preparationError(_ data: Data) -> YouTubeError {
        // Never pass server output (paths, signed URLs, etc.) to logs or UI.
        struct Response: Decodable { let error: String }
        guard let response = try? JSONDecoder().decode(Response.self, from: data),
              !response.error.isEmpty else { return .http(502) }
        let reason = response.error.lowercased()
        if reason.contains("sign in") || reason.contains("private video") {
            return .preparationFailed("YouTube requires sign-in for the backup player.")
        }
        if reason.contains("video unavailable") || reason.contains("video is unavailable") {
            return .preparationFailed("This recording is unavailable to the backup player.")
        }
        if reason.contains("timed out") {
            return .preparationFailed("The backup server ran out of time preparing audio.")
        }
        return .preparationFailed("The backup server couldn’t prepare this audio.")
    }
}
