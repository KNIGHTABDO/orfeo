import Foundation

/// Resolves the shared App Group identifier on both paid Apple Developer installs
/// (`group.com.knightabdo.knightmusic`) and Free SideStore installs where SideSign
/// appends `.<TEAMID>` (e.g. `group.com.knightabdo.knightmusic.GR6MHZ8GV5`).
public enum OrfeoAppGroup {
    public static let baseID = "group.com.knightabdo.knightmusic"

    public static let identifier: String = {
        let fm = FileManager.default
        if fm.containerURL(forSecurityApplicationGroupIdentifier: baseID) != nil {
            return baseID
        }
        if let groups = Bundle.main.infoDictionary?["ALTAppGroups"] as? [String] {
            for candidate in groups where fm.containerURL(forSecurityApplicationGroupIdentifier: candidate) != nil {
                return candidate
            }
        }
        if let bundleID = Bundle.main.bundleIdentifier {
            for part in bundleID.split(separator: ".") where part.count == 10 {
                let team = String(part)
                if team.allSatisfy({ $0.isASCII && ($0.isUppercase || $0.isNumber) }) {
                    let candidate = "\(baseID).\(team)"
                    if fm.containerURL(forSecurityApplicationGroupIdentifier: candidate) != nil {
                        return candidate
                    }
                }
            }
        }
        return baseID
    }()
}
