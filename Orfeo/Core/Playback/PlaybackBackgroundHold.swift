import Observation
import UIKit

/// Keeps the app awake between two songs. iOS only lets a closed app run while it makes sound, and finding the next
/// YouTube song can take a few silent seconds.
@MainActor
final class PlaybackBackgroundHold {
    private weak var player: PlayerEngine?
    private var hold: BackgroundHold?

    init(player: PlayerEngine) {
        self.player = player
        observe()
    }

    private func observe() {
        guard let player else { return }
        withObservationTracking {
            _ = player.isBuffering
            _ = player.isPlaying
        } onChange: { [weak self] in
            Task { @MainActor [weak self] in
                self?.update()
                self?.observe()
            }
        }
    }

    private func update() {
        guard let player, player.isBuffering else {
            hold?.end()
            hold = nil
            return
        }
        if hold == nil { hold = BackgroundHold("NextSong") }
    }
}
