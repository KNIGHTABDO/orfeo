"""Durable runs: each chat turn is a run with a replayable event list, kept in sqlite.

Same idea as Hermes's /v1/runs: the app can drop the stream and reattach later, and see the whole run again.
"""
import collections
import contextlib
import json
import os
import sqlite3
import sys
import threading
import time
import traceback
import uuid

from . import agy, claude, fastpath

TERMINAL = ("completed", "failed", "cancelled")
MAX_PARALLEL = int(os.environ.get("ORFEO_BRAIN_MAX_PARALLEL", "6"))
# Song imports arrive by the dozen: they get their own, smaller share so a chat never waits behind them.
MAX_BACKGROUND = max(1, min(MAX_PARALLEL - 1, int(os.environ.get("ORFEO_BRAIN_MAX_BACKGROUND", "3"))))


class Run:
    def __init__(self, run_id, session_id, prompt, background=False):
        self.id = run_id
        self.session_id = session_id
        self.prompt = prompt
        self.background = background
        self.status = "queued"
        self.output = ""
        self.error = None
        self.events = []
        self.created = time.time()
        self.cond = threading.Condition()
        self.turn = None
        self.stop_requested = False

    def emit(self, ev):
        with self.cond:
            ev.setdefault("run_id", self.id)
            self.events.append(ev)
            self.cond.notify_all()

    def finish(self, status, output="", error=None):
        with self.cond:
            self.status = status
            self.output = output
            self.error = error
            self.cond.notify_all()

    def view(self):
        return {"run_id": self.id, "id": self.id, "session_id": self.session_id, "status": self.status,
                "completed": self.status in TERMINAL, "output": self.output, "error": self.error,
                "created_at": self.created, "step": self.last_step()}

    def last_step(self):
        """The latest tool call, so the app can show progress without following the stream."""
        ev = next((e for e in reversed(list(self.events)) if e.get("event") == "tool.started"), None)
        return {"name": ev.get("tool_name") or "tool", "preview": ev.get("preview") or ""} if ev else None

    def wait(self, timeout):
        """True once the run is over."""
        with self.cond:
            return self.cond.wait_for(lambda: self.status in TERMINAL, timeout)


class Store:
    def __init__(self, data_dir, workspace, tools_dir):
        os.makedirs(data_dir, exist_ok=True)
        self.workspace = workspace
        self.tools_dir = tools_dir
        self.db_path = os.path.join(data_dir, "brain.db")
        self.runs = {}
        self.lock = threading.Lock()
        self.start_lock = threading.Lock()
        self.session_locks = {}
        self.slots = threading.Semaphore(MAX_PARALLEL)
        self.background_slots = threading.Semaphore(MAX_BACKGROUND)
        self.agy_paused_until = 0.0
        self.metrics = {
            "total_runs": 0,
            "fastpath_runs": 0,
            "agy_runs": 0,
            "claude_runs": 0,
            "failed_runs": 0,
            "recent_ms": collections.deque(maxlen=100),
        }
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("create table if not exists sessions(session_id text primary key, conversation_id text,"
                       " updated real)")
            db.execute("create table if not exists runs(id text primary key, session_id text, status text,"
                       " output text, error text, created real, events text)")
            # What was said, and by which driver, so the other one can catch up when it takes over.
            db.execute("create table if not exists turns(id integer primary key autoincrement, session_id text,"
                       " driver text, prompt text, output text, created real)")
            db.execute("create index if not exists turns_session on turns(session_id, id)")
            have = {row[1] for row in db.execute("pragma table_info(runs)")}
            for column in ("prompt text", "background integer"):
                if column.split()[0] not in have:
                    db.execute(f"alter table runs add column {column}")
            # A run that was live when the service stopped can't finish any more. One that had not begun starts now.
            db.execute("update runs set status='failed', error='the brain restarted during this run'"
                       " where status not in ('completed','failed','cancelled')"
                       " and (status != 'queued' or prompt is null)")
            waiting = db.execute("select id, session_id, prompt, background, created from runs where status='queued'"
                                 " order by created, rowid").fetchall()
        for run_id, session_id, prompt, background, created in waiting:
            run = Run(run_id, session_id, prompt, bool(background))
            run.created = created
            self._launch(run)

    def _db(self):
        return sqlite3.connect(self.db_path, timeout=10)

    def stats(self):
        with self.lock:
            recent = list(self.metrics["recent_ms"])
            active = len(self.runs)
            out = {
                "active_runs": active,
                "max_parallel": MAX_PARALLEL,
                "max_background": MAX_BACKGROUND,
                "total_runs": self.metrics["total_runs"],
                "fastpath_runs": self.metrics["fastpath_runs"],
                "agy_runs": self.metrics["agy_runs"],
                "claude_runs": self.metrics["claude_runs"],
                "agy_paused_s": max(0, round(self.agy_paused_until - time.time())),
                "claude_available": claude.available(),
                "failed_runs": self.metrics["failed_runs"],
                "avg_ms": round(sum(recent) / len(recent), 1) if recent else 0.0,
            }
        return out

    # sessions: the app's session_id -> agy conversation id ("claude:<session_id>" -> Claude Code's)
    def conversation(self, session_id):
        with self._db() as db:
            r = db.execute("select conversation_id from sessions where session_id=?", (session_id,)).fetchone()
        return r[0] if r else None

    def set_conversation(self, session_id, conv):
        with self._db() as db:
            db.execute("insert into sessions values(?,?,?) on conflict(session_id) do update set"
                       " conversation_id=excluded.conversation_id, updated=excluded.updated",
                       (session_id, conv, time.time()))

    def missed_turns(self, session_id, driver):
        """The latest turns of this chat that the other driver answered since `driver` last did."""
        with self._db() as db:
            rows = db.execute(
                "select prompt, output from turns where session_id=? and id > coalesce((select max(id) from turns"
                " where session_id=? and driver=?), 0) order by id desc limit 8",
                (session_id, session_id, driver)).fetchall()
        return rows[::-1]

    def save_turn(self, session_id, driver, prompt, output):
        with self._db() as db:
            db.execute("insert into turns(session_id, driver, prompt, output, created) values(?,?,?,?,?)",
                       (session_id, driver, prompt[:4000], output[:4000], time.time()))

    def save(self, run):
        with self._db() as db:
            db.execute("insert or replace into runs(id, session_id, status, output, error, created, events, prompt,"
                       " background) values(?,?,?,?,?,?,?,?,?)",
                       (run.id, run.session_id, run.status, run.output, run.error, run.created,
                        json.dumps(run.events), run.prompt if run.status == "queued" else None, int(run.background)))

    def get(self, run_id):
        with self.lock:
            run = self.runs.get(run_id)
        if run:
            return run
        with self._db() as db:
            r = db.execute("select id, session_id, status, output, error, created, events from runs where id=?",
                           (run_id,)).fetchone()
        if not r:
            return None
        run = Run(r[0], r[1], "")
        run.status, run.output, run.error, run.created = r[2], r[3] or "", r[4], r[5]
        run.events = json.loads(r[6] or "[]")
        return run

    def start(self, session_id, prompt, run_id=None, background=False):
        """`run_id` is the app's own id for this message: sending it again returns the same run, never a second one."""
        run = Run(run_id or "run_" + uuid.uuid4().hex[:16], session_id or "default", prompt, background)
        with self.start_lock:
            known = self.get(run_id) if run_id else None
            if known:
                return known
            self.save(run)
            self._launch(run)
        return run

    def _launch(self, run):
        with self.lock:
            self.runs[run.id] = run
            lock = self.session_locks.setdefault(run.session_id, threading.Lock())
        threading.Thread(target=self._work, args=(run, lock), daemon=True).start()

    def stop(self, run):
        run.stop_requested = True
        if run.turn:
            run.turn.cancel()
        elif run.status == "queued":
            self._end(run, "cancelled", error="stopped")

    def _work(self, run, session_lock):
        with session_lock, (self.background_slots if run.background else contextlib.nullcontext()), self.slots:
            if run.status in TERMINAL:      # stopped while it waited
                return
            if run.stop_requested:
                return self._end(run, "cancelled", error="stopped")
            try:
                self._run(run)
            except Exception as e:  # a run left "running" would spin in the app until the service restarts
                traceback.print_exc()
                self._end(run, "failed", error=f"Knight hit an internal error: {type(e).__name__}")

    def _run(self, run):
        run.status = "running"
        self.save(run)      # from here on a restart must not start it a second time
        run.emit({"event": "run.started"})
        fp = fastpath.try_handle(run.prompt, self.tools_dir, run.emit)
        if fp is not None:
            self._record(fp)
            if run.stop_requested:
                return self._end(run, "cancelled", fp["output"], "stopped")
            if fp["ok"]:
                return self._end(run, "completed", fp["output"])
            return self._end(run, "failed", fp["output"], fp["error"])
        res = self._answer(run)
        self._record(res)
        if run.stop_requested:
            return self._end(run, "cancelled", res["output"], "stopped")
        if res["ok"]:
            return self._end(run, "completed", res["output"])
        self._end(run, "failed", res["output"], res["error"])

    def _answer(self, run):
        """agy answers; when it is out of quota or signed out, Claude Code takes the turn instead."""
        agy_error = None
        if time.time() >= self.agy_paused_until or not claude.available():
            res = self._drive(run, agy.Turn, run.session_id, run.prompt)
            pause = None if res["ok"] or run.stop_requested else agy.blocked_for(res["error"])
            if pause is None or not claude.available():
                return res
            self.agy_paused_until = time.time() + pause
            agy_error = res["error"]
            print(f"agy unavailable, Claude takes over for {pause:.0f} s: {agy_error[:300]}", file=sys.stderr, flush=True)
        prompt = run.prompt
        started = [e["preview"] for e in run.events if e.get("event") == "tool.started" and e.get("preview")]
        if started:
            prompt += ("\n\n(Another assistant began this request and was cut off. It already ran these commands, so check"
                       " what they did before repeating any:\n" + "\n".join(started[-10:]) + ")")
        res = self._drive(run, claude.Turn, "claude:" + run.session_id, prompt)
        if not res["ok"] and not run.stop_requested and agy.blocked_for(res["error"]) is not None:
            print(f"Claude unavailable too: {res['error'][:300]}", file=sys.stderr, flush=True)
            res["error"] = "Knight's Gemini and Claude accounts are both unavailable right now (limit or sign-in). Try again later."
        return res

    def _drive(self, run, driver, key, prompt):
        missed = self.missed_turns(run.session_id, driver.name)
        conv = self.conversation(key)
        tools = tools_started(run)
        res = self._turn(run, driver, conv, with_history(prompt, missed))
        # A stale conversation id (the CLI lost it) fails fast with no text: retry once as a new conversation.
        # Never after a timeout or once a tool ran: the second turn would add songs and run commands again.
        if (conv and not res["ok"] and not res["output"] and not run.stop_requested
                and not res.get("timed_out") and tools_started(run) == tools
                and (not res["saw_result"] or "No conversation found" in (res["error"] or ""))
                and agy.blocked_for(res["error"]) is None):
            res = self._turn(run, driver, None, with_history(prompt, missed))
        res["driver"] = driver.name
        if res["ok"]:
            self.save_turn(run.session_id, driver.name, run.prompt, res["output"])
        if res.get("conversation_id") and (res["ok"] or agy.blocked_for(res["error"]) is None):
            self.set_conversation(key, res["conversation_id"])
        return res

    def _record(self, res):
        with self.lock:
            self.metrics["total_runs"] += 1
            if res.get("fastpath"):
                self.metrics["fastpath_runs"] += 1
            else:
                self.metrics[res.get("driver", "agy") + "_runs"] += 1
            if not res.get("ok"):
                self.metrics["failed_runs"] += 1
            ms = res.get("duration_ms")
            if ms is not None:
                self.metrics["recent_ms"].append(ms)

    def _turn(self, run, driver, conv, prompt):
        run.turn = driver(prompt, self.workspace, conv, run.emit, self.tools_dir)
        try:
            return run.turn.run()
        except OSError as e:
            return {"ok": False, "conversation_id": conv, "output": "", "error": f"could not start {driver.name}: {e}",
                    "saw_result": False}
        finally:
            run.turn = None

    def _end(self, run, status, output="", error=None):
        if status == "completed":
            run.emit({"event": "run.completed", "output": output})
        elif status == "cancelled":
            run.emit({"event": "run.cancelled", "output": output})
        else:
            run.emit({"event": "run.failed", "error": {"message": error or "Knight failed"}})
        run.finish(status, output, error)
        try:
            self.save(run)
            with self.lock:
                self.runs.pop(run.id, None)
            self._prune()
        except sqlite3.Error:
            # Kept in memory, so the app can still read how it ended.
            traceback.print_exc()

    def _prune(self):
        with self._db() as db:
            db.execute("delete from runs where created < ?", (time.time() - 7 * 86400,))


def tools_started(run):
    return sum(e.get("event") == "tool.started" for e in run.events)


def with_history(prompt, missed):
    """Puts the turns another driver answered in front of the prompt."""
    if not missed:
        return prompt
    lines = [f"User: {p[:1500]}\nKnight: {o[:1500]}" for p, o in missed]
    return ("(Earlier in this chat, for context; don't answer it again:\n" + "\n\n".join(lines)
            + ")\n\nThe new message:\n" + prompt)
