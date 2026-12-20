"""Deterministic sub-100ms slash-command router for orfeo-brain.

Only intercepts explicit leading `/` commands so natural-language chat and
conversational memory always pass straight through to agy.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import uuid

PREFIX_RE = re.compile(r"^\s*\[(?:orfeo|knight music)\]\s*", re.IGNORECASE)


def enabled() -> bool:
    return os.environ.get("ORFEO_BRAIN_FASTPATH", "1").strip().lower() not in ("0", "false", "no", "off")


def strip_prefix(prompt: str) -> str:
    return PREFIX_RE.sub("", prompt or "").strip()


def _run_tool(tools_dir: str, args: list[str], timeout: int = 180) -> tuple[int, dict, str]:
    tool = os.path.join(tools_dir, "orfeo-tool")
    if os.path.isfile(tool) and os.access(tool, os.X_OK):
        cmd = [tool, *args]
    else:
        py_tool = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "orfeo_tool.py")
        cmd = [sys.executable, py_tool, *args]
    env = dict(os.environ)
    env["PATH"] = tools_dir + os.pathsep + env.get("PATH", "")
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    raw = (proc.stdout or proc.stderr or "").strip()
    try:
        data = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except ValueError:
        data = {}
    return proc.returncode, data, raw


def _format_stats(d: dict) -> str:
    newest = d.get("newest") or []
    latest = ""
    if newest:
        n = newest[0]
        latest = f" Latest: {n.get('name')} by {n.get('artist')}."
    return (
        f"Your library has {d.get('tracks', 0)} tracks across {d.get('albums', 0)} albums "
        f"and {d.get('artists', 0)} artists ({d.get('hours', 0)} hours).{latest}"
    )


def _format_recent(d: dict) -> str:
    albums = d.get("albums") or []
    if not albums:
        return f"No albums added in the last {d.get('days', 14)} days."
    lines = [f"- {a.get('name')} by {a.get('artist')} ({a.get('songs', 0)} tracks)" for a in albums[:15]]
    return f"Added in the last {d.get('days', 14)} days ({d.get('count', len(albums))}):\n" + "\n".join(lines)


def _format_top(d: dict) -> str:
    tracks = d.get("tracks") or []
    if not tracks:
        return "No play history yet."
    lines = [f"- {t.get('title')} by {t.get('artist')} ({t.get('plays', 0)} plays)" for t in tracks[:15]]
    return "Most played:\n" + "\n".join(lines)


def _format_artwork(d: dict, album_id: str | None) -> str:
    if album_id:
        return f"Artwork for {album_id}: {d.get('state', 'unknown')}."
    counts = d.get("counts") or {}
    remote = d.get("remote") or {}
    return (
        f"Artwork factory: {counts.get('published', 0)} published, {counts.get('working', 0)} working, "
        f"{counts.get('new', 0)} queued, {remote.get('queued', 0)} waiting for GPU "
        f"({len(remote.get('claimed') or [])} rendering)."
    )


def _format_scan(d: dict) -> str:
    return (
        f"Apple motion scan done: {d.get('apple', 0)} Apple Music, "
        f"{d.get('localAnimated', 0)} local animated, {d.get('needsAi', 0)} need AI artwork "
        f"({d.get('checked', 0)} checked in {round((d.get('durationMs') or 0) / 1000, 1)}s)."
    )


def _format_add(d: dict) -> str:
    if d.get("duplicate"):
        return f"{d.get('title')} by {d.get('artist')} is already in your library."
    ka = d.get("knight_added") or {}
    dur = d.get("duration_fmt")
    ldur = d.get("lyrics_duration_fmt")
    if dur and ldur:
        sync = f" (audio {dur}, lyrics {ldur})"
    elif dur:
        sync = f" (audio {dur}, no synced lyrics found)"
    else:
        sync = ""
    block = json.dumps([ka], ensure_ascii=False)
    return f"Added {d.get('title')} by {d.get('artist')}{sync}.\n```knight-added\n{block}\n```"


def try_handle(prompt: str, tools_dir: str, emit) -> dict | None:
    """Handle explicit `/` commands directly; return None to fall through to agy."""
    if not enabled():
        return None
    text = strip_prefix(prompt)
    if not text.startswith("/"):
        return None

    parts = text.split(None, 1)
    cmd = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""

    tool_name = None
    tool_args: list[str] = []
    formatter = None
    timeout = 30

    if cmd == "/stats":
        tool_name = "library.stats"
        tool_args = ["library.stats"]
        formatter = _format_stats
    elif cmd == "/recent":
        nums = rest.split()
        tool_name = "library.recent"
        tool_args = ["library.recent", *nums[:2]]
        formatter = _format_recent
    elif cmd == "/top":
        nums = rest.split()
        tool_name = "library.top"
        tool_args = ["library.top", *nums[:1]]
        formatter = _format_top
    elif cmd == "/artwork":
        album_id = rest or None
        tool_name = "artwork.status"
        tool_args = ["artwork.status"] + ([album_id] if album_id else [])
        formatter = lambda d: _format_artwork(d, album_id)
    elif cmd == "/scan":
        tool_name = "artwork.scan"
        tool_args = ["artwork.scan"] + (["--force"] if "--force" in rest.split() else [])
        formatter = _format_scan
        timeout = 150
    elif cmd == "/add":
        if " - " not in rest:
            return None
        artist, title = (x.strip() for x in rest.split(" - ", 1))
        if not artist or not title:
            return None
        tool_name = "music.add"
        tool_args = ["music.add", artist, title]
        formatter = _format_add
        timeout = 240
    else:
        return None

    t0 = time.monotonic()
    tid = f"fp-{uuid.uuid4().hex[:10]}"
    preview = "orfeo-tool " + " ".join(tool_args)
    emit({
        "event": "tool.started",
        "id": tid,
        "tool_call_id": tid,
        "tool_name": tool_name,
        "args": {"command": preview},
        "preview": preview,
    })
    try:
        code, data, raw = _run_tool(tools_dir, tool_args, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        emit({
            "event": "tool.completed",
            "id": tid,
            "tool_call_id": tid,
            "tool_name": tool_name,
            "status": "failed",
            "output": str(e)[:500],
        })
        return {
            "ok": False,
            "conversation_id": None,
            "output": "",
            "error": str(e)[:300],
            "saw_result": True,
            "fastpath": True,
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    emit({
        "event": "tool.completed",
        "id": tid,
        "tool_call_id": tid,
        "tool_name": tool_name,
        "status": "completed" if code == 0 else "failed",
        "output": raw[:2000],
    })
    if code != 0 or data.get("error"):
        err = data.get("error") or raw or f"exit {code}"
        return {
            "ok": False,
            "conversation_id": None,
            "output": "",
            "error": str(err)[:300],
            "saw_result": True,
            "fastpath": True,
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    reply = formatter(data)
    emit({"event": "message.delta", "delta": reply})
    return {
        "ok": True,
        "conversation_id": None,
        "output": reply,
        "error": None,
        "saw_result": True,
        "fastpath": True,
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }
