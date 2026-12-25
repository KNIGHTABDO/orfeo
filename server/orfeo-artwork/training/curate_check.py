"""Validate curated train/dev splits for leakage, render quality, loop seams, and contact sheets."""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(".recovery/knight-motion")


def phash_int(path: Path) -> int:
    with Image.open(path) as img:
        small = img.convert("L").resize((9, 8))
        px = list(small.get_flattened_data())
        return sum(1 << k for k in range(72) if k % 9 and px[k] > px[k - 1])


def primary_artist(name: str) -> str:
    return name.split("/")[0].split(",")[0].split("&")[0].strip().casefold()


def check_split_hygiene(train_rows: list[dict], dev_rows: list[dict]) -> list[str]:
    errors = []
    holdout = [json.loads(l) for l in (ROOT / "holdout.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    h_ids = {r["id"] for r in holdout}
    h_artists = {primary_artist(r["artist"]) for r in holdout}
    h_hashes = {r["id"]: phash_int(ROOT / r["file"]) for r in holdout}

    seen_ids = set()
    seen_artists: dict[str, int] = {}
    for split_name, rows in (("train", train_rows), ("dev", dev_rows)):
        for r in rows:
            rid = r["id"]
            art = primary_artist(r["artist"])
            if rid in h_ids:
                errors.append(f"{split_name} id={rid} overlaps holdout ID")
            if rid in seen_ids:
                errors.append(f"duplicate id={rid} across train/dev")
            seen_ids.add(rid)
            if art in h_artists:
                errors.append(f"{split_name} id={rid} artist '{r['artist']}' overlaps holdout")
            if art in seen_artists:
                errors.append(f"{split_name} id={rid} artist '{r['artist']}' duplicates id={seen_artists[art]}")
            seen_artists[art] = rid
            h = phash_int(ROOT / r["file"])
            for hid, hh in h_hashes.items():
                if (h ^ hh).bit_count() <= 6:
                    errors.append(f"{split_name} id={rid} pHash too close to holdout id={hid}")
            if r["id"] == 105:
                errors.append(f"{split_name} includes excluded Unknown Artist id=105")
    return errors


def load_gray(path: Path, size: tuple[int, int] | None = None) -> np.ndarray:
    with Image.open(path) as img:
        g = img.convert("L")
        if size is not None and g.size != size:
            g = g.resize(size, Image.Resampling.BILINEAR)
        return np.asarray(g, dtype=np.float32)


def mask_bool_grid(masks: list[dict], w: int, h: int) -> np.ndarray:
    if not masks:
        return np.zeros((h, w), dtype=bool)
    mask_img = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask_img)
    for m in masks:
        shape = m.get("shape", "rect")
        x = float(m.get("x", 0)) * w
        y = float(m.get("y", 0)) * h
        mw = float(m.get("w", 1)) * w
        mh = float(m.get("h", 1)) * h
        if shape == "ellipse":
            draw.ellipse([x, y, x + mw, y + mh], fill=255)
        elif shape == "poly" and isinstance(m.get("points"), list) and len(m["points"]) >= 3:
            pts = [(float(px) * w, float(py) * h) for px, py in m["points"]]
            draw.polygon(pts, fill=255)
        else:
            draw.rectangle([x, y, x + mw, y + mh], fill=255)
    return np.asarray(mask_img) > 127


def compute_frame_metrics(rec: dict, cover_path: Path, out_dir: Path, keep_masks: list[dict]) -> dict[str, Any]:
    if not rec.get("renderOk"):
        return {"renderOk": False, "error": rec.get("planError") or rec.get("renderError") or "render failed"}
    sq_saved = rec["square"]["saved"]
    tall_saved = rec["tall"]["saved"]
    sq_paths = [out_dir / s["file"] for s in sq_saved]
    frames = [load_gray(p, (180, 180)) for p in sq_paths]
    cover = load_gray(cover_path, (180, 180))

    # Frames 0..len-2 are [0, 1/30, 0.5, ..., loop-1/30]; last is exact loop
    exact_loop_diff = float(np.mean(np.abs(frames[0] - frames[-1])))
    end_to_start = float(np.mean(np.abs(frames[-2] - frames[0])))
    start_step = float(np.mean(np.abs(frames[1] - frames[0])))
    # Adjacent 0.5s steps (indices 2..len-3)
    steps_05 = [float(np.mean(np.abs(frames[i] - frames[i - 1]))) for i in range(3, len(frames) - 2)]
    p90_step = max(float(np.percentile(steps_05, 90)) if steps_05 else 0.5, 0.5)
    # Use max(start_step*2.5, p90_step/3, 0.5) to avoid penalizing genuine continuous velocity at 1/30s boundary
    denom = max(start_step, p90_step / 6.0, 0.5)
    seam_ratio = float(end_to_start / denom)

    # Temporal range on core loop frames
    stack = np.stack(frames[:-1], axis=0)
    rng = stack.max(axis=0) - stack.min(axis=0)
    alive_pct16 = float(np.mean(rng > 16.0) * 100.0)
    alive_pct32 = float(np.mean(rng > 32.0) * 100.0)
    mean_half_diff = float(np.mean(steps_05)) if steps_05 else 0.0
    max_half_diff = float(np.max(steps_05)) if steps_05 else 0.0

    # Drift from original cover
    drifts = [float(np.mean(np.abs(f - cover))) for f in frames[:-1]]
    drift_mean = float(np.mean(drifts))
    drift_max = float(np.max(drifts))

    # Keep mask fidelity
    kgrid = mask_bool_grid(keep_masks, 180, 180)
    if kgrid.any():
        keep_diffs = [float(np.mean(np.abs(f[kgrid] - cover[kgrid]))) for f in frames[:-1]]
        keep_l1 = float(np.mean(keep_diffs))
        keep_max_l1 = float(np.max(keep_diffs))
    else:
        keep_l1 = None
        keep_max_l1 = None

    # Tall framing health (check top/bottom 10% bands for flat black bars)
    tall_img = load_gray(out_dir / tall_saved[1]["file"], (135, 180))
    band = 18
    def is_black_bar(arr: np.ndarray) -> bool:
        return float(arr.mean()) < 12.0 and float(arr.std()) < 3.0
    tall_black_bar = is_black_bar(tall_img[:band]) or is_black_bar(tall_img[-band:])

    # Hard horizontal seam check at ~1/8 and ~7/8 height in tall
    row_means = tall_img.mean(axis=1)
    row_steps = np.abs(np.diff(row_means))
    med_row = float(np.median(row_steps)) + 1e-6
    seam_idx = [int(round(180 / 8)), int(round(180 * 7 / 8))]
    tall_hard_seam = any(
        any(row_steps[max(0, min(len(row_steps) - 1, idx + d))] > max(18.0, med_row * 6.0) for d in (-1, 0, 1))
        for idx in seam_idx
    )

    return {
        "renderOk": True,
        "exactLoopDiff": round(exact_loop_diff, 3),
        "endToStart": round(end_to_start, 3),
        "startStep": round(start_step, 3),
        "seamRatio": round(seam_ratio, 3),
        "alivePct16": round(alive_pct16, 2),
        "alivePct32": round(alive_pct32, 2),
        "meanHalfDiff": round(mean_half_diff, 2),
        "maxHalfDiff": round(max_half_diff, 2),
        "driftMean": round(drift_mean, 2),
        "driftMax": round(drift_max, 2),
        "keepL1": round(keep_l1, 2) if keep_l1 is not None else None,
        "keepMaxL1": round(keep_max_l1, 2) if keep_max_l1 is not None else None,
        "tallBlackBar": bool(tall_black_bar),
        "tallHardSeam": bool(tall_hard_seam),
        "sqMsPerFrame": rec["square"]["msPerFrame"],
        "tallMsPerFrame": rec["tall"]["msPerFrame"],
    }


def make_contact_sheets(rows: list[dict], out_base: Path, sheet_dir: Path, per_sheet: int = 6) -> list[Path]:
    sheet_dir.mkdir(parents=True, exist_ok=True)
    tw, th = 220, 220
    tall_w = 165
    pad = 8
    header = 24
    cols_x = [pad, pad + (tw + pad), pad + 2 * (tw + pad), pad + 3 * (tw + pad), pad + 4 * (tw + pad)]
    sheet_w = cols_x[-1] + tall_w + pad
    paths = []

    for s_idx in range(0, len(rows), per_sheet):
        chunk = rows[s_idx : s_idx + per_sheet]
        sheet_h = pad + len(chunk) * (th + header + pad)
        canvas = Image.new("RGB", (sheet_w, sheet_h), (24, 24, 26))
        draw = ImageDraw.Draw(canvas)
        for r_i, row in enumerate(chunk):
            y0 = pad + r_i * (th + header + pad)
            label = f"#{row['id']} [{row['split']}] {row['artist']} — {row['album'][:34]} | {row['metrics_short']}"
            draw.text((pad, y0 + 4), label, fill=(230, 230, 230))
            yt = y0 + header
            # Original
            with Image.open(ROOT / row["file"]) as im:
                im = im.convert("RGB")
                im.thumbnail((tw, th), Image.Resampling.LANCZOS)
                canvas.paste(im, (cols_x[0], yt))
            od = out_base / str(row["id"])
            # t=0 (sq_00), t=2.5 (sq_06), t=5.5 (sq_12), tall t=2.5 (tall_01)
            for cx, fn, size in (
                (cols_x[1], "sq_00.jpg", (tw, th)),
                (cols_x[2], "sq_06.jpg", (tw, th)),
                (cols_x[3], "sq_12.jpg", (tw, th)),
                (cols_x[4], "tall_01.jpg", (tall_w, th)),
            ):
                p = od / fn
                if p.exists():
                    with Image.open(p) as im:
                        im = im.convert("RGB").resize(size, Image.Resampling.LANCZOS)
                        canvas.paste(im, (cx, yt))
        sp = sheet_dir / f"curated_sheet_{s_idx // per_sheet + 1}.png"
        canvas.save(sp)
        paths.append(sp)
    return paths


def run_check(train_file: Path, dev_file: Path) -> None:
    train_rows = [json.loads(l) for l in train_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    dev_rows = [json.loads(l) for l in dev_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    for r in train_rows:
        r["split"] = "train"
    for r in dev_rows:
        r["split"] = "dev"

    hygiene_errs = check_split_hygiene(train_rows, dev_rows)
    if hygiene_errs:
        print("HYGIENE_ERRORS:")
        for e in hygiene_errs:
            print("  -", e)
        sys.exit(2)
    print(f"HYGIENE OK: train={len(train_rows)} dev={len(dev_rows)} (0 overlaps with holdout or across splits)")

    all_rows = train_rows + dev_rows
    out_base = ROOT / "previews" / "curated"
    tasks = [
        {
            "id": r["id"],
            "albumId": str(r["id"]),
            "coverPath": str((ROOT / r["file"]).resolve()),
            "plan": r["plan"],
            "outDir": str((out_base / str(r["id"])).resolve()),
        }
        for r in all_rows
    ]
    tpath = out_base / "tasks.json"
    opath = out_base / "render_results.json"
    tpath.parent.mkdir(parents=True, exist_ok=True)
    tpath.write_text(json.dumps(tasks), encoding="utf-8")

    subprocess.check_call([
        "node", "server/orfeo-artwork/training/eval_render.mjs",
        "--batch", str(tpath), "--out", str(opath), "--size", "540",
    ])

    res_data = json.loads(opath.read_text(encoding="utf-8"))
    by_id = {x["id"]: x for x in res_data["results"]}

    failures = []
    sheet_rows = []
    report = []
    for r in all_rows:
        rec = by_id[r["id"]]
        m = compute_frame_metrics(rec, ROOT / r["file"], out_base / str(r["id"]), r["plan"].get("keep", []))
        issues = []
        if not m.get("renderOk"):
            issues.append(f"render_fail:{m.get('error')}")
        else:
            if m["exactLoopDiff"] > 1.5:
                issues.append(f"loop_diff={m['exactLoopDiff']}")
            if m["alivePct16"] < 1.0:
                issues.append(f"too_static={m['alivePct16']}%")
            if m["driftMean"] > 38.0:
                issues.append(f"high_drift={m['driftMean']}")
            if m["keepL1"] is not None and m["keepL1"] > 6.0:
                issues.append(f"keep_l1={m['keepL1']}")
            if m["tallBlackBar"]:
                issues.append("tall_black_bar")
        status = "PASS" if not issues else "WARN:" + ",".join(issues)
        if issues:
            failures.append((r["id"], r["artist"], r["album"], issues))
        print(f"  [{r['split']:5s}] #{r['id']:3d} {r['artist'][:20]:20s} | hero={str(rec.get('hero')):10s} | "
              f"loop={m.get('exactLoopDiff')} seam={m.get('seamRatio')} alive16={m.get('alivePct16')}% "
              f"drift={m.get('driftMean')} keep={m.get('keepL1')} ms={m.get('sqMsPerFrame')} | {status}")
        m_short = f"hero={rec.get('hero')} loop={m.get('exactLoopDiff')} alive={m.get('alivePct16')}% drift={m.get('driftMean')} {status}"
        sheet_rows.append({**r, "metrics": m, "metrics_short": m_short})
        report.append({"id": r["id"], "split": r["split"], "artist": r["artist"], "album": r["album"],
                       "hero": rec.get("hero"), "look": rec.get("look"), "metrics": m, "issues": issues})

    (out_base / "metrics_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    sheets = make_contact_sheets(sheet_rows, out_base, out_base / "sheets", per_sheet=6)
    print(f"SHEETS ({len(sheets)}):", [str(s) for s in sheets])
    print(f"SUMMARY: total={len(all_rows)} passed={len(all_rows) - len(failures)} warnings={len(failures)}")


if __name__ == "__main__":
    run_check(ROOT / "curated_train.jsonl", ROOT / "curated_dev.jsonl")
