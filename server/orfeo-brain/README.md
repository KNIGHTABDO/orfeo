# orfeo-brain (Knight AI 2)

Knight's brain on Gemini through `agy` (model `gemini-helium-medium`; override with `ORFEO_AGY_MODEL`). It speaks the same HTTP run API as
Hermes, so the app (`HermesClient.swift`) works unchanged.

- `orfeo_brain/service.py`: HTTP on 127.0.0.1:8650. `/health`, `/v1/models`, `POST /v1/runs`, `GET /v1/runs/<id>`,
  `/v1/runs/<id>/events` (SSE, full replay), `POST /v1/runs/<id>/stop`. Bearer key = Hermes's `API_SERVER_KEY`.
- `orfeo_brain/runs.py`: runs + replayable events in sqlite (`~/orfeo-brain/data/brain.db`); app session → agy
  conversation, so chats keep memory.
- `orfeo_brain/fastpath.py`: answers some simple requests straight from the tools, without starting a model.
- `orfeo_brain/agy.py`: one agy process per turn (stream-json → `message.delta`, `tool.started/completed`,
  `run.completed/failed/cancelled`). Idle limit 300 s, hard limit 1200 s, stop kills the process group.
- `workspace/AGENTS.md`: Knight's brief (style, add-song procedure, reply blocks, animated covers).
- `tools/orfeo_tool.py`: `orfeo-tool library.* | artwork.*`, prints JSON. Reads the Navidrome and AutoMix DBs
  read-only; artwork calls go to the factory (`docs/artwork-api.md`).
- `tools/song_match.py`: the one "same song?" rule (duplicate check, YouTube search, cover lookup).
- `tools/navidrome_playlists.py`: playlists made in the app are edited through the Subsonic API, signed in with
  `ORFEO_NAVIDROME_URL` / `_USER` / `_PASSWORD`, else `MUSIC_DOMAIN` and `NAVIDROME_ADMIN_*` from the stack's
  `.env` (`ORFEO_STACK_ENV`, default `/srv/orfeo/app/server/cloud/.env`).
- `artwork_stub.py`: a stand-in factory for tests (opt-in).

## Install / switch
    deploy/install.sh                 # ~/orfeo-brain, systemd unit orfeo-brain.service (127.0.0.1:8650)
    python3 tests/chat_test.py        # 9 chat tests; --base http://127.0.0.1:8642 runs them on Hermes
    deploy/switch.sh brain            # Funnel :8443 -> brain   (deploy/switch.sh hermes = roll back)

Logs: `journalctl -u orfeo-brain -f`. The deploy files assume the author's host (user `knight`); the cloud stack in
`server/cloud` proxies to the brain on port 8650.
