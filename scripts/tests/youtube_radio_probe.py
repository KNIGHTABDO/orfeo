"""What plays after a YouTube song: the production radio seeding, against canned YouTube answers."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

YT = Path(__file__).resolve().parents[2] / "Orfeo/Core/YouTube"
music = (YT / "YouTubeMusic.swift").read_text()
similar = re.search(r"    func similarSongs\(to song: Song\).*?\n    }\n", music, re.S)
if not similar:
    sys.exit("YouTubeMusic.similarSongs(to:) not found")

FIXTURE = r'''
import Foundation
struct YTArtistRef: Sendable { var name: String }
struct YTSong: Sendable {
    var videoId: String, title: String, artists: [YTArtistRef], isVideo: Bool
    var artistLine: String { artists.map(\.name).joined(separator: ", ") }
    init(_ id: String, _ title: String, _ artist: String, video: Bool = false) {
        videoId = id; self.title = title; artists = [YTArtistRef(name: artist)]; isVideo = video
    }
}
struct Song { var title: String; var artist: String?; var youTubeVideoId: String? }
struct Logger { func error(_ text: String) {} }
enum Log { static let playback = Logger() }
struct Down: Error {}

struct FakeYouTube {
    var radios: [String: [YTSong]]
    var searches: [String: [YTSong]] = [:]
    func radio(videoId: String) async throws -> [YTSong] { radios[videoId] ?? [] }
    func searchSongs(_ query: String) async throws -> [YTSong] {
        guard let found = searches[query] else { print("  unexpected search: \(query)"); throw Down() }
        return found
    }
SIMILAR
}

func filler(_ prefix: String, _ count: Int = 45) -> [YTSong] {
    (0..<count).map { YTSong("\(prefix)\($0)", "\(prefix) song \($0)", "\(prefix) artist \($0)") }
}
nonisolated(unsafe) var failures = 0
func check(_ name: String, _ youTube: FakeYouTube, _ seed: YTSong, keeps: [String], drops: [String]) async {
    let song = Song(title: seed.title, artist: seed.artistLine, youTubeVideoId: seed.videoId)
    let ids = ((try? await youTube.similarSongs(to: song)) ?? []).map(\.videoId)
    let ok = keeps.allSatisfy(ids.contains) && !drops.contains(where: ids.contains)
    print(ok ? "PASS" : "FAIL", name, ok ? "" : "got \(ids.prefix(8))")
    if !ok { failures += 1 }
}

@main struct Probe {
    static func main() async {
        let hello = YTSong("hello", "Hello", "Adele")
        await check("official song keeps its radio, without covers",
                    FakeYouTube(radios: ["hello": [hello, YTSong("cover", "Hello (Cover)", "Someone")] + filler("style")]),
                    hello, keeps: ["style0"], drops: ["hello", "cover"])

        let upload = YTSong("upload", "Adele - Hello (lyrics)", "belizzi", video: true)
        await check("uploaded video borrows the official song's radio",
                    FakeYouTube(radios: ["upload": [upload] + filler("name"), "hello": [hello] + filler("style")],
                                searches: ["adele hello": [YTSong("other", "Hello", "Lionel Richie"), hello]]),
                    upload, keeps: ["style0"], drops: ["name0", "hello", "upload"])

        let concert = YTSong("concert", "Cheb Bilal - LIVE 2012 in ORAN", "Youcef Nasro", video: true)
        let bilal = YTSong("bilal", "Jit Par Hasard", "Cheb Bilal")
        await check("concert continues with its artist",
                    FakeYouTube(radios: ["concert": [concert] + filler("name"), "bilal": [bilal] + filler("rai")],
                                searches: ["cheb bilal 2012 in oran": [YTSong("fan", "Enfin", "Nasro"), bilal]]),
                    concert, keeps: ["bilal", "rai0"], drops: ["name0"])

        let surah = YTSong("surah", "Surah Yasin", "Al Sudais")
        await check("unrelated filler is replaced by the same reciter",
                    FakeYouTube(radios: ["surah": [surah] + filler("rap", 18)],
                                searches: ["surah yasin Al Sudais": [surah], "Al Sudais": filler("recitation", 20)]),
                    surah, keeps: ["recitation0"], drops: ["rap0", "surah"])

        let beat = YTSong("beat", "[FREE] Drake Type Beat - Down", "sonni", video: true)
        await check("type beats stay instrumentals",
                    FakeYouTube(radios: ["beat": [beat] + filler("beats")],
                                searches: ["drake type beat down": [YTSong("drake", "Down", "Drake")]]),
                    beat, keeps: ["beats0"], drops: ["drake"])

        await check("a failed lookup keeps YouTube's radio",
                    FakeYouTube(radios: ["upload": [upload] + filler("name")], searches: [:]),
                    upload, keeps: ["name0"], drops: ["upload"])

        let salam = YTSong("salam", "Salam", "DYSTINCT")
        await check("one-word titles do not drop longer ones",
                    FakeYouTube(radios: ["salam": [salam, YTSong("longer", "Salam Alaykoum", "Someone")] + filler("style")]),
                    salam, keeps: ["longer"], drops: ["salam"])
        exit(failures == 0 ? 0 : 1)
    }
}
'''

with tempfile.TemporaryDirectory(prefix="orfeo-radio-") as folder:
    source = Path(folder) / "Probe.swift"
    source.write_text(FIXTURE.replace("SIMILAR", similar.group(0)))
    binary = Path(folder) / "probe"
    subprocess.run(["swiftc", "-swift-version", "5", "-parse-as-library", str(YT / "YouTubeRadioSeed.swift"), str(source),
                    "-o", str(binary)], check=True)
    sys.exit(subprocess.run([str(binary)], timeout=60).returncode)
