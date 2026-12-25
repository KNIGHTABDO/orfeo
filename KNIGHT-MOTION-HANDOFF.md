# Orfeo • Knight Motion — Handoff

> **IMPORTANT — How to talk to the user:**
> Keep ALL replies to the user **simple, short, friendly, and in plain everyday English**. Avoid technical jargon, long metric dumps, and internal filenames unless the user specifically asks. Give the quick "what's done / what's running / what's next" version.

## Goal

Train a free, custom `Inkling-2-Mini` model that turns each album cover into a tasteful, seamless 8-second animated artwork in **both sizes** (`1080x1080` square and `1080x1440` tall 3:4) using Orfeo's existing `render/scene.html` runtime (cover fractions via `h.at(x, y)` / `h.rect()` automatically fit both square and tall!).
Let each cover dictate the motion — calm and subtle when the cover calls for it, bold/graphic when it calls for it. No forced constant busyness, no arbitrary neon, no cartoon clipart/pasted symbols, no lyric-text spam, no unreadable titles, and no plain pan/zoom alone.

---

## Current State (2026-12-20, after Pilot Run 1)

### 1. Model, Auth & Storage
- **Locked free model:** `thinkingmachines/Inkling-2-Mini:peft:65536:free` (ONLY free training & sampling; NO paid models or fallbacks).
- **Credentials:** Windows holds the official Tinker auth (`.recovery/knight-motion-env/Scripts/python.exe`). **Never print, copy, log, or send credentials** to SSH, files, or other agents.
- **Storage cap:** 100 GB hard limit (script aborts saves at >= 95 GB).
  - Run `.recovery/knight-motion-env/Scripts/python.exe server/orfeo-artwork/training/account.py` before saving.
  - **Current total:** **6 checkpoints, 9.604 GB / 100 GB** (3 pre-existing = 7.387 GB + 3 lightweight `run1-r16` sampler checkpoints = 0.739 GB each).
  - **Best checkpoint so far:** `knight-motion-run1-r16-ep5`
    `tinker://27c3ec11-c833-5a68-8434-298d66b39666:train:0/sampler_weights/knight-motion-run1-r16-ep5`
- **Oracle ARM packer host:** `ssh -o BatchMode=yes -i .recovery/orfeo-cloud-ssh ubuntu@84.235.234.104` has `~/motion-prep/bin/python` with `tml-renderers 0.5.2` (`Inkling2`). Already wrapped in `server/orfeo-artwork/training/remote_pack.py` (CPU-light `nice -n 15`, zero Tinker auth sent to Oracle).

### 2. Live Production Artwork Queue (AGY Paused, Rendering Active!)
- Per user request, **AGY plan generation is PAUSED** right now so it stops using the user's shared Gemini quota:
  - Applied live via `PUT /artwork/v1/settings`: `{"nightPause": true, "nightStart": "00:00", "nightEnd": "24:00", "autoscan": false}`.
  - Verified `paused: true`, `concept: 0`, zero in-flight `agy` child processes (last turn finished at `19:14:47Z`).
  - **Do NOT set `director: false`** — that falls back to ugly template plans.
- **Rendering is STILL RUNNING** normally on both:
  - Local PC worker (`node cli.mjs worker ...`, PID `14472`, `desktopLastJob=311`).
  - Oracle `orfeo-render.timer` (active, takes over after cutoff).
  - Last snapshot (`19:22:28Z`): **68 published**, **8 in `review`** (completed renders waiting safely to auto-publish once resumed), **80 `rendering_remote`** (`79` queued, `1` claimed), **97 `render_tasks` done**, `138 new`, `14 retry_later`, `3 failed` (missing covers: `#20, #24, #63`).
- **To resume AGY generation later** (only when user asks):
  `PUT http://127.0.0.1:4535/artwork/v1/settings` with `{"nightPause": false, "autoscan": true}` (using Bearer token from `/config/artwork/token` inside `orfeo-artwork`). Queued `review` jobs publish automatically with `critic: false`.

### 3. Reusable Tooling Built & Verified (`server/orfeo-artwork/training/`)
Full details and tables live in **`server/orfeo-artwork/training/EXPERIMENT_LOG.md`**.
- `prompt.py` — Shared restrained creative-director system prompt, chat builders, JSON extractor (`normalizePlan`-compatible; forbids `video`/`plate`, teaches non-`screen` blends on bright covers and tall 3:4 margins).
- `remote_pack.py` — Batched Oracle `tml-renderers` completion packer, SFT packer (`render_for_sft` -> `exs[0]`), token parser (with truncation fallback), and local right-shift `datum_from_packed`.
- `eval_render.mjs` — Compile-only `normalizePlan` validator + isolated sandboxed offline headless Chrome renderer (`render/scene.html`, **both `square` and `tall`**, `fade=0` so loop seams show). Never executes generated JS in Node.
- `curate_check.py` — Leakage check (ID/artist/pHash vs `holdout.jsonl`), frame metrics (`exactLoopDiff`, `seamRatio`, `alivePct16`, `driftMean`, `keepL1`, tall black-bar/seam checks), and contact sheets.
- `eval_compare.py` — Resumable sampling harness with quota backoff.
- `train_lora.py` — Free `Inkling-2-Mini` LoRA SFT loop (hard-asserts free model, step-0 dev loss, per-epoch dev loss, storage guard before every save).
- `eval_report.py` — 3-way holdout metrics + side-by-side comparison sheets.
- `account.py`, `baseline.py`, `prepare.py` — Existing preflight/baseline/prep scripts.

### 4. Private Data & Previews (All in Ignored `.recovery/knight-motion/` — NEVER Commit!)
- `review.jsonl` — 106 covers (21 had candidate plans; do NOT blindly copy them — e.g. Bronski Beat `#1` painted stick-figure runners over the title).
- `holdout.jsonl` — **20 frozen unseen covers. NEVER train on these, related artists, or near duplicates.**
- `build_curated.py`, `curated_train.jsonl` (24 artist-diverse covers), `curated_dev.jsonl` (6 artist-diverse covers) — all 30/30 verified `validPlan`, `renderOk`, `exactLoopDiff=0.0`, visually inspected across 5 contact sheets.
- `packed/{train,dev}_packed.jsonl` — already packed on Oracle.
- `runs/run1-r16/{config.json, metrics.jsonl, summary.json}` — Pilot Run 1 logs.
- `eval/{base-holdout, base-holdout-8k, lora-dev-run1, lora-holdout, agy-holdout}` — saved outputs & plans.
- `previews/holdout_compare/holdout_compare_{1,2}.png` — side-by-side `[Original | Base | LoRA | AGY]` sheets for 10 unseen holdout covers (`#19, #21, #26, #27, #29, #35, #36, #37, #40, #41`).

---

## Pilot Run 1 Results (`run1-r16`, rank=16, 5 epochs, batch=4, lr=1e-4)
- **Dev loss curve:** `0.9979 (ep0) -> 0.8049 -> 0.7263 -> 0.6769 -> 0.6514 -> 0.6388 (ep5)`
- **Dev generation (n=6):** `6/6` strict JSON (`438–1042` tok, `7.5–11 s`), `5/6` valid render (`#4 Baby Keem` missed a hero layer).
- **Frozen 20-cover unseen holdout (square + tall offline):**
  - **Untuned Base 4k (n=20):** `0/20` valid JSON (overthought past 4096 tok).
  - **Untuned Base 8k (n=5 diag):** `2/5` valid JSON (`3/5` still hit 8192 `stop=length`).
  - **LoRA `run1-r16-ep5` 4k (n=20):** `18/20 (90%)` strict JSON, `15/20 (75%)` `normalizePlan` valid, **`14/20 (70%)` clean offline renders**, `meanExactLoopDiff = 0.050` (max `0.408`), `meanSeamRatio = 0.403`, `meanDrift = 1.37`, `meanKeepL1 = 0.79`, `0` tall hard seams, `23.9 ms/frame` (**2x faster** than AGY), **way cleaner taste** than AGY (no spinning discs on `#19`, no cartoon heart on `#21`, no red wash on `#26`, no mugshot silhouettes on `#27`, no boombox on `#29`, no lyric spam on `#41`).
  - **AGY prod (n=20):** `20/20` valid/render, `meanExactLoopDiff = 1.705` (**max `26.34` jump on `#27`!**), `meanDrift = 22.13` (max `42.80`), `meanKeepL1 = 5.08`, `2` tall hard seams, `46.3 ms/frame`.

**Why NOT switched to production yet:**
1. **Too faint on ~half of holdout covers:** `meanAlivePct16 = 3.51%` (only `7/14 >= 1%`). Quiet covers should still be clearly noticeable on a phone.
2. **6/20 failures:**
   - 3 `no hero` (`#25, #40, #43` — emitted support shaders without a `code`/hero layer).
   - 2 `4096 stop=length` (`#33, #34`).
   - 1 JS runtime bug (`#36 Oh Wonder` — `TypeError: object is not iterable`, destructured `h.rect()` as an array instead of `{x, y, w, h}`).
3. **Low technique diversity:** `uniqueHeroes = 2` (`pairwiseLookJaccard = 0.354` vs AGY `10` / `0.155`).

---

## Next Steps (Iteration 2)
1. Check `account.py` + live queue status briefly (confirm AGY is still paused and renders are finishing cleanly).
2. Expand the curated dataset from **30 -> 60–80 artist-diverse covers** from `review.jsonl` (strictly disjoint from `holdout.jsonl`):
   - Calibrate motion visibility so even calm/restrained covers land around **`alivePct16` 8%–30%** (clearly alive, never nearly frozen, never chaotic).
   - Always include a hero layer (`kind: "code"` or diverse hero shaders like `aurora`, `waves`, `smoke`, `rain`, `stars`, `caustics`, `ink`, `petals`, `flock`, `particles` when genuinely natural for the art) to raise diversity and eliminate `no hero` errors.
   - Explicitly show `const r = h.rect();` object access (never array destructuring) inside `code` targets to kill the `#36` `TypeError`.
   - Keep `multiply`/`normal` blends on light/white covers and verify all targets via `curate_check.py` + visual contact sheets.
3. Train **`run2`** on free `thinkingmachines/Inkling-2-Mini:peft:65536:free` (e.g., `rank=32`, 6 epochs, staying well under 100 GB total storage).
4. Evaluate `run2` vs `run1-r16-ep5` vs AGY on the same 20 frozen `holdout.jsonl` covers (square + tall) using `eval_report.py` and visually inspect the side-by-side comparison sheets.
5. Add a **1-shot `normalizePlan`/runtime self-repair retry** in any serving wrapper so occasional bad JSON or `no hero` outputs self-fix automatically.
6. Only consider switching production after convincing evidence (~95%+ clean renders, clearly visible + tasteful motion, zero regressions).

---

## Hard Rules (Always Preserve)
- Talk simply to the user (plain everyday English, short, no jargon dumps).
- Free model only: `thinkingmachines/Inkling-2-Mini:peft:65536:free`. Stay well under 100 GB.
- Never print/copy/expose credentials or commit `.recovery/` data.
- Preserve all existing uncommitted git changes (`git status`). No iOS builds. Keep `critic: false` (single render in 2 sizes) in production.
- Never execute generated JS directly in Node (compile-only via `normalizePlan`, run only in isolated offline Chromium).
- Do NOT resume AGY generation unless the user explicitly asks.
