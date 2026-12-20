import Foundation

/// Pre-filled, editable defaults for Knight's own setup, so a fresh install only needs the password.
enum OrfeoDefaults {
    static let serverName = "Knight"
    static let username = "knight"
    /// Reachable anywhere (Oracle Cloud HTTPS).
    static let navidromeAddress = "https://music.84-235-234-104.sslip.io"
    /// Optional local LAN address (leave empty for cloud-only).
    static let navidromeLANAddress = ""
    /// Knight AI Brain (`orfeo-brain` / agy CLI).
    static let knightAIAddress = "https://knight.84-235-234-104.sslip.io"
}
