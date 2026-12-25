import Foundation

/// Download statuses, observed song by song: one song's progress redraws only what shows that song, not every
/// view that asked about any download.
@MainActor @Observable
final class DownloadStatusTable {
    @MainActor @Observable
    final class Entry {
        var status: DownloadStatus?
        /// Kept apart so "is it downloaded" does not follow progress.
        var state: DownloadState?
    }

    /// Bumps when a song is added, removed or changes state, never for progress.
    private(set) var stateRevision = 0
    /// Bumps on every change, for code that follows transfers.
    private(set) var revision = 0
    /// Songs queued or downloading.
    private(set) var activeIds: Set<String> = []

    @ObservationIgnored private var storage: [String: DownloadStatus] = [:]
    @ObservationIgnored private var entries: [String: Entry] = [:]

    subscript(id: String) -> DownloadStatus? {
        get { storage[id] }
        set {
            let old = storage[id]
            guard old != newValue else { return }
            storage[id] = newValue
            let observed = entry(id)
            observed.status = newValue
            revision &+= 1
            guard old?.state != newValue?.state else { return }
            observed.state = newValue?.state
            stateRevision &+= 1
            if newValue?.state == .queued || newValue?.state == .downloading {
                activeIds.insert(id)
            } else {
                activeIds.remove(id)
            }
        }
    }

    /// Observed: this song's status, progress included.
    func status(for id: String) -> DownloadStatus? { entry(id).status }

    /// Observed: this song's state only.
    func state(for id: String) -> DownloadState? { entry(id).state }

    /// Every status; observers hear about state changes, not progress.
    var settled: [String: DownloadStatus] {
        _ = stateRevision
        return storage
    }

    /// Every status; observers hear about everything.
    var all: [String: DownloadStatus] {
        _ = revision
        return storage
    }

    func removeAll() {
        for id in Array(storage.keys) { self[id] = nil }
    }

    private func entry(_ id: String) -> Entry {
        if let known = entries[id] { return known }
        let new = Entry()
        new.status = storage[id]
        new.state = storage[id]?.state
        entries[id] = new
        return new
    }
}
