# Rendering a big batch on vast.ai

For one new album at a time the server renders by itself. Use this when many albums wait.

1. Every album has its plan first (`POST /artwork/v1/director/batch`, works while the factory is paused).
2. Lift the pause so the plans become render tasks (`rendering_remote`). Planning costs no GPU time, renting does.
3. `python3 vast/rent.py run --budget 1.0`. Try a few albums before the whole library.
4. The machine prints a pairing code. Check that it matches the log, then `artworkctl pair <code>` on the server.

The machine is destroyed when the queue is empty and when `rent.py` stops (Ctrl+C, Ctrl+Break, closing its window).
If `rent.py` is killed (Task Manager, a crash, the PC sleeping or going offline), the machine sees the heartbeat stop,
takes no new covers and destroys itself after 4 to 5 minutes, or up to 10 minutes later when it is still uploading.
This needs the factory to be deployed with `/render/beat`; `rent.py` warns when it is not. Its own timer is the last
resort. `python3 vast/rent.py stop` destroys anything left. The vast.ai key is read from `VAST_API_KEY`; never
commit it. The rented machine only ever gets the render token, through pairing.

`python3 test/test_vast.py` checks the shutdown paths against a fake vast.ai. It has not been run on a real machine yet.
