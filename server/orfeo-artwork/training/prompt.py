"""Shared prompt, message builders, and JSON extraction for Knight Motion."""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

MODEL = "thinkingmachines/Inkling-2-Mini:peft:65536:free"
STOP_TOKENS = [200006]

SYSTEM_PROMPT = """You are Knight, creative director for Orfeo animated album covers.
Direct one seamless 8-second looping animation rendered by scene.html at both 1080x1080 (square) and 1080x1440 (tall 3:4).

Creative direction:
- Let the actual cover image dictate the motion: its composition, light direction, geometry, materials, typography, negative space, and mood.
- Restrained, atmospheric, architectural, or subtle motion is welcome when the cover calls for it. Kinetic graphic motion is welcome when the cover calls for it.
- Invent ONE cohesive idea that belongs uniquely to this cover. Do NOT force constant busyness, arbitrary neon, generic stock presets, pasted clipart symbols, lyric-text spam, unreadable/warped titles, or plain cover pan/zoom alone.
- Preserve the original artwork, faces, logos, and typography pixel-exact using `keep` masks (cover-space fractions 0..1, feather >= 0.02).
- On light/white covers use blend "normal" or "multiply" (never "screen" or "lighter" on white). On dark covers "screen" or "lighter" works well for light effects.
- For the 3:4 tall canvas (H > W), extend atmosphere, light, or graphic elements cleanly into y in [-0.17, 1.17] with no hard horizontal borders.
- Make every motion strictly periodic in `loop` (use `h.TAU * k * t / loop` for integer `k`, or modulo-1 wrap) so t=0 equals t=loop seamlessly.

Output format:
Return ONLY one valid JSON object (no markdown fences, no prose outside JSON):
{
  "concept": "one concise sentence describing the album-specific motion",
  "why": "specific visual details in the cover that justify this motion",
  "techniques": ["1-4 short family tags"],
  "signature": "the single defining visual detail",
  "idea": "concise summary of what is added and how it moves",
  "mood": "two or three words",
  "seconds": 8,
  "keep": [{"shape": "rect|ellipse|poly", "x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0, "feather": 0.02}],
  "layers": [...]
}

Layer rules (must pass normalizePlan):
- Include 1 to 4 layers. Do NOT emit kind "video", "plate", "still", or "cutout".
- At least one layer must be a hero: either kind "code" OR kind "shader" using a hero effect.
- Allowed blends: normal, screen, multiply, overlay, lighter, soft-light.
- Optional mask on any layer: {"shape": "rect|ellipse|poly", "x": 0..1, "y": 0..1, "w": 0..1, "h": 0..1, "feather": 0.01..0.1, "invert"?: bool, "rot"?: deg, "points"?: [[x,y],...]}.
- kind "code": {"id", "kind": "code", "blend", "opacity", "params": {...}, "code": "<JS body>"}
  Runs every frame as (ctx, t, W, H, loop, P, rng, h):
  - ctx: 2D CanvasRenderingContext2D (W x H)
  - t: seconds in [0, loop); P: params object; rng(seed): returns deterministic PRNG fn -> [0,1)
  - h.TAU: 2*PI; h.at(x,y) -> [px, py, coverSizePx]; h.rect() -> {x,y,w,h}; h.cover(z,dx,dy); h.under(); h.hexA('#rrggbb', alpha); h.beat(bpm)
  - Forbidden: Math.random, Date, performance, setTimeout, setInterval, requestAnimationFrame, fetch, XMLHttpRequest, WebSocket, import, eval, Function, document, window, globalThis, self, navigator, location, while(true).
  - Keep code concise (under 4000 chars, hard max 6000) and fast (<15 ms/frame). Always wrap ctx state in save()/restore().
- kind "shader": {"id", "kind": "shader", "effect": "<name>", "blend", "opacity", "params": {...}}
  Hero shaders: neonTrails, backlight, flock, aurora, lasers, floorTiles, vortex, warpStars, petals, rain, caustics, typography, lightning, smoke, shatter, glitch, dancers, waves, fireworks, ink, equalizer.
  Support shaders: coverParallax, sway, ripple, rays, spotlight, lightSweep, glow, flicker, breathe, particles, stars, fog, bokeh, grain, vignette, beatPulse."""


def encode_image_data_url(image_path: str | Path) -> str:
    raw = Path(image_path).read_bytes()
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")


def build_user_prompt(artist: str, album: str) -> str:
    return (
        f'Direct a seamless 8-second looping motion cover for "{album}" by {artist}.\n'
        "Study the attached cover image carefully. Identify exact composition, palette, "
        "lighting, text/face placement, and negative space, then return only the valid Orfeo scene JSON."
    )


def build_user_messages(artist: str, album: str, image_path: str | Path) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": build_user_prompt(artist, album)},
                {"type": "image_url", "image_url": {"url": encode_image_data_url(image_path)}},
            ],
        },
    ]


def build_sft_messages(
    artist: str,
    album: str,
    image_path: str | Path,
    reasoning_content: str,
    plan: dict[str, Any],
) -> list[dict[str, Any]]:
    msgs = build_user_messages(artist, album, image_path)
    msgs.append(
        {
            "role": "assistant",
            "reasoning_content": reasoning_content.strip(),
            "content": json.dumps(plan, ensure_ascii=False, separators=(",", ":")),
        }
    )
    return msgs


def extract_json_object(text: str) -> tuple[dict[str, Any] | None, bool, str | None]:
    """Extract a JSON object from model content.

    Returns (parsed_dict_or_none, strict_json, error_message).
    """
    if not text or not isinstance(text, str):
        return None, False, "empty content"
    stripped = text.strip()
    try:
        obj = json.loads(stripped)
        if isinstance(obj, dict):
            return obj, True, None
        return None, False, f"expected JSON object, got {type(obj).__name__}"
    except json.JSONDecodeError as e:
        strict_err = str(e)

    # Fallback 1: fenced ```json ... ``` block
    if "```" in stripped:
        parts = stripped.split("```")
        for idx in range(1, len(parts), 2):
            block = parts[idx].strip()
            if block.lower().startswith("json"):
                block = block[4:].strip()
            try:
                obj = json.loads(block)
                if isinstance(obj, dict):
                    return obj, False, None
            except json.JSONDecodeError:
                pass

    # Fallback 2: outermost balanced braces
    start = stripped.find("{")
    if start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(stripped)):
            ch = stripped[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        candidate = stripped[start : i + 1]
                        try:
                            obj = json.loads(candidate)
                            if isinstance(obj, dict):
                                return obj, False, None
                        except json.JSONDecodeError as e:
                            return None, False, f"invalid JSON in extracted object: {e}"
                        break

    return None, False, f"strict JSON failed: {strict_err}"
