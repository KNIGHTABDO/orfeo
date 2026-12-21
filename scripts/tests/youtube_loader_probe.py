"""Run the production loader and URLSession range transfer against loopback fixtures.
Only AVFoundation requests, logging and the stream resolver are mocked.
"""
from pathlib import Path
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
expected = b"0123456789abcdef"
requests = []


class Fixture(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        raw = self.headers.get("Range", "")
        start, end = map(int, raw.removeprefix("bytes=").split("-"))
        end = min(end, len(expected) - 1)
        path = self.path.split("?", 1)[0]
        requests.append({"fixture": path, "range": raw})
        if path in ("/unknown-missing", "/expired", "/persistent", "/persistent-next"):
            body, status = b"", 404
        elif path in ("/short200", "/complete200", "/unknown-ignored-range"):
            body = expected[:4] if path == "/short200" else expected
            status = 200
        elif path == "/renew-changed":
            body, status = b"", 403
        elif path == "/renew-same":
            body, status = b"", 403
        elif path == "/renew-changed-next" or path == "/renew-same-next":
            body, status = expected[start:end + 1], 206
        elif path == "/short206":
            body, status = expected[start:start + 2], 206
        else:
            body, status = expected[start:end + 1], 206
        self.send_response(status)
        if status == 206:
            if path == "/wrong-range":
                content_range = f"bytes {start + 1}-{end + 1}/16"
            elif path == "/wrong-total":
                content_range = f"bytes {start}-{end}/32"
            else:
                content_range = f"bytes {start}-{end}/16"
            self.send_header("Content-Range", content_range)
            if path == "/etag-change":
                self.send_header("ETag", '"v1"' if start == 0 else '"v2"')
            elif path in ("/renew-changed-next", "/renew-same-next"):
                self.send_header("ETag", '"stable"')
            elif path not in ("/wrong-range", "/wrong-total"):
                self.send_header("ETag", '"stable"')
        self.send_header("Content-Type", "audio/mp4")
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
 var outcome="pending"
 func finishLoading(){outcome="success"}
 func finishLoading(with error:Error){outcome="failure:"+error.localizedDescription}
}
actor YouTubeMusic {
 static let shared=YouTubeMusic()
 func stream(videoId:String) async throws -> YTStream {
  let url = URL(string:CommandLine.arguments[1])!
  let unknown = url.path.hasPrefix("/unknown-")
  return YTStream(url:url,userAgent:nil,contentLength:unknown ? nil : 16,
                  client:unknown ? "server" : "fixture",expires:.distantFuture,chunkSize:4,itag:140)
 }
 func renew(videoId:String,expired:YTStream,status:Int) async throws -> YTStream {
  var new = expired
  new.url = URL(string:expired.url.absoluteString + "-next")!
  new.expires = Date().addingTimeInterval(600)
  if expired.url.path == "/renew-changed" { new.itag = 141 }
  return new
 }
 func serverStream(videoId:String) -> YTStream? { nil }
 func head(videoId:String,url:URL) -> YTHead? { nil }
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
  let loader = YouTubeResourceLoader(videoId:"AaBbCcDdE_0",serverOnly:false)
  precondition(YouTubeResourceLoader.videoId(in:YouTubeResourceLoader.url(videoId:"AaBbCcDdE_0")!) == "AaBbCcDdE_0")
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
  let out:[String:Any] = ["outcome":r.outcome,"receivedBytes":r.dataRequest!.received.count,
    "bytesBase64":r.dataRequest!.received.base64EncodedString(),"declaredLength":r.contentInformationRequest!.contentLength]
  let data=try! JSONSerialization.data(withJSONObject:out,options:[.sortedKeys]);print(String(data:data,encoding:.utf8)!)
 }
}
'''
try:
    with tempfile.TemporaryDirectory(prefix="km-loader-probe-") as temp:
        source = Path(temp) / "Probe.swift"
        binary = Path(temp) / "probe"
        source.write_text(stubs + models + transfer + methods + main)
        build = subprocess.run(["swiftc", "-parse-as-library", str(source), "-o", str(binary)],
                               capture_output=True, text=True, timeout=120)
        if build.returncode:
            raise RuntimeError(build.stderr)
        output = {
            "source_sha256": hashlib.sha256(loader.encode()).hexdigest(),
            "cases": [],
        }
        for case in ("expired", "persistent", "unknown-missing", "correct", "wrong-range", "wrong-total", "short206", "short200", "complete200",
                     "unknown-correct", "unknown-ignored-range", "zero-length-all", "etag-change", "renew-same", "renew-changed"):
            before = len(requests)
            case_path = "correct" if case == "zero-length-all" else case
            requested_length = "0" if case == "zero-length-all" else "16"
            run = subprocess.run([str(binary), f"http://127.0.0.1:{server.server_port}/{case_path}", requested_length],
                                 capture_output=True, text=True, timeout=30)
            if run.returncode:
                raise RuntimeError(run.stderr)
            result = json.loads(run.stdout)
            output["cases"].append({"fixture": case, "result": result, "requests": requests[before:]})
        outcomes = {item["fixture"]: item["result"]["outcome"] for item in output["cases"]}
        assert outcomes == {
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
        }, (outcomes, output["cases"])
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
        print(f"{len(outcomes)} loader fixtures passed")
finally:
    server.shutdown()
    server.server_close()
