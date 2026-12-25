"""Offline unit tests for Knight AI's fast compound tools, fastpath, and WAL Store."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

BRAIN_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = BRAIN_ROOT / "tools"
sys.path.insert(0, str(BRAIN_ROOT))
sys.path.insert(0, str(TOOLS_DIR))

import music_ops  # noqa: E402
from orfeo_brain import agy, claude, fastpath, runs  # noqa: E402

FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 2500
FAKE_MP3 = b"ID3" + b"\x00" * 15000


class MusicOpsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="orfeo-brain-test-")
        self.music_dir = os.path.join(self.tmp, "Music")
        os.makedirs(self.music_dir)
        self.nav_db = os.path.join(self.tmp, "navidrome.db")
        con = sqlite3.connect(self.nav_db)
        con.execute(
            "CREATE TABLE media_file (id TEXT, title TEXT, artist TEXT, album TEXT, path TEXT, duration REAL, missing INT)"
        )
        con.execute(
            "INSERT INTO media_file VALUES ('m1','Blinding Lights','The Weeknd','After Hours',"
            "'The Weeknd - After Hours/01.mp3',200.0,0)"
        )
        con.commit()
        con.close()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_duplicate_detection_sqlite_and_disk(self):
        hit = music_ops.find_duplicate("The Weeknd", "Blinding Lights", navidrome_db=self.nav_db, music_dir=self.music_dir)
        self.assertTrue(hit["exists"])
        self.assertEqual(hit["matches"][0]["source"], "navidrome")

        folder = os.path.join(self.music_dir, "Daft Punk - One More Time")
        os.makedirs(folder)
        Path(os.path.join(folder, "Daft Punk - One More Time.mp3")).write_bytes(FAKE_MP3)
        disk_hit = music_ops.find_duplicate("Daft Punk", "One More Time", navidrome_db=self.nav_db, music_dir=self.music_dir)
        self.assertTrue(disk_hit["exists"])
        self.assertEqual(disk_hit["matches"][0]["source"], "disk")

        miss = music_ops.find_duplicate("Radiohead", "Nude", navidrome_db=self.nav_db, music_dir=self.music_dir)
        self.assertFalse(miss["exists"])

    def test_duplicate_detection_other_alphabets_and_versions(self):
        con = sqlite3.connect(self.nav_db)
        for i, (title, artist) in enumerate([("Ва Марьяна", "Leila inc."), ("Aïcha", "Khaled"), ("Hello", "Adele"),
                                             ("Nightcall (Slowed)", "Kavinsky")]):
            con.execute("INSERT INTO media_file VALUES (?,?,?,'',?,200.0,0)", (f"x{i}", title, artist, f"x/{i}.mp3"))
        con.commit()
        con.close()

        def exists(artist, title):
            return music_ops.find_duplicate(artist, title, navidrome_db=self.nav_db, music_dir=self.music_dir)["exists"]

        self.assertTrue(exists("Leila inc.", "ва марьяна"))
        self.assertTrue(exists("Khaled", "AÏCHA"))
        self.assertTrue(exists("Adele", "Hello (Official Video)"))
        self.assertTrue(exists("Kavinsky", "Nightcall (slowed)"))
        self.assertFalse(exists("Adele", "Hello (Slowed)"))
        self.assertFalse(exists("Kavinsky", "Nightcall"))
        self.assertFalse(exists("Leila inc.", "Ва Марьяна (Deep Slowed Cover)"))

    def test_each_download_gets_its_own_cookies(self):
        shared = os.path.join(self.tmp, "cookies.txt")
        Path(shared).write_text("# Netscape HTTP Cookie File\n" + "x" * 20)
        os.chmod(shared, 0o440)
        copy, error = music_ops.private_cookies(shared, self.music_dir)
        self.assertIsNone(error)
        self.assertNotEqual(copy, shared)
        self.assertEqual(Path(copy).read_text(), Path(shared).read_text())
        self.assertEqual(os.stat(copy).st_mode & 0o777, 0o600)
        self.assertIn(copy, music_ops.build_ytdlp_cmd(cookies_file=copy, bgutil_url=""))

    def test_unreadable_cookies_do_not_stop_a_download(self):
        shared = os.path.join(self.tmp, "cookies.txt")
        Path(shared).write_text("secret")
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "Permission denied")):
            copy, error = music_ops.private_cookies(shared, self.music_dir)
        self.assertEqual(copy, "")
        self.assertIn("Permission denied", error)
        self.assertNotIn("--cookies", music_ops.build_ytdlp_cmd(cookies_file=copy, bgutil_url=""))

    def test_score_candidate_prefers_official_audio(self):
        official = {"title": "Midnight City (Official Audio)", "uploader": "M83 - Topic", "duration": 243}
        live = {"title": "Midnight City (Live Concert Reaction)", "uploader": "FanCam", "duration": 243}
        karaoke = {"title": "Midnight City (Karaoke Instrumental)", "uploader": "Sing", "duration": 243}
        self.assertGreater(
            music_ops.score_candidate(official, "M83", "Midnight City", 243),
            music_ops.score_candidate(live, "M83", "Midnight City", 243),
        )
        self.assertGreater(
            music_ops.score_candidate(official, "M83", "Midnight City", 243),
            music_ops.score_candidate(karaoke, "M83", "Midnight City", 243),
        )

    def test_music_add_parallel_pipeline_and_playlist(self):
        started = {}
        lock = threading.Lock()

        def fake_dl(artist, title, tmp_dir, url=None, cookies_file=None, bgutil_url=None):
            with lock:
                started["dl"] = time.monotonic()
            time.sleep(0.08)
            p = os.path.join(tmp_dir, "src.mp3")
            Path(p).write_bytes(FAKE_MP3)
            return p, {"url": "https://www.youtube.com/watch?v=abc"}

        def fake_cover(artist, title, album=""):
            with lock:
                started["cover"] = time.monotonic()
            time.sleep(0.08)
            return FAKE_JPEG

        def fake_search(artist, title):
            with lock:
                started["lyrics"] = time.monotonic()
            time.sleep(0.08)
            return [{"duration": 215.2, "syncedLyrics": "[00:01.00] First line\n[00:05.00] Second line"}]

        def fake_retag(src_mp3, dest_mp3, **_kw):
            shutil.copyfile(src_mp3, dest_mp3)

        with (
            mock.patch.object(music_ops, "_download_youtube_mp3", side_effect=fake_dl),
            mock.patch.object(music_ops, "fetch_itunes_cover", side_effect=fake_cover),
            mock.patch.object(music_ops, "fetch_lrclib_search", side_effect=fake_search),
            mock.patch.object(music_ops, "probe_audio", return_value=(215.0, {})),
            mock.patch.object(music_ops, "match_lrclib", return_value=("[00:01.00] First line\n[00:05.00] Second line\n", 215.2)),
            mock.patch.object(music_ops, "_retag_mp3", side_effect=fake_retag),
        ):
            res = music_ops.music_add(
                "Tame Impala",
                "Let It Happen",
                playlist="Night Drive",
                music_dir=self.music_dir,
                navidrome_db=self.nav_db,
            )

        self.assertTrue(res["ok"])
        self.assertFalse(res["duplicate"])
        self.assertEqual(res["lyrics_lines"], 2)
        self.assertEqual(res["duration_fmt"], "3:35")
        self.assertEqual(res["knight_added"]["playlist"], "Night Drive")
        self.assertTrue(os.path.isfile(res["mp3_path"]))
        self.assertTrue(os.path.isfile(os.path.join(self.music_dir, "Tame Impala - Let It Happen", "cover.jpg")))
        self.assertTrue(os.path.isfile(os.path.join(self.music_dir, "Tame Impala - Let It Happen", "Tame Impala - Let It Happen.lrc")))
        pl = Path(self.music_dir, "Night Drive.m3u8").read_text(encoding="utf-8")
        self.assertIn("Tame Impala - Let It Happen/Tame Impala - Let It Happen.mp3", pl)
        # Verify download, cover, and lyrics ran concurrently.
        spread = max(started.values()) - min(started.values())
        self.assertLess(spread, 0.06)

    def test_music_batch_concurrent(self):
        items = [{"artist": f"Artist {i}", "title": f"Song {i}"} for i in range(4)]

        def fake_add(artist, title, **_kw):
            time.sleep(0.05)
            folder = f"{artist} - {title}"
            mp3_path = os.path.join(self.music_dir, folder, f"{folder}.mp3")
            os.makedirs(os.path.dirname(mp3_path), exist_ok=True)
            Path(mp3_path).write_bytes(FAKE_MP3)
            return {
                "ok": True,
                "duplicate": False,
                "artist": artist,
                "title": title,
                "album": f"{title} - Single",
                "folder": folder,
                "mp3_path": mp3_path,
                "knight_added": {"artist": artist, "title": title, "album": f"{title} - Single", "folder": folder},
            }

        with mock.patch.object(music_ops, "music_add", side_effect=fake_add):
            t0 = time.monotonic()
            res = music_ops.music_batch(items, max_workers=4, playlist="Batch Mix", music_dir=self.music_dir)
            elapsed = time.monotonic() - t0

        self.assertTrue(res["ok"])
        self.assertEqual(res["added"], 4)
        self.assertEqual(res["knight_added"][0]["playlist"], "Batch Mix")
        self.assertLess(elapsed, 0.18)


class FastpathAndStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="orfeo-store-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_natural_language_bypasses_fastpath(self):
        events = []
        self.assertIsNone(fastpath.try_handle("[Orfeo] What is my most played song?", self.tmp, events.append))
        self.assertIsNone(fastpath.try_handle("Remember PELICAN", self.tmp, events.append))
        self.assertIsNone(fastpath.try_handle("/add incomplete", self.tmp, events.append))
        self.assertEqual(events, [])

    def test_fastpath_stats_and_add(self):
        events = []
        with mock.patch.object(
            fastpath,
            "_run_tool",
            return_value=(0, {"tracks": 427, "albums": 352, "artists": 248, "hours": 24.5, "newest": [{"name": "Dawn FM", "artist": "The Weeknd"}]}, "{}"),
        ):
            res = fastpath.try_handle("[Orfeo] /stats", self.tmp, events.append)
        self.assertIsNotNone(res)
        self.assertTrue(res["ok"])
        self.assertIn("427 tracks", res["output"])
        self.assertEqual([e["event"] for e in events], ["tool.started", "tool.completed", "message.delta"])

        add_events = []
        with mock.patch.object(
            fastpath,
            "_run_tool",
            return_value=(
                0,
                {
                    "ok": True,
                    "duplicate": False,
                    "artist": "M83",
                    "title": "Midnight City",
                    "duration_fmt": "4:03",
                    "lyrics_duration_fmt": "4:03",
                    "knight_added": {"artist": "M83", "title": "Midnight City", "album": "Midnight City - Single", "folder": "M83 - Midnight City"},
                },
                "{}",
            ),
        ):
            add_res = fastpath.try_handle("[Orfeo] /add M83 - Midnight City", self.tmp, add_events.append)
        self.assertTrue(add_res["ok"])
        self.assertIn("```knight-added", add_res["output"])

    def test_store_wal_fastpath_events_and_stats(self):
        store = runs.Store(self.tmp, self.tmp, self.tmp)
        with store._db() as db:
            mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(mode.lower(), "wal")

        with mock.patch.object(
            fastpath,
            "_run_tool",
            return_value=(0, {"counts": {"published": 12, "working": 1, "new": 4}, "remote": {"queued": 3, "claimed": []}}, "{}"),
        ):
            run = store.start("sess-1", "[Orfeo] /artwork")
            deadline = time.time() + 5
            while run.status not in runs.TERMINAL and time.time() < deadline:
                time.sleep(0.02)

        saved = store.get(run.id)
        self.assertEqual(saved.status, "completed")
        ev_names = [e["event"] for e in saved.events]
        self.assertEqual(ev_names, ["run.started", "tool.started", "tool.completed", "message.delta", "run.completed"])
        st = store.stats()
        self.assertEqual(st["fastpath_runs"], 1)
        self.assertEqual(st["total_runs"], 1)
        self.assertEqual(agy.MODEL, os.environ.get("ORFEO_AGY_MODEL", "gemini-helium-medium"))


class StepStatusTests(unittest.TestCase):
    def agy_status(self, output):
        got = []
        t = agy.Turn("", ".", None, got.append, "")
        t.handle({"event": "step_update", "step_update": {"step_type": "tool", "step_index": 1, "state": "DONE", "tool_name": "run",
                  "tool_info": {"parameters": {"CommandLine": "orfeo-tool music.add a b"}, "output": output}}})
        return got[-1]["event"], got[-1]["status"]

    def test_agy_exit_codes(self):
        for output, want in [("Command exited with code 1.\nboom", "failed"), ("Command exited with code 127.", "failed"),
                             ("Command exited with code -9.", "failed"), ("Command exited with code 0.\nok", "completed"),
                             ("the log says: Command exited with code 1.", "completed"), ("", "completed"), (None, "completed"),
                             ({"a": 1}, "completed")]:
            self.assertEqual(self.agy_status(output), ("tool.completed", want), output)

    def test_claude_is_error(self):
        for block, want in [({"is_error": True}, "failed"), ({"is_error": False}, "completed"), ({}, "completed")]:
            got = []
            t = claude.Turn("", ".", None, got.append, "")
            t.handle({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "x", "name": "Bash", "input": {"command": "ls"}}]}})
            t.handle({"type": "user", "message": {"content": [dict({"type": "tool_result", "tool_use_id": "x", "content": "out"}, **block)]}})
            self.assertEqual((got[-1]["event"], got[-1]["status"]), ("tool.completed", want))


if __name__ == "__main__":
    unittest.main()
