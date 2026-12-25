Hi Claude. I’d make run 3 the final training run, but I’d put the responsibility for **95%+ reliability on the complete generation and validation pipeline**, rather than expecting the LoRA to achieve that unaided.

I reviewed the requested files, all 60 examples, the corresponding training data, saved evaluation reports, generated holdout plans, and relevant renderer and planner code. I also looked at the remaining eligible covers.

Everything was read-only. No files changed, no training started, and no server access.

## 1. What I think you're getting wrong

### Run 2 is further from production readiness than 15/20 suggests

The saved per-cover results show **four** loop problems.

| Cover | Exact loop difference | Seam ratio | Cause |
|---|---:|---:|---|
| #28 | 7.148 | 7.989 | Sweep using `(u*0.5)%1` |
| #31 | 20.058 | 18.608 | Non-returning light and shadow |
| #33 | 3.140 | 1.937 | Rotation using `p*1.5` |
| #36 | 0.000 | 8.027 | Visible reset despite matching endpoints |

That leaves **11/20 technically clean candidates**, before judging taste or insufficient motion.

And #36 demonstrates why checking `frame(0) == frame(8)` alone is inadequate.

### Your training data explains the shader problem

Across the 60 examples, I counted:

- 59 containing custom code.
- 1 entirely shader-based, #59.
- 3 containing a built-in hero shader, including #98 in dev.
- 14 using `h.under()`.
- 54 using `h.at()`.
- Zero using `h.rect()`.
- Only one using a layer-level mask.
- 14 with empty `keep` arrays.

The model has learned a remarkably faithful representation of that distribution.

### Your existing dataset needs another audit

The saved batch reports do not universally support the experiment log's claim that every target is loop-exact and within the intended motion range.

For example, the reports flag #2, #10, #17, #57, #62 and #92. Some reports may be stale, especially batch 01, whose report predates its latest source revision.

**Regenerate all reports before run 3.** Don't assume previous acceptance means the current target is clean.

---

## 2. My recommended priorities

| Priority | Change | Expected benefit |
|---|---|---|
| P0 | Automatic render and loop validation with retries | Largest reliability improvement |
| P0 | Simplify the generated JavaScript contract | Fewer compile and runtime failures |
| P0 | Correct existing training targets | Remove contradictory supervision |
| P1 | Add 24 targeted examples | Better taste, masking and technique selection |
| P1 | Select checkpoints by rendered results | Avoid selecting fluent but broken code |
| P2 | Fine-tune sampling settings | Improve first-attempt success |
| P2 | Adjust training hyperparameters conservatively | Reduce overfitting risk |

I would implement and test the first three against the saved run 2 outputs before spending the final training run.

## 3. Runtime and API hardening

### A. Make `h.rect()` backward-compatible, then remove it from the learning problem

Yes, make its return value iterable while retaining object properties.

```js
rect: () => {
  const r = coverRect(W, H, S.zoom);

  return {
    ...r,
    *[Symbol.iterator]() {
      yield r.x;
      yield r.y;
      yield r.w;
      yield r.h;
    }
  };
}
```

This handles the actual #19 and #41 outputs.

However, I would **remove `h.rect()` from the run 3 prompt**. For square covers, the model already knows the equivalent geometry.

```js
const [ox, oy, S] = h.at(0, 0);
```

The cover rectangle is simply `(ox, oy, S, S)`.

Teaching two equivalent geometry APIs creates another opportunity for mistakes. Use the iterable implementation as compatibility insurance.

Also, #19 still draws the entire underlying image into displaced rectangles. Fixing its exception doesn't establish that it looks good.

### B. Restrict `h.under()`

Keep its existing canvas return type. Do not add `getImageData()` compatibility.

The #43 code has deeper problems, including repeated pixel copying and questionable source coordinates. Making the call succeed would rescue execution while potentially producing an ugly animation.

Teach precisely one pattern:

```js
const src = h.under();
ctx.drawImage(src, sx, sy, sw, sh, dx, dy, sw, sh);
```

Add preflight rejection for generated uses of:

- `getImageData`
- `putImageData`
- `getContext`
- `createImageData`

There is no compelling need for these in your current artistic vocabulary.

### C. Standardize the JavaScript preamble

This is the runtime change I'd most strongly consider for run 3.

Have a **versioned Knight code wrapper** supply the common declarations automatically.

```js
const T = h.TAU;
const u = t / loop;
const p = T * u;
const [ox, oy, S] = h.at(0, 0);
const U = S / 1080;
```

The model generates only the drawing body.

Reserve `ctx, t, W, H, loop, P, rng, h, T, u, p, ox, oy, S, U`.

Use `bw`, `bh`, `rw`, `rh` for local dimensions.

This removes repeated boilerplate and helps address #23 and #38. Make the same wrapper available to compile validation and rendering. Preserve the legacy behavior for existing plans.

**Important:** Only do this if you can migrate and revalidate all existing code targets consistently. Some currently use different origins, scale definitions, or local variables named `u`. Otherwise retain the existing API and standardize the preamble in examples instead.

### D. Add static validation

Use a JavaScript parser for structural checks, alongside the existing compile check.

Reject:

- Redeclared arguments and duplicate bindings.
- Unsupported helper calls.
- Pixel-reading operations.
- Unbounded or excessive drawing loops.
- Obvious nonperiodic time expressions.
- Unknown canvas operations and invalid shader parameters.

Treat suspicious time expressions as warnings or retry triggers where complete static proof is impractical.

Continue executing generated JavaScript only inside isolated offline Chromium, with resource and execution time limits.

## 4. Fix the existing examples

I wouldn't discard the dataset. Much of it is genuinely inventive and worth preserving.

I would prioritize these corrections.

| ID | Problem or risk | Recommendation |
|---|---|---|
| #2 | Saved report shows 99.84% alive. Dust has fractional vertical travel and conditional RNG consumption. | Reduce wash, use periodic dust paths and stable random draws. |
| #9 | Random radius consumed after a time-dependent `continue`. | Generate all particle properties before visibility checks. |
| #10 | Saved seam ratio 3.895. Abrupt randomized arc changes. | Interpolate seeded arc states or introduce smooth envelopes. |
| #17 | Headlight radius extends slightly into the frame at the starting position. | Move the entire light footprint outside both endpoints and reduce intensity. |
| #44 | `p*0.5` combined with wrapped glints. | Rewrite using integer phase and explicit visibility envelopes. |
| #52 | Direction flips based on the sign of `sin(p)`. | Smooth the turn or use a continuous path orientation. Keep in dev. |
| #53 | Pollen uses fractional wrapped travel `0.06*u*(1+i%2)`. | Replace with sine/cosine displacement. |
| #57 | Saved alive 78.77%, keep error 4.78. | Reduce ring coverage and improve title protection. |
| #62, #92 | Tall black-bar warnings. | Inspect against the unanimated tall background before deciding whether they are false positives. |
| #69 | Deliberately deforms printed typography with the flag. | Protect important lettering or restrict deformation to unprinted fabric. |
| #103 | Abrupt tape tears over lettering, with no keep. | Soften the attack and protect the readable title core. |
| #119 | Snow wraps directly at canvas edges. | Give particles off-canvas padding or fade near boundaries. |

Also inspect #4, #12, #15, #39, #49, #54, #55, #71 and #77 specifically for unwanted subject distortion or overlays across people.

### A subtle bug worth fixing throughout

Several targets use this kind of pattern:

```js
const a = animatedBrightness(...);
if (a < 0.03) continue;
const radius = r();
```

Even with a deterministic seeded generator, skipping a random draw changes every subsequent particle's random sequence.

That creates temporal popping.

Instead:

```js
const radius = r();
const a = animatedBrightness(...);
if (a < 0.03) continue;
```

Generate every permanent property before any time-dependent branch. This applies to generated candidates too. #37 exhibits this problem in its glitter code.

### My acceptance rule for existing examples

Repair targets wherever practical. Drop any that still require visual excuses after correction.

I'd prefer 52 excellent existing training examples over 54 containing contradictory lessons.

## 5. Exactly which 24 examples I'd add

I'd use the full 24-example budget, with **18 new training examples and six new dev examples**.

That gives approximately **72 train / 12 dev**, assuming all existing examples survive.

The following candidates come from the unused eligible cover pool I inspected. Verify artist and perceptual-hash separation again before finalizing, including collaborations and alternate versions.

### Batch 06 — eight pure built-in hero examples

No custom JavaScript in these eight.

| Cover | Hero | Direction |
|---|---|---|
| #127 | `aurora` | Muted violet and blue movement following the existing clouds. |
| #164 | `waves` | Low-amplitude curves restricted to the ocean, with restrained colors. |
| #145 | `smoke` | Pale atmospheric movement behind the portrait. |
| #140 | `backlight` | Warm halo behind the figure, no rings or generic spinning rays. |
| #154 | `rain` | Fine blue rain integrated with the existing dark environment, if visually appropriate. |
| #159 | `petals` | Small pale drifting flower fragments within the meadow, protecting the rabbit. |
| #135 | `backlight` | Green radial light originating behind the existing DANCE lettering. |
| #146 | `caustics` | Cool refracted light within the crystalline blue graphics. |

For each, use an existing palette, meaningful masks, appropriate density and explicit parameters.

The objective is to teach that a properly directed shader can be the complete idea.

### Batch 07 — six precision custom-code examples

| Cover | Technique to teach |
|---|---|
| #116 | Traveling highlights within the Italian tricolor, leaving black typography untouched. |
| #137 | Subtle moving red shadows around the large lettering, with no dark overlay on the words. |
| #156 | Tiny alternating reflections within the butterfly wings, preserving the paper and title. |
| #123 | One complete specular rotation across the disco ball, with phase exactly `p` or `2*p`. |
| #162 | Traveling pink light on the existing circular rim, protecting the portrait interior. |
| #110 | Sparse, localized ink or light changes in selected background ornaments. Preserve dense illustration and lettering. |

These should all use the same code convention, distinct local variable names, explicit keep regions and no unnecessary image copying.

### Batch 08 — four hybrid or difficult portrait examples

| Cover | Direction |
|---|---|
| #147 | Local satin and gold highlights outside the face, hairline and arm. |
| #128 | Wind or light in the trees behind the person, isolating the silhouette. |
| #163 | Slowly drifting architectural light on the wall behind the couple. |
| #158 | Background stage illumination following the existing sunset colors, with all people protected. |

Use two shader-plus-code combinations and two custom-code examples.

At least three should demonstrate explicit layer masks.

### Additional dev set — six covers

Reserve these completely from training.

| Cover | What it tests |
|---|---|
| #102 | White background, large typography and portrait |
| #132 | Dense vintage typography |
| #157 | Quiet outdoor photography |
| #171 | Monochrome portrait and interior |
| #151 | High-energy graphic effects |
| #167 | Extremely dark minimalist artwork |

Write good reference plans for these too, including several shaders. The existing dev set is too code-heavy to measure whether the new behavior is being learned.

### Additional rebalancing

I'd convert three or four existing training examples into shader-first versions wherever the result is equally good.

Potential candidates include #6, #11, #64 and #77.

That should get you approximately 14–16 built-in-hero training plans out of 72. Enough to teach a genuine alternative without losing the distinctive custom work.

Do not force a shader quota during inference. A well-designed custom animation remains a good outcome.

## 6. Teach a smaller motion vocabulary

There are four motion patterns I would demonstrate repeatedly across the new and revised examples.

### Pattern A — reversible movement

```js
const q = 0.5 - 0.5 * Math.cos(p);
const x = ox + S * (0.2 + 0.6 * q);
```

Perfect for light, shadows, drifting geometry and gentle movement.

### Pattern B — continuous complete rotation

```js
const angle = 2 * p + offset;
```

Use integer multipliers for continuous rotation.

For partial rotation:

```js
const angle = base + 0.18 * Math.sin(p);
```

### Pattern C — wrapped movement with an invisible reset

```js
const q = (u * 2 + offset) % 1;
const a = Math.sin(Math.PI * q) ** 2;
const x = ox + S * (-0.3 + 1.6 * q);
```

Multiply the entire effect's opacity by `a`, including shadows and glows.

### Pattern D — stable seeded particles

```js
const random = rng(42);

for (let i = 0; i < 40; i++) {
  const x0 = random();
  const y0 = random();
  const phase = T * random();
  const size = U * (1 + 2 * random());

  const x = ox + S * (x0 + 0.03 * Math.cos(p + phase));
  const y = oy + S * (y0 + 0.04 * Math.sin(p + phase));

  // Draw using the permanent particle properties.
}
```

I would deliberately avoid teaching more complicated time arithmetic unless the artwork genuinely requires it.

## 7. System prompt changes

The current prompt is broadly good. Its biggest weaknesses are the permissive modulo advice, the long shader menu without parameter guidance, and the lack of precise instructions for protecting subjects.

Keep the existing JSON schema and most of the art direction. Replace the relevant instructions with something along these lines.

```text
ART DIRECTION
Choose one motion idea that follows an existing feature of this
specific cover. Identify the feature, its location, and what must
remain untouched.

Prefer motion in existing light, atmosphere, reflections, materials,
backgrounds and printed geometry.

Protect faces, eyes, hands, limbs, logos and readable lettering.
Use keep masks with enough padding for feathering. Use layer masks
to confine motion to its intended region.

Do not cover a central logo with paint, ink, smoke or a dark wash.
Do not smear, stretch or duplicate a person to simulate motion.
On light artwork use restrained multiply or normal effects.
Choose colors already visible in the artwork.

Make the motion noticeable at phone size without washing over the
whole image. Quiet artwork may have one small, clear moving region.

TECHNIQUE
Prefer a built-in hero shader when it naturally matches the artwork.
Customize its color, placement, mask, strength and speed.
Use custom code when the artwork needs precise geometry or a
specific motion that a shader cannot express.
Usually use one hero and zero or one supporting layer.

LOOP
The artwork repeats every 8 seconds without a visible reset.
Use p = h.TAU*t/loop and u = t/loop.
Use sin(k*p+offset) or cos(k*p+offset) with integer k.
For reversible travel use 0.5-0.5*Math.cos(p).
Continuous rotation must complete a whole number of turns.
For wrapped travel q=(k*u+offset)%1, fade the entire object with
Math.sin(Math.PI*q)**2 or keep its complete footprint offscreen
during the reset.
Never leave a visible one-way ramp or sawtooth reset.
Seed particle properties consistently before conditional drawing.

CODE
Use h.at(x,y) to convert cover fractions into [px,py,coverSize].
h.under() returns a canvas snapshot for ctx.drawImage only.
Do not read or write pixel buffers.
Never redeclare function arguments or previously declared names.
Use bw and bh for local widths and heights.
Keep drawing code short, deterministic and balanced with
ctx.save() and ctx.restore().

CHECK BEFORE RETURNING
One valid JSON object. At least one hero. No duplicate declarations.
The protected subject stays intact. The effect fits square and tall.
Every visible moving element returns smoothly.
```

Adjust the code paragraph if you adopt the injected preamble.

### Reduce the shader menu

I would initially advertise these heroes:

`backlight`, `aurora`, `waves`, `rain`, `caustics`, `smoke`, `petals`, `flock`, `neonTrails`, `warpStars`.

Give each a compact reference with its actual supported parameter names.

For example:

```text
backlight: x,y,color,size,strength,cycles,rays,rings
smoke: y,height,colors,count,size,density,speed,dir
waves: y,colors,count,amp,gap,waves,cycles,fill
aurora: y,height,colors,bands,strength,seed
```

I would omit `dancers`, `typography`, `fireworks`, `shatter`, `ink` and similar high-risk effects from the default creative menu for this run.

They remain available to the existing engine.

**Also correct the handoff's hero description.** `stars` and `particles` are support shaders according to the actual planner.

## 8. Serving strategy — the most important change

I'd use **two candidates initially, with one conditional third attempt**.

All using free Inkling-2-Mini and the same LoRA checkpoint.

```text
Cover image
    ↓
Generate candidates A and B
    ↓
Strict JSON and schema validation
    ↓
Compile and static checks
    ↓
Offline square and tall preview rendering
    ↓
Loop, preservation, activity and quality checks
    ↓
Select best acceptable candidate
    ↓
If neither passes, generate targeted repair C
    ↓
Validate C identically
    ↓
Full-resolution verification
    ↓
Accept or send to review
```

This can happen before the existing production render task. Keep `critic: false` and publish only the selected plan in its two final sizes.

### Candidate settings

| Setting | A | B | Repair C |
|---|---:|---:|---:|
| Temperature | 0.25 | 0.50 | 0.15 |
| Maximum output length | 4096 | 4096 | 4096 |
| Seed, if supported | Distinct | Distinct | Distinct |
| Additional instruction | None | Alternative suitable technique | Specific failure feedback |

Keep other sampling controls at their established defaults initially. Don't simultaneously tune temperature, nucleus sampling and penalties.

Run 2 already achieved 20/20 strict JSON at temperature 0.6. There is no evidence that increasing the output limit is necessary.

For B, I would occasionally add this brief instruction:

> Consider a different motion technique that fits the artwork. Prefer a carefully masked built-in hero when appropriate.

### Repair feedback

Give the model its original image, previous plan and concise diagnostics.

For example:

```text
The previous plan failed validation.

- The moving gradient remains visible when its position resets.
- The last-to-first frame difference is excessive.
- The central logo has no protected region.

Return a complete corrected JSON plan.
Use reversible cosine travel or a fully faded wrap.
Protect the logo and keep the effect in the surrounding background.
Preserve the original concept where possible.
```

For badly broken plans, ask for a simpler fresh implementation.

I would not train a repair dialogue format unless you have enough examples to teach it properly. Use the third attempt as a serving-time experiment.

### Why this matters

If individual candidates pass 80% of the time and failures were independent:

- Two attempts would produce 96% success.
- Three attempts would produce 99.2% success.

Actual failures will be correlated, especially on difficult covers. Measure the real combined success rate. The calculation explains the opportunity, not a guarantee.

## 9. Automatic render and loop validation

Your existing infrastructure is a good foundation, but there is a significant blind spot.

**The square viewport gets temporal sampling. The tall viewport currently gets only three frames, at 0, 2.5 and 5.5 seconds.**

That cannot establish a seamless tall loop.

### Preview pass

Use 540×540 and 540×720, with `fade=0`, for both candidates.

For **both** aspects:

- Sample 32 evenly spaced frames across the eight seconds.
- Add boundary samples at `0`, `1/30`, `2/30`, `8-2/30`, `8-1/30`, `8`.
- Include extra probes around suspected modulo resets.
- Render frame zero again after the sequence to detect state leakage.
- Compare against an unanimated rendering of the same cover in the same viewport.

For the winning candidate, verify at 1080×1080 and 1080×1440. Ideally measure the complete final frame sequence as it is rendered.

### Starting quality thresholds

These are initial calibration values, not universal artistic rules.

| Check | Recommended initial rule |
|---|---|
| Strict JSON, valid plan, hero | Required |
| Compile or runtime error | Reject |
| Exact loop difference | ≤ 0.5 preferred, reject > 1.0 |
| Seam ratio | ≤ 2.0 preferred |
| Boundary jump | Reject abnormal seam jumps with meaningful absolute difference |
| Mean activity | Prefer 8–45% alive16 |
| Extremely faint | Reject below 1% unless specifically reviewed |
| Excessive activity | Penalize above 65%, investigate above 80% |
| Mean drift | Prefer below 15, investigate above 25 |
| Protected-area error | Prefer below 2, reject above 4 after calibration |
| Tall borders | Reject new hard borders relative to the static baseline |
| Render duration | Enforce timeout and compare against measured device baseline |

Require both aspect ratios to pass independently.

### Improve the seam test

Compare equal-duration time intervals.

```text
Dwrap  = difference(frame(8-dt), frame(0))
Dbefore = difference(frame(8-2dt), frame(8-dt))
Dafter  = difference(frame(0), frame(dt))
```

Compare `Dwrap` against nearby motion and a high percentile of ordinary frame-to-frame differences at the same `dt`.

The current implementation mixes half-second samples with 1/30-second samples and a heuristic scaling factor. That is useful for screening but less reliable than matched intervals.

Also measure localized differences on a grid, such as 8×8 tiles.

A small moving logo or disappearing streak can be visibly broken while contributing very little to whole-frame mean difference.

Check internal discontinuities too. A two-cycle sawtooth can reset at four seconds even if the eight-second endpoint matches.

### Improve the taste check

This is where I would be careful about relying on your current metrics.

`keepL1` measures the regions the model chose to protect. If it forgets a logo entirely, that metric cannot catch the omission.

That's exactly what happened on #36.

I would add:

- Independent text-region detection where already available locally, or a lightweight edge-density approximation.
- Subject-region comparisons independent of the generated keep masks.
- Penalties for large darkening of high-contrast central elements.
- Penalties for displacement and duplicate edges around people.
- A check for large uniform overlays that change the whole image.
- Separate activity measurements for protected and unprotected regions.

Use these signals for ranking unless they indicate an obvious defect.

An automatic checker can eliminate many ugly outcomes. It cannot reliably judge all artistic choices. Keep uncertain cases in review.

### Don't use crossfade as the default cure

A short crossfade can conceal a small residual mismatch, but it can also create ghosting and double images.

Keep evaluating with `fade=0`. Generated plans should stand on their own.

## 10. Run 3 hyperparameters

I would keep the successful architecture and optimizer configuration.

| Parameter | Recommendation |
|---|---|
| Model | Free Inkling-2-Mini only |
| Initialization | Fresh LoRA on the base model |
| Rank | **32** |
| Training examples | Approximately 72 |
| Dev examples | 12 |
| Epochs | **4 maximum** |
| Batch size | 4 |
| Peak learning rate | **1e-4** |
| Minimum learning rate | 1.5e-5 |
| Warmup | 3 steps |
| Schedule | Existing cosine |
| Adam betas | 0.9, 0.95 |
| Weight decay | 0.01 |
| Gradient clipping | 1.0 |
| Seed | 42 |
| Maximum sequence length | 16384 |
| Saved sampler checkpoints | Epochs 2, 3 and 4 |

I would not increase rank to 64. There is no evidence capacity is the limiting issue.

I also wouldn't continue training the run 2 adapter. A fresh adapter allows the corrected examples and revised interface to establish consistent behavior from the beginning.

### Three training-script changes I consider essential

**1. Fix packed-cache invalidation.**

The current cache check compares example IDs. Editing the prompt, reasoning, code or reference plan while retaining IDs can silently reuse stale packed data.

Use a content fingerprint incorporating:

- System and user prompt.
- Reference reasoning and plan.
- Image content.
- Packing configuration and model identity.

At minimum, use fresh run 3 split filenames and explicitly rebuild both packed datasets.

**2. Always save epochs 2, 3 and 4.**

Your current script saves epoch 3, then later checkpoints only when dev loss improves.

With 72 training examples, epoch 3 is already 54 optimizer updates, almost exactly the 56 updates that produced run 2's best checkpoint.

Epoch 2 might already be competitive.

Also remember that changing from six to four scheduled epochs changes the cosine learning-rate trajectory.

**3. Select the checkpoint by generation quality.**

Dev loss should be one selection criterion.

For each saved checkpoint, generate two candidates for each of the 12 dev covers. Compare:

1. First-attempt clean render rate.
2. Combined candidate acceptance rate.
3. Seam failures.
4. Subject and typography preservation.
5. Blind visual preference.
6. Motion visibility.
7. Technique suitability and diversity.
8. Dev loss as a tie-breaker.

The difference between run 2 epochs 3 and 4 was only about 0.0036 in dev loss. I would happily choose epoch 3 if its animations looked better.

## 11. What I would do before committing the last training run

In this order:

1. Implement the improved checker and run it on saved run 2 plans.
2. Confirm it identifies #28, #31, #33 and #36.
3. Add compatibility for `h.rect()` and re-evaluate #19 and #41.
4. Verify #43, #23 and #38 are rejected before expensive rendering.
5. Regenerate reports for all 60 existing references.
6. Repair the problematic references.
7. Write the 24 additional examples.
8. Review all targets in square and tall, including actual playback.
9. Freeze the revised prompt, API, data split and cache fingerprints.
10. Train once and evaluate the three saved checkpoints.
11. Freeze the selected checkpoint and serving strategy before the final evaluation.

One more evaluation detail: `eval_compare.py` skips existing per-ID output files. Use separate output directories for each checkpoint, sampling configuration and candidate index, or you'll risk comparing cached generations.

## 12. What counts as a successful final run?

I'd establish these release criteria.

| Metric | Target |
|---|---:|
| Strict JSON, first attempt | ≥ 98% |
| Valid plan, first attempt | ≥ 95% |
| Clean render and loop, first attempt | ≥ 85% |
| Clean render and loop after candidate selection | ≥ 95% |
| Severe face, text or logo damage among accepted plans | Zero observed |
| Obvious loop jumps among accepted plans | Zero observed |
| Human-approved taste among delivered covers | ≥ 95% target |
| Paid model usage | Zero |

Keep reporting the percentage sent to review. Rejecting half the covers and accepting the clean half would not meet the delivery goal.

**One final caution:** the frozen 20 covers are now a useful regression suite, but you've inspected their individual failures and are designing changes around them. They are no longer a completely independent estimate of future quality.

Keep them frozen, never train on them, and reserve as many additional unseen artist-disjoint covers as possible for a final blind evaluation. Even a perfect 20/20 result cannot establish 95% population reliability with high confidence.

---

**My recommendation in one sentence:** Train a fresh rank-32 adapter for four epochs on roughly 72 carefully corrected and rebalanced examples, save epochs 2–4, and deploy the best rendered checkpoint behind a two-candidate validator with one conditional repair.

That is the approach I'd trust most with your one remaining training run. The model already understands the creative task surprisingly well. The biggest remaining opportunity is making its output dependable.
