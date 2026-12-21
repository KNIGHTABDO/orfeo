import Foundation

// Compile with Orfeo/Core/Customization/LivingBackgroundSettings.swift.
@main
struct LivingBackgroundSettingsSmoke {
    @MainActor static func main() {
        let suite = "background-test-\(UUID())"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let expanded: Set<LivingBackgroundSettings.Screen> = [.library, .knight, .youTube, .settings]

        let fresh = LivingBackgroundSettings(defaults: defaults)
        precondition(fresh.screens == Set(LivingBackgroundSettings.Screen.allCases))
        fresh.set(.library, false)
        precondition(!LivingBackgroundSettings(defaults: defaults).isOn(for: .library))

        defaults.removePersistentDomain(forName: suite)
        defaults.set(["home", "queue"], forKey: "livingBackground.screens")
        defaults.set(false, forKey: "livingBackground.followsLight")
        let upgraded = LivingBackgroundSettings(defaults: defaults)
        precondition(upgraded.screens == expanded.union([.home, .queue]))
        precondition(!upgraded.followsLightAppearance)
        for screen in expanded { upgraded.set(screen, false) }
        precondition(LivingBackgroundSettings(defaults: defaults).screens == [.home, .queue])

        defaults.removePersistentDomain(forName: suite)
        defaults.set(["search"], forKey: "livingBackground.screens")
        let homeOff = LivingBackgroundSettings(defaults: defaults)
        precondition(homeOff.screens == [.search])
        homeOff.enabled = false
        homeOff.set(.library, true)
        let disabled = LivingBackgroundSettings(defaults: defaults)
        precondition(!disabled.isOn(for: .library))
        disabled.enabled = true
        precondition(disabled.isOn(for: .library) && !disabled.isOn(for: .home))
        print("Fresh install, upgrade, opt-outs and saved preferences passed")
    }
}
