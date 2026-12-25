import Foundation

/// Picks what a YouTube radio should start from. YouTube builds a radio for an official song from its style, but
/// for an uploaded video it mostly follows the words of the title, so videos borrow the radio of the official song.
enum YouTubeRadioSeed {
    struct Match: Sendable {
        var song: YTSong
        /// False when only the artist agrees: the song itself is then a good suggestion too.
        var isSameSong: Bool
    }

    /// YouTube answers with this few songs when it knows nothing about the seed (recitations, live streams, rain
    /// sounds): a fixed list of unrelated hits. A real radio has about 50.
    static let unrelatedLimit = 25

    static func query(title: String, artist: String) -> String {
        let words = core(title).joined(separator: " ")
        // "Artist - Title" already names the artist; the byline is then only the uploader.
        let namesArtist = title.range(of: #"\s[-–—|]\s"#, options: .regularExpression) != nil
        return namesArtist || artist.isEmpty ? words : "\(words) \(artist)"
    }

    /// The official song behind a video, or else a song by the artist the video names.
    static func official(title: String, artist: String, in results: [YTSong]) -> Match? {
        // Instrumentals "in the style of" an artist are not that artist's songs.
        guard title.range(of: "type beat", options: .caseInsensitive) == nil else { return nil }
        let titleWords = Set(core(title))
        let known = titleWords.union(words(title)).union(words(artist))
        let candidates = results.prefix(8)
        if let song = candidates.first(where: { candidate in
            let name = Set(core(withoutGuests(candidate.title)))
            return !name.isEmpty && name.isSubset(of: titleWords)
                && words(candidate.artistLine).contains { isDistinctive($0) && known.contains($0) }
        }) {
            return Match(song: song, isSameSong: true)
        }
        // The title names the artist more reliably than the byline, which may be a fan's channel.
        for names in [Set(words(title)), known] {
            if let song = candidates.first(where: { candidate in
                let lead = words(leadArtist(candidate.artists.first?.name ?? ""))
                return lead.contains { $0.count > 2 && isDistinctive($0) } && names.isSuperset(of: lead)
            }) {
                return Match(song: song, isSameSong: false)
            }
        }
        return nil
    }

    /// Another upload, cover or version of the song called `seed`.
    static func isSameSong(_ title: String, as seed: String) -> Bool {
        let a = Set(core(seed)), b = Set(core(withoutGuests(title)))
        guard !a.isEmpty else { return false }
        // A one-word title is often part of another one ("Salam" / "Salam Alaykoum").
        return a == b || (a.count > 1 && a.isSubset(of: b))
    }

    /// Equal for the audio and the video of one song.
    static func key(title: String, artist: String) -> String {
        core(withoutGuests(title)).joined(separator: " ") + "|"
            + words(leadArtist(artist)).joined(separator: " ")
    }

    // MARK: Words

    private static let noise: Set<String> = [
        "official", "officiel", "officielle", "video", "audio", "lyrics", "lyric", "lyrical", "paroles", "clip",
        "hd", "hq", "4k", "mv", "feat", "ft", "featuring", "prod", "by", "visualizer", "visualiser", "exclusive",
        "exclusif", "music", "live", "version", "remix", "cover", "slowed", "reverb", "sped", "up", "tiktok",
        "full", "original", "كلمات", "الكلمات", "حصريا", "حصري", "فيديو", "كليب",
    ]
    private static let commonNameWords: Set<String> = [
        "the", "and", "dj", "cheb", "cheba", "mc", "lil", "big", "young", "sheikh",
    ]

    private static func isDistinctive(_ word: String) -> Bool {
        word.count > 1 && !commonNameWords.contains(word) && !noise.contains(word)
    }

    private static func words(_ text: String) -> [String] {
        text.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
            .components(separatedBy: CharacterSet.alphanumerics.inverted)
            .filter { !$0.isEmpty }
    }

    /// The words of a title without brackets and upload decoration ("Official Video", "slowed").
    private static func core(_ title: String) -> [String] {
        let bare = title.replacingOccurrences(of: #"[\(\[\{【].*?[\)\]\}】]"#, with: " ", options: .regularExpression)
        let main = words(bare).filter { !noise.contains($0) }
        return main.isEmpty ? words(title).filter { !noise.contains($0) } : main
    }

    private static func leadArtist(_ artist: String) -> String {
        artist.replacingOccurrences(of: #"(?i)\s*(,|&|\sx\s|\s(feat|ft)\b).*$"#, with: "", options: .regularExpression)
    }

    private static func withoutGuests(_ title: String) -> String {
        title.replacingOccurrences(of: #"(?i)\s(feat|ft|featuring)\b.*$"#, with: "", options: .regularExpression)
    }
}
