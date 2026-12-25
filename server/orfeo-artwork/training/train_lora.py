"""Conservative free Inkling-2-Mini LoRA SFT training on Tinker.

Hard-locked to thinkingmachines/Inkling-2-Mini:peft:65536:free.
Enforces strict <100 GB checkpoint headroom before every save.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import tinker

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import account
import prompt as pr
import remote_pack as rp

ROOT = Path(".recovery/knight-motion")
STORAGE_HARD_CAP_GB = 95.0  # Safety margin below user's 100 GB cap
STORAGE_ABORT_GB = 90.0
BACKOFF_SECS = (10, 30, 90, 240)


def retry_call(fn, label: str):
    last_err = None
    for attempt in range(len(BACKOFF_SECS) + 1):
        try:
            return fn()
        except Exception as e:
            last_err = e
            msg = str(e).lower()
            if attempt < len(BACKOFF_SECS) and any(k in msg for k in ("rate", "quota", "429", "503", "timeout", "temporar", "overload", "connection")):
                wait = BACKOFF_SECS[attempt]
                print(f"  [backoff {wait}s] {label}: {str(e)[:180]}", flush=True)
                time.sleep(wait)
                continue
            raise
    raise last_err


def split_fingerprint(rows: list[dict[str, Any]]) -> str:
    """Hash of everything that goes into packing: prompts, reasoning, plan, image bytes and model.
    Editing an example while keeping its id must never reuse a stale pack."""
    hsh = hashlib.sha256(pr.MODEL.encode())
    for r in rows:
        msgs = pr.build_sft_messages(r["artist"], r["album"], ROOT / r["file"], r["reasoning_content"], r["plan"])
        hsh.update(json.dumps([str(r["id"]), msgs], sort_keys=True, ensure_ascii=False).encode())
    return hsh.hexdigest()


def pack_or_load(jsonl_path: Path, cache_path: Path, batch_size: int = 6) -> list[dict[str, Any]]:
    rows = [json.loads(l) for l in jsonl_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    fp = split_fingerprint(rows)
    fp_path = cache_path.with_suffix(".fingerprint")
    if cache_path.exists() and fp_path.exists() and fp_path.read_text(encoding="utf-8").strip() == fp:
        cached = rp.load_packed_cache(cache_path)
        print(f"Loaded packed cache {cache_path} ({len(cached)} examples, fingerprint match)", flush=True)
        return cached

    packed_all: list[dict[str, Any]] = []
    for i in range(0, len(rows), batch_size):
        chunk = rows[i : i + batch_size]
        items = [
            {
                "id": str(r["id"]),
                "messages": pr.build_sft_messages(
                    r["artist"], r["album"], ROOT / r["file"], r["reasoning_content"], r["plan"]
                ),
            }
            for r in chunk
        ]
        print(f"Packing {jsonl_path.name} [{i}..{i + len(chunk)}/{len(rows)}] on Oracle...", flush=True)
        packed_all.extend(rp.pack_sft(items, timeout=300))

    rp.save_packed_cache(packed_all, cache_path)
    fp_path.write_text(fp, encoding="utf-8")
    return packed_all


def compute_loss_from_output(fb: Any, batch_datums: list[tinker.Datum]) -> tuple[float, dict[str, Any]]:
    metrics = dict(getattr(fb, "metrics", None) or {})
    # Compute exact weighted mean NLL directly from loss_fn_outputs logprobs if present
    outputs = getattr(fb, "loss_fn_outputs", None) or []
    num = 0.0
    den = 0.0
    for out, datum in zip(outputs, batch_datums):
        lp_td = out.get("logprobs") if isinstance(out, dict) else getattr(out, "logprobs", None)
        w_td = datum.loss_fn_inputs.get("weights")
        if lp_td is None or w_td is None:
            continue
        lps = lp_td.data if hasattr(lp_td, "data") else list(lp_td)
        ws = w_td.data
        for lp, w in zip(lps, ws):
            if w > 0:
                num += -float(lp) * float(w)
                den += float(w)
    if den > 0:
        return num / den, metrics
    if "loss:mean" in metrics:
        return float(metrics["loss:mean"]), metrics
    if "loss:sum" in metrics:
        return float(metrics["loss:sum"]) / max(1, len(batch_datums)), metrics
    return float("nan"), metrics


def eval_dev(tc: Any, dev_datums: list[tinker.Datum], batch_size: int = 4) -> tuple[float, dict[str, Any]]:
    losses = []
    weights = []
    last_metrics = {}
    for i in range(0, len(dev_datums), batch_size):
        b = dev_datums[i : i + batch_size]
        fb = retry_call(lambda b=b: tc.forward(b, "cross_entropy").result(), f"dev_forward[{i}]")
        loss, last_metrics = compute_loss_from_output(fb, b)
        losses.append(loss * len(b))
        weights.append(len(b))
    mean_loss = sum(losses) / max(1, sum(weights))
    return mean_loss, last_metrics


def lr_at(step: int, total_steps: int, peak_lr: float, min_lr: float, warmup_steps: int) -> float:
    if step <= warmup_steps:
        return peak_lr * (step / max(1, warmup_steps))
    progress = (step - warmup_steps) / max(1, total_steps - warmup_steps)
    progress = min(1.0, max(0.0, progress))
    return min_lr + 0.5 * (peak_lr - min_lr) * (1.0 + math.cos(math.pi * progress))


def check_storage_ok(service: tinker.ServiceClient, headroom_gb: float = 5.0) -> tuple[float, int]:
    total_bytes, unknown = account.inventory(service)
    total_gb = total_bytes / 1e9
    if unknown > 0:
        print(f"WARNING: {unknown} checkpoints have unknown size; proceeding cautiously (known={total_gb:.3f} GB)", flush=True)
    if total_gb + headroom_gb >= STORAGE_HARD_CAP_GB:
        raise RuntimeError(
            f"Storage cap guard triggered: known={total_gb:.3f} GB + headroom={headroom_gb:.1f} GB >= {STORAGE_HARD_CAP_GB:.1f} GB"
        )
    return total_gb, unknown


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--train", default=str(ROOT / "curated_train.jsonl"))
    ap.add_argument("--dev", default=str(ROOT / "curated_dev.jsonl"))
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--epochs", type=int, default=5)
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--min-lr", type=float, default=1.5e-5)
    ap.add_argument("--warmup-steps", type=int, default=2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--max-length", type=int, default=16384)
    ap.add_argument("--pack-only", action="store_true")
    args = ap.parse_args()

    assert pr.MODEL == "thinkingmachines/Inkling-2-Mini:peft:65536:free", "Only free Inkling-2-Mini allowed!"

    packed_dir = ROOT / "packed"
    train_packed = pack_or_load(Path(args.train), packed_dir / f"{Path(args.train).stem}_packed.jsonl")
    dev_packed = pack_or_load(Path(args.dev), packed_dir / f"{Path(args.dev).stem}_packed.jsonl")

    for name, items in (("train", train_packed), ("dev", dev_packed)):
        tot = [x["num_tokens"] for x in items]
        wt = [x["weighted_tokens"] for x in items]
        print(
            f"TOKEN_STATS {name}: n={len(items)} total=[{min(tot)}, med={statistics.median(tot):.0f}, max={max(tot)}] "
            f"weighted=[{min(wt)}, med={statistics.median(wt):.0f}, max={max(wt)}]",
            flush=True,
        )
        assert max(tot) < 60000 and min(wt) > 0

    train_datums = [rp.datum_from_packed(x["model_input_json"], x["weights"], max_length=args.max_length, reduction="mean") for x in train_packed]
    dev_datums = [rp.datum_from_packed(x["model_input_json"], x["weights"], max_length=args.max_length, reduction="mean") for x in dev_packed]
    if args.pack_only:
        print("PACK_ONLY DONE", flush=True)
        return

    run_dir = ROOT / "runs" / args.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    metrics_path = run_dir / "metrics.jsonl"

    service = tinker.ServiceClient()
    start_gb, _ = check_storage_ok(service, headroom_gb=10.0)
    assert start_gb < STORAGE_ABORT_GB

    used_rank = args.rank
    try:
        tc = service.create_lora_training_client(
            base_model=pr.MODEL,
            rank=used_rank,
            seed=args.seed,
            train_mlp=True,
            train_attn=True,
            train_unembed=True,
        ).result()
    except Exception as e:
        if used_rank != 32 and "rank" in str(e).lower():
            print(f"Rank {used_rank} rejected ({e}); retrying with rank=32", flush=True)
            used_rank = 32
            tc = service.create_lora_training_client(
                base_model=pr.MODEL,
                rank=used_rank,
                seed=args.seed,
                train_mlp=True,
                train_attn=True,
                train_unembed=True,
            ).result()
        else:
            raise

    config_log = {
        "run_id": args.run_id,
        "model": pr.MODEL,
        "rank": used_rank,
        "epochs": args.epochs,
        "batch_size": args.batch_size,
        "lr": args.lr,
        "min_lr": args.min_lr,
        "warmup_steps": args.warmup_steps,
        "seed": args.seed,
        "train_n": len(train_datums),
        "dev_n": len(dev_datums),
        "start_storage_gb": round(start_gb, 3),
    }
    (run_dir / "config.json").write_text(json.dumps(config_log, indent=2), encoding="utf-8")
    print(f"TRAINING_START {json.dumps(config_log)}", flush=True)

    def log_row(obj: dict[str, Any]) -> None:
        with metrics_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(obj) + "\n")

    # Step 0 dev baseline
    t0 = time.time()
    dev0, dev0_metrics = eval_dev(tc, dev_datums)
    print(f"[ep 0 | step 0] dev_loss={dev0:.4f} raw_metrics={dev0_metrics} ({time.time() - t0:.1f}s)", flush=True)
    log_row({"event": "dev_eval", "epoch": 0, "step": 0, "dev_loss": round(dev0, 6), "raw_metrics": dev0_metrics})

    steps_per_epoch = math.ceil(len(train_datums) / args.batch_size)
    total_steps = steps_per_epoch * args.epochs
    global_step = 0
    best_dev = dev0
    best_epoch = 0
    saved_checkpoints: list[dict[str, Any]] = []

    for epoch in range(1, args.epochs + 1):
        idxs = list(range(len(train_datums)))
        random.Random(args.seed + epoch).shuffle(idxs)
        ep_losses = []
        for b_start in range(0, len(idxs), args.batch_size):
            batch_idxs = idxs[b_start : b_start + args.batch_size]
            batch = [train_datums[k] for k in batch_idxs]
            global_step += 1
            cur_lr = lr_at(global_step, total_steps, args.lr, args.min_lr, args.warmup_steps)
            adam = tinker.AdamParams(
                learning_rate=cur_lr,
                beta1=0.9,
                beta2=0.95,
                eps=1e-8,
                weight_decay=0.01,
                grad_clip_norm=1.0,
            )
            st0 = time.time()
            fb = retry_call(lambda batch=batch: tc.forward_backward(batch, "cross_entropy").result(), f"fb_s{global_step}")
            retry_call(lambda adam=adam: tc.optim_step(adam_params=adam).result(), f"opt_s{global_step}")
            tr_loss, raw_m = compute_loss_from_output(fb, batch)
            dt = round(time.time() - st0, 2)
            ep_losses.append(tr_loss)
            print(f"[ep {epoch}/{args.epochs} | step {global_step}/{total_steps}] lr={cur_lr:.2e} train_loss={tr_loss:.4f} ({dt}s)", flush=True)
            log_row({
                "event": "train_step",
                "epoch": epoch,
                "step": global_step,
                "lr": cur_lr,
                "train_loss": round(tr_loss, 6),
                "raw_metrics": raw_m,
                "elapsed_s": dt,
            })

        mean_tr = sum(ep_losses) / max(1, len(ep_losses))
        dt0 = time.time()
        dev_loss, dev_m = eval_dev(tc, dev_datums)
        print(f"=== END EPOCH {epoch}: mean_train={mean_tr:.4f} dev_loss={dev_loss:.4f} ({time.time() - dt0:.1f}s) ===", flush=True)
        log_row({
            "event": "dev_eval",
            "epoch": epoch,
            "step": global_step,
            "mean_train_loss": round(mean_tr, 6),
            "dev_loss": round(dev_loss, 6),
            "raw_metrics": dev_m,
        })

        is_best = dev_loss < best_dev
        if is_best:
            best_dev = dev_loss
            best_epoch = epoch

        # Save the last three epochs: the checkpoint is picked by rendered quality, not dev loss alone.
        save_it = epoch > args.epochs - 3
        if save_it and len(saved_checkpoints) < 3:
            cur_gb, _ = check_storage_ok(service, headroom_gb=5.0)
            name = f"knight-motion-{args.run_id}-ep{epoch}"
            resp = retry_call(lambda name=name: tc.save_weights_for_sampler(name=name).result(), f"save_{name}")
            after_gb, _ = check_storage_ok(service, headroom_gb=0.0)
            ck = {
                "name": name,
                "epoch": epoch,
                "step": global_step,
                "dev_loss": round(dev_loss, 6),
                "path": resp.path,
                "storage_gb_before": round(cur_gb, 3),
                "storage_gb_after": round(after_gb, 3),
            }
            saved_checkpoints.append(ck)
            print(f"SAVED_SAMPLER: {name} path={resp.path} storage={after_gb:.3f} GB", flush=True)
            log_row({"event": "checkpoint_saved", **ck})

    # Choose best saved checkpoint by dev_loss
    selected = min(saved_checkpoints, key=lambda c: c["dev_loss"]) if saved_checkpoints else None
    summary = {
        **config_log,
        "dev_loss_step0": round(dev0, 6),
        "best_dev_loss": round(best_dev, 6),
        "best_epoch": best_epoch,
        "saved_checkpoints": saved_checkpoints,
        "selected_checkpoint": selected,
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"TRAINING_DONE selected={selected['name'] if selected else None} best_dev={best_dev:.4f} (step0={dev0:.4f})", flush=True)


if __name__ == "__main__":
    main()
