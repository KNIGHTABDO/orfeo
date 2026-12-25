"""Resumable sampling & evaluation harness for Base Inkling-2-Mini vs Knight Motion LoRA."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import tinker

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import prompt as pr
import remote_pack as rp

ROOT = Path(".recovery/knight-motion")
BACKOFF_SECS = (10, 30, 90, 240)


def sample_with_backoff(client: Any, model_input: tinker.ModelInput, params: tinker.SamplingParams, label: str) -> Any:
    last_err = None
    for attempt in range(len(BACKOFF_SECS) + 1):
        try:
            return client.sample(prompt=model_input, num_samples=1, sampling_params=params).result()
        except Exception as e:
            last_err = e
            msg = str(e)
            if attempt < len(BACKOFF_SECS) and any(k in msg.lower() for k in ("rate", "quota", "429", "503", "timeout", "temporar", "overload", "connection")):
                wait = BACKOFF_SECS[attempt]
                print(f"  [backoff {wait}s] {label}: {msg[:160]}", flush=True)
                time.sleep(wait)
                continue
            raise
    raise last_err


def run_sampling(
    manifest_path: Path,
    out_dir: Path,
    mode: str,
    model_path: str | None = None,
    temperature: float = 0.6,
    max_tokens: int = 4096,
    limit: int | None = None,
    batch_pack: int = 4,
) -> None:
    assert pr.MODEL == "thinkingmachines/Inkling-2-Mini:peft:65536:free"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(l) for l in manifest_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if limit is not None:
        rows = rows[:limit]

    todo = [r for r in rows if not (out_dir / f"id-{r['id']}.json").exists()]
    print(f"EVAL_SAMPLE mode={mode} total={len(rows)} cached={len(rows) - len(todo)} todo={len(todo)} out={out_dir}", flush=True)
    if not todo:
        return

    service = tinker.ServiceClient()
    if mode == "base":
        client = service.create_sampling_client(base_model=pr.MODEL).result()
    elif mode == "lora":
        if not model_path:
            raise ValueError("--model-path is required for --mode lora")
        client = service.create_sampling_client(model_path=model_path).result()
    else:
        raise ValueError(f"Unknown mode: {mode}")

    sp = tinker.SamplingParams(max_tokens=max_tokens, temperature=temperature, stop=pr.STOP_TOKENS)

    for start in range(0, len(todo), batch_pack):
        chunk = todo[start : start + batch_pack]
        pack_items = [
            {"id": str(r["id"]), "messages": pr.build_user_messages(r["artist"], r["album"], ROOT / r["file"])}
            for r in chunk
        ]
        packed = rp.pack_completions(pack_items, timeout=240)
        raw_results = []
        for r in chunk:
            rid = str(r["id"])
            mi = tinker.ModelInput.model_validate_json(packed[rid]["model_input_json"])
            t0 = time.time()
            reply = sample_with_backoff(client, mi, sp, label=f"{mode}#{rid}")
            elapsed = round(time.time() - t0, 2)
            seq = reply.sequences[0]
            tokens = list(seq.tokens)
            stop_reason = str(getattr(seq, "stop_reason", ""))
            raw_results.append((r, tokens, packed[rid]["num_tokens"], elapsed, stop_reason))
            print(f"  sampled {mode} #{rid} ({r['artist']} - {r['album'][:28]}): {len(tokens)} tok in {elapsed}s stop={stop_reason}", flush=True)

        parse_items = [{"id": str(r["id"]), "tokens": toks} for r, toks, _, _, _ in raw_results]
        parsed_map = rp.parse_completions(parse_items, timeout=180)
        for r, toks, prompt_toks, elapsed, stop_reason in raw_results:
            rid = str(r["id"])
            parsed = parsed_map[rid]
            plan, strict_json, json_err = pr.extract_json_object(parsed["content"])
            rec = {
                "id": r["id"],
                "artist": r["artist"],
                "album": r["album"],
                "file": r["file"],
                "mode": mode,
                "model": pr.MODEL,
                "model_path": model_path,
                "temperature": temperature,
                "prompt_tokens": prompt_toks,
                "completion_tokens": len(toks),
                "stop_reason": stop_reason,
                "elapsed_s": elapsed,
                "parse_ok": parsed["parse_ok"],
                "parse_error": parsed["parse_error"],
                "strict_json": strict_json,
                "json_error": json_err,
                "reasoning_content": parsed["reasoning_content"],
                "content": parsed["content"],
                "plan": plan,
                "tokens": toks,
            }
            (out_dir / f"id-{rid}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            print(
                f"  saved id-{rid}.json | parse_ok={parsed['parse_ok']} strict={strict_json} "
                f"has_plan={plan is not None} err={json_err}",
                flush=True,
            )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=["base", "lora"], required=True)
    ap.add_argument("--model-path", default=None)
    ap.add_argument("--temperature", type=float, default=0.6)
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--batch-pack", type=int, default=4)
    args = ap.parse_args()
    run_sampling(
        Path(args.manifest),
        Path(args.out),
        args.mode,
        model_path=args.model_path,
        temperature=args.temperature,
        max_tokens=args.max_tokens,
        limit=args.limit,
        batch_pack=args.batch_pack,
    )


if __name__ == "__main__":
    main()
