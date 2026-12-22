"""Run the production loader and URLSession range transfer against loopback fixtures.
Only AVFoundation requests, logging and the player response are mocked.
Requires Swift and ffmpeg. Media is generated locally, including for the example video ID.
"""
from pathlib import Path
import base64
import hashlib
import http.server
import json
import subprocess
import tempfile
import threading

root = Path(__file__).resolve().parents[2]
loader = (root / "Orfeo/Core/YouTube/YouTubeResourceLoader.swift").read_text()
music = (root / "Orfeo/Core/YouTube/YouTubeMusic.swift").read_text()
models = music[music.index("enum YouTubeError:"):music.index("/// YouTube Music over InnerTube:")]
methods = loader.replace("import AVFoundation", "")
transfer = (root / "Orfeo/Core/YouTube/YouTubeRangeTransfer.swift").read_text()
hls = (root / "Orfeo/Core/YouTube/YouTubeHLS.swift").read_text()
expected = b"0123456789abcdef"
requests = []
with tempfile.TemporaryDirectory() as folder:
    audio = Path(folder) / "test.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                    "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(audio)], check=True)
    tone = audio.read_bytes()
    assert len(tone) > 32768
    # Reuse the generated AAC packets to make a 1:30:59 recording without network access.
    recording = Path(folder) / "long.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-stream_loop", "-1", "-i", str(audio),
                    "-t", "5459", "-c:a", "copy", "-movflags", "+faststart", str(recording)], check=True)
    long_audio = recording.read_bytes()
    assert len(long_audio) > 60 << 20
failures = {0: 1, 65536: 2, 65536 + (60 << 20): 1}



class Fixture(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        raw = self.headers.get("Range", "")
        start, end = map(int, raw.removeprefix("bytes=").split("-"))
        path = self.path.split("?", 1)[0]
        data = tone if path == "/audio" else expected
        if path == "/unknown-long":
            data = long_audio
        if path == "/capped":
            end = min(end, start + 1)
        end = min(end, len(data) - 1)
        requests.append({"fixture": path, "range": raw})
        if path == "/unknown-long" and failures.get(start, 0):
            failures[start] -= 1
            body, status = b"", 502
        elif path == "/unknown-prepare":
            body, status = b'{"error":"video unavailable https://private.invalid/token"}', 502
        elif path in ("/unknown-gateway", "/audio/gateway"):
            body, status = b"", 502
        elif path in ("/audio/missing", "/unknown-missing", "/expired", "/persistent", "/persistent-next"):
            body, status = b"", 404
        elif path in ("/short200", "/complete200", "/unknown-ignored-range"):
            body = expected[:4] if path == "/short200" else expected
            status = 200
        elif path == "/renew-changed":
            body, status = b"", 403
        elif path == "/renew-same":
            body, status = b"", 403
        elif path == "/renew-changed-next" or path == "/renew-same-next":
            body, status = data[start:end + 1], 206
        elif path == "/short206":
            body, status = expected[start:start + 2], 206
        else:
            body, status = data[start:end + 1], 206
        self.send_response(status)
        if status == 206:
            if path == "/wrong-range":
                content_range = f"bytes {start + 1}-{end + 1}/16"
            elif path == "/wrong-total":
                content_range = f"bytes {start}-{end}/32"
            else:
                content_range = f"bytes {start}-{end}/{len(data)}"
            self.send_header("Content-Range", content_range)
            if path == "/etag-change":
                self.send_header("ETag", '"v1"' if start == 0 else '"v2"')
            elif path in ("/renew-changed-next", "/renew-same-next"):
                self.send_header("ETag", '"stable"')
            elif path not in ("/wrong-range", "/wrong-total"):
                self.send_header("ETag", '"stable"')
        self.send_header("Content-Type", "application/json" if path == "/unknown-prepare" else "audio/mp4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Rejected headers cancel the data task.

    def log_message(self, *_):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
threading.Thread(target=server.serve_forever, daemon=True).start()
stubs = r'''
import Foundation
import FoundationNetworking
let fixtureID = ProcessInfo.processInfo.environment["FIXTURE_VIDEO_ID"] ?? "AaBbCcDdE_0"
protocol AVAssetResourceLoaderDelegate {}
final class AVAssetResourceLoader {}
actor YouTubeConfigStore {
 static let shared = YouTubeConfigStore()
 let disabled = false
 let message: String? = nil
 func current() -> YouTubeConfigStore { self }
}
struct Logger { func warning(_ s:String) {} }
enum Log { static let playback=Logger() }
enum AVFileType:String { case m4a="public.mpeg-4-audio" }
final class ContentInfo { var contentType:String?;var contentLength:Int64=0;var isByteRangeAccessSupported=false }
final class DataRequest {
 let requestedOffset:Int64 = CommandLine.arguments[1].hasSuffix("/unknown-missing") ? 90000 : 0
 lazy var currentOffset = requestedOffset
 let requestedLength=Int(CommandLine.arguments[2])!;let requestsAllDataToEndOfResource=true
 var received=Data()
 func respond(with data:Data) { received.append(data);currentOffset+=Int64(data.count) }
}
final class AVAssetResourceLoadingRequest {
 var contentInformationRequest:ContentInfo?=ContentInfo();var dataRequest:DataRequest?=DataRequest()
 var outcome="pending";var redirect:URLRequest?;var response:URLResponse?
 func finishLoading(){outcome="success"}
 func finishLoading(with error:Error){outcome="failure:"+error.localizedDescription}
}
actor YouTubeMusic {
 static let shared=YouTubeMusic()
 var verifiedHead: YTHead?
 func stream(videoId:String) async throws -> YTStream {
  let url = URL(string:CommandLine.arguments[1])!
  precondition(videoId == fixtureID)
  if url.path == "/audio" {
   let good = YTStream(url:url,userAgent:nil,contentLength:nil,client:"fixture",
                       expires:.distantFuture,chunkSize:32768,itag:139)
   var missing = good
   missing.url = url.appendingPathComponent("missing")
   missing.itag = 140
   var gateway = missing
   gateway.url = url.appendingPathComponent("gateway")
   let chosen = try await VerifiedStream.firstPlayable([missing, missing, gateway, good], avoiding:nil)
   precondition(chosen.stream.itag == 139)
   missing.url = url.appendingPathComponent("avoid")
   let retry = try await VerifiedStream.firstPlayable([missing, good], avoiding:140)
   precondition(retry.stream.itag == 139)
   verifiedHead = chosen.head
   return chosen.stream
  }
  let unknown = url.path.hasPrefix("/unknown-")
  return YTStream(url:url,userAgent:nil,contentLength:unknown ? nil : 16,
                  client:unknown ? "server" : "fixture",expires:.distantFuture,chunkSize:unknown ? 524288 : 4,itag:140)
 }
 func renew(videoId:String,expired:YTStream,status:Int) async throws -> YTStream {
  var new = expired
  new.url = URL(string:expired.url.absoluteString + "-next")!
  new.expires = Date().addingTimeInterval(600)
  if expired.url.path == "/renew-changed" { new.itag = 141 }
  return new
 }
 func serverStream(videoId:String) -> YTStream? { nil }
 func head(videoId:String,url:URL) -> YTHead? { verifiedHead }
 func invalidate(videoId:String,matchingURL:URL){}
 func reject(videoId:String,stream:YTStream){}
}
'''
main = r'''
@main struct Probe {
 static func main() async {
  let url = URL(string:CommandLine.arguments[1])!
  for (bytes, valid) in [("0000ftypM4A ",true), ("{ \"error\": 404 }",false), ("0000ftyp",false)] {
    let chunk = YouTubeRangeTransfer.Chunk(data:Data(bytes.utf8),total:100,entityTag:nil)
    precondition(((try? YTHead.verified(url:url,chunk:chunk)) != nil) == valid)
  }
  let id = UUID()
  let link = YouTubePlayerLink(entryID:id, videoID:fixtureID, position:5432.99)!
  precondition(link.id == id && link.embed.absoluteString == "https://www.youtube.com/embed/\(fixtureID)?playsinline=1&start=5432")
  precondition(link.music.absoluteString == "https://music.youtube.com/watch?v=\(fixtureID)")
  precondition(YouTubePlayerLink(entryID:id, videoID:"a/b?cdefghi", position:0) == nil)
  let master = """
  #EXTM3U
  #EXT-X-MEDIA:URI="https://h/expire/1797978869/small",TYPE=AUDIO,GROUP-ID="233",NAME="Default",DEFAULT=YES
  #EXT-X-MEDIA:URI="https://h/dub",TYPE=AUDIO,GROUP-ID="234",NAME="A, dub",DEFAULT=NO
  #EXT-X-MEDIA:URI="https://h/original",TYPE=AUDIO,GROUP-ID="234",NAME="Default",DEFAULT=YES
  """
  let renditions = YouTubeHLS.renditions(in: master)
  precondition(renditions.map(\.itag) == [234, 233] && renditions[0].url.path == "/original")
  precondition(YouTubeHLS.expiry(of: renditions[1].url).timeIntervalSince1970 == 1797978869)
  let loader = YouTubeResourceLoader(videoId:fixtureID,serverOnly:false)
  precondition(YouTubeResourceLoader.videoId(in:YouTubeResourceLoader.url(videoId:fixtureID)!) == fixtureID)
  let av = AVAssetResourceLoader()
  let r = AVAssetResourceLoadingRequest()
  loader.queue.sync {
    let old = AVAssetResourceLoadingRequest()
    _ = loader.resourceLoader(av,shouldWaitForLoadingOfRequestedResource:old)
    loader.resourceLoader(av,didCancel:old)
    _ = loader.resourceLoader(av,shouldWaitForLoadingOfRequestedResource:r)
  }
  while loader.queue.sync(execute: { r.outcome == "pending" }) {
    try! await Task.sleep(for:.milliseconds(10))
  }
  if url.path == "/unknown-long" {
    try! r.dataRequest!.received.write(to:URL(fileURLWithPath:CommandLine.arguments[3]))
  }
  let out:[String:Any] = ["outcome":r.outcome,"receivedBytes":r.dataRequest!.received.count,
    "bytesBase64":url.path == "/unknown-long" ? "" : r.dataRequest!.received.base64EncodedString(),"declaredLength":r.contentInformationRequest!.contentLength]
  let data=try! JSONSerialization.data(withJSONObject:out,options:[.sortedKeys]);print(String(data:data,encoding:.utf8)!)
 }
}
'''
try:
    with tempfile.TemporaryDirectory(prefix="km-loader-probe-") as temp:
        source = Path(temp) / "Probe.swift"
        binary = Path(temp) / "probe"
        source.write_text(stubs + models + hls + transfer + methods + main)
        build = subprocess.run(["swiftc", "-parse-as-library", str(source), "-o", str(binary)],
                               capture_output=True, text=True, timeout=120)
        if build.returncode:
            raise RuntimeError(build.stderr)
        output = {
            "source_sha256": hashlib.sha256(loader.encode()).hexdigest(),
            "cases": [],
        }
        recovered_long = Path(temp) / "recovered.m4a"
        for case in ("unknown-long", "unknown-gateway", "unknown-prepare", "capped", "audio", "expired", "persistent", "unknown-missing", "correct", "wrong-range", "wrong-total", "short206", "short200", "complete200",
                     "unknown-correct", "unknown-ignored-range", "zero-length-all", "etag-change", "renew-same", "renew-changed"):
            before = len(requests)
            case_path = "correct" if case == "zero-length-all" else case
            requested_length = "0" if case == "zero-length-all" else "16"
            run = subprocess.run([str(binary), f"http://127.0.0.1:{server.server_port}/{case_path}", requested_length, str(recovered_long)],
                                 capture_output=True, text=True, timeout=30)
            if run.returncode:
                raise RuntimeError(run.stderr)
            result = json.loads(run.stdout)
            output["cases"].append({"fixture": case, "result": result, "requests": requests[before:]})
        outcomes = {item["fixture"]: item["result"]["outcome"] for item in output["cases"]}
        assert outcomes == {
            "unknown-long": "success",
            "capped": "success",
            "unknown-prepare": "failure:This recording is unavailable to the backup player.",
            "unknown-gateway": "failure:YouTube Music answered with HTTP 502.",
            "audio": "success",
            "expired": "success",
            "persistent": "failure:YouTube Music answered with HTTP 404.",
            "unknown-missing": "failure:YouTube Music answered with HTTP 404.",
            "correct": "success",
            "wrong-range": "failure:YouTube Music sent something unexpected.",
            "wrong-total": "failure:The YouTube audio changed while recovering. Retry playback.",
            "short206": "failure:YouTube Music sent something unexpected.",
            "short200": "failure:The YouTube audio server did not honor a byte-range request. Retry playback.",
            "complete200": "failure:The YouTube audio server did not honor a byte-range request. Retry playback.",
            "unknown-correct": "success",
            "unknown-ignored-range": "failure:The YouTube audio server did not honor a byte-range request. Retry playback.",
            "zero-length-all": "success",
            "etag-change": "failure:The YouTube audio changed while recovering. Retry playback.",
            "renew-same": "success",
            "renew-changed": "failure:The YouTube audio changed while recovering. Retry playback.",
        }, outcomes
        by_fixture = {item["fixture"]: item["result"] for item in output["cases"]}
        expected_b64 = "MDEyMzQ1Njc4OWFiY2RlZg=="
        assert by_fixture["correct"]["bytesBase64"] == expected_b64
        assert by_fixture["unknown-correct"]["bytesBase64"] == expected_b64
        assert by_fixture["zero-length-all"]["bytesBase64"] == expected_b64
        assert by_fixture["renew-same"]["bytesBase64"] == expected_b64
        assert by_fixture["wrong-range"]["receivedBytes"] == 0
        assert by_fixture["wrong-total"]["receivedBytes"] == 0
        assert by_fixture["short206"]["receivedBytes"] == 0
        assert by_fixture["short200"]["receivedBytes"] == 0
        assert by_fixture["complete200"]["receivedBytes"] == 0
        assert by_fixture["renew-changed"]["receivedBytes"] == 0
        assert by_fixture["expired"]["bytesBase64"] == expected_b64
        # The first three reads can race. Read four must use the renewed URL,
        # even though it has a shorter validity period than the revoked one.
        assert not any(r["fixture"] == "/expired" and r["range"] == "bytes=12-15" for r in requests)
        assert len([r for r in requests if r["fixture"] == "/unknown-missing"]) == 1
        recovered = base64.b64decode(by_fixture["audio"]["bytesBase64"])
        assert recovered == tone
        assert any(r["fixture"] == "/audio/missing" for r in requests)
        assert not any(r["fixture"] == "/audio/avoid" for r in requests)
        assert any(r["fixture"] == "/audio" and r["range"].startswith("bytes=32768-") for r in requests)
        pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1",
                              "-ar", "44100", "pipe:1"], input=recovered, stdout=subprocess.PIPE, check=True).stdout
        assert len(pcm) >= 6 * 44100 * 2 and any(pcm[:44100])
        assert sum(r["fixture"] == "/unknown-gateway" for r in requests) == 3
        assert sum(r["fixture"] == "/unknown-prepare" for r in requests) == 1
        assert by_fixture["unknown-prepare"]["receivedBytes"] == 0
        assert sum(r["fixture"] == "/audio/gateway" for r in requests) == 1
        assert by_fixture["capped"]["bytesBase64"] == expected_b64
        assert not any(failures.values())
        assert recovered_long.read_bytes() == long_audio
        for position in (3, 5450):
            samples = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", str(position),
                                               "-i", str(recovered_long), "-t", "1", "-f", "s16le", "pipe:1"])
            assert any(samples)
        print(f"{len(outcomes)} fixtures passed, including byte-exact 1:30:59 recovery and bounded 502 retries")
finally:
    server.shutdown()
    server.server_close()
