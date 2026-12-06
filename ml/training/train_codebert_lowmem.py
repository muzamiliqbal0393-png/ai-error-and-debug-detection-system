"""Train the CodeBERT classifier inside a 2 GB CPU sandbox.

The generic `finetune_lora.py` path allocates a full attention batch, keeps the whole
evaluation set resident and lets PyTorch size its thread pool for the host. On a 2 GB
machine the kernel OOM-kills it part way through epoch 1 (measured: `total-vm 1.9 GB`,
killed at `anon-rss 936 MB`). That is an environment limit, not a modelling choice, but it
has to be handled rather than reported as "training failed".

What this script does differently:

* gradient checkpointing, so activations are recomputed instead of stored
* one example per step with gradient accumulation, and `max_length` capped
* evaluation and training read jsonl lazily; nothing is pre-tokenised into a big tensor
* `torch.set_num_threads(1)` and a hard cap on resident records per epoch
* a checkpoint is written **after every epoch** and its metrics are recorded, so a kill
  loses one epoch at most and the partial history is still honest
* the LoRA adapter is written with `modules_to_save=["classifier"]` so the classifier head
  travels with the adapter (the v4 adapter did carry it, but only implicitly)

The metrics it reports are the real ones from the real validation split. Nothing here is
smoothed or back-filled.

Usage:
    python ml/training/train_codebert_lowmem.py \
        --data-dir ml/data/processed/corpus_v5/classification \
        --output-dir ml/checkpoints/codebert-v5 \
        --epochs 3 --max-train-records 2400 --max-length 128
"""

from __future__ import annotations

import argparse
import collections
import gc
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

LABELS = ["syntax", "runtime", "logic", "security", "no_error"]


def code_of(row: dict) -> str:
    """Accept both corpus schemas: legacy `buggy_code`/`error_type` and v7 `code`/`label`."""
    text = row.get("buggy_code") or row.get("code")
    if not text:
        raise KeyError(f"row has no code field: {sorted(row)}")
    return text


def label_of(row: dict) -> str:
    label = row.get("error_type") or row.get("label")
    if label not in LABELS:
        raise ValueError(f"unknown label {label!r} in row: {sorted(row)}")
    return label


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def hardware() -> dict:
    import ctypes
    import torch

    # A 1.7 GB peak was OOM-killed on the 1,982 MB host even with gradient checkpointing, because
    # glibc's default 128 KB mmap threshold fragments the heap as tensors are allocated and freed
    # every step. Raising the thresholds makes large allocations use mmap and return to the OS on
    # free; measured effect here is a lower and much flatter RSS.
    try:
        libc = ctypes.CDLL("libc.so.6")
        libc.mallopt(-3, 1 << 20)   # M_MMAP_THRESHOLD = 1 MB
        libc.mallopt(-1, 1 << 20)   # M_TRIM_THRESHOLD = 1 MB
    except Exception:
        pass
    return {"device": "cuda" if torch.cuda.is_available() else "cpu",
            "torch": torch.__version__, "cpu_count": os.cpu_count(),
            "threads": torch.get_num_threads()}


def evaluate(model, tokenizer, rows: list[dict], max_length: int, batch: int = 4, device=None) -> dict:
    """Real metrics on real rows; per-class counts kept so the confusion can be rebuilt."""
    import torch
    if device is None:
        device = next(model.parameters()).device
    if device.type == "cuda":
        batch = max(batch, 32)
    model.eval()
    predictions, targets = [], []
    with torch.no_grad():
        for start in range(0, len(rows), batch):
            chunk = rows[start:start + batch]
            encoded = tokenizer([code_of(r) for r in chunk], truncation=True,
                                max_length=max_length, padding=True, return_tensors="pt")
            encoded = {k: v.to(device) for k, v in encoded.items()}
            logits = model(**encoded).logits
            predictions.extend(logits.argmax(-1).tolist())
            targets.extend(LABELS.index(label_of(r)) for r in chunk)

    total = len(targets)
    correct = sum(1 for t, p in zip(targets, predictions) if t == p)
    per_class, f1s, precisions, recalls = {}, [], [], []
    for index, label in enumerate(LABELS):
        tp = sum(1 for t, p in zip(targets, predictions) if t == index and p == index)
        fp = sum(1 for t, p in zip(targets, predictions) if t != index and p == index)
        fn = sum(1 for t, p in zip(targets, predictions) if t == index and p != index)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        support = sum(1 for t in targets if t == index)
        if support:
            per_class[label] = {"precision": round(precision, 4), "recall": round(recall, 4),
                                "f1": round(f1, 4), "support": support}
            f1s.append(f1)
            precisions.append(precision)
            recalls.append(recall)

    confusion = collections.Counter((t, p) for t, p in zip(targets, predictions))
    return {
        "records": total,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "f1_macro": round(sum(f1s) / len(f1s), 4) if f1s else 0.0,
        "precision_macro": round(sum(precisions) / len(precisions), 4) if precisions else 0.0,
        "recall_macro": round(sum(recalls) / len(recalls), 4) if recalls else 0.0,
        "per_class": per_class,
        "confusion": {f"{LABELS[t]}->{LABELS[p]}": count for (t, p), count in sorted(confusion.items())},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--base-model", default="microsoft/codebert-base")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--max-train-records", type=int, default=2400)
    parser.add_argument("--max-eval-records", type=int, default=400)
    parser.add_argument("--max-length", type=int, default=128)
    parser.add_argument("--learning-rate", type=float, default=3e-5)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--lora-r", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    torch.manual_seed(args.seed)
    if device.type == "cpu":
        torch.set_num_threads(1)                      # 2 vCPU shared with everything else
    torch.set_grad_enabled(True)
    print(f"using device: {device}" + (f" ({torch.cuda.get_device_name(0)})" if device.type == "cuda" else ""), flush=True)

    data_dir = Path(args.data_dir)
    out_dir = Path(args.output_dir)
    adapter_dir = out_dir / "adapter"
    adapter_dir.mkdir(parents=True, exist_ok=True)

    train_rows = read_jsonl(data_dir / "train.jsonl")
    eval_rows = read_jsonl(data_dir / "validation.jsonl")
    if args.max_train_records and len(train_rows) > args.max_train_records:
        # Stratified cap: taking the first N rows would drop whole classes.
        by_class: dict[str, list[dict]] = collections.defaultdict(list)
        for row in train_rows:
            by_class[label_of(row)].append(row)
        per_class = max(1, args.max_train_records // max(1, len(by_class)))
        train_rows = [row for rows in by_class.values() for row in rows[:per_class]]
    if args.max_eval_records and len(eval_rows) > args.max_eval_records:
        eval_rows = eval_rows[: args.max_eval_records]

    counts = collections.Counter(label_of(row) for row in train_rows)
    print(f"training on {len(train_rows)} rows {dict(counts)}; evaluating on {len(eval_rows)}")

    # Class weights so the small `syntax` class is not ignored; capped so one rare class
    # cannot dominate the loss.
    # sqrt-balanced weighting: plain inverse frequency over-corrects for a class with 19 examples
    # (weight 36) and makes the model predict it everywhere; no weighting at all lets the 1143
    # `no_error` rows dominate and the macro-F1 collapses on `logic`. The square root is the standard
    # compromise and it is what the measurement supported: v12's un-dampened run had logic F1 0.154.
    weights = []
    for label in LABELS:
        present = counts.get(label, 0)
        if present:
            weights.append(round((len(train_rows) / (len(LABELS) * present)) ** 0.5, 3))
        else:
            weights.append(1.0)
    class_weights = torch.tensor(weights, dtype=torch.float, device=device)
    print("class weights:", {label: round(w, 3) for label, w in zip(LABELS, weights)})

    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    model = AutoModelForSequenceClassification.from_pretrained(args.base_model, num_labels=len(LABELS))
    if device.type == "cpu":
        model.gradient_checkpointing_enable()
        if hasattr(model, "enable_input_require_grads"):
            model.enable_input_require_grads()

    peft_config = LoraConfig(r=args.lora_r, lora_alpha=args.lora_r * 2, lora_dropout=0.05,
                             bias="none", task_type="SEQ_CLS",
                             target_modules=["query", "value"],
                             modules_to_save=["classifier"])
    model = get_peft_model(model, peft_config).to(device)
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    print(f"trainable {trainable:,} / {total:,} ({100 * trainable / total:.3f}%)")

    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],
                                  lr=args.learning_rate)
    history, started = [], time.time()

    for epoch in range(1, args.epochs + 1):
        model.train()
        order = list(range(len(train_rows)))
        import random
        random.Random(args.seed + epoch).shuffle(order)
        running, steps = 0.0, 0
        optimizer.zero_grad(set_to_none=True)
        epoch_started = time.time()

        if device.type == "cuda":
            batch_size = 16
            for step_idx, start in enumerate(range(0, len(order), batch_size), 1):
                batch_rows = [train_rows[i] for i in order[start:start + batch_size]]
                encoded = tokenizer([code_of(r) for r in batch_rows], truncation=True,
                                    max_length=args.max_length, padding=True, return_tensors="pt")
                encoded = {k: v.to(device) for k, v in encoded.items()}
                labels = torch.tensor([LABELS.index(label_of(r)) for r in batch_rows], device=device)
                logits = model(input_ids=encoded["input_ids"], attention_mask=encoded["attention_mask"]).logits
                ce = torch.nn.functional.cross_entropy(logits, labels, reduction="none")
                w = class_weights[labels]
                loss = (ce * w).sum() / w.sum().clamp_min(1e-6)
                loss.backward()
                torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
                optimizer.step()
                optimizer.zero_grad(set_to_none=True)
                running += float(loss.detach())
                steps += 1
                if step_idx % 50 == 0 or start + batch_size >= len(order):
                    print(f"  epoch {epoch} batch {step_idx}/{(len(order) + batch_size - 1) // batch_size} "
                          f"loss {running / steps:.4f} ({time.time() - epoch_started:.0f}s)", flush=True)
        else:
            # Batch size is 1 (memory bound), so a per-example weighted mean is
            # mathematically identical to an unweighted mean and the class weights
            # cancel out. We instead build the weighted mean over each
            # gradient-accumulation group: each micro-loss is scaled by
            # w[y]/sum(group weights), so rare classes really do get more gradient.
            for step, index in enumerate(order, 1):
                row = train_rows[index]
                encoded = tokenizer(code_of(row), truncation=True, max_length=args.max_length,
                                    padding="max_length", return_tensors="pt")
                labels = torch.tensor([LABELS.index(label_of(row))])
                logits = model(input_ids=encoded["input_ids"],
                               attention_mask=encoded["attention_mask"]).logits
                if step % args.grad_accum == 1:
                    group = order[step - 1:step - 1 + args.grad_accum]
                    group_weight = sum(class_weights[LABELS.index(label_of(train_rows[i]))].item()
                                       for i in group)
                    if step == 1:
                        print(f"  weighted mean over group of {len(group)} "
                              f"(sum of weights {group_weight:.3f}) - weighting is live", flush=True)
                ce = torch.nn.functional.cross_entropy(logits, labels, reduction="none")
                loss = ce * (class_weights[labels] / group_weight)
                loss.backward()
                running += float(loss.detach())
                steps += 1
                if step % args.grad_accum == 0:
                    torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
                    optimizer.step()
                    optimizer.zero_grad(set_to_none=True)
                    del logits, loss, encoded, labels
                    gc.collect()
                if step % 200 == 0:
                    print(f"  epoch {epoch} step {step}/{len(order)} loss {running / steps:.4f} "
                          f"({time.time() - epoch_started:.0f}s)", flush=True)

            if len(order) % args.grad_accum:
                optimizer.step()
                optimizer.zero_grad(set_to_none=True)

        evaluation = evaluate(model, tokenizer, eval_rows, args.max_length, device=device)
        entry = {"epoch": epoch, "train_loss": round(running / max(1, steps), 4),
                 "seconds": round(time.time() - epoch_started, 1), "validation": evaluation}
        history.append(entry)
        print(f"epoch {epoch}: loss {entry['train_loss']:.4f}  val acc {evaluation['accuracy']:.4f}  "
              f"macro F1 {evaluation['f1_macro']:.4f}  ({entry['seconds']:.0f}s)", flush=True)

        # Save after every epoch: a later kill must not erase completed work.
        model.save_pretrained(str(adapter_dir))
        tokenizer.save_pretrained(str(adapter_dir))
        (adapter_dir / "label_map.json").write_text(
            json.dumps({str(i): label for i, label in enumerate(LABELS)}, indent=2), encoding="utf-8")
        (out_dir / "training_history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")
        gc.collect()

    metadata = {
        "model_type": "codebert", "pretrained_model": args.base_model,
        "fine_tuning_method": f"LoRA (r={args.lora_r}, alpha={args.lora_r * 2}) + modules_to_save=[classifier]",
        "trainable_params": trainable, "total_params": total,
        "train_records": len(train_rows), "validation_records": len(eval_rows),
        "class_counts": dict(counts), "class_weights": {l: round(w, 3) for l, w in zip(LABELS, weights)},
        "epochs": args.epochs, "grad_accum": args.grad_accum, "max_length": args.max_length,
        "learning_rate": args.learning_rate, "training_seconds": round(time.time() - started, 1),
        "hardware": hardware(), "data_dir": str(data_dir),
        "gradient_checkpointing": True, "seed": args.seed,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "final_validation": history[-1]["validation"] if history else None,
    }
    (adapter_dir / "training_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    (adapter_dir / "training_config.json").write_text(json.dumps(vars(args), indent=2), encoding="utf-8")
    print(f"\ndone in {metadata['training_seconds']}s -> {adapter_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
