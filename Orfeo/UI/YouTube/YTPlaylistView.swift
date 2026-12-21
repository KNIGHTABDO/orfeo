import SwiftUI

struct YTPlaylistView: View {
    let browseId: String

    var body: some View {
        YTLoader(id: browseId, load: { [browseId] in try await YouTubeMusic.shared.playlist(browseId) }) { page in
            YTPlaylistTracks(page: page).id(browseId)
        }
        .navigationBarTitleDisplayMode(.inline)
        .toolbarBackground(.hidden, for: .navigationBar)
        .scrollEdgeEffectStyle(.soft, for: .top)
    }
}

private struct YTPlaylistTracks: View {
    @Environment(AppModel.self) private var app
    @Environment(PlayerEngine.self) private var player
    @Environment(UIState.self) private var ui
    @State private var page: YTPlaylistPage
    @State private var seenTokens: Set<String> = []
    @State private var isLoading = false
    @State private var pageError: String?
    @State private var work: Task<Void, Never>?

    init(page: YTPlaylistPage) {
        _page = State(initialValue: page)
    }

    var body: some View {
        let songs = page.songs.map(\.song)
        let count = page.continuation == nil ? KMFormat.songCount(songs.count) : "\(songs.count) loaded"
        let detail = [page.detail, count].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 24) {
                YTCollectionHeader(title: page.title, subtitle: page.subtitle, detail: detail,
                                   thumbnail: page.thumbnail, songs: songs, onPlay: { shuffle in
                    if shuffle {
                        let revision = player.playbackLoadRevision
                        loadPages(all: true) {
                            guard revision == player.playbackLoadRevision else { return }
                            player.play($0, shuffle: true)
                        }
                    } else {
                        playLoaded(songs, at: 0)
                    }
                })
                    .padding(.horizontal, Theme.margin)
                    .padding(.top, 8)
                    .disabled(isLoading)
                YTSongList(songs: songs, playSelection: { loaded, index in
                    playLoaded(loaded, at: index)
                })
                if page.continuation != nil {
                    VStack(alignment: .leading, spacing: 8) {
                        if isLoading {
                            ProgressView().accessibilityLabel("Loading playlist tracks")
                        } else {
                            if let pageError { Text(pageError).font(.footnote).foregroundStyle(Theme.secondaryLabel) }
                            Button(pageError == nil ? "Load more tracks" : "Retry") { loadPages(all: false) }
                                .buttonStyle(.glass)
                        }
                    }
                    .padding(.horizontal, Theme.margin)
                }
            }
            .padding(.bottom, 24)
        }
        .navigationTitle(page.title)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                YTAddAllMenu(songs: songs, hasMore: page.continuation != nil) {
                    loadPages(all: true) { NavidromeImportCenter.shared.addAll($0, app: app, ui: ui) }
                }
                .disabled(isLoading)
            }
        }
        .onDisappear { work?.cancel() }
        .onChange(of: app.accountActivation) { work?.cancel() }
    }

    private func playLoaded(_ songs: [Song], at index: Int) {
        player.play(songs, startAt: index)
        // A second tap can reuse the in-flight page fetch. Only extend its own queue.
        pendingQueue = (player.order.map(\.id), songs.count)
        if !isLoading { loadPages(all: true) }
    }

    @State private var pendingQueue: (ids: [UUID], count: Int)?

    private func loadPages(all: Bool, action: (([Song]) -> Void)? = nil) {
        guard !isLoading else { return }
        guard page.continuation != nil else {
            pendingQueue = nil
            action?(page.songs.map(\.song))
            return
        }
        isLoading = true
        pageError = nil
        let account = app.accountActivation
        work = Task {
            defer {
                if !Task.isCancelled, account == app.accountActivation, let pendingQueue,
                   player.order.map(\.id) == pendingQueue.ids {
                    player.enqueue(Array(page.songs.dropFirst(pendingQueue.count).map(\.song)))
                }
                pendingQueue = nil
                isLoading = false
                work = nil
            }
            do {
                while let token = page.continuation {
                    let next = try await YouTubeMusic.shared.continuePlaylist(token: token)
                    guard !Task.isCancelled, account == app.accountActivation else { return }
                    seenTokens.insert(token)
                    page.songs += next.songs
                    page.continuation = next.continuation.flatMap { seenTokens.contains($0) ? nil : $0 }
                    if !all && pendingQueue == nil { break }
                }
                action?(page.songs.map(\.song))
            } catch {
                guard !Task.isCancelled, account == app.accountActivation else { return }
                Log.api.warning("YouTube playlist continuation failed: \(error.localizedDescription)")
                pageError = "Couldn’t load more tracks."
                if action != nil { player.report("Couldn’t load the full YouTube playlist. \(error.localizedDescription)") }
            }
        }
    }
}
