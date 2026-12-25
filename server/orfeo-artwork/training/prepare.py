"""Build private review and holdout manifests. No examples are accepted automatically."""
import base64
import io
import json
import sys
from pathlib import Path
from PIL import Image


def prepare(root):
    rows = []
    for line in (root / "source.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        raw = base64.b64decode(row.pop("image"), validate=True)
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            if min(image.size) < 224:
                continue
            small = image.convert("L").resize((9, 8))
            pixels = list(small.get_flattened_data())
            row["hash"] = sum(1 << k for k in range(72)
                              if k % 9 and pixels[k] > pixels[k - 1])
            # Remove metadata and keep the original composition.
            out = image.convert("RGB")
            out.thumbnail((768, 768), Image.Resampling.LANCZOS)
            row["file"] = f"{row['id']}.jpg"
            out.save(root / row["file"], quality=94)
        rows.append(row)

    def overlaps(a, b):
        return (a['artist'].split('/')[0].strip().casefold() ==
                b['artist'].split('/')[0].strip().casefold()
                or (a['hash'] ^ b['hash']).bit_count() <= 6)

    # Freeze the original evaluation IDs across subsequent library imports.
    frozen = root / "holdout_ids.json"
    if frozen.exists():
        ids = json.loads(frozen.read_text())
        test = [r for r in rows if r["id"] in ids]
        assert len(test) == len(ids)
    else:
        candidates = [r for r in rows if r['plan']]
        test = []
        for row in rows:
            if not any(overlaps(row, r) for r in candidates + test):
                test.append(row)
                if len(test) == 20:
                    break
        if len(test) < 12:
            raise ValueError("Not enough independent album covers for evaluation")
        frozen.write_text(json.dumps([r["id"] for r in test]))

    pool = []
    for row in rows:
        if not any(overlaps(row, r) for r in test + pool):
            pool.append(row)
    for name, group in [('holdout', test), ('review', pool)]:
        with (root / f"{name}.jsonl").open("w", encoding="utf-8") as f:
            for row in group:
                data = {k: row[k] for k in ("id", "artist", "album", "file")}
                if name == "review" and row["plan"]:
                    data["candidate"] = {k:v for k,v in row["plan"].items()
                                         if k in ("concept","why","idea","seconds","keep","layers")}
                print(json.dumps(data, ensure_ascii=False), file=f)
        print(name, len(group))
    print("published candidates for review", sum(bool(r["plan"]) for r in pool))
    print("excluded for size or overlap", sum(1 for _ in (root / "source.jsonl").open()) - len(test) - len(pool))


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
