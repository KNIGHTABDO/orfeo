import Foundation

/// A track added by the Hermes agent to the music library.
struct AddedTrack: Codable, Hashable, Identifiable, Sendable {
    var id: String { "\(artist):\(title):\(album)" }
    var artist: String
    var title: String
    var album: String
    var folder: String?
    var playlist: String?
}

/// Parses and strips the ```knight-added ... ``` fenced block from assistant output.
enum KnightAddedParser {
    struct ParseResult: Sendable {
        let cleanedText: String
        let addedTracks: [AddedTrack]
    }

    /// Extracts the added tracks of every ```knight-added ... ``` block in the text and strips the blocks.
    static func parse(_ text: String) -> ParseResult {
        let pattern = "```knight-added[\\s\\S]*?```"
        guard let regex = try? NSRegularExpression(pattern: pattern, options: []) else {
            return ParseResult(cleanedText: text, addedTracks: [])
        }
        let matches = regex.matches(in: text, range: NSRange(text.startIndex..., in: text))
        guard !matches.isEmpty else { return ParseResult(cleanedText: text, addedTracks: []) }

        var tracks: [AddedTrack] = []
        var cleaned = text
        // Last block first, so the earlier ranges stay valid.
        for match in matches.reversed() {
            guard let range = Range(match.range, in: cleaned) else { continue }
            let inner = String(cleaned[range].dropFirst("```knight-added".count).dropLast(3))
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if let data = inner.data(using: .utf8) {
                let decoder = JSONDecoder()
                if let list = try? decoder.decode([AddedTrack].self, from: data) {
                    tracks = list + tracks
                } else if let single = try? decoder.decode(AddedTrack.self, from: data) {
                    tracks = [single] + tracks
                }
            }
            cleaned.removeSubrange(range)
        }
        // The same song listed twice would be two cards with one identity.
        var seen = Set<String>()
        tracks = tracks.filter { seen.insert($0.id).inserted }
        cleaned = cleaned.trimmingCharacters(in: .whitespacesAndNewlines)

        return ParseResult(cleanedText: cleaned, addedTracks: tracks)
    }
}
