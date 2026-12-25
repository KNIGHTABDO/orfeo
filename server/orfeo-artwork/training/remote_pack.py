"""CPU-light multimodal prompt packing and token parsing via Oracle tml-renderers.

No Tinker credentials ever leave Windows. Only selected cover images, artist/album
names, and scene plans are sent over SSH stdin to the user's own Oracle host.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import tinker

SSH_KEY = ".recovery/orfeo-cloud-ssh"
SSH_HOST = "ubuntu@84.235.234.104"

# Executed on Oracle host via stdin. Reads one JSON request on stdin, writes one JSON response on stdout.
REMOTE_WORKER = r"""
import json, sys
from tml_renderers import chat, tinker as tt
from tml_renderers.renderers import Inkling2

req = json.load(sys.stdin)
mode = req["mode"]
r = Inkling2()

if mode == "completion":
    out = []
    for item in req["items"]:
        msgs = chat.OpenAIMessage.from_openai_chat_dicts(item["messages"])
        spans, _ = r.render_for_completion(msgs)
        mi = tt.token_spans_to_tinker_model_input(spans)
        out.append({
            "id": item["id"],
            "model_input_json": mi.model_dump_json(),
            "num_tokens": sum(int(c.length) for c in mi.chunks),
        })
    print(json.dumps({"ok": True, "items": out}))

elif mode == "sft":
    out = []
    for item in req["items"]:
        msgs = chat.OpenAIMessage.from_openai_chat_dicts(item["messages"])
        exs = r.render_for_sft(msgs)
        if not exs:
            raise ValueError(f"render_for_sft returned empty list for {item['id']}")
        mi, w = tt.training_example_to_tinker_model_input_and_weights(exs[0])
        out.append({
            "id": item["id"],
            "model_input_json": mi.model_dump_json(),
            "weights": w,
            "num_tokens": len(w),
            "weighted_tokens": sum(1 for x in w if x > 0),
        })
    print(json.dumps({"ok": True, "items": out}))

elif mode == "parse":
    dummy = chat.OpenAIMessage.from_openai_chat_dicts([{"role": "user", "content": "hi"}])
    _, parser = r.render_for_completion(dummy)
    out = []
    for item in req["items"]:
        toks = item["tokens"]
        raw_text = r.tokenizer.decode(toks)
        content = ""
        reasoning = ""
        parse_ok = False
        parse_error = None
        try:
            res = parser.parse_tokens(toks)
            oai_msgs = chat.OpenAIMessage.to_openai_chat_dicts(chat.OpenAIMessage.from_messages(res))
            contents = [m.get("content") or "" for m in oai_msgs if m.get("role") == "assistant"]
            reasons = [m.get("reasoning_content") or "" for m in oai_msgs if m.get("role") == "assistant"]
            content = "\n".join(c for c in contents if c).strip()
            reasoning = "\n".join(rc for rc in reasons if rc).strip()
            parse_ok = True
        except Exception as e:
            parse_error = f"{type(e).__name__}: {e}"
            # Fallback extraction if truncated before end_message/end_sampling
            if "<|content_text|>" in raw_text:
                after = raw_text.split("<|content_text|>", 1)[1]
                for stop_tag in ("<|end_message|>", "<|content_model_end_sampling|>"):
                    if stop_tag in after:
                        after = after.split(stop_tag, 1)[0]
                content = after.strip()
            if "<|content_thinking|>" in raw_text:
                think = raw_text.split("<|content_thinking|>", 1)[1]
                if "<|end_message|>" in think:
                    think = think.split("<|end_message|>", 1)[0]
                reasoning = think.strip()
        out.append({
            "id": item["id"],
            "parse_ok": parse_ok,
            "parse_error": parse_error,
            "content": content,
            "reasoning_content": reasoning,
            "raw_text": raw_text,
            "num_tokens": len(toks),
        })
    print(json.dumps({"ok": True, "items": out}))

else:
    raise ValueError(f"unknown mode: {mode}")
"""


def _call_remote(payload: dict[str, Any], timeout: int = 180) -> dict[str, Any]:
    # Pass code as python -c via double-quoted safe script? Even cleaner: write a tiny launcher using base64
    import base64

    code_b64 = base64.b64encode(REMOTE_WORKER.encode("utf-8")).decode("ascii")
    remote_cmd = (
        f"nice -n 15 ~/motion-prep/bin/python -c "
        f"\"import base64; exec(base64.b64decode('{code_b64}').decode('utf-8'))\""
    )
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-i", SSH_KEY, SSH_HOST, remote_cmd],
        input=json.dumps(payload).encode("utf-8"),
        capture_output=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"remote_pack SSH failed (rc={proc.returncode}): {err[-1000:]}")
    out_str = proc.stdout.decode("utf-8", errors="replace").strip()
    return json.loads(out_str)


def pack_completions(items: list[dict[str, Any]], timeout: int = 180) -> dict[str, dict[str, Any]]:
    """Pack completion prompts into Tinker ModelInput JSONs on Oracle.

    items: [{"id": str|int, "messages": [...]}]
    Returns {str(id): {"model_input_json": str, "num_tokens": int}}.
    """
    resp = _call_remote({"mode": "completion", "items": items}, timeout=timeout)
    return {str(it["id"]): it for it in resp["items"]}


def pack_sft(items: list[dict[str, Any]], timeout: int = 300) -> list[dict[str, Any]]:
    """Pack SFT examples into unshifted (ModelInput JSON, weights) on Oracle."""
    resp = _call_remote({"mode": "sft", "items": items}, timeout=timeout)
    return resp["items"]


def parse_completions(items: list[dict[str, Any]], timeout: int = 180) -> dict[str, dict[str, Any]]:
    """Parse generated token lists into content + reasoning_content on Oracle."""
    resp = _call_remote({"mode": "parse", "items": items}, timeout=timeout)
    return {str(it["id"]): it for it in resp["items"]}


def datum_from_packed(
    model_input_json: str,
    weights: list[float],
    max_length: int = 16384,
    reduction: str = "mean",
) -> tinker.Datum:
    """Right-shift unshifted (ModelInput, weights) into a Tinker cross_entropy Datum.

    Mirrors tinker_cookbook.supervised.common.datum_from_model_input_weights exactly.
    """
    mi = tinker.ModelInput.model_validate_json(model_input_json)
    chunks = list(mi.chunks)

    if max_length is not None:
        total_len = sum(int(c.length) for c in chunks)
        while total_len > max_length and chunks:
            last = chunks[-1]
            if isinstance(last, tinker.types.EncodedTextChunk):
                overflow = total_len - max_length
                if overflow < int(last.length):
                    chunks[-1] = tinker.types.EncodedTextChunk(tokens=list(last.tokens[:-overflow]))
                    total_len = max_length
                else:
                    chunks.pop()
                    total_len -= int(last.length)
            else:
                chunks.pop()
                total_len -= int(last.length)

    # Drop empty text chunks and trailing image chunks
    chunks = [
        c for c in chunks
        if not (isinstance(c, tinker.types.EncodedTextChunk) and int(c.length) == 0)
    ]
    while chunks and isinstance(
        chunks[-1], (tinker.types.ImageChunk, tinker.types.ImageAssetPointerChunk)
    ):
        chunks.pop()

    if not chunks:
        raise ValueError("No chunks remain after filtering")
    last_chunk = chunks[-1]
    if not isinstance(last_chunk, tinker.types.EncodedTextChunk):
        raise ValueError("Last chunk must be EncodedTextChunk")
    total_len = sum(int(c.length) for c in chunks)
    if total_len < 2:
        raise ValueError("Need at least 2 tokens for input/target shift")

    input_chunks = list(chunks[:-1])
    if int(last_chunk.length) > 1:
        input_chunks.append(tinker.types.EncodedTextChunk(tokens=list(last_chunk.tokens[:-1])))

    all_tokens: list[int] = []
    for c in chunks:
        if isinstance(c, tinker.types.EncodedTextChunk):
            all_tokens.extend(int(tok) for tok in c.tokens)
        else:
            all_tokens.extend([0] * int(c.length))

    target_tokens = all_tokens[1:]
    w_shifted = [float(x) for x in weights[1 : len(target_tokens) + 1]]

    input_len = sum(int(c.length) for c in input_chunks)
    if input_len != len(target_tokens) or input_len != len(w_shifted):
        raise ValueError(
            f"Alignment mismatch: input_len={input_len}, "
            f"targets={len(target_tokens)}, weights={len(w_shifted)}"
        )

    if reduction == "mean":
        w_sum = sum(w_shifted)
        if w_sum > 0:
            w_shifted = [x / w_sum for x in w_shifted]
    elif reduction != "none":
        raise ValueError(f"Unknown reduction: {reduction!r}")

    return tinker.Datum(
        model_input=tinker.ModelInput(chunks=input_chunks),
        loss_fn_inputs={
            "weights": tinker.TensorData(
                data=w_shifted,
                dtype="float32",
                shape=[len(w_shifted)],
            ),
            "target_tokens": tinker.TensorData(
                data=target_tokens,
                dtype="int64",
                shape=[len(target_tokens)],
            ),
        },
    )


def save_packed_cache(items: list[dict[str, Any]], path: str | Path) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")


def load_packed_cache(path: str | Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
