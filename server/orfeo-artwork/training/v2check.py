"""Render and measure hand-made v2 training examples, and draw a contact sheet to look at.

Usage: python server/orfeo-artwork/training/v2check.py v2/batch_01.json [more batch files]
Batch file: JSON list of {"id", "reasoning", "plan"}; covers come from eligible.json.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from curate_check import compute_frame_metrics  # noqa: E402

ROOT = Path(".recovery/knight-motion")
OUT = ROOT / "previews" / "v2"


def issues_of(m: dict) -> list[str]:
    if not m.get("renderOk"):
        return [f"render_fail:{str(m.get('error'))[:160]}"]
    out = []
    if m["exactLoopDiff"] > 1.0:
        out.append(f"loop={m['exactLoopDiff']}")
    if m["seamRatio"] > 2.0:
        out.append(f"seam={m['seamRatio']}")
    if m["alivePct16"] < 6.0:
        out.append(f"faint={m['alivePct16']}%")
    if m["alivePct16"] > 70.0:
        out.append(f"busy={m['alivePct16']}%")
    if m["driftMean"] > 30.0:
        out.append(f"drift={m['driftMean']}")
    if m["keepL1"] is not None and m["keepL1"] > 4.0:
        out.append(f"keep={m['keepL1']}")
    if m["tallBlackBar"]:
        out.append("tall_bar")
    if m["tallHardSeam"]:
        out.append("tall_seam")
    if (m.get("sqMsPerFrame") or 0) > 60:
        out.append(f"slow={m['sqMsPerFrame']}ms")
    return out


def sheet(rows: list[dict], path: Path) -> None:
    T, TW, pad, head = 230, 172, 6, 18
    frames = ["sq_00.jpg", "sq_04.jpg", "sq_08.jpg", "sq_12.jpg"]
    width = pad + (T + pad) * 5 + (TW + pad) * 2
    cv = Image.new("RGB", (width, pad + len(rows) * (T + head + pad)), (22, 22, 24))
    d = ImageDraw.Draw(cv)
    for i, r in enumerate(rows):
        y = pad + i * (T + head + pad)
        d.text((pad, y + 2), r["label"], fill=(235, 235, 235) if not r["issues"] else (255, 140, 120))
        y += head
        x = pad
        with Image.open(ROOT / r["file"]) as im:
            cv.paste(im.convert("RGB").resize((T, T)), (x, y))
        x += T + pad
        od = OUT / str(r["id"])
        for f in frames:
            p = od / f
            if p.exists():
                with Image.open(p) as im:
                    cv.paste(im.convert("RGB").resize((T, T)), (x, y))
            x += T + pad
        for f in ("tall_00.jpg", "tall_01.jpg"):
            p = od / f
            if p.exists():
                with Image.open(p) as im:
                    cv.paste(im.convert("RGB").resize((TW, T)), (x, y))
            x += TW + pad
    cv.save(path, quality=88)


def main() -> None:
    eligible = {r["id"]: r for r in json.loads((ROOT / "eligible.json").read_text(encoding="utf-8"))}
    rows = []
    for f in sys.argv[1:]:
        for ex in json.loads((ROOT / f).read_text(encoding="utf-8")):
            rows.append({**eligible[ex["id"]], **ex})
    OUT.mkdir(parents=True, exist_ok=True)
    tasks = [{"id": r["id"], "albumId": str(r["id"]), "coverPath": str((ROOT / r["file"]).resolve()),
              "plan": r["plan"], "outDir": str((OUT / str(r["id"])).resolve())} for r in rows]
    tag = Path(sys.argv[1]).stem if len(sys.argv) == 2 else "multi"
    tpath, opath = OUT / f"{tag}_tasks.json", OUT / f"{tag}_results.json"
    tpath.write_text(json.dumps(tasks), encoding="utf-8")
    subprocess.check_call(["node", str(HERE / "eval_render.mjs"), "--batch", str(tpath), "--out", str(opath), "--size", "540"],
                          stdout=subprocess.DEVNULL)
    res = {x["id"]: x for x in json.loads(opath.read_text(encoding="utf-8"))["results"]}
    report = []
    for r in rows:
        rec = res[r["id"]]
        m = compute_frame_metrics(rec, ROOT / r["file"], OUT / str(r["id"]), r["plan"].get("keep", []))
        r["issues"] = issues_of(m)
        short = (f"alive={m.get('alivePct16')}% loop={m.get('exactLoopDiff')} seam={m.get('seamRatio')} "
                 f"drift={m.get('driftMean')} keep={m.get('keepL1')} ms={m.get('sqMsPerFrame')}")
        r["label"] = f"#{r['id']} {r['artist'][:22]} | hero={rec.get('hero')} | {short} | {'OK' if not r['issues'] else ' '.join(r['issues'])}"
        print(r["label"])
        report.append({"id": r["id"], "hero": rec.get("hero"), "look": rec.get("look"), "metrics": m, "issues": r["issues"]})
    (OUT / f"{tag}_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    for i in range(0, len(rows), 6):
        p = OUT / f"{tag}_sheet{i // 6 + 1}.jpg"
        sheet(rows[i:i + 6], p)
        print("SHEET", p.resolve())


if __name__ == "__main__":
    main()
