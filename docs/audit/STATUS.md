# Audit status

Read this first if the work stopped. The brief: one clean main, then a bug-only audit by 4 agents, then `REPORT.md`. No fixes.

This repository is public. Security findings go in these files only as a short neutral line; how to exploit them, and
anything about where secrets are, goes in `.recovery/audit-private/` on the PC (ignored by git).

## Phase 1: one clean main (2026-12-25)
- [x] Backup outside the repo: `../orfeo-backups/2026-12-25/orfeo-all-refs.bundle` (all branches, tags and uncommitted
      work as `backup/*` branches; verified with a test clone).
- [x] Uncommitted work on the PC committed. It was the code the server already ran.
- [x] Merged `claude/relaxed-cannon-f4rw2o`, then `claude/ecstatic-keller-8b1xiu`.
- [x] Code that was only on the server saved (`server/cloud/ops`, Knight's failed steps, renderer checks).
- [x] Server tests pass on Linux: brain 20, artwork 33 + 15, cookies 7.
- [x] Branches compared. All but these are inside main's history or squash-merged (PRs 2 to 6):
      `desktop/foundation` (Linux desktop app, unfinished, kept for the user to decide);
      `render-engine` (its work is in main).
- [x] Main pushed (`031c65e`), iOS build and playback tests green
- [x] 62 merged branches deleted on GitHub. Left: `main`, `desktop/foundation`. Three local branches stay because they are open in worktree folders (`orfeo-perf-opus`, `orfeo-render-engine`, `docs-refresh`).
- [x] Server: cookies fix deployed, `orfeo-dashboard` rebuilt (old files in `~/deploy-backup-20261225-dashboard`, old image `cloud-orfeo-dashboard:pre-20261225`). Studio login page loads (not checked past the login), stored cookies load in yt-dlp, Knight added a test song in 23 s and it was removed again.
      Later correction (agent 4): the server's `scene.html` also had a light-sweep fix that was never in git; it is in main now. The server still lacks main's `iterRect` helper (not deployed, no job needs it today).

## Phase 2: audit
Two rounds maximum per agent (the user's decision, 2026-12-25). Audited code: main at `031c65e`.
- [x] Round 1: every agent reads its whole area. Done: all four.
- [x] Round 2 (last): weak spots, plus trying to disprove another agent's Critical and High bugs (1 checks 2, 2 checks 3, 3 checks 4, 4 checks 1). Done: agent 1 (agent 2 had no High bugs yet, so the lead checks agent 2's). Done: agents 3, 4. Agent 2 was stopped by the user near the end of round 2; its report was complete, only a rotation probe was still running.

## Phase 3
Lead's own checks so far (code read line by line): A1-01, A1-02, A1-03, A1-18, A1-19, A3-02, A3-05, A3-06, A3-07, A3-08, A3-09, A3-10 are real. Also A3-03, A3-04, A3-11, A3-16, A3-20, A3-S1, A3-S3, A3-S5, A1-04, A1-06, A1-07, A1-17, A2-01 to A2-04, A2-07, A2-09 to A2-11, A4-02, A4-04, A4-16, A4-21, A4-05, A4-17. A1-18: real, now Medium: after about 20 to 45 s without data. A1-02: only if the second account already has a backup. A3-01 needs a correction (covers are also in a private GitHub vault, by hand, Dec 23).
Test leftovers removed on 2026-12-25: 4 test songs, playlist "audit-a3 mix", covers of the 3 test albums. Left on purpose (no delete function, harmless): queue rows of jobs 395-397, Navidrome's "missing" rows, `audit-*` Knight sessions.
- [x] Lead checks every Critical and High bug, removes duplicates, writes `REPORT.md`

## Phase 4: fixes and v3 (the user's decision, 2026-12-25)
"When agent 2 is done launch 2 sonnet 5.6 subagents working on fixing all of found bugs (don't let them run a lot of tests), I prefer you review everything, fix and improve what you can, then merge everything to main after a global single test; when you got everything good release asap v3."
- [x] Two agents, two branches (`fix/app`, `fix/server`), no shared files. Notes in `fix-A.md` and `fix-B.md`.
- [ ] Lead reviews every change, one global CI run, merge to main
- [ ] Server deploy with a backup first, then release v3
The user's decisions (2026-12-25): off-site backup goes to the private GitHub repo `orfeo-vault`; Knight stays set up as it is (A3-S1 accepted) and runs on agy (Gemini 4 Helium) with Claude Sonnet as backup, both on medium; the Kick widget is removed completely; the 47 fallback covers are planned again with Gemini and rendered on a vast.ai GPU as on Dec 23 (allowed by the user), afterwards new covers keep rendering on the server.
Done: off-site backup runs nightly and was test-restored; Knight's Claude backup is Sonnet 5.6.

## Phase 5: work that goes on when the app is closed (asked by the user, done by the lead after both agents)
Checked live: a Knight run whose app connection was cut after 3 s still finished on the server and its answer was kept.
Found in the app (code read by the lead), to fix after `fix/app` and `fix/server` are in:
- BG-1 (High): leave the app right after Send, before the server answered: the message gets no reply, ever (`HermesService.sendMessage`, catch path while in background). Fix: the app picks the run id and saves the reply as "running" first; the server treats a repeated id as the same run, so sending again is safe.
- BG-2 (Medium): iOS stops the app after about 30 s, so long jobs give no "Knight answered" or "added" notification until the app is opened. Fix: a background URLSession request that the server answers when the run ends; iOS then wakes the app. Not possible after a force quit.
- BG-3 (High): adding many songs goes one by one from the app (`NavidromeImportCenter.drain`); closed app = only the current song is added. Fix: hand all songs to the server at once, with their own limit so a normal chat never waits behind them.
- BG-4 (Medium): the watch for an added song uses clock time, so after 3 minutes in the background it says "Not found yet" or "Couldn't add" without looking once more (`ArrivalWatcher.resumePendingWatches`, `performWatch`, `NavidromeImportCenter.confirmArrival`).
- BG-5 (Medium, suspected): in the background, no background task is held while the next YouTube song is being looked up, so music can stop between songs.
Fine already: normal downloads (iOS runs them), backup upload when leaving, artwork and imports on the server.

## Where the work stopped (2026-12-25, usage limit reached)
Everything is on branch `v3` (worktree `../orfeo-v3`), pushed. Not merged to main, not deployed, not released.
- BG-1 to BG-5 are written, app and server side. The iOS build of 0294e10 passed. Never tried on an iPhone or against the live server.
- Playback tests of 0294e10: `youtube_loader_probe` timed out after 30 s in its "persistent" case, the other four jobs passed. After a rerun: completed success attempt 2. The commit before touched none of the loader's code and passed.
- Review: `fix/server` fully read. `fix/app` read except the end of the screen changes (`QueueView` and the files after it in `git diff main...fix/app -- Orfeo/UI`).
- Backup: a chat now leaves the server copy only through a recorded deletion.

Left, in order:
1. Read the rest of the screen changes; one `[shots:...]` run to look at the screens.
2. Merge `v3` into main.
3. Back up the server, then deploy it (steps in `fix-B.md`). Knight's server first: the new app needs `/v1/runs?ids=` and `/wait`. Try `/wait` through Caddy, a repeated `run_id` and background runs.
4. Covers: plan the 47 again, render again the 14 thin-beam covers and jobs 3 and 67, clear the wrong Apple flag of "Legends Never Die". vast.ai limit: $1.
5. Release: tag `v3.0` on main, never on a `[shots]` commit; notes in the commit body.
6. Clean up the branches and worktrees `fix/app`, `fix/server`, `v3`, `probe/agent-2`.
