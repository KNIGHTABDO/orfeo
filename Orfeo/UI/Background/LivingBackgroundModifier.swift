import SwiftUI

extension View {
    /// Screen background: the living cover colors when Settings › Background has this screen on,
    /// otherwise the plain theme background.
    func livingBackground(_ screen: LivingBackgroundSettings.Screen,
                          source: LivingBackground.Source = .nowPlaying,
                          fallback: Color = Theme.background) -> some View {
        modifier(LivingBackgroundModifier(screen: screen, source: source, fallback: fallback))
    }

    /// Keep the native grouped cards and let the cover show through between them.
    func livingFormBackground(_ screen: LivingBackgroundSettings.Screen = .settings) -> some View {
        scrollContentBackground(.hidden)
            .livingBackground(screen, fallback: Theme.groupedBackground)
    }
}

private struct LivingBackgroundModifier: ViewModifier {
    let screen: LivingBackgroundSettings.Screen
    let source: LivingBackground.Source
    let fallback: Color

    @Environment(PlayerEngine.self) private var player
    @Environment(\.colorScheme) private var colorScheme
    @State private var isScrolling = false

    func body(content: Content) -> some View {
        content.frame(maxWidth: .infinity, maxHeight: .infinity).background {
            if isActive {
                LivingBackground(source: source, isHeld: isScrolling)
                    .transition(.opacity)
            } else {
                fallback.ignoresSafeArea()
            }
        }
        .animation(.easeInOut(duration: 0.6), value: isActive)
        // Redrawing the full-screen field also redraws the glass above it: leave that time to the scrolling.
        .onScrollPhaseChange { _, phase in isScrolling = phase.isScrolling }
        .onDisappear { isScrolling = false }
    }

    private var isActive: Bool {
        let settings = LivingBackgroundSettings.shared
        guard settings.isOn(for: screen) else { return false }
        if colorScheme == .light && !settings.followsLightAppearance { return false }
        // Nothing playing: a now-playing background would only show placeholder colors.
        if source == .nowPlaying && player.currentSong == nil { return false }
        return true
    }
}

extension LivingBackgroundSettings {
    /// Whether a screen with its own cover (album page) is painted by the living background.
    @MainActor func paints(_ screen: Screen, colorScheme: ColorScheme) -> Bool {
        isOn(for: screen) && (colorScheme == .dark || followsLightAppearance)
    }
}
