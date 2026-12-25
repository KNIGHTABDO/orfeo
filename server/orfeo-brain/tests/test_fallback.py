"""Claude Code stands in when agy is out of quota: driven with two fake CLIs that print what the real ones do."""
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from orfeo_brain import agy, claude, runs  # noqa: E402

QUOTA = "RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 2h21m33s."

FAKE_AGY = """#!%(py)s
import json, os, sys
open(os.environ["FAKE_LOG"], "a").write(json.dumps(["agy", sys.argv]) + "\\n")
mode = open(os.environ["FAKE_MODE"]).read()
if mode == "quota":
    sys.stderr.write("AGY_ERROR: " + json.dumps({"short_error": "%(quota)s"}) + "\\n"); sys.exit(3)
if mode == "auth":
    sys.stderr.write("Error: authentication required. Run 'agy' to log in, then retry.\\n"); sys.exit(1)
if mode == "bug":
    sys.stderr.write("segfault\\n"); sys.exit(2)
def p(o): print(json.dumps(o), flush=True)
p({"event": "init", "conversation_id": "agy-1"})
if mode == "midway":
    p({"event": "step_update", "step_update": {"step_type": "tool", "step_index": 1, "tool_name": "run_command",
       "tool_info": {"parameters": {"CommandLine": "orfeo-tool music.add A B"}}}})
    p({"event": "result", "result": {"status": "ERROR", "error": "%(quota)s", "conversation_id": "agy-1"}}); sys.exit(3)
p({"event": "step_update", "step_update": {"step_type": "agent_response", "step_index": 1, "text_delta": "from agy"}})
p({"event": "result", "result": {"status": "SUCCESS", "conversation_id": "agy-1"}})
"""

FAKE_CLAUDE = """#!%(py)s
import json, os, sys
open(os.environ["FAKE_LOG"], "a").write(json.dumps(["claude", sys.argv]) + "\\n")
def p(o): print(json.dumps(o), flush=True)
p({"type": "system", "subtype": "init", "session_id": "cl-1"})
if os.environ.get("FAKE_CLAUDE_OUT"):
    p({"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in - Please run /login", "session_id": "cl-1"})
    sys.exit(1)
p({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "orfeo-tool library.stats"}}]}})
p({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "{}"}]}})
p({"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "text"}}})
for t in ("from ", "claude"):
    p({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": t}}})
p({"type": "assistant", "message": {"content": [{"type": "text", "text": "from claude"}]}})
p({"type": "result", "subtype": "success", "is_error": False, "result": "from claude", "session_id": "cl-1"})
"""


@unittest.skipIf(os.name == "nt", "the fake CLIs need a POSIX shebang")
class FallbackTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        d = Path(self.dir.name)
        for name, src in (("agy", FAKE_AGY), ("claude", FAKE_CLAUDE)):
            f = d / name
            f.write_text(src % {"py": sys.executable, "quota": QUOTA} if name == "agy" else src % {"py": sys.executable})
            f.chmod(f.stat().st_mode | stat.S_IXUSR)
        self.log, self.mode_file = d / "log", d / "mode"
        self.log.write_text("")
        for p in (mock.patch.object(agy, "AGY", str(d / "agy")), mock.patch.object(claude, "CLAUDE", str(d / "claude")),
                  mock.patch.object(claude, "ENABLED", True),
                  mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log), "FAKE_MODE": str(self.mode_file)})):
            p.start()
            self.addCleanup(p.stop)
        self.store = runs.Store(str(d / "data"), str(d), str(d))

    def ask(self, prompt, mode, session="s"):
        self.mode_file.write_text(mode)
        run = self.store.start(session, prompt)
        end = time.time() + 15
        while time.time() < end and (run.status not in runs.TERMINAL or run.id in self.store.runs):
            time.sleep(0.02)
        return run

    def calls(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()]

    def test_agy_answers_when_it_can(self):
        self.assertEqual(self.ask("hi there", "ok").output, "from agy")
        self.assertEqual([c[0] for c in self.calls()], ["agy"])

    def test_quota_switches_to_claude_and_rests_agy(self):
        run = self.ask("hi there", "quota")
        self.assertEqual((run.status, run.output), ("completed", "from claude"))
        self.assertEqual([e["event"] for e in run.events], ["run.started", "tool.started", "tool.completed",
                                                            "message.delta", "message.delta", "run.completed"])
        self.assertEqual(run.events[1]["tool_name"], "library.stats")
        args = self.calls()[-1][1]
        self.assertEqual(args[args.index("--model") + 1], "claude-sonnet-5-5")
        self.assertEqual(args[args.index("--effort") + 1], "medium")
        self.assertIn("--dangerously-skip-permissions", args)
        self.ask("again please", "quota")
        self.assertEqual([c[0] for c in self.calls()], ["agy", "claude", "claude"])
        self.assertIn("cl-1", self.calls()[-1][1])  # same Claude conversation
        self.assertEqual(self.store.stats()["claude_runs"], 2)

    def test_signed_out_agy_switches_too(self):
        self.assertEqual(self.ask("hi there", "auth").output, "from claude")

    def test_other_errors_do_not_switch(self):
        self.assertEqual(self.ask("hi there", "bug").status, "failed")
        self.assertNotIn("claude", [c[0] for c in self.calls()])

    def test_context_follows_both_ways(self):
        self.ask("first question", "ok")
        self.ask("second question", "quota")
        self.assertIn("first question", self.calls()[-1][1][-1])
        self.store.agy_paused_until = 0
        self.ask("third question", "ok")
        back = self.calls()[-1]
        self.assertEqual(back[0], "agy")
        self.assertIn("second question", " ".join(back[1]))
        self.assertNotIn("first question", " ".join(back[1]))  # agy answered that one itself

    def test_cut_off_midway_tells_claude_what_ran(self):
        self.assertEqual(self.ask("add A B", "midway").output, "from claude")
        self.assertIn("orfeo-tool music.add A B", self.calls()[-1][1][-1])

    def test_both_out_is_a_clear_error(self):
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_OUT": "1"}):
            run = self.ask("hi there", "quota")
        self.assertEqual(run.status, "failed")
        self.assertIn("both unavailable", run.error)

    def test_blocked_for(self):
        self.assertEqual(agy.blocked_for(QUOTA), 3600)
        self.assertEqual(agy.blocked_for("quota reached. Resets in 4m10s."), 250)
        self.assertEqual(agy.blocked_for("You've hit your session limit"), 600)
        self.assertIsNone(agy.blocked_for("Knight took too long and was stopped."))


if __name__ == "__main__":
    unittest.main()
