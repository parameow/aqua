"""Fine-tune an open model (Qwen) on the replies you liked in Skein. Runs in its own environment.

This file is not imported by Skein: `skein model train` copies it into ~/.skein/training and runs
it with the training environment's Python, which has torch, transformers and peft installed.

    python train_script.py train --data examples.jsonl --base Qwen/Qwen3-8B --out RUN_DIR
    python train_script.py merge --base Qwen/Qwen3-8B --out RUN_DIR

What it does: it shows the model each conversation in the model's own chat format (with the
same tools Skein offers it) and trains it to write the replies you liked. Only the model's own
words count towards training: your messages and what the tools returned are there as context.
It trains a small LoRA "adapter" (a few million numbers on top of the model's billions), which
`merge` then folds into a full copy of the model, ready to turn into a file Ollama can load.

Progress is printed as lines starting with "@@ " followed by JSON, for Skein to show.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import sys
import time

# Newer transformers swap some layers for "hub kernels" downloaded when the model loads. On Windows
# those need a package (triton) that isn't there, and loading fails. Plain PyTorch is all we need.
os.environ.setdefault("USE_HUB_KERNELS", "NO")

ASSISTANT = re.compile(r"<\|im_start\|>assistant\n(.*?<\|im_end\|>)", re.DOTALL)


def say(**data) -> None:
    print("@@ " + json.dumps(data), flush=True)


def hf_messages(messages: list[dict]) -> list[dict]:
    """Skein's examples are in Ollama's chat form; the Hugging Face chat template wants this."""
    out = []
    for m in messages:
        m = dict(m)
        if m.get("role") == "assistant":
            if m.get("thinking"):
                m["reasoning_content"] = m.pop("thinking")
            if m.get("tool_calls"):
                m["tool_calls"] = [
                    {"type": "function", "function": {"name": c["function"]["name"],
                                                      "arguments": c["function"].get("arguments") or {}}}
                    for c in m["tool_calls"]
                ]
        if m.get("role") == "tool":
            m.pop("tool_name", None)
        m.pop("images", None)
        out.append(m)
    return out


def encode(tok, example: dict, max_len: int):
    """Token ids and labels (-100 = not trained on) for one example, or None if it doesn't fit."""
    prompt = hf_messages(example["prompt"])
    full = prompt + hf_messages(example["completion"])
    tools = example.get("tools") or None
    head = tok.apply_chat_template(prompt, tools=tools, add_generation_prompt=True, tokenize=False)
    text = tok.apply_chat_template(full, tools=tools, tokenize=False)
    if not text.startswith(head):
        return None
    # Train on the model's own turns after the prompt (not on tool results in between).
    marker = "<|im_start|>assistant\n"
    spans = [(m.start(1), m.end(1)) for m in ASSISTANT.finditer(text) if m.start() >= len(head) - len(marker)]
    if not spans:
        return None
    enc = tok(text, return_offsets_mapping=True, add_special_tokens=False)
    ids, offsets = enc["input_ids"], enc["offset_mapping"]
    if len(ids) > max_len:
        return None
    labels = [-100] * len(ids)
    for i, (a, b) in enumerate(offsets):
        if b > a and any(s <= a < e for s, e in spans):
            labels[i] = ids[i]
    if all(x == -100 for x in labels):
        return None
    return ids, labels


def load_examples(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def pick_device(torch):
    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def train(args) -> None:
    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    device = pick_device(torch)
    say(stage="loading", message=f"Loading {args.base} on {device}…")
    tok = AutoTokenizer.from_pretrained(args.base)

    examples = load_examples(args.data)
    data, skipped = [], 0
    for ex in examples:
        got = encode(tok, ex, args.max_len)
        if got is None:
            skipped += 1
        else:
            data.append(got)
    if not data:
        say(stage="error", message="None of the examples could be used (too long, or empty).")
        sys.exit(2)
    say(stage="data", examples=len(data), skipped=skipped,
        message=f"{len(data)} examples ready" + (f" ({skipped} too long or empty, left out)" if skipped else ""))

    four_bit = args.four_bit == "yes" or (args.four_bit == "auto" and device == "cuda" and _big(args.base))
    kwargs: dict = {}
    if device == "cuda":
        if four_bit:
            from transformers import BitsAndBytesConfig

            kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=torch.bfloat16)
        kwargs["dtype"] = torch.bfloat16
        kwargs["device_map"] = {"": 0}
    elif device == "mps":
        kwargs["dtype"] = torch.float16
    else:
        kwargs["dtype"] = torch.float32
    model = AutoModelForCausalLM.from_pretrained(args.base, **kwargs)
    if device == "mps":
        model.to("mps")
    model.config.use_cache = False
    if four_bit:
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    else:
        model.gradient_checkpointing_enable()
        model.enable_input_require_grads()
    lora = LoraConfig(r=args.rank, lora_alpha=args.rank * 2, lora_dropout=0.05, bias="none", task_type="CAUSAL_LM",
                      target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"])
    model = get_peft_model(model, lora)
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    say(stage="model", message=f"Training {trainable / 1e6:.1f}M numbers on top of the model"
        + (" (loaded in 4-bit to fit your graphics card)" if four_bit else ""))

    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=args.lr, weight_decay=0.0)
    accum = max(1, args.accum)
    total = math.ceil(len(data) * args.epochs / accum) if args.steps <= 0 else args.steps
    warmup = max(1, int(total * 0.05))

    def lr_at(step: int) -> float:
        if step < warmup:
            return args.lr * (step + 1) / warmup
        progress = (step - warmup) / max(1, total - warmup)
        return args.lr * 0.5 * (1 + math.cos(math.pi * min(1.0, progress)))

    model.train()
    step, micro, running, started = 0, 0, 0.0, time.time()
    order: list[int] = []
    while step < total:
        if not order:
            order = list(range(len(data)))
            random.shuffle(order)
        ids, labels = data[order.pop()]
        input_ids = torch.tensor([ids], device=model.device)
        target = torch.tensor([labels], device=model.device)
        out = model(input_ids=input_ids, labels=target)
        (out.loss / accum).backward()
        running += float(out.loss.detach())
        micro += 1
        if micro % accum:
            continue
        for g in opt.param_groups:
            g["lr"] = lr_at(step)
        torch.nn.utils.clip_grad_norm_(params, 1.0)
        opt.step()
        opt.zero_grad(set_to_none=True)
        step += 1
        elapsed = time.time() - started
        say(stage="train", step=step, total=total, loss=round(running / accum, 4),
            eta=round(elapsed / step * (total - step)), message=f"Step {step} of {total}, loss {running / accum:.3f}")
        running = 0.0
    adapter = os.path.join(args.out, "adapter")
    model.save_pretrained(adapter)
    tok.save_pretrained(adapter)
    say(stage="trained", message=f"Training finished in {round((time.time() - started) / 60, 1)} minutes.", adapter=adapter)


def _big(base: str) -> bool:
    m = re.search(r"(\d+(?:\.\d+)?)B", base)
    return bool(m) and float(m.group(1)) >= 6


def merge(args) -> None:
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    say(stage="merging", message="Folding the training into a full copy of the model…")
    adapter = os.path.join(args.out, "adapter")
    model = AutoModelForCausalLM.from_pretrained(args.base, dtype=torch.bfloat16, low_cpu_mem_usage=True)
    model = PeftModel.from_pretrained(model, adapter).merge_and_unload()
    merged = os.path.join(args.out, "merged")
    model.save_pretrained(merged, safe_serialization=True)
    AutoTokenizer.from_pretrained(adapter).save_pretrained(merged)
    say(stage="merged", message="Merged.", merged=merged)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["train", "merge"])
    p.add_argument("--data")
    p.add_argument("--base", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--max-len", type=int, default=8192)
    p.add_argument("--epochs", type=float, default=2)
    p.add_argument("--steps", type=int, default=0, help="Stop after this many steps (0: use --epochs).")
    p.add_argument("--accum", type=int, default=8, help="Examples per training step.")
    p.add_argument("--rank", type=int, default=16)
    p.add_argument("--lr", type=float, default=1e-4)
    p.add_argument("--four-bit", choices=["auto", "yes", "no"], default="auto")
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()
    os.makedirs(args.out, exist_ok=True)
    if args.action == "train":
        train(args)
    else:
        merge(args)


if __name__ == "__main__":
    main()
