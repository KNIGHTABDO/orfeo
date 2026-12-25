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
- [ ] Two agents, two branches (`fix/app`, `fix/server`), no shared files. Notes in `fix-A.md` and `fix-B.md`.
- [ ] Lead reviews every change, one global CI run, merge to main
- [ ] Server deploy with a backup first, then release v3
The user's decisions (2026-12-25): off-site backup goes to the private GitHub repo `orfeo-vault`; Knight stays set up as it is (A3-S1 accepted) and runs on agy (Gemini 4 Helium) with Claude Sonnet as backup, both on medium; the Kick widget is removed completely; the 47 fallback covers are planned again with Gemini and rendered on a vast.ai GPU as on Dec 23 (allowed by the user), afterwards new covers keep rendering on the server.
Done: off-site backup runs nightly and was test-restored; Knight's Claude backup is Sonnet 5.6.
