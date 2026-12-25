"""Knight motion plan checker: static preflight on the code, then a dense render of both sizes
(every 1/30 s, square and tall) to catch loop jumps, internal cuts and state leaks.

Usage (from the repo root):
  python server/orfeo-artwork/training/knight_check.py --batch v2/batch_01.json [more]   hand-made examples
  python server/orfeo-artwork/training/knight_check.py --eval eval/lora-holdout-run2      model outputs
  add --tag NAME to name the output folder, --no-render for preflight only.
Generated code only ever runs inside the isolated offline Chromium of eval_render.mjs.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from curate_check import mask_bool_grid  # noqa: E402

ROOT = Path(".recovery/knight-motion")
PARAMS = {"ctx", "t", "W", "H", "loop", "P", "rng", "h"}
PIXEL_APIS = ("getImageData", "putImageData", "createImageData", "getContext", "toDataURL", "toBlob")
UNSAFE_SHADERS = {"glitch"}  # reseeds by the unwrapped beat number, so it never loops

# ---------------------------------------------------------------- static preflight

def _strip_js(code: str) -> str:
    """Blank out comments and string literals (keeping length) so the scans only see code."""
    out, i, n = [], 0, len(code)
    while i < n:
        c = code[i]
        if code.startswith("//", i):
            j = code.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i)); i = j
        elif code.startswith("/*", i):
            j = code.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", code[i:j])); i = j
        elif c in "'\"`":
            j = i + 1
            while j < n and code[j] != c:
                j += 2 if code[j] == "\\" else 1
            out.append(c + " " * (min(j, n) - i - 1) + (c if j < n else "")); i = j + 1
        else:
            out.append(c); i += 1
    return "".join(out)


def _decl_names(src: str) -> list[tuple[int, str]]:
    """(depth, name) for every const/let/var binding, with destructuring and comma lists."""
    found = []
    depth_at = np.cumsum([1 if ch == "{" else -1 if ch == "}" else 0 for ch in src]) if src else []
    for m in re.finditer(r"\b(const|let|var)\s+", src):
        depth = int(depth_at[m.start()]) if len(depth_at) else 0
        if re.search(r"\bfor\s*\(\s*$", src[max(0, m.start() - 12):m.start()]):
            depth += 1                                          # for (let i ...) is its own scope
        # Take the declaration up to the statement end at this nesting level.
        j, level, buf = m.end(), 0, []
        while j < len(src):
            ch = src[j]
            if ch in "([{":
                level += 1
            elif ch in ")]}":
                if level == 0:
                    break
                level -= 1
            elif ch == ";" and level == 0:
                break
            buf.append(ch); j += 1
        decl = "".join(buf)
        # Split top-level commas into declarators; each binding is the part before '=' (or 'of'/'in').
        parts, level, cur = [], 0, []
        for ch in decl:
            if ch in "([{":
                level += 1
            elif ch in ")]}":
                level -= 1
            if ch == "," and level == 0:
                parts.append("".join(cur)); cur = []
            else:
                cur.append(ch)
        parts.append("".join(cur))
        for part in parts:
            target = re.split(r"(?<![=!<>])=(?!=)|\bof\b|\bin\b", part, maxsplit=1)[0].strip()
            if target.startswith(("[", "{")):
                inner = re.sub(r"=[^,\]}]*", "", target)               # drop defaults
                inner = re.sub(r"\b\w+\s*:", "", inner)                 # {a: b} binds b
                names = re.findall(r"[A-Za-z_$][\w$]*", inner)
            else:
                names = re.findall(r"^[A-Za-z_$][\w$]*", target)
            found += [(depth, nm) for nm in names]
    return found


def _ratio_ok(x: float) -> bool:
    return abs(x - round(x)) < 1e-6


def preflight(plan: dict) -> tuple[list[str], list[str]]:
    """Errors reject the plan before rendering; warnings are hints for the repair prompt."""
    errors, warnings = [], []
    layers = plan.get("layers") if isinstance(plan, dict) else None
    if not isinstance(layers, list) or not layers:
        return ["no layers"], []
    loop = float(plan.get("seconds") or 8)
    for l in layers:
        lid = l.get("id", "?")
        if l.get("kind") == "shader" and l.get("effect") in UNSAFE_SHADERS:
            errors.append(f"{lid}: shader '{l.get('effect')}' does not loop")
        if l.get("kind") != "code":
            continue
        src = _strip_js(str(l.get("code") or ""))
        for api in PIXEL_APIS:
            if re.search(rf"\.{api}\s*\(", src):
                errors.append(f"{lid}: uses {api} (pixel buffers are not available; draw with ctx.drawImage)")
        decls = _decl_names(src)
        for d, nm in decls:
            if nm in PARAMS and d == 0:
                errors.append(f"{lid}: redeclares the argument '{nm}'")
            elif nm in PARAMS:
                warnings.append(f"{lid}: shadows the argument '{nm}' in a block")
        top = [nm for d, nm in decls if d == 0]
        dups = sorted({nm for nm in top if top.count(nm) > 1})
        if dups:
            errors.append(f"{lid}: declares {', '.join(dups)} twice")
        # Time arithmetic that cannot return to its start inside one loop.
        for m in re.finditer(r"(?<![\w.])p\s*\*\s*(\d*\.\d+)|(?<![\w.])(\d*\.\d+)\s*\*\s*p(?![\w$])", src):
            k = float(m.group(1) or m.group(2))
            if not _ratio_ok(k):
                warnings.append(f"{lid}: phase p*{k:g} is not a whole number of cycles")
        for m in re.finditer(r"(?<![\w.])u\s*\*\s*(\d*\.\d+)|(?<![\w.])(\d*\.\d+)\s*\*\s*u(?![\w$])", src):
            k = float(m.group(1) or m.group(2))
            if not _ratio_ok(k):
                warnings.append(f"{lid}: u*{k:g} travels a fractional distance per loop")
        for m in re.finditer(r"h\.beat\(\s*(\d+(?:\.\d+)?)\s*\)", src):
            if not _ratio_ok(float(m.group(1)) * loop / 60):
                warnings.append(f"{lid}: h.beat({m.group(1)}) does not fit a whole number of beats in {loop:g}s")
    return errors, warnings

# ---------------------------------------------------------------- dense metrics

def _load(out_dir: Path, info: dict) -> tuple[np.ndarray, np.ndarray]:
    gw, gh = info["gw"], info["gh"]
    f = np.frombuffer((out_dir / info["file"]).read_bytes(), np.uint8).astype(np.float32).reshape(-1, gh, gw)
    still = np.frombuffer((out_dir / info["still"]).read_bytes(), np.uint8).astype(np.float32).reshape(gh, gw)
    return f, still


def _tiles(a: np.ndarray, s: int = 16) -> np.ndarray:
    """Mean over s*s tiles of the last two axes."""
    h, w = a.shape[-2] // s * s, a.shape[-1] // s * s
    a = a[..., :h, :w]
    return a.reshape(*a.shape[:-2], h // s, s, w // s, s).mean(axis=(-3, -1))


def _jumps(seq: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per step k (frame k -> k+1, cyclic, last = wrap): how far that step stands out from the
    steps around it, for the whole frame and for the worst 16 px tile."""
    nxt = np.roll(seq, -1, axis=0)
    diff = np.abs(nxt - seq)
    g = diff.mean(axis=(1, 2))
    t = _tiles(diff)                                        # (n, ty, tx)
    n = len(seq)
    gs, ts = np.zeros(n), np.zeros(n)
    for k in range(n):
        nb = [(k + o) % n for o in (-3, -2, -1, 1, 2, 3)]
        gs[k] = g[k] / max(float(np.median(g[nb])), 0.35)
        ref = np.maximum(np.median(t[nb], axis=0), 1.5)
        score = np.where(t[k] > 8.0, t[k] / ref, 0.0)       # ignore tiles that barely change
        ts[k] = float(score.max())
    return gs, ts


def aspect_metrics(out_dir: Path, info: dict) -> dict:
    f, still = _load(out_dir, info)
    n = info["perLoop"]
    seq, f_loop, f_again = f[:n], f[n], f[n + 1]
    gs, ts = _jumps(seq)
    internal = [(k, ts[k]) for k in range(n - 1) if ts[k] > 4.0 or gs[k] > 4.0]
    rng = seq.max(axis=0) - seq.min(axis=0)
    return {
        "exactLoop": round(float(np.abs(f_loop - seq[0]).mean()), 3),
        "stateLeak": round(float(np.abs(f_again - seq[0]).mean()), 3),
        "seamGlobal": round(float(gs[n - 1]), 2),
        "seamTile": round(float(ts[n - 1]), 2),
        "cuts": [[round((k + 1) / 30, 2), round(float(max(ts[k], gs[k])), 1)] for k, _ in
                 sorted(internal, key=lambda x: -x[1])[:5]],
        "alive16": round(float((rng > 16).mean() * 100), 2),
        "drift": round(float(np.abs(seq - still).mean()), 2),
        "msPerFrame": info.get("msPerFrame"),
        "_seq": seq, "_still": still,
    }


def tall_border(seq: np.ndarray, still: np.ndarray) -> float:
    """Largest new horizontal edge (row-mean step) that the animation adds to the bare tall frame."""
    base = np.abs(np.diff(still.mean(axis=1)))
    worst = 0.0
    for fr in seq[:: max(1, len(seq) // 16)]:
        worst = max(worst, float((np.abs(np.diff(fr.mean(axis=1))) - base).max()))
    return round(worst, 2)


def dense_metrics(rec: dict, out_dir: Path, keep: list[dict]) -> dict:
    sq = aspect_metrics(out_dir, rec["denseSquare"])
    tl = aspect_metrics(out_dir, rec["denseTall"])
    # Speed comes from the normal GPU pass; the dense pass reads pixels back and runs on the CPU.
    sq["msPerFrame"], tl["msPerFrame"] = rec["square"]["msPerFrame"], rec["tall"]["msPerFrame"]
    k = mask_bool_grid(keep, sq["_seq"].shape[2], sq["_seq"].shape[1])
    keep_l1 = round(float(np.abs(sq["_seq"][:, k] - sq["_still"][k]).mean()), 2) if k.any() else None
    border = tall_border(tl["_seq"], tl["_still"])
    for m in (sq, tl):
        m.pop("_seq"); m.pop("_still")
    return {"square": sq, "tall": tl, "keepL1": keep_l1, "tallBorder": border}

# ---------------------------------------------------------------- verdict

LIMITS = {"exactLoop": 1.0, "stateLeak": 1.0, "seamTile": 4.0, "seamGlobal": 3.0, "cut": 6.0,
          "faint": 3.0, "busy": 70.0, "drift": 30.0, "keep": 4.0, "border": 20.0, "slow": 60.0}


def verdict(pre_err: list[str], pre_warn: list[str], rec: dict, dm: dict | None) -> tuple[list[str], list[str]]:
    """(reject reasons, warnings). A plan ships only with no reject reasons."""
    rej, warn = list(pre_err), list(pre_warn)
    if not rec.get("validPlan"):
        return rej + [f"invalid_plan:{str(rec.get('planError'))[:160]}"], warn
    if not rec.get("renderOk") or dm is None:
        errs = []
        for key in ("square", "tall", "denseSquare", "denseTall"):
            v = rec.get(key) or {}
            errs += v.get("compileErrors", []) + v.get("runtimeErrors", [])
        return rej + [f"render_fail:{(errs or [rec.get('renderError')])[0]}"[:200]], warn
    for name in ("square", "tall"):
        m = dm[name]
        if m["exactLoop"] > LIMITS["exactLoop"]:
            rej.append(f"{name}:loop={m['exactLoop']}")
        if m["stateLeak"] > LIMITS["stateLeak"]:
            rej.append(f"{name}:state_leak={m['stateLeak']}")
        if m["seamTile"] > LIMITS["seamTile"] or m["seamGlobal"] > LIMITS["seamGlobal"]:
            rej.append(f"{name}:seam tile={m['seamTile']} global={m['seamGlobal']}")
        big = [c for c in m["cuts"] if c[1] > LIMITS["cut"]]
        if big:
            warn.append(f"{name}:cuts at " + ",".join(f"{c[0]}s(x{c[1]})" for c in big))
        if (m["msPerFrame"] or 0) > LIMITS["slow"]:
            warn.append(f"{name}:slow={m['msPerFrame']}ms")
    a = dm["square"]["alive16"]
    if a < LIMITS["faint"]:
        rej.append(f"faint={a}%")
    elif a > LIMITS["busy"]:
        warn.append(f"busy={a}%")
    if dm["square"]["drift"] > LIMITS["drift"]:
        warn.append(f"drift={dm['square']['drift']}")
    if dm["keepL1"] is not None and dm["keepL1"] > LIMITS["keep"]:
        warn.append(f"keep={dm['keepL1']}")
    if dm["tallBorder"] > LIMITS["border"]:
        warn.append(f"tall_border={dm['tallBorder']}")
    return rej, warn

# ---------------------------------------------------------------- CLI

def _as_plan(p):
    if isinstance(p, dict):
        return p
    if isinstance(p, str):
        try:
            return json.loads(p)
        except json.JSONDecodeError:
            try:
                return ast.literal_eval(p)
            except (ValueError, SyntaxError):
                return None
    return None


def load_items(args) -> list[dict]:
    items = []
    if args.batch:
        eligible = {r["id"]: r for r in json.loads((ROOT / "eligible.json").read_text(encoding="utf-8"))}
        for f in args.batch:
            for ex in json.loads((ROOT / f).read_text(encoding="utf-8")):
                items.append({"id": ex["id"], "file": eligible[ex["id"]]["file"], "plan": ex["plan"]})
    if args.eval:
        for p in sorted((ROOT / args.eval).glob("id-*.json"), key=lambda q: int(q.stem[3:])):
            r = json.loads(p.read_text(encoding="utf-8"))
            items.append({"id": int(r["id"]), "file": r["file"], "plan": _as_plan(r.get("plan"))})
    return items


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", nargs="*")
    ap.add_argument("--eval")
    ap.add_argument("--tag")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--dense", type=int, default=288)
    args = ap.parse_args()
    items = load_items(args)
    tag = args.tag or (Path(args.eval).name if args.eval else "batches")
    out = ROOT / "previews" / "check" / tag
    out.mkdir(parents=True, exist_ok=True)

    pre = {}
    for it in items:
        pre[it["id"]] = preflight(it["plan"]) if isinstance(it["plan"], dict) else (["no plan"], [])
    res = {}
    to_render = [it for it in items if isinstance(it["plan"], dict) and not pre[it["id"]][0]]
    if to_render and not args.no_render:
        tasks = [{"id": it["id"], "albumId": str(it["id"]), "coverPath": str((ROOT / it["file"]).resolve()),
                  "plan": it["plan"], "outDir": str((out / str(it["id"])).resolve())} for it in to_render]
        (out / "tasks.json").write_text(json.dumps(tasks), encoding="utf-8")
        subprocess.check_call(["node", str(HERE / "eval_render.mjs"), "--batch", str(out / "tasks.json"),
                               "--out", str(out / "render.json"), "--size", "540", "--dense", str(args.dense)],
                              stdout=subprocess.DEVNULL)
        res = {r["id"]: r for r in json.loads((out / "render.json").read_text(encoding="utf-8"))["results"]}

    report, passed = [], 0
    for it in items:
        err, warn = pre[it["id"]]
        rec, dm = res.get(it["id"], {}), None
        if rec.get("renderOk") and rec.get("denseSquare"):
            dm = dense_metrics(rec, out / str(it["id"]), (it["plan"] or {}).get("keep", []))
        if args.no_render or err:
            rej = err
        else:
            rej, warn = verdict(err, warn, rec, dm)
        passed += not rej
        line = f"#{it['id']:<4}"
        if dm:
            s, t = dm["square"], dm["tall"]
            line += (f" alive={s['alive16']:5.1f}% loop={s['exactLoop']}/{t['exactLoop']} "
                     f"seam={s['seamTile']}/{t['seamTile']} drift={s['drift']} keep={dm['keepL1']} ")
        line += " | " + ("REJECT " + "; ".join(rej) if rej else "PASS") + (" | warn: " + "; ".join(warn) if warn else "")
        print(line)
        report.append({"id": it["id"], "reject": rej, "warn": warn, "metrics": dm})
    (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"PASSED {passed}/{len(items)}  report: {(out / 'report.json').resolve()}")


if __name__ == "__main__":
    main()
