import Foundation
import SwiftUI
import UIKit
import GRDB

/// Main coordination service for Hermes AI chat and song arrival tracking.
@MainActor @Observable
final class HermesService {
    let settings = HermesSettings()
    let store = KnightConversationStore()
    private(set) var client: HermesClient

    weak var app: AppModel?
    weak var library: LibraryRepository?
    weak var artwork: AnimatedArtworkService?
    weak var ui: UIState?

    // Live streaming state
    var activeConversationId: String?
    var isRunning = false
    var currentStreamingText = ""
    var activeToolSteps: [ToolStep] = []

    // Import tracking state
    var importStatus: [String: String] = [:] // messageId -> status text
    var matchedSongs: [String: [Song]] = [:] // messageId -> [Song]

    @ObservationIgnored private var streamingTask: Task<Void, Never>?
    @ObservationIgnored private var currentRunId: String?
    /// The live run while the server has not confirmed it yet.
    @ObservationIgnored private var unconfirmedRunId: String?
    /// What an import job is doing right now: run id → its latest tool step.
    private(set) var jobSteps: [String: ToolStepLabel.Info] = [:]
    @ObservationIgnored private var backgroundTaskId: UIBackgroundTaskIdentifier = .invalid
    private var isBackgrounded: Bool { UIApplication.shared.applicationState == .background }
    @ObservationIgnored private var isRecovering = false
    /// Bumped whenever a stream is replaced, so a dead stream that ends late can't touch the live state.
    @ObservationIgnored private var streamGeneration = 0
    @ObservationIgnored private var pendingReconnect = false
    /// Sends stopped before the server answered with a run id: stopped as soon as it does.
    @ObservationIgnored private var stoppedBeforeStart: Set<Int> = []
    @ObservationIgnored private var notificationTokens: [NSObjectProtocol] = []

    init() {
        self.client = HermesClient(settings: settings)
        // Deleting the chat Knight is working in stops the work first, from wherever it is deleted.
        store.willDelete = { [weak self] ids in
            guard let self else { return }
            if let active = self.activeConversationId, ids.contains(active) { self.stopStreaming() }
            self.stopJobs(in: ids)
        }

        notificationTokens.append(NotificationCenter.default.addObserver(
            forName: UIApplication.willEnterForegroundNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.handleWillEnterForeground()
            }
        })

        Task {
            await self.recoverRunningMessages()
        }
    }

    func configure(app: AppModel, library: LibraryRepository, artwork: AnimatedArtworkService) {
        self.app = app
        self.library = library
        self.artwork = artwork
        Task {
            await self.recoverRunningMessages()
        }
    }

    // MARK: - Background Task Management

    private func beginBackgroundTask() {
        endBackgroundTask()
        var bgTaskId: UIBackgroundTaskIdentifier = .invalid
        bgTaskId = UIApplication.shared.beginBackgroundTask(withName: "HermesRun") { [weak self] in
            let toEnd = bgTaskId
            bgTaskId = .invalid
            if toEnd != .invalid {
                UIApplication.shared.endBackgroundTask(toEnd)
            }
            Task { @MainActor [weak self] in
                guard let self = self else { return }
                if self.backgroundTaskId == toEnd {
                    self.backgroundTaskId = .invalid
                }
                self.streamingTask?.cancel()
            }
        }
        self.backgroundTaskId = bgTaskId
    }

    private func endBackgroundTask() {
        guard backgroundTaskId != .invalid else { return }
        let taskId = backgroundTaskId
        backgroundTaskId = .invalid
        UIApplication.shared.endBackgroundTask(taskId)
    }

    // MARK: - Lifecycle Notifications

    private func handleWillEnterForeground() {
        Task {
            await self.recoverRunningMessages(reconnecting: true)
        }
    }

    // MARK: - Stop Actions

    func stopStreaming() {
        guard isRunning else { return }
        let runIdToStop = currentRunId
        let confirmed = runIdToStop != nil && runIdToStop != unconfirmedRunId
        if !confirmed { stoppedBeforeStart.insert(streamGeneration) }
        streamGeneration += 1 // the cancelled stream must not clear the state of a run started right after
        streamingTask?.cancel()
        streamingTask = nil
        endBackgroundTask()

        if let conversationId = activeConversationId,
           var convo = store.conversation(for: conversationId) {
            var finalText = currentStreamingText
            if finalText.isEmpty {
                finalText = "Stopped."
            } else {
                finalText += "\n\n*(Stopped)*"
            }
            let finalSteps = activeToolSteps.map { var s = $0; s.isRunning = false; return s }

            if let runId = runIdToStop,
               let msgIdx = convo.messages.firstIndex(where: { $0.runId == runId }) {
                convo.messages[msgIdx].text = finalText
                convo.messages[msgIdx].toolSteps = finalSteps
                convo.messages[msgIdx].status = "stopped"
                convo.updatedAt = Date()
                store.save(convo)
            } else {
                let assistantMsg = KnightMessage(
                    role: .assistant,
                    text: finalText,
                    toolSteps: finalSteps,
                    addedTracks: [],
                    matchedSongIds: [],
                    date: Date(),
                    runId: runIdToStop,
                    status: "stopped"
                )
                convo.messages.append(assistantMsg)
                convo.updatedAt = Date()
                store.save(convo)
            }
        }

        if confirmed, let runId = runIdToStop { stopOnServer(runId) }
        clearLiveState()
    }

    private func stopOnServer(_ runId: String) {
        KnightRunListener.shared.forget(runId)
        Task { [client] in
            do {
                try await client.stopRun(runId: runId)
            } catch {
                Log.app.warning("stopRun failed for \(runId): \(error)")
            }
        }
    }

    private func stopJobs(in conversationIds: Set<String>) {
        for conversation in store.conversations where conversationIds.contains(conversation.id) {
            for message in conversation.messages where message.isJob == true && message.status == "running" {
                if let runId = message.runId { stopOnServer(runId) }
            }
        }
    }

    func stop() {
        stopStreaming()
    }

    // MARK: - Sending Messages

    func sendMessage(
        conversationId: String,
        text: String,
        app: AppModel,
        library: LibraryRepository,
        artwork: AnimatedArtworkService,
        ui: UIState
    ) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }

        self.app = app
        self.library = library
        self.artwork = artwork
        self.ui = ui
        // The first chat is when "tell me when Knight answers" starts to matter.
        Task { await AppNotifications.shared.requestAuthorizationIfNeeded() }

        // Find or create conversation
        var conversation = store.conversation(for: conversationId) ?? KnightConversation(
            id: conversationId,
            title: String(trimmed.prefix(40)),
            updatedAt: Date(),
            messages: []
        )

        if conversation.messages.isEmpty, conversation.title.isEmpty || conversation.title == "New Chat" {
            conversation.title = String(trimmed.prefix(40))
        }

        // The question and its answer-to-be are saved before anything is sent, so closing the app at any moment
        // loses nothing: recovery sends the question again under the same id.
        let reply = Self.pendingReply()
        let messageId = reply.id, runId = reply.runId ?? Self.newRunId()
        conversation.messages.append(KnightMessage(role: .user, text: trimmed, date: Date()))
        conversation.messages.append(reply)
        conversation.updatedAt = Date()
        store.save(conversation)

        // Reset live streaming state
        activeConversationId = conversationId
        isRunning = true
        currentStreamingText = ""
        activeToolSteps = []
        currentRunId = runId
        unconfirmedRunId = runId

        // A run still streaming (an inline notification reply can arrive mid-run) stays "running" in the store
        // and is settled by recovery; its cancelled stream must not touch the new run's live state.
        streamGeneration += 1
        let sendGeneration = streamGeneration
        streamingTask?.cancel()
        streamingTask = Task {
            do {
                self.beginBackgroundTask()
                defer { self.endBackgroundTask() }

                // Not cancelled with this task: the server may already have the request, and Stop needs its answer.
                let start = Task { try await self.deliver(runId: runId, conversationId: conversationId,
                                                          messageId: messageId, text: trimmed, isJob: false) }
                let confirmedId = try await start.value
                if self.stoppedBeforeStart.remove(sendGeneration) != nil {
                    self.stopOnServer(confirmedId)
                    return
                }
                // Replaced by a newer message: this one stays "running" for recovery, the live state is not ours.
                guard sendGeneration == self.streamGeneration else { return }
                self.currentRunId = confirmedId
                self.unconfirmedRunId = nil
                await self.consumeEvents(
                    runId: confirmedId,
                    conversationId: conversationId,
                    messageId: messageId,
                    app: app,
                    library: library,
                    artwork: artwork,
                    ui: ui
                )
            } catch is CancellationError {
                // Cancelled
            } catch {
                if self.stoppedBeforeStart.remove(sendGeneration) != nil || sendGeneration != self.streamGeneration {
                    Log.api.info("Hermes startRun failed after the send was replaced: \(error.localizedDescription)")
                    return
                }
                if self.isBackgrounded, !Self.isRefusal(error) {
                    Log.api.info("Hermes startRun failed while in background: \(error.localizedDescription)")
                } else {
                    self.markEnded(conversationId: conversationId, messageId: messageId,
                                   text: "Error: \(error.localizedDescription)", steps: [], status: "failed")
                    self.notifyReply(conversationId: conversationId, text: error.localizedDescription, failed: true)
                }
                self.clearLiveState()
            }
        }
    }

    // MARK: - Delivery

    private static func newRunId() -> String {
        "run_" + UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    }

    private static func pendingReply(isJob: Bool = false) -> KnightMessage {
        KnightMessage(role: .assistant, text: "", date: Date(), runId: newRunId(), status: "running",
                      unsent: true, isJob: isJob ? true : nil)
    }

    private static func isRefusal(_ error: Error) -> Bool {
        if case HermesError.refused = error { return true }
        return false
    }

    /// Hands a question to the server and returns the run's id. Repeating it is safe: one id is one run.
    private func deliver(runId: String, conversationId: String, messageId: String, text: String, isJob: Bool) async throws -> String {
        await client.update(baseURL: settings.baseURL, apiKey: settings.apiKey)
        var attempt = 0
        while true {
            do {
                let confirmed = try await client.startRun(conversationId: conversationId, input: text, runId: runId,
                                                          background: isJob).runId
                if var conversation = store.conversation(for: conversationId),
                   let index = conversation.messages.firstIndex(where: { $0.id == messageId }) {
                    conversation.messages[index].runId = confirmed      // a server without own ids makes its own
                    conversation.messages[index].unsent = nil
                    store.save(conversation)
                }
                if !isJob {
                    await KnightRunListener.shared.listen(to: [confirmed], baseURL: settings.baseURL, apiKey: settings.apiKey)
                }
                return confirmed
            } catch {
                attempt += 1
                guard attempt < 3, !Self.isRefusal(error) else { throw error }
                try await Task.sleep(for: .seconds(attempt))
            }
        }
    }

    /// Gives Knight a job the import queue follows by itself: no live chat, and as many at once as needed.
    /// False when the server could not be reached; the job then stays saved and recovery sends it later.
    func submitJob(conversationId: String, title: String, text: String) async -> Bool {
        if store.conversation(for: conversationId) == nil {
            store.save(KnightConversation(id: conversationId, title: title, updatedAt: Date(), messages: [
                KnightMessage(role: .user, text: text, date: Date()), Self.pendingReply(isJob: true),
            ]))
        }
        guard let reply = store.conversation(for: conversationId)?.messages.last(where: { $0.role == .assistant }),
              reply.unsent == true, reply.status == "running", let runId = reply.runId else { return true }
        do {
            _ = try await deliver(runId: runId, conversationId: conversationId, messageId: reply.id, text: text, isJob: true)
            return true
        } catch {
            guard Self.isRefusal(error) else { return false }
            markEnded(conversationId: conversationId, messageId: reply.id, text: "Error: \(error.localizedDescription)",
                      steps: [], status: "failed")
            return true
        }
    }

    /// Leaving the chat of an import job frees Knight for the next question; the job goes on.
    func stopWatchingJob(in conversationId: String) {
        guard isRunning, activeConversationId == conversationId,
              store.conversation(for: conversationId)?.messages.last(where: { $0.role == .assistant })?.isJob == true
        else { return }
        streamGeneration += 1
        streamingTask?.cancel()
        streamingTask = nil
        endBackgroundTask()
        clearLiveState()
    }

    // MARK: - Event Streaming

    private func consumeEvents(
        runId: String,
        conversationId: String,
        messageId: String,
        app: AppModel?,
        library: LibraryRepository?,
        artwork: AnimatedArtworkService?,
        ui: UIState?
    ) async {
        streamGeneration += 1
        let generation = streamGeneration
        self.activeConversationId = conversationId
        self.isRunning = true
        self.currentStreamingText = ""
        self.activeToolSteps = []
        self.currentRunId = runId

        var attempt = 0
        while true {
            var outcome: RunOutcome?
            // A re-attached stream replays from the start: drop the old copy when the first event arrives.
            var replaying = attempt > 0
            do {
                for try await event in await self.client.events(runId: runId) {
                    try Task.checkCancellation()
                    if replaying {
                        replaying = false
                        self.currentStreamingText = ""
                        self.activeToolSteps = []
                    }
                    switch event {
                    case .textDelta(let delta):
                        self.currentStreamingText += delta
                    case .toolStarted(let id, let name, let argumentsJSON):
                        Self.upsertStep(&self.activeToolSteps, id: id, name: name, argumentsJSON: argumentsJSON)
                    case .toolFinished(let id, let failed):
                        Self.finishStep(&self.activeToolSteps, id: id, failed: failed)
                    case .completed(let fullText):
                        outcome = .completed(fullText)
                    case .cancelled(let fullText):
                        outcome = .cancelled(fullText)
                    case .failed(let error):
                        outcome = .failed(error)
                    }
                }
            } catch is CancellationError {
                break
            } catch {
                Log.api.info("Hermes stream broke: \(error.localizedDescription)")
            }
            // A replaced stream that ends late must not finish the message with partial text.
            guard generation == streamGeneration, !Task.isCancelled else { break }

            if outcome == nil {
                // No verdict in the stream: a dropped connection is not a failed answer. Ask the server.
                do {
                    let status = try await client.runStatus(runId: runId)
                    outcome = RunOutcome(status, partial: currentStreamingText)
                } catch HermesError.runNotFound {
                    outcome = .failed("Knight no longer has this request. Ask again.")
                } catch {
                    Log.api.info("Hermes run status unavailable: \(error.localizedDescription)")
                }
                guard generation == streamGeneration, !Task.isCancelled else { break }
            }
            if let outcome {
                await finish(outcome, conversationId: conversationId, messageId: messageId, steps: self.activeToolSteps,
                             partial: self.currentStreamingText, app: app, library: library, artwork: artwork, ui: ui)
                break
            }
            // Still running: the message stays "running"; in the background, or after a long outage,
            // recovery takes it up again later.
            attempt += 1
            guard !isBackgrounded, attempt <= 30 else { break }
            do { try await Task.sleep(for: .seconds(min(attempt * 2, 15))) } catch { break }
            guard generation == streamGeneration else { break }
        }

        if generation == streamGeneration, self.activeConversationId == conversationId {
            clearLiveState()
        }
    }

    /// How a run ended.
    private enum RunOutcome {
        case completed(String)
        case cancelled(String)
        case failed(String)

        /// Nil while the run is still going.
        init?(_ status: RunStatusResponse, partial: String) {
            let output = status.output.flatMap { $0.isEmpty ? nil : $0 } ?? partial
            if status.isCompleted {
                self = .completed(output)
            } else if status.status == "cancelled" {
                self = .cancelled(output)
            } else if status.status == "failed" {
                self = .failed(status.error ?? (output.isEmpty ? "Knight couldn’t finish. Try again." : output))
            } else {
                return nil
            }
        }
    }

    private static func upsertStep(_ steps: inout [ToolStep], id: String, name: String, argumentsJSON: String) {
        let info = ToolStepLabel.label(for: name, argumentsJSON: argumentsJSON)
        let step = ToolStep(id: id, name: name, argumentsJSON: argumentsJSON, label: info.label,
                            systemImage: info.systemImage, isRunning: true)
        if let index = steps.firstIndex(where: { $0.id == id }) {
            steps[index] = step
        } else {
            steps.append(step)
        }
    }

    private static func finishStep(_ steps: inout [ToolStep], id: String, failed: Bool) {
        guard let index = steps.firstIndex(where: { $0.id == id }) else { return }
        steps[index].isRunning = false
        steps[index].failed = failed
    }

    /// Writes a run's verdict into its message.
    private func finish(_ outcome: RunOutcome, conversationId: String, messageId: String, steps: [ToolStep],
                        partial: String, app: AppModel?, library: LibraryRepository?,
                        artwork: AnimatedArtworkService?, ui: UIState?) async {
        switch outcome {
        case .completed(let text):
            await handleRunCompleted(conversationId: conversationId, messageId: messageId, rawText: text, steps: steps,
                                     app: app, library: library, artwork: artwork, ui: ui)
        case .cancelled(let text):
            markEnded(conversationId: conversationId, messageId: messageId,
                      text: text.isEmpty ? "Stopped." : text + "\n\n*(Stopped)*", steps: steps, status: "stopped")
        case .failed(let error):
            let text = partial.isEmpty || partial == error ? "Error: \(error)" : partial + "\n\n*(Error: \(error))*"
            markEnded(conversationId: conversationId, messageId: messageId, text: text, steps: steps, status: "failed")
            notifyReply(conversationId: conversationId, text: error, failed: true)
        }
    }

    private func markEnded(conversationId: String, messageId: String, text: String, steps: [ToolStep], status: String) {
        guard var convo = store.conversation(for: conversationId),
              let index = convo.messages.firstIndex(where: { $0.id == messageId }) else { return }
        convo.messages[index].text = text
        convo.messages[index].status = status
        if let runId = convo.messages[index].runId {
            jobSteps[runId] = nil
            KnightRunListener.shared.forget(runId)
        }
        convo.messages[index].toolSteps = steps.map { var s = $0; s.isRunning = false; return s }
        convo.updatedAt = Date()
        store.save(convo)
    }

    /// The tool steps of a finished run, which recovery never saw live.
    private func replayedSteps(runId: String) async -> [ToolStep] {
        var steps: [ToolStep] = []
        do {
            for try await event in await client.events(runId: runId) {
                switch event {
                case .toolStarted(let id, let name, let argumentsJSON):
                    Self.upsertStep(&steps, id: id, name: name, argumentsJSON: argumentsJSON)
                case .toolFinished(let id, let failed):
                    Self.finishStep(&steps, id: id, failed: failed)
                case .textDelta, .completed, .cancelled, .failed:
                    break
                }
            }
        } catch {
            Log.api.info("Hermes: no replay for \(runId): \(error.localizedDescription)")
        }
        return steps
    }

    /// `streamingTask` is kept after a run ends, so liveness comes from the live state, not the task handle.
    private var isStreamLive: Bool { isRunning && streamingTask != nil }

    private func clearLiveState() {
        isRunning = false
        activeConversationId = nil
        currentStreamingText = ""
        activeToolSteps = []
        currentRunId = nil
        unconfirmedRunId = nil
    }

    /// Inline reply from a notification. The app may have been launched in the background just for this, so the
    /// services fall back to the root model.
    func sendReply(conversationId: String, text: String) {
        guard let app = app ?? AppModel.shared else {
            Log.app.error("Knight reply dropped: the app model isn't ready")
            return
        }
        sendMessage(conversationId: conversationId, text: text, app: app,
                    library: library ?? app.library, artwork: artwork ?? app.artwork, ui: ui ?? UIState())
    }

    /// Tells the user Knight answered (or failed) when they aren't looking at that chat.
    private func notifyReply(conversationId: String, text: String, failed: Bool) {
        let notifications = AppNotifications.shared
        let watching = UIApplication.shared.applicationState == .active
            && notifications.visibleConversationId == conversationId
        // The import queue reports its own songs.
        let isJob = store.conversation(for: conversationId)?.messages.last(where: { $0.role == .assistant })?.isJob == true
        guard !watching, !isJob else { return }
        let chat = store.conversation(for: conversationId)?.title
        let preview = Self.notificationPreview(text)
        notifications.post(
            .knight,
            id: "knight.\(conversationId)",
            title: failed ? "Knight couldn't finish" : "Knight",
            subtitle: chat.flatMap { $0.isEmpty || $0 == "New Chat" ? nil : $0 },
            body: preview.isEmpty ? (failed ? "Something went wrong. Open the chat to try again." : "Replied in your chat.") : preview,
            category: failed ? AppNotifications.Category.failure : AppNotifications.Category.knight,
            info: [AppNotifications.Key.route: "knight:\(conversationId)",
                   AppNotifications.Key.conversationId: conversationId],
            thread: "knight.\(conversationId)",
            relevance: failed ? 0.6 : 0.9)
    }

    /// Plain text for a banner: no markdown markers, links reduced to their titles, one paragraph.
    nonisolated static func notificationPreview(_ markdown: String) -> String {
        var text = markdown
        text = text.replacingOccurrences(of: #"\[([^\]]+)\]\([^)]*\)"#, with: "$1", options: .regularExpression)
        text = text.replacingOccurrences(of: #"(?m)^\s{0,3}(#{1,6}|>|[-*+]|\d+\.)\s+"#, with: "", options: .regularExpression)
        text = text.replacingOccurrences(of: #"[*_`~]{1,3}"#, with: "", options: .regularExpression)
        text = text.replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
        text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return text.count > 220 ? String(text.prefix(219)) + "…" : text
    }

    private func handleRunCompleted(
        conversationId: String,
        messageId: String,
        rawText: String,
        steps: [ToolStep],
        app: AppModel?,
        library: LibraryRepository?,
        artwork: AnimatedArtworkService?,
        ui: UIState?
    ) async {
        let artworkParsed = KnightArtworkParser.parse(rawText)
        let parsed = KnightAddedParser.parse(artworkParsed.cleanedText)
        let finalSteps = steps.map { var s = $0; s.isRunning = false; return s }
        var isJob = false

        if var updatedConvo = self.store.conversation(for: conversationId),
           let msgIdx = updatedConvo.messages.firstIndex(where: { $0.id == messageId }) {
            isJob = updatedConvo.messages[msgIdx].isJob == true
            if let runId = updatedConvo.messages[msgIdx].runId {
                jobSteps[runId] = nil
                KnightRunListener.shared.forget(runId)
            }
            updatedConvo.messages[msgIdx].text = parsed.cleanedText
            updatedConvo.messages[msgIdx].toolSteps = finalSteps
            updatedConvo.messages[msgIdx].addedTracks = parsed.addedTracks
            updatedConvo.messages[msgIdx].artworkJobs = artworkParsed.jobs.isEmpty ? nil : artworkParsed.jobs
            updatedConvo.messages[msgIdx].status = "completed"
            updatedConvo.updatedAt = Date()
            self.store.save(updatedConvo)
        }
        notifyReply(conversationId: conversationId, text: parsed.cleanedText, failed: false)

        if self.activeConversationId == conversationId { clearLiveState() }

        // The import queue checks its songs itself.
        if !isJob, !parsed.addedTracks.isEmpty,
           let app = app ?? self.app,
           let library = library ?? self.library,
           let artwork = artwork ?? self.artwork {
            let uiState = ui ?? self.ui ?? UIState()
            self.runArrivalWatcher(
                conversationId: conversationId,
                messageId: messageId,
                tracks: parsed.addedTracks,
                app: app,
                library: library,
                artwork: artwork,
                ui: uiState
            )
        }
    }

    // MARK: - Recovery of Running Messages

    /// Settles messages still marked "running" (the app was suspended or killed mid-run). With `reconnecting`,
    /// the current stream is assumed dead (it was suspended in the background) and is replaced.
    func recoverRunningMessages(reconnecting: Bool = false) async {
        guard !isRecovering else {
            if reconnecting { pendingReconnect = true }
            return
        }
        isRecovering = true
        var reconnect = reconnecting
        repeat {
            pendingReconnect = false
            await recoverPass(reconnecting: reconnect)
            reconnect = true
        } while pendingReconnect
        isRecovering = false
    }

    private func recoverPass(reconnecting: Bool) async {

        await client.update(baseURL: settings.baseURL, apiKey: settings.apiKey)
        await deliverUnsent()

        struct RunningTarget {
            let conversationId: String
            let message: KnightMessage
            let runId: String
            var messageId: String { message.id }
            var isJob: Bool { message.isJob == true }
        }

        var targets: [RunningTarget] = []
        for convo in store.conversations {
            for msg in convo.messages where msg.status == "running" && msg.unsent != true {
                if let runId = msg.runId, !runId.isEmpty {
                    targets.append(RunningTarget(conversationId: convo.id, message: msg, runId: runId))
                }
            }
        }
        // The live stream reports for itself, unless it is assumed dead.
        if !reconnecting { targets.removeAll { currentRunId == $0.runId && isStreamLive } }
        guard !targets.isEmpty else { return }
        // The run the chat is showing goes first, so it's reattached before any other.
        targets.sort { a, b in a.runId == currentRunId && b.runId != currentRunId }

        let statuses: [String: RunStatusResponse]
        do {
            statuses = try await runStatusesRetrying(ids: targets.map(\.runId))
        } catch {
            // Messages stay "running"; the chat and imports retry recovery until the server answers.
            Log.api.warning("Hermes: run status unavailable: \(error.localizedDescription)")
            if let currentRunId, targets.contains(where: { $0.runId == currentRunId }), !isStreamLive { clearLiveState() }
            return
        }

        var running: [RunningTarget] = []
        for target in targets {
            // Something else may have settled it while this pass was waiting.
            guard let message = store.conversation(for: target.conversationId)?.messages
                .first(where: { $0.id == target.messageId }), message.status == "running" else { continue }
            if currentRunId == target.runId, isStreamLive {
                guard reconnecting else { continue }
                streamGeneration += 1
                streamingTask?.cancel()
                streamingTask = nil
                endBackgroundTask()
            }

            guard let status = statuses[target.runId] else {
                markEnded(conversationId: target.conversationId, messageId: target.messageId,
                          text: message.text.isEmpty ? "Knight no longer has this request. Ask again." : message.text,
                          steps: message.toolSteps, status: "failed")
                if currentRunId == target.runId { clearLiveState() }
                continue
            }
            if let outcome = RunOutcome(status, partial: message.text) {
                let steps = message.toolSteps.isEmpty ? await replayedSteps(runId: target.runId) : message.toolSteps
                await finish(outcome, conversationId: target.conversationId, messageId: target.messageId,
                             steps: steps, partial: message.text, app: self.app, library: self.library,
                             artwork: self.artwork, ui: self.ui)
                if currentRunId == target.runId { clearLiveState() }
                continue
            }

            running.append(target)
            if target.isJob {
                jobSteps[target.runId] = status.step.map { Self.label(for: $0) }
                // Streamed only while its own chat is open.
                guard AppNotifications.shared.visibleConversationId == target.conversationId else { continue }
            }
            // Never steal the stream of another run that's alive.
            if isStreamLive && currentRunId != target.runId { continue }
            // Still running: reconnect to /events (replaying from start)
            beginBackgroundTask()
            streamingTask?.cancel()
            // Set now, not when the task starts: the next target of this pass must see the stream as taken.
            isRunning = true
            activeConversationId = target.conversationId
            currentRunId = target.runId
            streamingTask = Task {
                defer { self.endBackgroundTask() }
                await self.consumeEvents(
                    runId: target.runId,
                    conversationId: target.conversationId,
                    messageId: target.messageId,
                    app: self.app,
                    library: self.library,
                    artwork: self.artwork,
                    ui: self.ui
                )
            }
        }

        let listener = KnightRunListener.shared
        await listener.listen(to: running.filter { !$0.isJob }.map(\.runId), baseURL: settings.baseURL, apiKey: settings.apiKey)
        await listener.listen(to: running.filter(\.isJob).sorted { $0.message.date < $1.message.date }.map(\.runId),
                              one: true, baseURL: settings.baseURL, apiKey: settings.apiKey)
    }

    private static func label(for step: RunStatusResponse.Step) -> ToolStepLabel.Info {
        let arguments = try? JSONEncoder().encode(["command": step.preview ?? ""])
        return ToolStepLabel.label(for: step.name, argumentsJSON: arguments.map { String(decoding: $0, as: UTF8.self) } ?? "{}")
    }

    /// Questions the server never confirmed (the app was closed right after Send, or there was no connection).
    private func deliverUnsent() async {
        for conversation in store.conversations {
            for (index, message) in conversation.messages.enumerated()
            where message.status == "running" && message.unsent == true {
                guard let runId = message.runId, runId != unconfirmedRunId else { continue }
                let question = conversation.messages[..<index].last { $0.role == .user }?.text
                // An hour later the answer is no longer what the user is waiting for.
                guard let question, Date().timeIntervalSince(message.date) < 3600 else {
                    markEnded(conversationId: conversation.id, messageId: message.id,
                              text: "This never reached Knight. Try again.", steps: [], status: "failed")
                    continue
                }
                do {
                    _ = try await deliver(runId: runId, conversationId: conversation.id, messageId: message.id,
                                          text: question, isJob: message.isJob == true)
                } catch {
                    guard Self.isRefusal(error) else { return }     // unreachable: the rest would wait as long
                    markEnded(conversationId: conversation.id, messageId: message.id,
                              text: "Error: \(error.localizedDescription)", steps: [], status: "failed")
                }
            }
        }
    }

    /// Right after returning to the foreground the network often needs a moment.
    private func runStatusesRetrying(ids: [String]) async throws -> [String: RunStatusResponse] {
        var attempt = 0
        while true {
            do {
                return try await client.runStatuses(ids: ids)
            } catch {
                attempt += 1
                guard attempt < 4 else { throw error }
                try await Task.sleep(for: .seconds(Double(attempt)))
            }
        }
    }

    // MARK: - Arrival Watcher & Matched Songs (Untouched)

    func runArrivalWatcher(
        conversationId: String,
        messageId: String,
        tracks: [AddedTrack],
        app: AppModel,
        library: LibraryRepository,
        artwork: AnimatedArtworkService,
        ui: UIState
    ) {
        ArrivalWatcher.shared.watch(
            conversationId: conversationId,
            messageId: messageId,
            tracks: tracks,
            app: app,
            library: library,
            artwork: artwork,
            ui: ui,
            hermes: self
        )
    }

    func appendMatchedSong(conversationId: String, messageId: String, song: Song) {
        if var list = matchedSongs[messageId] {
            if !list.contains(where: { $0.id == song.id }) {
                list.append(song)
                matchedSongs[messageId] = list
            }
        } else {
            matchedSongs[messageId] = [song]
        }

        if var convo = store.conversation(for: conversationId),
           let msgIndex = convo.messages.firstIndex(where: { $0.id == messageId }) {
            if !convo.messages[msgIndex].matchedSongIds.contains(song.id) {
                convo.messages[msgIndex].matchedSongIds.append(song.id)
                convo.updatedAt = Date()
                store.save(convo)
            }
        }
    }

    func loadSongsIfNeeded(for message: KnightMessage, library: LibraryRepository) async {
        guard matchedSongs[message.id] == nil, !message.matchedSongIds.isEmpty else { return }
        let songs = await library.songs(ids: message.matchedSongIds)
        if !songs.isEmpty {
            matchedSongs[message.id] = songs
        }
    }
}
