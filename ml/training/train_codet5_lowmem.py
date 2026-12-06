"""Train CodeT5-small repair on verified pairs, inside a 2 GB CPU sandbox.

Same constraints as `train_codebert_lowmem.py` and the same rule: save after every epoch,
report only measured metrics.

Two deliberate choices about the *data* decide whether this model is worth anything:

1. **Only refinement pairs.** The corpus builder already separated pairs where the fix is a
   small edit from pairs where the fixed side is a different program. A 60M-parameter
   seq2seq model can learn the first; asked to learn the second it copies its input, which
   is exactly what `codet5-v2` did (identity output on its only probe).
2. **Prompt format fixed at training time and reused at inference.** The prompt is
   `repair <language>: <buggy code>`; `ml/evaluation/evaluate_repair.py` and the product's
   inference path use the same string, so a mismatch cannot masquerade as a bad model.

Usage:
    python ml/training/train_codet5_lowmem.py \
        --data-dir ml/data/processed/repair_v5 \
        --output-dir ml/checkpoints/codet5-v5 \
        --epochs 3 --max-train-records 1500
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import random
import time
from datetime import datetime, timezone
from pathlib import Path

PROMPT = "repair {language}: {code}"
OUTPUT_TOKENIZER_FALLBACK = Path(__file__).resolve().parents[2] / "ml" / "checkpoints" / "codet5-v7" / "adapter"
MAX_TARGET = 256      # repair_v7 hunks are cut to <=512 chars (~210 tokens) on the target side


def code_of(row: dict) -> str:
    """Accept both corpus schemas: v6 `buggy_code`/`fixed_code` and v7 `before`/`after`."""
    text = row.get("buggy_code") or row.get("before")
    if not text:
        raise KeyError(f"row has no buggy code field: {sorted(row)}")
    return text


def fix_of(row: dict) -> str:
    text = row.get("fixed_code") or row.get("after")
    if not text:
        raise KeyError(f"row has no fixed code field: {sorted(row)}")
    return text


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--base-model", default="Salesforce/codet5-small")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--max-train-records", type=int, default=1500)
    parser.add_argument("--max-input-length", type=int, default=192)
    parser.add_argument("--learning-rate", type=float, default=5e-4)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--lora-r", type=int, default=8)
    parser.add_argument("--tokenizer-from", default=None,
                        help="directory holding a working CodeT5 tokenizer")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    torch.manual_seed(args.seed)
    if device.type == "cpu":
        torch.set_num_threads(1)
    print(f"using device: {device}" + (f" ({torch.cuda.get_device_name(0)})" if device.type == "cuda" else ""), flush=True)

    data_dir, out_dir = Path(args.data_dir), Path(args.output_dir)
    adapter_dir = out_dir / "adapter"
    adapter_dir.mkdir(parents=True, exist_ok=True)

    rows = read_jsonl(data_dir / "train.jsonl")
    random.Random(args.seed).shuffle(rows)
    if args.max_train_records:
        rows = rows[: args.max_train_records]
    print(f"training on {len(rows)} verified refinement pairs")

    # Tokenizer resolution: prefer the base model's own tokenizer (that is the tokenizer the
    # checkpoint will be served with), then an explicit override, then a previously saved
    # tokenizer directory. The two known failure modes are recorded instead of silently falling
    # back: transformers 5.x rejected CodeT5's published added-token dict, and a tokenizer
    # config saved by an older run can carry `extra_special_tokens` as a list, which crashes
    # `_set_model_specific_special_tokens`. `protobuf` is required by the slow tokenizer path
    # and was missing here until it was installed.
    candidates = [args.base_model]
    if args.tokenizer_from:
        candidates.append(args.tokenizer_from)
    candidates.append(str(OUTPUT_TOKENIZER_FALLBACK))
    tokenizer, tokenizer_errors = None, []
    for candidate in candidates:
        try:
            tokenizer = AutoTokenizer.from_pretrained(candidate)
            print(f"tokenizer   : {type(tokenizer).__name__} from {candidate} ({len(tokenizer):,} tokens)")
            break
        except Exception as exc:
            tokenizer_errors.append(f"{candidate}: {type(exc).__name__}: {exc}"[:300])
    if tokenizer is None:
        raise SystemExit("could not build a CodeT5 tokenizer; attempts:\n  " + "\n  ".join(tokenizer_errors))
    model = AutoModelForSeq2SeqLM.from_pretrained(args.base_model)
    if device.type == "cpu":
        model.gradient_checkpointing_enable()
        if hasattr(model, "enable_input_require_grads"):
            model.enable_input_require_grads()

    peft_config = LoraConfig(r=args.lora_r, lora_alpha=args.lora_r * 2, lora_dropout=0.05,
                             bias="none", task_type="SEQ_2_SEQ_LM", target_modules=["q", "v"])
    model = get_peft_model(model, peft_config).to(device)
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    print(f"trainable {trainable:,} / {total:,} ({100 * trainable / total:.3f}%)")

    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],
                                  lr=args.learning_rate)
    history, started = [], time.time()

    for epoch in range(1, args.epochs + 1):
        model.train()
        order = list(range(len(rows)))
        random.Random(args.seed + epoch).shuffle(order)
        running, steps = 0.0, 0
        optimizer.zero_grad(set_to_none=True)
        epoch_started = time.time()

        if device.type == "cuda":
            batch_size = 16
            for step_idx, start in enumerate(range(0, len(order), batch_size), 1):
                batch_rows = [rows[i] for i in order[start:start + batch_size]]
                inputs = tokenizer([PROMPT.format(language=r["language"], code=code_of(r)) for r in batch_rows],
                                   truncation=True, max_length=args.max_input_length, padding=True, return_tensors="pt")
                targets = tokenizer([fix_of(r) for r in batch_rows],
                                    truncation=True, max_length=MAX_TARGET, padding=True, return_tensors="pt")
                labels = targets["input_ids"].clone()
                labels[labels == tokenizer.pad_token_id] = -100
                output = model(input_ids=inputs["input_ids"].to(device),
                               attention_mask=inputs["attention_mask"].to(device),
                               labels=labels.to(device))
                loss = output.loss
                loss.backward()
                torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
                optimizer.step()
                optimizer.zero_grad(set_to_none=True)
                running += float(loss.detach())
                steps += 1
                if step_idx % 25 == 0 or start + batch_size >= len(order):
                    print(f"  epoch {epoch} batch {step_idx}/{(len(order) + batch_size - 1) // batch_size} "
                          f"loss {running / steps:.4f} ({time.time() - epoch_started:.0f}s)", flush=True)
        else:
            for step, index in enumerate(order, 1):
                row = rows[index]
                inputs = tokenizer(PROMPT.format(language=row["language"], code=code_of(row)),
                                   truncation=True, max_length=args.max_input_length,
                                   padding="max_length", return_tensors="pt")
                targets = tokenizer(fix_of(row), truncation=True, max_length=MAX_TARGET,
                                    padding=False, return_tensors="pt")
                labels = targets["input_ids"].clone()
                labels[labels == tokenizer.pad_token_id] = -100
                output = model(input_ids=inputs["input_ids"], attention_mask=inputs["attention_mask"],
                               labels=labels)
                loss = output.loss
                (loss / args.grad_accum).backward()
                running += float(loss.detach())
                steps += 1
                if step % args.grad_accum == 0:
                    torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
                    optimizer.step()
                    optimizer.zero_grad(set_to_none=True)
                    del output, loss, inputs, targets, labels
                    gc.collect()
                if step % 100 == 0:
                    print(f"  epoch {epoch} step {step}/{len(order)} loss {running / steps:.4f} "
                          f"({time.time() - epoch_started:.0f}s)", flush=True)
            if len(order) % args.grad_accum:
                optimizer.step()
                optimizer.zero_grad(set_to_none=True)

        entry = {"epoch": epoch, "train_loss": round(running / max(1, steps), 4),
                 "seconds": round(time.time() - epoch_started, 1)}
        history.append(entry)
        print(f"epoch {epoch}: loss {entry['train_loss']:.4f} ({entry['seconds']:.0f}s)", flush=True)

        model.save_pretrained(str(adapter_dir))
        tokenizer.save_pretrained(str(adapter_dir))
        (out_dir / "training_history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")
        gc.collect()

    metadata = {
        "model_type": "codet5", "pretrained_model": args.base_model,
        "fine_tuning_method": f"LoRA (r={args.lora_r}, alpha={args.lora_r * 2}) on q,v",
        "prompt_format": PROMPT, "trainable_params": trainable, "total_params": total,
        "tokenizer_source": tokenizer.name_or_path, "tokenizer_errors": tokenizer_errors,
        "train_records": len(rows), "epochs": args.epochs,
        "max_input_length": args.max_input_length, "max_target_length": MAX_TARGET,
        "learning_rate": args.learning_rate, "training_seconds": round(time.time() - started, 1),
        "hardware": {"device": device.type, "torch": torch.__version__, "cpu_count": os.cpu_count(),
                     "gpu": torch.cuda.get_device_name(0) if device.type == "cuda" else None},
        "data_dir": str(data_dir), "completed_at": datetime.now(timezone.utc).isoformat(),
        "history": history,
    }
    (adapter_dir / "training_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    (adapter_dir / "training_config.json").write_text(json.dumps(vars(args), indent=2), encoding="utf-8")
    print(f"\ndone in {metadata['training_seconds']}s -> {adapter_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
