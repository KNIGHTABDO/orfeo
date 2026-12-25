# Orfeo • Knight Motion — Experiment Log

Resumable log for free `Inkling-2-Mini` LoRA training, evaluation, and production artwork queue checks. No credentials, account IDs, or private cover images are stored here.

## Environment & Tinker Storage Preflight

- **Date:** 2026-12-20
- **Model (hard-locked free endpoint):** `thinkingmachines/Inkling-2-Mini:peft:65536:free` (no paid endpoints or fallbacks used)
- **Auth & Packing Split:** Tinker credentials remain strictly on Windows (`.recovery/knight-motion-env/Scripts/python.exe`). Multimodal prompt packing (`tml-renderers` 0.5.2 `Inkling2`) and token parsing run CPU-light (`nice -n 15`) on the user's Oracle ARM host via `server/orfeo-artwork/training/remote_pack.py`.
- **Storage Cap:** 100 GB hard user limit (script guard aborts saves at >= 95 GB with 5 GB headroom).
  - **Start:** 3 pre-existing checkpoints = **7.387 GB** (0 unknown sizes)
  - **End:** 6 checkpoints = **9.604 GB** (0 unknown sizes; +2.217 GB across 3 lightweight sampler checkpoints from `run1-r16`)
  - **Free model listed:** `True`
- **Saved Sampler Checkpoints (`run1-r16`, 0.739 GB each):**
  - `knight-motion-run1-r16-ep3` (`tinker://27c3ec11-c833-5a68-8434-298d66b39666:train:0/sampler_weights/knight-motion-run1-r16-ep3`)
  - `knight-motion-run1-r16-ep4` (`tinker://27c3ec11-c833-5a68-8434-298d66b39666:train:0/sampler_weights/knight-motion-run1-r16-ep4`)
  - `knight-motion-run1-r16-ep5` (`tinker://27c3ec11-c833-5a68-8434-298d66b39666:train:0/sampler_weights/knight-motion-run1-r16-ep5`) — **selected by dev loss**

## Tooling Added (`server/orfeo-artwork/training/`)

- `prompt.py` — Shared restrained, cover-dictated system prompt (`normalizePlan`-compatible JSON contract, no `video`/`plate` emission, non-`screen` blend rules for light covers, tall 3:4 margins), chat message builders, and JSON extractor.
- `remote_pack.py` — Batched Oracle `tml-renderers` completion packer, SFT packer (`render_for_sft` -> `exs[0]`), token parser (with truncation fallback), and local right-shift `datum_from_packed` matching `tinker_cookbook.supervised.common.datum_from_model_input_weights`.
- `eval_render.mjs` — Compile-only `normalizePlan` validator + isolated sandboxed offline headless Chrome renderer (`render/scene.html` at both `square` and `tall` 3:4 viewports, `fade=0` so loop seams are exposed). Never executes generated JS in Node.
- `curate_check.py` — Leakage verifier (ID, primary artist, pHash vs `holdout.jsonl` and across train/dev), numeric frame metrics (`exactLoopDiff`, `seamRatio`, `alivePct16`, `driftMean`, `keepL1`, tall black-bar/hard-seam checks), and contact-sheet generator.
- `eval_compare.py` — Resumable free-endpoint sampling harness with quota/transient backoff.
- `train_lora.py` — Free `Inkling-2-Mini` LoRA SFT loop with step-0 dev baseline, cosine LR, per-epoch dev loss evaluation, storage-guard check before every save, and sampler checkpointing.
- `eval_report.py` — 3-way holdout metrics aggregator (`base` vs `lora` vs `agy`) and side-by-side contact-sheet generator.

## Curated Dataset (Private, Ignored in `.recovery/knight-motion/`)

- **Source:** `review.jsonl` (106 covers; 21 had candidate plans). Strictly disjoint from frozen `holdout.jsonl` (20 covers).
- **Hygiene:** Verified 0 ID, primary-artist, or pHash overlaps with `holdout.jsonl` and 0 duplicate artists between train and dev. Excluded `#105` (Unknown Artist), `#114` (pure black), `#144` (mislabeled cover art), generic compilations (`#51`, `#109`), and emoji grid (`#7`).
- **Candidate Audit Finding:** Smoke-rendering candidate `#1` (Bronski Beat) confirmed why candidates must not be blindly copied — giant stick-figure runners were painted directly over "THE AGE OF CONSENT" making the title messy. All selected candidate covers were rewritten to be cover-native, restrained, and legible.
- **Final Curated Splits:** **24 train / 6 dev** (30 distinct artists across geometric minimalist, bright white/paper `multiply` sleeves, dark portraits, nocturnal architecture, landscapes, analog film, club/disco, and coastal surf).
  - **Token stats:**
    - `train` (n=24): total tokens `[2264, med=2664, max=3173]`, weighted assistant `[690, med=994, max=1454]`
    - `dev` (n=6): total tokens `[2425, med=2534, max=2650]`, weighted assistant `[805, med=868, max=998]`
- **Render & Visual Verification (`curate_check.py` + 5 contact sheets inspected):**
  - Caught and fixed periodic sweep wrap bugs in 6 examples (`#6`, `#44`, `#45`, `#115`, `#155`, `#156`) plus a `multiply`-mode alpha inversion bug where `1 - d` jumped dark at the loop boundary. Boosted subtle doorway shimmer on `#72` (disiz) and paper sunlight on `#156` (Paramore).
  - Final curated quality: **30/30 `validPlan=True`, 30/30 `renderOk=True`, 30/30 `exactLoopDiff=0.0`**, 29/30 PASS (sole warning: `#92` Chase Atlantic's intentionally pitch-black border triggering `tall_black_bar`).

## LoRA Training Run — `run1-r16`

- **Config:** `rank=16`, `train_mlp=True`, `train_attn=True`, `train_unembed=True`, `epochs=5`, `batch_size=4`, `steps=30`, `lr=1e-4` (2-step warmup, cosine decay to `1.5e-5`), `beta1=0.9`, `beta2=0.95`, `weight_decay=0.01`, `grad_clip_norm=1.0`, `seed=42`, `reduction="mean"`.
- **Duration:** ~13 min (~18–21 s/step).

| Epoch | Step | Mean Train Loss | Dev Loss | Checkpoint Saved | Total Storage |
|---:|---:|---:|---:|---|---:|
| 0 | 0 | — | **0.9979** | — | 7.387 GB |
| 1 | 6 | 0.9040 | 0.8049 | — | 7.387 GB |
| 2 | 12 | 0.7488 | 0.7263 | — | 7.387 GB |
| 3 | 18 | 0.6682 | 0.6769 | `knight-motion-run1-r16-ep3` | 8.126 GB |
| 4 | 24 | 0.6078 | 0.6514 | `knight-motion-run1-r16-ep4` | 8.865 GB |
| 5 | 30 | **0.5795** | **0.6388** | `knight-motion-run1-r16-ep5` *(selected)* | 9.604 GB |

### Dev Split Generation Check (`run1-r16-ep5`, n=6, `temp=0.6`, `max_tokens=4096`)
- **6/6** strict valid JSON (`stop=stop`, **438–1042 tokens**, **7.5–11.0 s/cover**).
- **5/6** passed `normalizePlan` and rendered cleanly in offline Chromium:
  - `#115` Booba: `loop=0.0, seam=0.001, alive16=64.59%, drift=6.67, keep=1.89` (strong gallery beam)
  - `#164` The Handsome Family: `loop=0.0, seam=0.125, alive16=5.68%, drift=4.70, keep=0.36` (clean turquoise swell)
  - `#162` Steve Lacy: `loop=0.0, alive16=8.78%, drift=2.66, keep=0.40` (clean ring shimmer)
  - `#128` J. Cole: `loop=0.0, seam=0.008, alive16=0.0%, drift=0.74, keep=0.34` (too faint)
  - `#155` Olivia Rodrigo: `loop=1.491, seam=3.275, alive16=0.0%, drift=3.05, keep=1.19` (gentle clouds, slight seam)
  - `#4` Baby Keem: failed `normalizePlan` (`no hero` — emitted support shader without `code`).

## 3-Way Frozen Holdout Evaluation (`holdout.jsonl`, n=20)

All plans rendered offline in isolated sandboxed Chromium (`540x540` square + `540x720` tall, `fade=0`). AGY production plans were exported read-only from Oracle `queue.db` (none used external `video`/`plate` layers on these 20 albums; 0 stripped).

| Metric | Untuned Base 4k (n=20) | Untuned Base 8k *(n=5 diag)* | LoRA `run1-r16-ep5` 4k (n=20) | AGY Prod (n=20) |
|---|---:|---:|---:|---:|
| Strict valid JSON | 0/20 (0%) | 2/5 (40%) | **18/20 (90%)** | **20/20 (100%)** |
| `normalizePlan` pass | 0/20 (0%) | 2/5 (40%) | **15/20 (75%)** | **20/20 (100%)** |
| Offline render OK | 0/20 (0%) | 2/5 (40%) | **14/20 (70%)** | **20/20 (100%)** |
| `hasCode` count | 0 | 1 | 15 | 18 |
| `keep` mask used | 0 | 2 | 15 | 20 |
| Unique hero signatures | 0 | 2 | 2 | **10** |
| Pairwise look Jaccard *(lower=diverse)* | — | — | 0.354 | **0.155** |
| Mean / Max `exactLoopDiff` *(lower=cleaner)* | — | 0.000 / 0.000 | **0.050 / 0.408** | 1.705 / **26.337** |
| Mean / Max `seamRatio` *(lower=smoother)* | — | 0.613 / 1.021 | **0.403 / 1.022** | 1.369 / 2.574 |
| Mean / Max `alivePct16` | — | 25.78% | **3.51%** (`7/14 >= 1%`) | 61.80% (`20/20 >= 1%`) |
| Mean / Max `drift` from cover | — | 6.09 / 9.56 | **1.37 / 3.99** | 22.13 / **42.80** |
| Mean `keepL1` *(lower=sharper locks)* | — | 2.36 | **0.79** | 5.08 |
| Tall hard horizontal seam | — | 0 | **0** | 2 |
| Tall black bar warning | — | 0 | 1 *(intentional dark `#26`)* | 0 |
| Mean square `ms/frame` (540px) | — | 19.0 ms | **23.9 ms** | 46.3 ms |
| Mean code length (chars) | — | — | **509** | 4781 |

- **Base 8k 5-cover diagnostic (`#19, #27, #34, #36, #37`):** Untuned base model still hit `8192 stop=length` on 3/5 covers (`#19`, `#36`, `#37`). The 2/5 that finished (`#27 Eminem` 4086 tok, `#34 The Weeknd` 5730 tok) were clean and tasteful (`loop=0.0`, `drift=9.56 / 2.61`), confirming the base model's primary failure is unbounded `<|content_thinking|>` overthinking — which `run1-r16` reduced by **4x–9x** (`490–1482` tok on most covers, `7–13 s`).
- **LoRA 6 Holdout Failures (all diagnosed):**
  - `no hero` (`normalizePlan`): `#25`, `#40`, `#43` (emitted support shaders without a `code` layer).
  - `stop=length` at 4096 tok: `#33` (truncated JSON), `#34` (empty content).
  - JS runtime `TypeError: object is not iterable`: `#36` Oh Wonder (destructured `h.rect()` as an array instead of `{x,y,w,h}`).

## Qualitative Visual Review (10 Unseen Holdout Covers Inspected Side-by-Side)

Inspected `.recovery/knight-motion/previews/holdout_compare/holdout_compare_{1,2}.png` (`#19, #21, #26, #27, #29, #35, #36, #37, #40, #41`):

- **#19 Ace Of Base (*All That She Wants*):** LoRA used `multiply` on the white pop-art sleeve and locked portraits/wordmark — much cleaner than AGY's spinning 45rpm discs & Ace-of-diamonds pips — **but** motion amplitude is too faint (`alive16=0.0%, drift=0.78`).
- **#21 Baby Panna (*Heart On The Floor*):** LoRA kept the gallery serene with warm floor breathing (`alive16=3.28%, drift=1.02, loop=0.0`) vs AGY's oversized glowing heart ripple pasted over the floorboards.
- **#26 Lil Wayne (*I Am Not A Human Being II*):** LoRA preserved the haunting pitch-black moth with subtle crimson halo & ember motes (`drift=0.96, loop=0.0`) vs AGY's massive full-frame red radial burst (`drift=42.80`, washes out the black void).
- **#27 Eminem (*The Marshall Mathers LP*):** LoRA kept the dark concrete alcove raw with faint dust & grain (`drift=0.75, loop=0.0`) vs AGY's jarring cartoon clone silhouettes inside mugshot brackets (which also had a **26.34 loop jump**!).
- **#29 Hotel Ugly (*Shut up My Moms Calling*):** LoRA preserved the ransom title and forest mirror ball with crisp sparkles (`alive16=13.99%, drift=1.46, loop=0.0`) vs AGY's loud cartoon cassette boombox.
- **#35 Gloria Estefan (*Megamix*):** LoRA added tasteful champagne light across the dimpled gold floor (`alive16=9.02%, drift=2.64, loop=0.0`) vs AGY's heavy gold equalizer rings cutting near her face.
- **#36 Oh Wonder (*Oh Wonder*):** LoRA proposed a clean `multiply` border shimmer (vastly better taste than AGY's Bauhaus rings + silhouette walkers) **but** crashed at runtime (`h.rect()` destructuring bug).
- **#37 Lana Del Rey (*High By The Beach*):** LoRA kept the pastel coastal portrait dreamy with faint lavender haze (`drift=0.43, loop=0.0`), though visibly too subtle (`alive16=0.39%`).
- **#40 Arctic Monkeys (*Favourite Worst Nightmare*):** LoRA failed `normalizePlan` (`no hero` — emitted `lightSweep + fog` only).
- **#41 bôa (*Twilight*):** LoRA preserved the surreal cobalt room with soft feather-like motes (`alive16=4.10%, drift=1.60, loop=0.231`) vs AGY's lyric-text spam (`"I have lost it all"`, `"I am falling"`) over the artwork.

## Verdict & Next Steps

**Verdict: DO NOT promote `run1-r16-ep5` to production yet.**
The pilot decisively proved free `Inkling-2-Mini` LoRA training works, fixes untuned Base's `0/20` token-runaway problem (`90%` strict JSON, `4x–9x` fewer tokens), achieves near-perfect loop closure (`0.050` vs AGY `1.705`), sharper typography/face protection (`keepL1 0.79` vs `5.08`), 2x faster rendering, and **dramatically better artistic restraint** than AGY's clipart/lyric-heavy production plans. However, **70% (14/20) end-to-end render reliability** and **overly faint motion (`mean alive16 = 3.51%`)** must be fixed before replacing AGY in production.

**Concrete Iteration 2 Plan:**
1. **Expand curated set from 30 -> 60–80 artist-diverse covers** from `review.jsonl`, keeping every target `alive16` in the sweet spot (**8%–30%**) so restrained covers are *clearly* alive on a phone screen rather than nearly static (`<1%`).
2. **Enforce `kind: "code"` (and diverse hero shaders where appropriate)** in every training example and add an explicit `h.rect()` object-access pattern (`const r = h.rect(); r.x, r.y, r.w, r.h`) so `no hero` and `TypeError: object is not iterable` drop to 0%.
3. **Train `run2` (rank 32, 6 epochs)** and compare against `run1-r16-ep5` on the expanded dev split + same frozen holdout.
4. **Add 1-shot `normalizePlan` / runtime self-repair retry** in the serving wrapper for occasional misses (e.g., `#25`, `#40`, `#43`, `#36`).
5. **Re-enable `critic`?** No — keep single-render-in-two-sizes in production as requested; rely on offline validation + retry on plan JSON only.

## Production Artwork Queue Snapshot (No Interruptions)

| Metric | Start (`18:47:17Z`) | Mid (`19:12Z`) | End (`19:22:28Z`) |
|---|---:|---:|---:|
| Total jobs (id 1..311) | 311 | 311 | 311 |
| `published` | 56 | 65 | **68** |
| `review` *(waiting safely while paused)* | 0 | 1 | **8** |
| `rendering_remote` | 40 | 79 | **80** |
| `concept` | 2 | 2 | **0** |
| `new` | 138 | 138 | 138 |
| `retry_later` | 72 | 23 | 14 |
| `failed` *(no cover: #20, #24, #63)* | 3 | 3 | 3 |
| `render_tasks` done / claimed / queued | 77 / 1 / 39 | 87 / 1 / 78 | **97 / 1 / 79** |

- **AGY Plan Generation Paused (per user request, 2026-12-20 ~20:14 CET):**
  - Applied live reversible pause via `PUT /artwork/v1/settings`: `{"nightPause": true, "nightStart": "00:00", "nightEnd": "24:00", "autoscan": false}`.
  - Verified `paused: true`, `concept: 0`, zero in-flight `agy` child processes (last turn completed at `19:14:47Z`), while rendering continued uninterrupted (`render_tasks.done` rose `87 -> 97` after pause, `orfeo-render.timer` active, local desktop worker PID 14472 active).
  - **To resume AGY generation later:** `PUT http://127.0.0.1:4535/artwork/v1/settings` with `{"nightPause": false, "autoscan": true}` (Bearer token from `/config/artwork/token` inside `orfeo-artwork`); queued `review` jobs publish automatically with `critic: false`.

## Run 2 (`run2-r32`, 2026-12-20): 60 hand-made v2 examples

Data: `.recovery/knight-motion/v2/batch_01..05` (60 examples written and render-checked by hand, every one loop-exact, alive 6-70%); split `v2_train.jsonl` (54) / `v2_dev.jsonl` (6: #52, #76, #87, #98, #108, #115). No holdout id/artist/pHash leakage. Packed caches are now named per input file and matched by ids (the old cache was matched by count only).

Training: rank 32, 6 epochs, batch 4, lr 1e-4. Dev loss 1.0645 (step 0) -> 0.7475 -> 0.6508 -> 0.6294 -> **0.6258 (ep4, selected)** -> 0.6304 -> 0.6469 (overfits after ep4). Checkpoints ep3 + ep4 saved; storage 12.56 GB.
Selected: `tinker://6a5f5930-d48d-5a22-81ff-370359fb71e0:train:0/sampler_weights/knight-motion-run2-r32-ep4`

Frozen holdout (n=20, 4k tokens), run1 -> run2 (AGY in brackets):

| Metric | run1-r16-ep5 | run2-r32-ep4 | AGY |
|---|---:|---:|---:|
| Strict JSON | 18/20 | **20/20** | 20/20 |
| normalizePlan valid | 15/20 | **18/20** | 20/20 |
| Render OK | 14/20 | **15/20** | 20/20 |
| Mean alive16 | 3.5% | **33.5%** (14/15 >= 1%) | 61.8% |
| Mean / max loop diff | 0.05 / 0.41 | 2.04 / **20.06** | 1.71 / 26.3 |
| Unique heroes | 2 | 1 (all code) | 10 |
| Mean drift / keepL1 | 1.37 / 0.79 | 8.33 / 1.18 | 22.1 / 5.08 |
| ms/frame | 18.3 | 19.8 | 55.8 |

Failures: `const [x,y,w,h]=h.rect()` destructuring TypeError (#19, #41; none of the 60 examples uses `h.rect()`, so the model guesses its shape from the prompt); `h.under().getImageData` (#43, under() is a canvas); duplicate `const` / redeclaring `W,H` (#23, #38). Loop jumps: #31 (linear ramp in `u` that never returns), #33 (`p*1.5` rotation), #28; #36 seam from a sawtooth reset.
Look: faintness is fixed and #34/#36/#40 now render; taste is mixed (#36 dark ink blob over the logo, #37 smeary streak over her arm).

**Verdict: not ready for production.** Next: (1) serving-side 1-shot repair retry on compile/render errors, and make `h.rect()` also iterable in scene.html (needs scene.html synced to worktree, main and VM); (2) a targeted batch: examples that use `const r=h.rect()` correctly, strictly integer frequencies, sweeps that start and end off-frame, and more built-in hero shaders; then run 3 (stop at ~4 epochs).

## Run 3 prep (2026-12-20)

Advice from GPT-6.3 Astra: `RUN3_ADVICE_ASTRA.md`. Done so far:

- `render/scene.html`: `h.rect()` also destructures as `[x, y, w, h]` (main checkout only; sync the
  render-engine worktree and the VM before the next deploy).
- `knight_check.py`: static preflight (pixel APIs, redeclared arguments, duplicate top-level names, the
  glitch shader; warnings for fractional phase/travel) plus a dense pass in `eval_render.mjs --dense`
  (every 1/30 s, square and tall, t=loop, t=0 again, and a still of the bare cover). Seam and internal
  cuts are measured per 16 px tile against the neighbouring steps, so small objects that jump are caught.
- `train_lora.py`: pack cache keyed by a content fingerprint; always saves the last three epochs.

Checker on run 2 holdout: **9/20 pass** (old count 15/20). It catches every known failure: #23, #38, #43
(preflight), #28, #31, #33, #36 (seam/loop), #19 and #27 (static), #41 (seams, busy). #37 warns: glitter
pops (random draws skipped behind an `if`). #26 timed out once in the first dense version (now chunked).

Checker on the 60 v2 targets: 59/60 pass. To fix before run 3: #10 (arc resets, seam x27), #74 (wipe row
spills above the cover in tall), #103 (beat tear at the wrap, seam ~4), #52 (direction flip at t=4).
Review: busy #2 (100%), #17, #57 (keep 4.6), #8, #5; popping in #16, #58, #66; tall edges #8, #9, #12.
