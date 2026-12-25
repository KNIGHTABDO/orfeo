"""Compute 3-way holdout metrics (Base vs LoRA vs AGY) and build visual comparison sheets."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import curate_check as cc

ROOT = Path(".recovery/knight-motion")


def load_eval_records(eval_dir: Path, holdout_rows: list[dict]) -> list[dict]:
    records = []
    for r in holdout_rows:
        p = eval_dir / f"id-{r['id']}.json"
        if p.exists():
            rec = json.loads(p.read_text(encoding="utf-8"))
        else:
            rec = {"id": r["id"], "artist": r["artist"], "album": r["album"], "file": r["file"], "plan": None, "missing": True}
        records.append(rec)
    return records


def pairwise_jaccard(looks: list[list[str]]) -> float:
    sets = [set(l) for l in looks if l]
    if len(sets) < 2:
        return 0.0
    total = 0.0
    count = 0
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            u = len(sets[i] | sets[j])
            total += (len(sets[i] & sets[j]) / u) if u else 0.0
            count += 1
    return total / max(1, count)


def run_eval_render(name: str, records: list[dict], holdout_by_id: dict[int, dict], out_base: Path, allow_strip_external: bool) -> dict[int, dict]:
    tasks = []
    for rec in records:
        rid = rec["id"]
        hr = holdout_by_id[rid]
        if rec.get("plan") is None:
            continue
        tasks.append({
            "id": rid,
            "albumId": str(rid),
            "coverPath": str((ROOT / hr["file"]).resolve()),
            "plan": rec["plan"],
            "outDir": str((out_base / name / str(rid)).resolve()),
        })
    if not tasks:
        return {}
    tpath = out_base / name / "tasks.json"
    opath = out_base / name / "render_results.json"
    tpath.parent.mkdir(parents=True, exist_ok=True)
    tpath.write_text(json.dumps(tasks), encoding="utf-8")
    cmd = ["node", "server/orfeo-artwork/training/eval_render.mjs", "--batch", str(tpath), "--out", str(opath), "--size", "540"]
    if allow_strip_external:
        cmd.append("--allow-strip-external")
    subprocess.check_call(cmd)
    data = json.loads(opath.read_text(encoding="utf-8"))
    return {x["id"]: x for x in data["results"]}


def summarize_set(name: str, records: list[dict], render_map: dict[int, dict], holdout_by_id: dict[int, dict], out_base: Path) -> tuple[dict[str, Any], dict[int, dict]]:
    n = len(records)
    strict_json = sum(1 for r in records if r.get("strict_json"))
    has_plan = sum(1 for r in records if r.get("plan") is not None)
    valid_plan = 0
    render_ok = 0
    has_code = 0
    has_ext = 0
    stripped_ext = 0
    keep_used = 0
    layer_counts = []
    code_chars = []
    heroes = []
    looks = []
    exact_loops = []
    seam_ratios = []
    alive16s = []
    drifts = []
    keep_l1s = []
    ms_list = []
    tall_bars = 0
    tall_seams = 0
    per_id: dict[int, dict] = {}

    for rec in records:
        rid = rec["id"]
        rr = render_map.get(rid)
        hr = holdout_by_id[rid]
        if not rr:
            per_id[rid] = {"renderOk": False, "error": rec.get("json_error") or "no plan"}
            continue
        if rr.get("validPlan"):
            valid_plan += 1
            layer_counts.append(rr["layerCount"])
            if rr.get("hasCode"):
                has_code += 1
                code_chars.append(rr["codeChars"])
            if rr.get("hasVideoOrPlate"):
                has_ext += 1
            if rr.get("strippedExternalLayers"):
                stripped_ext += 1
            if rr.get("keepCount", 0) > 0:
                keep_used += 1
            if rr.get("hero"):
                heroes.append(rr["hero"])
            if rr.get("look"):
                looks.append(rr["look"])
        keep_masks = (rec.get("plan") or {}).get("keep", [])
        m = cc.compute_frame_metrics(rr, ROOT / hr["file"], out_base / name / str(rid), keep_masks)
        per_id[rid] = {**rr, "metrics": m}
        if m.get("renderOk"):
            render_ok += 1
            exact_loops.append(m["exactLoopDiff"])
            seam_ratios.append(m["seamRatio"])
            alive16s.append(m["alivePct16"])
            drifts.append(m["driftMean"])
            if m["keepL1"] is not None:
                keep_l1s.append(m["keepL1"])
            if m.get("sqMsPerFrame") is not None:
                ms_list.append(m["sqMsPerFrame"])
            if m["tallBlackBar"]:
                tall_bars += 1
            if m["tallHardSeam"]:
                tall_seams += 1

    def avg(xs): return round(sum(xs) / len(xs), 3) if xs else None
    def mx(xs): return round(max(xs), 3) if xs else None

    summary = {
        "name": name,
        "total": n,
        "strictJsonRate": round(strict_json / max(1, n), 3),
        "extractedJsonRate": round(has_plan / max(1, n), 3),
        "validPlanRate": round(valid_plan / max(1, n), 3),
        "renderOkRate": round(render_ok / max(1, n), 3),
        "strictJsonCount": strict_json,
        "extractedJsonCount": has_plan,
        "validPlanCount": valid_plan,
        "renderOkCount": render_ok,
        "hasCodeCount": has_code,
        "hasExternalLayerCount": has_ext,
        "strippedExternalCount": stripped_ext,
        "keepUsedCount": keep_used,
        "avgLayers": avg(layer_counts),
        "avgCodeChars": avg(code_chars),
        "uniqueHeroes": len(set(heroes)),
        "pairwiseLookJaccard": round(pairwise_jaccard(looks), 3),
        "meanExactLoopDiff": avg(exact_loops),
        "maxExactLoopDiff": mx(exact_loops),
        "meanSeamRatio": avg(seam_ratios),
        "maxSeamRatio": mx(seam_ratios),
        "meanAlivePct16": avg(alive16s),
        "aliveGt1Count": sum(1 for a in alive16s if a >= 1.0),
        "meanDrift": avg(drifts),
        "maxDrift": mx(drifts),
        "meanKeepL1": avg(keep_l1s),
        "tallBlackBarCount": tall_bars,
        "tallHardSeamCount": tall_seams,
        "meanSqMsPerFrame": avg(ms_list),
    }
    return summary, per_id


def make_comparison_sheets(
    holdout_rows: list[dict],
    sets_per_id: dict[str, dict[int, dict]],
    out_base: Path,
    sheet_dir: Path,
    ids: list[int] | None = None,
    per_sheet: int = 5,
) -> list[Path]:
    sheet_dir.mkdir(parents=True, exist_ok=True)
    chosen = [r for r in holdout_rows if ids is None or r["id"] in ids]
    sq = 190
    tw = 142
    pad = 8
    head = 26
    names = ["base", "lora", "agy"]
    # Columns: Original | Base sq | Base tall | LoRA sq | LoRA tall | AGY sq | AGY tall
    xs = [pad]
    w_cols = [sq]
    for _ in names:
        xs.append(xs[-1] + w_cols[-1] + pad)
        w_cols.append(sq)
        xs.append(xs[-1] + w_cols[-1] + 4)
        w_cols.append(tw)
    sheet_w = xs[-1] + w_cols[-1] + pad
    paths = []

    for s_idx in range(0, len(chosen), per_sheet):
        chunk = chosen[s_idx : s_idx + per_sheet]
        sheet_h = pad + 20 + len(chunk) * (sq + head + pad)
        canvas = Image.new("RGB", (sheet_w, sheet_h), (20, 20, 22))
        draw = ImageDraw.Draw(canvas)
        hdrs = ["ORIGINAL", "BASE (sq)", "BASE (tall)", "LORA (sq)", "LORA (tall)", "AGY (sq)", "AGY (tall)"]
        for x, htxt in zip(xs, hdrs):
            draw.text((x, pad), htxt, fill=(195, 195, 200))
        for r_i, row in enumerate(chunk):
            rid = row["id"]
            y0 = pad + 20 + r_i * (sq + head + pad)
            bits = []
            for nm in names:
                info = sets_per_id.get(nm, {}).get(rid, {})
                m = info.get("metrics") or {}
                if m.get("renderOk"):
                    bits.append(f"{nm}:ok(a={m['alivePct16']}%,d={m['driftMean']},l={m['exactLoopDiff']})")
                else:
                    bits.append(f"{nm}:FAIL")
            draw.text((pad, y0 + 5), f"#{rid} {row['artist']} — {row['album'][:26]}  |  " + "  ".join(bits), fill=(235, 235, 235))
            yt = y0 + head
            with Image.open(ROOT / row["file"]) as im:
                im = im.convert("RGB")
                im.thumbnail((sq, sq), Image.Resampling.LANCZOS)
                canvas.paste(im, (xs[0], yt))
            for idx_n, nm in enumerate(names):
                ci = 1 + idx_n * 2
                od = out_base / nm / str(rid)
                p_sq = od / "sq_06.jpg"
                p_tl = od / "tall_01.jpg"
                if p_sq.exists():
                    with Image.open(p_sq) as im:
                        canvas.paste(im.convert("RGB").resize((sq, sq), Image.Resampling.LANCZOS), (xs[ci], yt))
                else:
                    draw.rectangle([xs[ci], yt, xs[ci] + sq, yt + sq], outline=(110, 45, 45), fill=(35, 24, 24))
                    draw.text((xs[ci] + 10, yt + 84), "NO RENDER", fill=(210, 120, 120))
                if p_tl.exists():
                    with Image.open(p_tl) as im:
                        canvas.paste(im.convert("RGB").resize((tw, sq), Image.Resampling.LANCZOS), (xs[ci + 1], yt))
                else:
                    draw.rectangle([xs[ci + 1], yt, xs[ci + 1] + tw, yt + sq], outline=(90, 45, 45), fill=(35, 24, 24))
        sp = sheet_dir / f"holdout_compare_{s_idx // per_sheet + 1}.png"
        canvas.save(sp)
        paths.append(sp)
    return paths


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-dir", default=str(ROOT / "eval" / "base-holdout"))
    ap.add_argument("--lora-dir", default=str(ROOT / "eval" / "lora-holdout"))
    ap.add_argument("--agy-dir", default=str(ROOT / "eval" / "agy-holdout"))
    ap.add_argument("--out", default=str(ROOT / "previews" / "holdout_eval"))
    ap.add_argument("--ids", default=None, help="Comma-separated holdout IDs for sheets")
    ap.add_argument("--sheets", default=str(ROOT / "previews" / "holdout_compare"), help="Folder for comparison sheets")
    args = ap.parse_args()

    holdout_rows = [json.loads(l) for l in (ROOT / "holdout.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    holdout_by_id = {r["id"]: r for r in holdout_rows}
    out_base = Path(args.out)
    out_base.mkdir(parents=True, exist_ok=True)

    summaries = {}
    sets_per_id = {}
    for name, dpath, allow_strip in (
        ("base", Path(args.base_dir), False),
        ("lora", Path(args.lora_dir), False),
        ("agy", Path(args.agy_dir), True),
    ):
        if not dpath.exists():
            continue
        recs = load_eval_records(dpath, holdout_rows)
        rmap = run_eval_render(name, recs, holdout_by_id, out_base, allow_strip_external=allow_strip)
        summ, per_id = summarize_set(name, recs, rmap, holdout_by_id, out_base)
        summaries[name] = summ
        sets_per_id[name] = per_id
        print(f"SUMMARY {name}:", json.dumps(summ))

    (out_base / "comparison_summary.json").write_text(json.dumps(summaries, indent=2), encoding="utf-8")
    (out_base / "comparison_per_id.json").write_text(json.dumps(sets_per_id, indent=2), encoding="utf-8")
    id_list = [int(x) for x in args.ids.split(",")] if args.ids else [19, 26, 27, 29, 34, 35, 36, 37, 40, 41]
    sheets = make_comparison_sheets(holdout_rows, sets_per_id, out_base, Path(args.sheets), ids=id_list)
    print("SHEETS:", [str(p) for p in sheets])


if __name__ == "__main__":
    main()
