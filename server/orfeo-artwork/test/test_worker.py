"""Unit tests & syntax verification for colab/worker.py and kaggle scripts."""

from __future__ import annotations

import importlib.util
import py_compile
import sys
import unittest
from pathlib import Path
from unittest import mock

ARTWORK_ROOT = Path(__file__).resolve().parent.parent
COLAB_WORKER = ARTWORK_ROOT / "colab" / "worker.py"
KAGGLE_WORKER = ARTWORK_ROOT / "kaggle" / "orfeo_kaggle_worker.py"
PUSH_KAGGLE = ARTWORK_ROOT / "kaggle" / "push_kaggle.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class WorkerScriptsTests(unittest.TestCase):
    def test_py_compile_all_scripts(self):
        for p in (COLAB_WORKER, KAGGLE_WORKER, PUSH_KAGGLE):
            py_compile.compile(str(p), doraise=True)

    def test_gpu_helpers_and_parallel_scaling(self):
        w = _load("orfeo_colab_worker_test", COLAB_WORKER)
        self.assertEqual(w.parse_gpu_indices("0\n1\n"), [0, 1])
        self.assertEqual(w.parse_gpu_indices("0\n"), [0])
        self.assertEqual(w.parse_gpu_indices(""), [])
        with mock.patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop("ORFEO_PARALLEL", None)
            self.assertEqual(w.default_parallel_for_gpus([0, 1]), 6)
            self.assertEqual(w.default_parallel_for_gpus([0]), 3)
            self.assertEqual(w.default_parallel_for_gpus([]), 3)
        self.assertEqual(w.pick_gpu_index(0, [0, 1]), 0)
        self.assertEqual(w.pick_gpu_index(1, [0, 1]), 1)
        self.assertEqual(w.pick_gpu_index(2, [0, 1]), 0)
        self.assertIsNone(w.pick_gpu_index(0, []))

        nvenc = ["-c:v", "h264_nvenc", "-preset", "p2", "-tune", "hq", "-rc", "vbr", "-cq", "20", "-b:v", "0"]
        self.assertEqual(w.encoder_args_for_gpu(nvenc, 1)[-2:], ["-gpu", "1"])
        x264 = ["-c:v", "libx264", "-preset", "fast", "-crf", "20"]
        self.assertEqual(w.encoder_args_for_gpu(x264, 0), x264)

    def test_quiet_owner_stops_the_worker(self):
        w = _load("orfeo_colab_worker_beat_test", COLAB_WORKER)
        orphaned = w.threading.Event()
        with mock.patch.object(w, "BEAT_GONE", 0.2), mock.patch.object(w, "BEAT_GRACE", 0), \
                mock.patch.object(w, "api", return_value={"age": None}), mock.patch.object(w.os, "_exit") as end:
            w.watch_owner(orphaned, poll=0.05)
        self.assertTrue(orphaned.is_set())
        end.assert_called_once_with(3)

    def test_scene_html_etag_cache(self):
        w = _load("orfeo_colab_worker_cache_test", COLAB_WORKER)
        cache = {"etag": None, "body": None}
        with mock.patch.object(w, "api_retry", side_effect=[(b"<html>v1</html>", '"e1"'), (None, '"e1"')]):
            b1, changed1 = w.fetch_scene_html_cached(cache)
            b2, changed2 = w.fetch_scene_html_cached(cache)
        self.assertEqual((b1, changed1), (b"<html>v1</html>", True))
        self.assertEqual((b2, changed2), (b"<html>v1</html>", False))

    def _render(self, w, outcomes, encoder=("-c:v", "libx264")):
        """Runs one album where each try ends as listed; returns (tries, browser restarts, reported result, uploads)."""
        import asyncio
        import json
        import tempfile
        tries, reported, uploads = [], [], []

        class FakeSlot:
            gpu_idx, restarts = None, 0
            browser = mock.Mock(is_connected=lambda: True)

            async def restart(self):
                self.restarts += 1

        async def fake_size(browser, url, scene, name, *a):
            if name == "square":
                tries.append(outcomes[len(tries)])
                if tries[-1] == "stuck":
                    await asyncio.sleep(60)
                if tries[-1]:
                    raise tries[-1]

        def api(method, path, data=None, raw=False, **k):
            if "/done" in path:
                reported.append(json.loads(data)["ok"])
            return b""

        task = {"id": 7, "fps": 30, "files": ["cover.jpg"], "sizes": {"square": [8, 8], "tall": [8, 12]},
                "scene": {"loop": 1, "cover": "cover.jpg", "layers": []}}
        slot = FakeSlot()
        with tempfile.TemporaryDirectory() as d, mock.patch.multiple(
                w, WORK=d, api_retry=api, render_size=fake_size, log=lambda *a: None,
                put_file=lambda t, n, p: uploads.append(n), fetch_scene_html_cached=lambda: (b"", None)):
            asyncio.run(w.run_one(slot, task, list(encoder), "chrome", "cdp", None))
        return len(tries), slot.restarts, reported, len(uploads)

    def test_lost_canvas_is_rendered_again_never_uploaded(self):
        w = _load("orfeo_colab_worker_lost", COLAB_WORKER)
        lost = w.CanvasLost("lost")
        self.assertEqual(self._render(w, [None]), (1, 0, [True], 3))
        self.assertEqual(self._render(w, [lost, None]), (2, 1, [True], 3))
        self.assertEqual(self._render(w, [lost] * 3), (3, 2, [False], 0))
        # Any other error is the scene's own fault: trying again would only cost GPU time.
        self.assertEqual(self._render(w, [RuntimeError("bad scene")]), (1, 0, [False], 0))

    def test_a_dead_encoder_falls_back_to_the_cpu(self):
        w = _load("orfeo_colab_worker_encoder", COLAB_WORKER)
        dead = w.EncoderDied("out of sessions")
        self.assertEqual(self._render(w, [dead, None], ["-c:v", "h264_nvenc"]), (2, 0, [True], 3))
        self.assertEqual(self._render(w, [dead], ["-c:v", "libx264"]), (1, 0, [False], 0))

    def test_a_stuck_render_fails_instead_of_waiting_forever(self):
        w = _load("orfeo_colab_worker_stuck", COLAB_WORKER)
        with mock.patch.object(w, "RENDER_LIMIT", 0.05):
            self.assertEqual(self._render(w, ["stuck"]), (1, 1, [False], 0))

    def test_push_kaggle_metadata(self):
        pk = _load("orfeo_push_kaggle_test", PUSH_KAGGLE)
        meta = pk.build_metadata("knight/orfeo-gpu", "Orfeo GPU", private=True)
        self.assertTrue(meta["enable_gpu"])
        self.assertTrue(meta["enable_internet"])
        self.assertEqual(meta["accelerator"], "nvidiaTeslaT4")
        self.assertEqual(meta["code_file"], "orfeo_kaggle_worker.py")


if __name__ == "__main__":
    unittest.main()
