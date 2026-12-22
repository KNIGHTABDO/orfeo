"""Play YouTube-shaped audio through the production loader with the real AVPlayer (macOS only).

Loopback cases use generated AAC: packed-audio HLS like YouTube's (up to ten hours, and live) and a fragmented
ten hour m4a like its direct links. `--live` plays real recordings through the production resolver instead; hosted
runners are often refused by YouTube, so that mode reports what happened and never fails the build.
"""
from pathlib import Path
import http.server
import json
import re
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
YT = ROOT / "Orfeo/Core/YouTube"
LIVE = "--live" in sys.argv
SEGMENT = 7.0
TEN_HOURS = 36000
LATENCY = 0.05
temp = tempfile.TemporaryDirectory(prefix="orfeo-avplayer-")
folder = Path(temp.name)

STUBS = r'''
import Foundation
struct Logger { func warning(_ s: String) { print("  log:", s) }; func info(_ s: String) { print("  log:", s) }; func error(_ s: String) { print("  log:", s) } }
enum Log { static let playback = Logger(); static let api = Logger() }
'''

LOOPBACK = r'''
actor YouTubeConfigStore {
    static let shared = YouTubeConfigStore()
    let disabled = false
    let message: String? = nil
    func current() -> YouTubeConfigStore { self }
}
actor YouTubeMusic {
    static let shared = YouTubeMusic()
    static var base: URL { URL(string: CommandLine.arguments[1])! }
    var verifiedHead: YTHead?
    func stream(videoId: String) async throws -> YTStream {
        let verified: VerifiedStream
        if videoId.hasPrefix("direct") {
            let direct = YTStream(url: Self.base.appendingPathComponent(videoId), userAgent: nil, contentLength: nil,
                                  client: "fixture", expires: .distantFuture, chunkSize: 2 << 20, itag: 140)
            verified = try await VerifiedStream.firstPlayable([direct], avoiding: nil)
        } else {
            verified = try await YouTubeHLS.verified(manifest: Self.base.appendingPathComponent("master/\(videoId)"),
                                                     client: "fixture", userAgent: nil, avoiding: nil)
        }
        if videoId != "live0000000" { verifiedHead = verified.head }
        return verified.stream
    }
    func renew(videoId: String, expired: YTStream, status: Int) async throws -> YTStream { expired }
    func serverStream(videoId: String) -> YTStream? { nil }
    func head(videoId: String, url: URL) -> YTHead? { verifiedHead?.url == url ? verifiedHead : nil }
    func invalidate(videoId: String, matchingURL: URL) {}
    func reject(videoId: String, stream: YTStream) {}
}
'''

MAIN = r'''
@main struct Probe {
    static func wait(_ limit: Double, _ done: () -> Bool) async -> Double? {
        let start = ProcessInfo.processInfo.systemUptime
        while ProcessInfo.processInfo.systemUptime - start < limit {
            if done() { return ProcessInfo.processInfo.systemUptime - start }
            try? await Task.sleep(for: .milliseconds(20))
        }
        return nil
    }

    @MainActor static func main() async {
        let id = CommandLine.arguments[2]
        let seekTo = Double(CommandLine.arguments[3])!
        let loader = YouTubeResourceLoader(videoId: id, serverOnly: false)
        let asset = AVURLAsset(url: YouTubeResourceLoader.url(videoId: id)!)
        asset.resourceLoader.setDelegate(loader, queue: loader.queue)
        let item = AVPlayerItem(asset: asset)
        item.preferredForwardBufferDuration = 20
        let player = AVQueuePlayer()
        player.isMuted = true
        player.insert(item, after: nil)
        player.play()
        var out: [String: Any] = ["id": id]
        func advanced(from base: Double, _ limit: Double) async -> Double? {
            await wait(limit) { item.status == .failed || item.currentTime().seconds > base + 1.5 }
        }
        let started = await advanced(from: 0, 25)
        out["started"] = item.status == .failed ? nil : started
        out["duration"] = item.duration.seconds.isFinite ? item.duration.seconds : -1
        if item.status != .failed, started != nil, seekTo > 0 {
            let finished = await player.seek(to: CMTime(seconds: seekTo, preferredTimescale: 600))
            out["seekFinished"] = finished
            let resumed = await advanced(from: seekTo, 25)
            out["seekResumed"] = item.status == .failed ? nil : resumed
            out["position"] = item.currentTime().seconds
        }
        if CommandLine.arguments[4] != "0", item.status != .failed {
            let base = item.currentTime().seconds
            try? await Task.sleep(for: .seconds(Double(CommandLine.arguments[4])!))
            out["playedMore"] = item.currentTime().seconds - base
        }
        out["hls"] = loader.playbackStream?.playlist ?? false
        out["itag"] = loader.playbackStream?.itag ?? 0
        out["error"] = item.error.map { "\($0)" } ?? loader.failure.map { "\($0)" } ?? ""
        out["waiting"] = player.reasonForWaitingToPlay?.rawValue ?? ""
        out["errorLog"] = item.errorLog()?.events.map { "\($0.errorStatusCode) \($0.errorComment ?? "")" } ?? []
        out["tracks"] = item.tracks.count
        player.pause()
        let data = try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
        print("RESULT " + String(data: data, encoding: .utf8)!)
        exit(0)
    }
}
'''


def adts_frames(data: bytes) -> list[bytes]:
    frames, at = [], 0
    while at + 7 <= len(data):
        assert data[at] == 0xFF and data[at + 1] & 0xF0 == 0xF0
        size = (data[at + 3] & 3) << 11 | data[at + 4] << 3 | data[at + 5] >> 5
        frames.append(data[at:at + size])
        at += size
    return frames


def timestamp_tag(seconds: float) -> bytes:
    """The ID3 PRIV frame that dates a packed-audio segment (RFC 8216, section 3.4)."""
    body = b"com.apple.streaming.transportStreamTimestamp\0" + (int(seconds * 90000) & (1 << 33) - 1).to_bytes(8, "big")
    frame = b"PRIV" + synchsafe(len(body)) + b"\0\0" + body
    return b"ID3\x04\0\0" + synchsafe(len(frame)) + frame


def synchsafe(value: int) -> bytes:
    return bytes(value >> shift & 0x7F for shift in (21, 14, 7, 0))


FRAME = 1024 / 44100
PER_SEGMENT = int(SEGMENT / FRAME)
SEGMENT_SECONDS = PER_SEGMENT * FRAME
DURATIONS = {"hlsshort000": 338, "hlslong0000": TEN_HOURS}
born = time.monotonic()
frames: list[bytes] = []
direct_file = folder / "direct.m4a"


class Fixture(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    served = 0

    def reply(self, status: int, body: bytes, kind: str, extra: dict[str, str] | None = None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
            Fixture.served += len(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def do_GET(self):
        time.sleep(LATENCY)
        base = f"http://127.0.0.1:{self.server.server_port}"
        kind, _, rest = self.path.lstrip("/").partition("/")
        if kind == "master":
            media = f"{base}/media/{rest}"
            text = ("#EXTM3U\n"
                    f'#EXT-X-MEDIA:URI="{media}?dub,1",TYPE=AUDIO,GROUP-ID="234",NAME="Dub",DEFAULT=NO,AUTOSELECT=YES\n'
                    f'#EXT-X-MEDIA:URI="{media}?small",TYPE=AUDIO,GROUP-ID="233",NAME="Default",DEFAULT=YES,AUTOSELECT=YES\n'
                    f'#EXT-X-MEDIA:URI="{media}?original",TYPE=AUDIO,GROUP-ID="234",NAME="Default",DEFAULT=YES,AUTOSELECT=YES\n')
            return self.reply(200, text.encode(), "application/vnd.apple.mpegurl")
        if kind == "media":
            name, _, query = rest.partition("?")
            assert query == "original", query
            pad = "x" * 1100  # Real segment links are over a kilobyte long.
            lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
            if name == "live0000000":
                first = int((time.monotonic() - born) / SEGMENT_SECONDS)
                lines += ["#EXT-X-TARGETDURATION:7", f"#EXT-X-MEDIA-SEQUENCE:{first}"]
                indices, end = range(first, first + 6), False
            else:
                lines += ["#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-TARGETDURATION:7"]
                indices, end = range(int(DURATIONS[name] / SEGMENT_SECONDS)), True
            for i in indices:
                lines += [f"#EXTINF:{SEGMENT_SECONDS:.6f},", f"{base}/segment/{i}/{pad}"]
            if end:
                lines.append("#EXT-X-ENDLIST")
            return self.reply(200, "\n".join(lines).encode(), "application/vnd.apple.mpegurl")
        if kind == "segment":
            index = int(rest.split("/")[0])
            start = index * PER_SEGMENT
            body = b"".join(frames[(start + i) % len(frames)] for i in range(PER_SEGMENT))
            return self.reply(200, timestamp_tag(start * FRAME) + body, "audio/aac")
        size = direct_file.stat().st_size
        first, last = re.match(r"bytes=(\d+)-(\d+)", self.headers["Range"]).groups()
        first, last = int(first), min(int(last), size - 1)
        if kind == "directcut00" and first >= 1 << 20:
            return self.reply(403, b"", "text/plain")
        with direct_file.open("rb") as f:
            f.seek(first)
            body = f.read(last - first + 1)
        self.reply(206, body, "audio/mp4", {"Content-Range": f"bytes {first}-{last}/{size}"})

    def log_message(self, *_):
        pass


def build() -> Path:
    music = (YT / "YouTubeMusic.swift").read_text()
    if LIVE:
        models = (YT / "YouTubeModels.swift").read_text()
        # The catalog models convert to the app's Song, which the resolver itself never needs.
        parts = [music, (YT / "YouTubeParser.swift").read_text(), (YT / "YouTubeConfig.swift").read_text(),
                 (YT / "YouTubeConfigStore.swift").read_text(), models]
    else:
        parts = [music[music.index("enum YouTubeError:"):music.index("/// YouTube Music over InnerTube:")], LOOPBACK]
    parts += [(YT / name).read_text() for name in ("YouTubeHLS.swift", "YouTubeRangeTransfer.swift", "YouTubeResourceLoader.swift")]
    sources = []
    for index, part in enumerate([STUBS + (LIVE_SONG if LIVE else ""), *parts, "import AVFoundation\n" + MAIN]):
        path = folder / f"Part{index}.swift"
        path.write_text(part if "import Foundation" in part else "import Foundation\n" + part)
        sources.append(str(path))
    binary = folder / "probe"
    result = subprocess.run(["swiftc", "-swift-version", "5", "-parse-as-library", *sources, "-o", str(binary)],
                            capture_output=True, text=True, timeout=300)
    if result.returncode:
        raise SystemExit("\n".join(line for line in result.stderr.splitlines() if "error:" in line)[:6000] or result.stderr[-4000:])
    return binary


def play(binary: Path, base: str, video: str, seek: float, more: float = 0) -> dict:
    run = subprocess.run([str(binary), base, video, str(seek), str(more)], capture_output=True, text=True, timeout=120)
    found = re.search(r"^RESULT (.*)$", run.stdout, re.M)
    logs = [line.strip() for line in run.stdout.splitlines() if line.startswith("  log:")]
    return (json.loads(found.group(1)) if found else {"id": video, "error": f"crashed: {run.stderr[-600:]}"}) | {"logs": logs}


# Only what YouTubeModels needs from the app's Song.
LIVE_SONG = (ROOT / "Orfeo/Core/API/Models.swift").read_text() if LIVE else ""


def loopback():
    adts, source = folder / "tone.aac", folder / "tone.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=70:sample_rate=44100",
                    "-ac", "2", "-c:a", "aac", "-b:a", "128k", "-f", "adts", str(adts)], check=True)
    frames.extend(adts_frames(adts.read_bytes()))
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(adts), "-c", "copy", "-bsf:a", "aac_adtstoasc", str(source)], check=True)
    muxing = subprocess.Popen(["ffmpeg", "-v", "error", "-stream_loop", "-1", "-i", str(source), "-t", str(TEN_HOURS),
                               "-c", "copy", "-movflags", "+dash+global_sidx", "-frag_duration", "10000000",
                               "-f", "mp4", str(direct_file)])
    binary = build()
    if muxing.wait(timeout=180):
        raise SystemExit("ffmpeg could not create the ten hour recording")
    print(f"ten hour direct file: {direct_file.stat().st_size >> 20} MiB")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    failures = []

    def check(video: str, ok, *args):
        before = Fixture.served
        result = play(binary, base, video, *args)
        passed = bool(ok(result))
        print("PASS" if passed else "FAIL", json.dumps(result), f"served={Fixture.served - before >> 10}K", flush=True)
        if not passed:
            failures.append(video)

    def seeks(duration: float):
        return lambda r: (r.get("started") and r.get("seekResumed") and abs(r["duration"] - duration) < 10
                          and not r["error"])
    check("hlsshort000", seeks(338), 300)
    check("hlslong0000", seeks(TEN_HOURS), 34000)
    check("directlong0", seeks(TEN_HOURS), 34000)
    check("live0000000", lambda r: r.get("started") and r.get("playedMore", 0) > 12 and not r["error"], 0, 16)
    # A link YouTube cuts off after 1 MiB must be refused before playback, not a minute into it.
    check("directcut00", lambda r: not r.get("started") and "403" in r["error"], 0)
    server.shutdown()
    if failures:
        raise SystemExit("failed: " + ", ".join(failures))


def live():
    binary = build()
    for video, seek in (("khnokW3Mw24", 250), ("GMpcG1Q9qSU", 6000), ("YN-5RSfmMqU", 34000), ("5GTLxmxVZH4", 0)):
        print(json.dumps(play(binary, "http://127.0.0.1", video, seek, 0 if seek else 12)), flush=True)


live() if LIVE else loopback()
