import AppIntents
import Foundation

@MainActor
public protocol IntentPlaybackHandling: AnyObject {
    func playPause() async
    func nextTrack() async
    func previousTrack() async
    func shuffleLibrary() async throws
    func playFavorites() async throws
    func playFavorites(startingAt songId: String) async throws
}

public enum IntentPlaybackBridge {
    @MainActor public static var handler: IntentPlaybackHandling?

    /// The app process wires the handler at launch; when it hasn't yet, say so instead of reporting a silent success.
    @MainActor public static func requireHandler() throws -> IntentPlaybackHandling {
        guard let handler else { throw IntentPlaybackError.appNotReady }
        return handler
    }
}

public enum IntentPlaybackError: Error, CustomLocalizedStringResourceConvertible {
    case appNotReady
    case emptyLibrary
    case noFavorites
    case songGone

    public var localizedStringResource: LocalizedStringResource {
        switch self {
        case .appNotReady: "Open Orfeo and sign in first, then try again."
        case .emptyLibrary: "There are no songs in your library yet."
        case .noFavorites: "You have no favorite songs yet."
        case .songGone: "That song is no longer in your library."
        }
    }
}

public struct PlayPauseIntent: AudioPlaybackIntent {
    public static var title: LocalizedStringResource = "Play/Pause"
    public static var description = IntentDescription("Toggles playback in Orfeo.")
    public static var openAppWhenRun: Bool = false

    public init() {}

    @MainActor
    public func perform() async throws -> some IntentResult {
        try await IntentPlaybackBridge.requireHandler().playPause()
        return .result()
    }
}

public struct NextTrackIntent: AudioPlaybackIntent {
    public static var title: LocalizedStringResource = "Next Track"
    public static var description = IntentDescription("Plays the next track in Orfeo.")
    public static var openAppWhenRun: Bool = false

    public init() {}

    @MainActor
    public func perform() async throws -> some IntentResult {
        try await IntentPlaybackBridge.requireHandler().nextTrack()
        return .result()
    }
}

public struct PreviousTrackIntent: AudioPlaybackIntent {
    public static var title: LocalizedStringResource = "Previous Track"
    public static var description = IntentDescription("Plays the previous track in Orfeo.")
    public static var openAppWhenRun: Bool = false

    public init() {}

    @MainActor
    public func perform() async throws -> some IntentResult {
        try await IntentPlaybackBridge.requireHandler().previousTrack()
        return .result()
    }
}

public struct ShuffleLibraryIntent: AudioPlaybackIntent {
    public static var title: LocalizedStringResource = "Shuffle Library"
    public static var description = IntentDescription("Shuffles your library in Orfeo.")
    public static var openAppWhenRun: Bool = false

    public init() {}

    @MainActor
    public func perform() async throws -> some IntentResult {
        try await IntentPlaybackBridge.requireHandler().shuffleLibrary()
        return .result()
    }
}

public struct PlayFavoritesIntent: AudioPlaybackIntent {
    public static var title: LocalizedStringResource = "Play Favorites"
    public static var description = IntentDescription("Plays your favorite songs in Orfeo.")
    public static var openAppWhenRun: Bool = false

    public init() {}

    @MainActor
    public func perform() async throws -> some IntentResult {
        try await IntentPlaybackBridge.requireHandler().playFavorites()
        return .result()
    }
}

public struct PlayFavoriteSongIntent: AudioPlaybackIntent {
    public static var title: LocalizedStringResource = "Play Favorite Song"
    public static var description = IntentDescription("Plays your favorite songs in Orfeo, starting with this one.")
    public static var openAppWhenRun: Bool = false
    public static var isDiscoverable: Bool = false

    @Parameter(title: "Song ID")
    public var songId: String

    public init() {}

    public init(songId: String) {
        self.songId = songId
    }

    @MainActor
    public func perform() async throws -> some IntentResult {
        try await IntentPlaybackBridge.requireHandler().playFavorites(startingAt: songId)
        return .result()
    }
}

@MainActor
public protocol IntentRecognitionHandling: AnyObject {
    /// Runs to the end of recognition. false when iOS refused to start from the background.
    func recognizeInBackground() async -> Bool
    func recognizeInForeground() async
}

public enum IntentRecognitionBridge {
    @MainActor public static var handler: IntentRecognitionHandling?
}

public struct RecognizeMusicIntent: AudioRecordingIntent, LiveActivityIntent {
    public static var title: LocalizedStringResource = "Recognize Music"
    public static var description = IntentDescription("Identifies music playing around you using Orfeo.")
    /// Stays in the current app when iOS allows the mic to start there, and opens Orfeo only when it doesn't.
    public static var supportedModes: IntentModes { [.background, .foreground(.dynamic)] }

    public init() {}

    @MainActor
    public func perform() async throws -> some IntentResult {
        guard let handler = IntentRecognitionBridge.handler else { throw IntentPlaybackError.appNotReady }
        if await handler.recognizeInBackground() { return .result() }
        try await continueInForeground(alwaysConfirm: false)
        await handler.recognizeInForeground()
        return .result()
    }
}
