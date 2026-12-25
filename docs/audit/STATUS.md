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
      Not deployed on purpose: `scene.html` in main has two older fixes the server lost on Dec 23 (see report).

## Phase 2: audit
- [ ] Round 1: agents 1 to 4, each in `docs/audit/agent-N.md`. Audited commit: main at `031c65e` (app and server code).
- [ ] Round 2: each agent tries to disprove another's Critical and High bugs (1→2, 2→3, 3→4, 4→1), then its weakest area again
- [ ] More rounds until almost nothing new

## Phase 3
- [ ] Lead checks every Critical and High bug, removes duplicates, writes `REPORT.md`
