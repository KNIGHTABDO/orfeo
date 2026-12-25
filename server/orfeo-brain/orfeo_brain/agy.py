"""Runs one agy turn and turns its stream-json lines into Hermes-style run events."""
import collections
import json
import os
import queue
import re
import signal
import subprocess
import threading
import time

AGY = os.environ.get("ORFEO_AGY_BIN", os.path.expanduser("~/.local/bin/agy"))
MODEL = os.environ.get("ORFEO_AGY_MODEL", "gemini-helium-medium")
IDLE_LIMIT = int(os.environ.get("ORFEO_AGY_IDLE_SECONDS", "300"))
HARD_LIMIT = int(os.environ.get("ORFEO_AGY_HARD_SECONDS", "1200"))
TIMED_OUT = "Knight took too long and was stopped."


class Turn:
    """One agy process. `emit(event_dict)` gets every mapped event; `run()` returns the final dict."""

    name = "agy"

    def __init__(self, prompt, workspace, conversation_id, emit, tools_dir):
        self.prompt = prompt
        self.workspace = workspace
        self.conversation_id = conversation_id
        self.emit = emit
        self.tools_dir = tools_dir
        self.proc = None
        self.cancelled = False
        self.text = ""
        self.conv = conversation_id
        self.result = None
        self._last_kind = None
        self._tools = {}  # step_index -> started?

    def cmd(self):
        c = [AGY, "-p", self.prompt, "--model", MODEL, "--output-format", "stream-json",
             "--dangerously-skip-permissions", "--print-timeout", f"{HARD_LIMIT}s"]
        if self.conversation_id:
            c += ["--conversation", self.conversation_id]
        return c

    def cancel(self):
        self.cancelled = True
        self._kill()

    def _kill(self):
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                for _ in range(20):
                    if self.proc.poll() is not None:
                        return
                    time.sleep(0.05)
                if self.proc.poll() is None:
                    os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def run(self):
        """Returns {"ok", "conversation_id", "output", "error", "saw_result"}."""
        env = dict(os.environ)
        env["PATH"] = self.tools_dir + os.pathsep + env.get("PATH", "")
        # agy reads its saved sign-in file only in an SSH session; elsewhere it wants a desktop keyring, which a server
        # service does not have, and every turn fails with "authentication failed".
        env.setdefault("SSH_CONNECTION", "127.0.0.1 0 127.0.0.1 22")
        self.proc = subprocess.Popen(self.cmd(), cwd=self.workspace, env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                     start_new_session=True)
        lines = queue.Queue()
        err_tail = collections.deque(maxlen=40)

        def pump_out():
            for line in self.proc.stdout:
                lines.put(line)
            lines.put(None)

        def pump_err():
            for line in self.proc.stderr:
                err_tail.append(line)

        threading.Thread(target=pump_out, daemon=True).start()
        err_pump = threading.Thread(target=pump_err, daemon=True)
        err_pump.start()
        started = last = time.monotonic()
        while True:
            try:
                line = lines.get(timeout=0.5)
            except queue.Empty:
                line = ""
            t = time.monotonic()
            # Checked on every pass: a process that keeps talking must not outlive the hard limit.
            if self.cancelled or t - started > HARD_LIMIT or (line == "" and t - last > IDLE_LIMIT):
                self._kill()
                err = "cancelled" if self.cancelled else TIMED_OUT
                return dict(self._done(False, err, started=started), timed_out=not self.cancelled)
            if line == "":
                continue
            if line is None:
                break
            last = time.monotonic()
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict):
                self.handle(ev)
        self.proc.wait()
        err_pump.join(timeout=2)
        duration_ms = int((time.monotonic() - started) * 1000)
        if self.cancelled:
            return self._done(False, "cancelled", started=started)
        result = self.result
        if result and str(result.get("status", "")).upper() == "SUCCESS":
            out = self.text.strip() or (result.get("response") or "").strip()
            return {"ok": True, "conversation_id": self.conv, "output": out, "error": None,
                    "saw_result": True, "duration_ms": duration_ms}
        msg = (result or {}).get("error") or (result or {}).get("response") or "".join(list(err_tail)[-5:]).strip()
        return self._done(False, msg or f"{self.name} exited with code {self.proc.returncode}",
                          saw_result=bool(result), started=started)

    def handle(self, ev):
        kind = ev.get("event")
        if kind == "init":
            self.conv = ev.get("conversation_id") or self.conv
        elif kind == "step_update":
            self._step(ev.get("step_update") or {})
        elif kind == "result":
            self.result = ev.get("result") or {}
            self.conv = self.result.get("conversation_id") or self.conv

    def _done(self, ok, error, saw_result=False, started=None):
        duration_ms = int((time.monotonic() - started) * 1000) if started is not None else 0
        return {"ok": ok, "conversation_id": self.conv, "output": self.text.strip(), "error": error,
                "saw_result": saw_result, "duration_ms": duration_ms}

    def _step(self, s):
        stype = s.get("step_type")
        idx = s.get("step_index")
        if stype == "agent_response":
            delta = s.get("text_delta") or ""
            if delta:
                if self._last_kind != ("resp", idx) and self.text and not self.text.endswith("\n\n"):
                    self._text("\n\n")
                self._last_kind = ("resp", idx)
                self._text(delta)
        elif stype == "tool":
            self._last_kind = ("tool", idx)
            info = s.get("tool_info") or {}
            name, args, preview = tool_view(s.get("tool_name") or info.get("name") or "tool",
                                            info.get("parameters") or {})
            tid = f"{s.get('conversation_id', 'c')}-{idx}"
            base = {"id": tid, "tool_call_id": tid, "tool_name": name, "args": args, "preview": preview}
            if not self._tools.get(idx):
                self._tools[idx] = True
                self.emit(dict(base, event="tool.started"))
            if s.get("state") == "DONE":
                outp = info.get("output")
                self.emit(dict(base, event="tool.completed", status=step_status(outp),
                               output=(outp[:2000] if isinstance(outp, str) else outp)))

    def _text(self, t):
        self.text += t
        self.emit({"event": "message.delta", "delta": t})


# agy puts "Duration: 3m3s" before the exit line of slower commands.
_EXIT = re.compile(r"\s*(?:Duration:[^\n]*\n\s*)?Command exited with code (-?\d+)\b")


def step_status(output):
    """"failed" when agy's shell output says the command did not exit with 0 (the app shows a failed step in red)."""
    m = _EXIT.match(output) if isinstance(output, str) else None
    return "failed" if m and int(m.group(1)) != 0 else "completed"


def tool_view(name, params):
    """Names and args the app's ToolStepLabel understands: shell commands look like Hermes's terminal tool."""
    cmd = params.get("CommandLine") or params.get("command")
    if cmd:
        first = cmd.strip().split()
        if len(first) >= 2 and first[0].endswith("orfeo-tool"):
            return first[1].strip(";&|"), {"command": cmd}, cmd
        return "terminal", {"command": cmd}, cmd
    args = {k: v for k, v in params.items() if isinstance(v, (str, int, float, bool))}
    preview = next((str(v) for v in args.values() if isinstance(v, str)), "")
    # The app labels web searches by Hermes's name for them.
    return {"search_web": "web_search"}.get(name, name), args, preview[:200]


_BLOCKED = re.compile(r"RESOURCE_EXHAUSTED|\b429\b|quota|rate.?limit|(?:usage|session|weekly|\bhour) limit|hit your (?:\w+ )?limit|authentication|"
                      r"not logged in|/login|credentials|could not start", re.I)
_RESET = re.compile(r"resets? in ((?:\d+[dhms]\s*)+)", re.I)
MAX_PAUSE = 3600.0


def blocked_for(error):
    """Seconds to stop using a driver after this error, or None when the error isn't about quota or sign-in.

    Capped at an hour: a blocked agy refuses within seconds, so checking again is cheap and catches an early reset.
    """
    if not _BLOCKED.search(error or ""):
        return None
    m = _RESET.search(error)
    if not m:
        return 600.0
    unit = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return min(MAX_PAUSE, float(sum(int(n) * unit[u.lower()] for n, u in re.findall(r"(\d+)([dhms])", m.group(1), re.I))))
