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
- [ ] Main pushed, CI green
- [ ] Old branches deleted
- [ ] Server deployed and checked
