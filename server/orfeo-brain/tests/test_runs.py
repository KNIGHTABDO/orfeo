"""What lets the app be closed: repeated sends, waiting for the end, imports beside chats, and a restart."""
import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from orfeo_brain import runs, service  # noqa: E402

ID = "run_" + "a" * 32


class RunTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.dir.cleanup)
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)
        self.answered = []

        def answer(_store, run):
            self.gate.wait(10)
            self.answered.append(run.prompt)
            return {"ok": True, "output": "done " + run.prompt, "error": None}

        patch = mock.patch.object(runs.Store, "_answer", answer)
        patch.start()
        self.addCleanup(patch.stop)

    def store(self):
        return runs.Store(self.dir.name, self.dir.name, self.dir.name)

    def until(self, check):
        end = time.monotonic() + 5
        while not check():
            self.assertLess(time.monotonic(), end, "took too long")
            time.sleep(0.01)

    def test_the_same_id_is_the_same_run(self):
        s = self.store()
        first = s.start("km-1", "add it", ID)
        self.assertIs(s.start("km-1", "add it", ID), first)
        self.gate.set()
        self.assertTrue(first.wait(5))
        self.until(lambda: ID not in s.runs)
        self.assertEqual(s.start("km-1", "add it", ID).output, "done add it")
        self.assertEqual(self.answered, ["add it"])

    def test_a_chat_does_not_wait_behind_imports(self):
        s = self.store()
        imports = [s.start(f"km-{i}", str(i), background=True) for i in range(20)]
        self.until(lambda: sum(r.status == "running" for r in imports) == runs.MAX_BACKGROUND)
        chat = s.start("km-chat", "hello")
        self.until(lambda: chat.status == "running")
        s.stop(imports[-1])
        self.gate.set()
        self.assertTrue(all(r.wait(5) for r in imports))
        self.assertEqual((imports[-1].status, "19" in self.answered), ("cancelled", False))

    def test_a_restart_starts_what_had_not_begun_and_only_that(self):
        s = self.store()
        begun = [s.start(f"km-{i}", str(i), background=True) for i in range(runs.MAX_BACKGROUND)]
        self.until(lambda: all(r.status == "running" for r in begun))
        waiting = s.start("km-w", "later", ID, background=True)
        again = self.store()
        self.assertEqual(again.get(begun[0].id).status, "failed")
        self.gate.set()
        run = again.get(waiting.id)
        self.assertTrue(run.wait(5))
        self.assertEqual((run.output, run.background), ("done later", True))
        self.until(lambda: not s.runs)      # the first store lives on in this process

    def test_http(self):
        class Handler(service.Handler):
            store, key = self.store(), "k"

            def log_message(self, *_):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def call(method, path, body=None):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
            c.request(method, path, body and json.dumps(body), {"Authorization": "Bearer k"})
            r = c.getresponse()
            answer = r.status, json.loads(r.read())
            c.close()
            return answer

        send = {"session_id": "km-1", "input": "hi", "run_id": ID, "background": True}
        self.assertEqual(call("POST", "/v1/runs", {**send, "run_id": "../x"})[0], 400)
        self.assertEqual(call("POST", "/v1/runs", send)[1]["run_id"], ID)
        self.assertEqual(call("POST", "/v1/runs", send)[1]["run_id"], ID)
        self.assertEqual([r["run_id"] for r in call("GET", f"/v1/runs?ids=run_gone,{ID}")[1]["runs"]], [ID])
        self.assertEqual(call("GET", "/v1/runs/run_gone/wait")[0], 404)
        threading.Timer(0.3, self.gate.set).start()
        status, run = call("GET", f"/v1/runs/{ID}/wait")
        self.assertEqual((status, run["status"], run["output"]), (200, "completed", "done hi"))
        self.assertEqual(self.answered, ["hi"])


if __name__ == "__main__":
    unittest.main()
