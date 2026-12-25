"""The stand-in driver: one Claude Code turn, used when agy is out of quota or signed out.

Same contract as agy.Turn, so the app sees the same events whichever model answers.
"""
import os

from . import agy

CLAUDE = os.environ.get("ORFEO_CLAUDE_BIN", os.path.expanduser("~/.local/bin/claude"))
MODEL = os.environ.get("ORFEO_CLAUDE_MODEL", "claude-sonnet-5-5")
EFFORT = os.environ.get("ORFEO_CLAUDE_EFFORT", "medium")
ENABLED = os.environ.get("ORFEO_CLAUDE_FALLBACK", "1").lower() not in ("0", "false", "no")


def available():
    return ENABLED and os.access(CLAUDE, os.X_OK)


class Turn(agy.Turn):
    name = "claude"

    def cmd(self):
        c = [CLAUDE, "-p", "--model", MODEL, "--effort", EFFORT, "--output-format", "stream-json", "--verbose",
             "--include-partial-messages", "--dangerously-skip-permissions"]
        if self.conversation_id:
            c += ["--resume", self.conversation_id]
        return c + ["--", self.prompt]

    def handle(self, ev):
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            self.conv = ev.get("session_id") or self.conv
        elif kind == "stream_event":
            self._stream(ev.get("event") or {})
        elif kind == "assistant":
            for b in (ev.get("message") or {}).get("content") or []:
                if b.get("type") == "tool_use":
                    self._tool_started(b)
        elif kind == "user":
            content = (ev.get("message") or {}).get("content")
            for b in content if isinstance(content, list) else []:
                if b.get("type") == "tool_result":
                    self._tool_done(b)
        elif kind == "result":
            ok = ev.get("subtype") == "success" and not ev.get("is_error")
            text = ev.get("result") or "; ".join(str(e) for e in ev.get("errors") or [])
            self.conv = ev.get("session_id") or self.conv
            self.result = {"status": "SUCCESS" if ok else "ERROR", "response": text}

    def _stream(self, e):
        if e.get("type") == "content_block_start" and (e.get("content_block") or {}).get("type") == "text":
            if self.text and not self.text.endswith("\n\n"):
                self._text("\n\n")
        elif e.get("type") == "content_block_delta" and (e.get("delta") or {}).get("type") == "text_delta":
            self._text(e["delta"].get("text") or "")

    def _tool_started(self, b):
        name, args, preview = agy.tool_view(b.get("name") or "tool", b.get("input") or {})
        tid = b.get("id") or f"tool-{len(self._tools)}"
        base = {"id": tid, "tool_call_id": tid, "tool_name": name, "args": args, "preview": preview}
        self._tools[tid] = base
        self.emit(dict(base, event="tool.started"))

    def _tool_done(self, b):
        base = self._tools.get(b.get("tool_use_id"))
        if not base:
            return
        out = b.get("content")
        if isinstance(out, list):
            out = "\n".join(p.get("text", "") for p in out if isinstance(p, dict))
        self.emit(dict(base, event="tool.completed", status="failed" if b.get("is_error") else "completed",
                       output=str(out or "")[:2000]))
