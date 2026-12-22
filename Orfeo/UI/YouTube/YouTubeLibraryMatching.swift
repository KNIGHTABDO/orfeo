import SwiftUI

private struct YouTubeLibraryMatchesKey: EnvironmentKey {
    static let defaultValue: [String: Song] = [:]
}
extension EnvironmentValues {
    var youTubeLibraryMatches: [String: Song] {
        get { self[YouTubeLibraryMatchesKey.self] }
        set { self[YouTubeLibraryMatchesKey.self] = newValue }
    }
}

struct YouTubeLibraryMatching: ViewModifier {
    let songs: [Song]
    @Environment(LibraryRepository.self) private var library
    @Environment(AppModel.self) private var app
    @State private var matches: [String: Song] = [:]
    /// Matches are keyed by song, so the previous ones stay up (no flicker) while a changed library is matched again.
    @State private var appliedAccount: Int?

    private struct Request: Equatable {
        let songs: [Song]
        let revision: Int
        let account: Int
    }

    func body(content: Content) -> some View {
        if songs.isEmpty {
            content
        } else {
            let account = app.accountActivation
            let query = library.youTubeLibraryIndex()
            let index = query.value
            let request = Request(songs: songs, revision: index.revision, account: account)
            content
                .environment(\.youTubeLibraryMatches, appliedAccount == account ? matches : [:])
                .task(id: ObjectIdentifier(query)) {
                    await query.runWhileObserved()
                }
                .task(id: request) {
                    let task = Task.detached(priority: .utility) { index.matches(request.songs) }
                    let found = await withTaskCancellationHandler {
                        await task.value
                    } onCancel: {
                        task.cancel()
                    }
                    guard !Task.isCancelled, account == app.accountActivation else { return }
                    let rows = await library.songs(ids: Array(Set(found.values)))
                    guard !Task.isCancelled, account == app.accountActivation else { return }
                    let byID = Dictionary(rows.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
                    matches = found.compactMapValues { byID[$0] }
                    appliedAccount = account
                }
        }
    }
}

extension Bool {
    /// Marks a row that plays the library's own copy. In the subtitle, so rows keep their height when matches arrive.
    func inLibrarySubtitle(_ subtitle: String?) -> String? {
        guard self else { return subtitle }
        return ["In Library", subtitle].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
    }
}
