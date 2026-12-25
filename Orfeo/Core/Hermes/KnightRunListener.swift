import Foundation
import UIKit

/// Lets iOS wake the app when Knight finishes. iOS itself holds one request per run, which the server answers only
/// when the run is over, so it works with the app suspended or closed by iOS (not after a swipe out of the app
/// switcher: iOS drops the requests then, and the answer is picked up at the next launch).
@MainActor
final class KnightRunListener: NSObject {
    nonisolated static let sessionIdentifier = "com.knightabdo.knightmusic.knight-runs"
    static let shared = KnightRunListener()

    /// Settles whatever finished. iOS gives a woken app about 30 seconds for it.
    var onFinished: (@MainActor () async -> Void)?

    private var session: URLSession!
    private var listening: [String: URLSessionTask] = [:]
    private var ready: Task<Void, Never>?
    private var settling: Task<Void, Never>?
    private var settleAgain = false

    override private init() {
        super.init()
        let config = URLSessionConfiguration.background(withIdentifier: Self.sessionIdentifier)
        config.sessionSendsLaunchEvents = true
        config.isDiscretionary = false
        config.timeoutIntervalForRequest = 90       // the server sends a byte every 15 s
        config.timeoutIntervalForResource = 3600    // and answers within 50 minutes
        session = URLSession(configuration: config, delegate: self, delegateQueue: .main)
        ready = Task { [weak self] in
            guard let self else { return }
            for task in await self.session.allTasks {
                if let runId = task.taskDescription { self.listening[runId] = task }
            }
        }
    }

    /// Reconnects to the requests of an earlier launch. Must happen at every launch, or their answers are lost.
    func activate() {}

    /// `one` is enough for a batch: the app settles every run it knows about each time it wakes.
    func listen(to runIds: [String], one: Bool = false, baseURL: URL?, apiKey: String) async {
        await ready?.value
        guard let baseURL, let last = runIds.last else { return }
        if one, runIds.contains(where: { listening[$0] != nil }) { return }
        for runId in one ? [last] : runIds where listening[runId] == nil {
            var request = URLRequest(url: baseURL.appendingPathComponent("v1/runs/\(runId)/wait"))
            request.setValue("Bearer \(apiKey)", forHTTPHeaderField: "Authorization")
            let task = session.downloadTask(with: request)
            task.taskDescription = runId
            listening[runId] = task
            task.resume()
        }
    }

    func forget(_ runId: String) {
        listening.removeValue(forKey: runId)?.cancel()
    }

    private func ended(_ runId: String?) {
        guard let runId, listening.removeValue(forKey: runId) != nil else { return }
        settle()
    }

    private func settle() {
        guard settling == nil else {
            settleAgain = true
            return
        }
        settling = Task { [weak self] in
            let hold = BackgroundHold("KnightFinished")
            repeat {
                self?.settleAgain = false
                await self?.onFinished?()
            } while self?.settleAgain == true
            self?.settling = nil
            AppDelegate.finishBackgroundEvents(identifier: Self.sessionIdentifier)
            hold.end()
        }
    }
}

extension KnightRunListener: URLSessionDownloadDelegate {
    /// The body is not needed: the app asks for the run itself, in the normal way.
    nonisolated func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                                didFinishDownloadingTo location: URL) {}

    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        let runId = task.taskDescription
        if let error { Log.api.info("Knight listener for \(runId ?? "?") ended: \(error.localizedDescription)") }
        MainActor.assumeIsolated { self.ended(runId) }
    }

    nonisolated func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        MainActor.assumeIsolated {
            guard self.settling == nil else { return }     // answered when that is done
            AppDelegate.finishBackgroundEvents(identifier: Self.sessionIdentifier)
        }
    }
}
