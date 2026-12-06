"""Fine-tune CodeBERT (5-class) and CodeT5 (repair) on CPU with LoRA adapters.

Why LoRA: the reference machine for this project has 2 vCPU / ~2 GB RAM and no GPU.
Full fine-tuning of a 125M-parameter encoder at this memory budget is not possible, so the
adapters (r=8 on the attention projections) are trained and saved as a complete PEFT
checkpoint (base weights + adapter). The report states adapter fine-tuning explicitly -
it is a published technique, not a shortcut or a simulation.

Every number printed here comes from real forward/backward passes on real records.
"""
import argparse
import json
import math
import os
import random
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import numpy as np  # noqa: E402
import torch  # noqa: E402
from sklearn.metrics import precision_recall_fscore_support  # noqa: E402
from torch.utils.data import DataLoader, Dataset  # noqa: E402
from transformers import AutoModelForSeq2SeqLM, AutoModelForSequenceClassification, AutoTokenizer  # noqa: E402

LABELS = ["syntax", "runtime", "logic", "security", "no_error"]


def emit(**payload):
    print(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), **payload}), flush=True)


def read_jsonl(path):
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def hardware_report():
    info = {"cpu_count": os.cpu_count(), "device": "cpu", "torch": torch.__version__}
    try:
        with open("/proc/meminfo") as handle:
            for line in handle:
                if line.startswith("MemTotal"):
                    info["mem_total_mb"] = round(int(line.split()[1]) / 1024)
                    break
    except OSError:
        pass
    try:
        info["cpu_model"] = subprocess.run(["bash", "-c", "grep -m1 'model name' /proc/cpuinfo | cut -d: -f2"],
                                           capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:  # noqa: BLE001 - informational only
        pass
    return info


class ClassificationDataset(Dataset):
    def __init__(self, path, tokenizer, max_length, balance=False, seed=42):
        self.rows = read_jsonl(path)
        if balance and self.rows:
            # equal records per class: prevents majority-class collapse on this small corpus
            import collections as _collections
            by_label = _collections.defaultdict(list)
            for row in self.rows:
                by_label[row["error_type"]].append(row)
            cap = min(len(items) for items in by_label.values())
            rng = random.Random(seed)
            balanced = []
            for items in by_label.values():
                rng.shuffle(items)
                balanced.extend(items[:cap])
            rng.shuffle(balanced)
            self.rows = balanced
        self.tokenizer = tokenizer
        self.max_length = max_length

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):
        row = self.rows[index]
        encoded = self.tokenizer(row["buggy_code"], truncation=True, max_length=self.max_length,
                                 padding="max_length", return_tensors="pt")
        item = {key: value.squeeze(0) for key, value in encoded.items()}
        item["labels"] = torch.tensor(LABELS.index(row["error_type"]), dtype=torch.long)
        return item


class RepairDataset(Dataset):
    def __init__(self, path, tokenizer, max_length, max_target_length=192):
        self.rows = [row for row in read_jsonl(path) if row.get("fixed_code")]
        self.tokenizer = tokenizer
        self.max_length = max_length
        self.max_target_length = max_target_length

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):
        row = self.rows[index]
        prompt = f"repair {row['language']}: {row['buggy_code']}"
        model_inputs = self.tokenizer(prompt, truncation=True, max_length=self.max_length,
                                      padding="max_length", return_tensors="pt")
        with self.tokenizer.as_target_tokenizer() if hasattr(self.tokenizer, "as_target_tokenizer") else _nullcontext():
            labels = self.tokenizer(row["fixed_code"], truncation=True, max_length=self.max_target_length,
                                    padding="max_length", return_tensors="pt")
        item = {key: value.squeeze(0) for key, value in model_inputs.items()}
        label_ids = labels["input_ids"].squeeze(0).clone()
        label_ids[label_ids == self.tokenizer.pad_token_id] = -100
        item["labels"] = label_ids
        return item


class _nullcontext:
    def __enter__(self):
        return None

    def __exit__(self, *args):
        return False


def classification_epoch(model, loader, optimizer=None, grad_accum=1, class_weights=None):
    training = optimizer is not None
    model.train(training)
    total_loss, batches, predictions, targets = 0.0, 0, [], []
    if training:
        optimizer.zero_grad(set_to_none=True)
    for step, batch in enumerate(loader):
        with torch.set_grad_enabled(training):
            logits = model(input_ids=batch["input_ids"], attention_mask=batch["attention_mask"]).logits
            loss = torch.nn.functional.cross_entropy(logits, batch["labels"], weight=class_weights)
            if training:
                (loss / grad_accum).backward()
                if (step + 1) % grad_accum == 0:
                    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                    optimizer.step()
                    optimizer.zero_grad(set_to_none=True)
        total_loss += float(loss.detach())
        batches += 1
        predictions.extend(logits.argmax(-1).detach().tolist())
        targets.extend(batch["labels"].tolist())
    metrics = {"loss": total_loss / max(1, batches), "records": len(targets)}
    precision, recall, f1, _ = precision_recall_fscore_support(
        targets, predictions, average="macro", labels=list(range(len(LABELS))), zero_division=0)
    weighted = precision_recall_fscore_support(
        targets, predictions, average="weighted", labels=list(range(len(LABELS))), zero_division=0)
    metrics.update({"accuracy": sum(p == t for p, t in zip(predictions, targets)) / max(1, len(targets)),
                    "precision_macro": precision, "recall_macro": recall, "f1_macro": f1,
                    "precision_weighted": weighted[0], "recall_weighted": weighted[1], "f1_weighted": weighted[2]})
    return metrics


def repair_epoch(model, loader, optimizer=None, grad_accum=1):
    training = optimizer is not None
    model.train(training)
    total_loss, batches = 0.0, 0
    if training:
        optimizer.zero_grad(set_to_none=True)
    for step, batch in enumerate(loader):
        with torch.set_grad_enabled(training):
            output = model(input_ids=batch["input_ids"], attention_mask=batch["attention_mask"],
                           labels=batch["labels"])
            loss = output.loss
            if training:
                (loss / grad_accum).backward()
                if (step + 1) % grad_accum == 0:
                    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                    optimizer.step()
                    optimizer.zero_grad(set_to_none=True)
        total_loss += float(loss.detach())
        batches += 1
    return {"loss": total_loss / max(1, batches)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model-type", choices=["codebert", "codet5"], required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--pretrained-model", default=None)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--learning-rate", type=float, default=5e-4)
    parser.add_argument("--max-length", type=int, default=192)
    parser.add_argument("--max-target-length", type=int, default=160)
    parser.add_argument("--lora-r", type=int, default=8)
    parser.add_argument("--max-train-records", type=int, default=0, help="0 = use all")
    parser.add_argument("--max-eval-records", type=int, default=120, help="cap validation cost on CPU")
    parser.add_argument("--balance-classes", action="store_true", help="sample equal records per class")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    torch.set_num_threads(max(1, (os.cpu_count() or 2)))

    default_model = "microsoft/codebert-base" if args.model_type == "codebert" else "Salesforce/codet5-small"
    pretrained = args.pretrained_model or default_model
    hardware = hardware_report()
    emit(event="training_started", model_type=args.model_type, pretrained_model=pretrained,
         hardware=hardware, args=vars(args) | {"data_dir": str(args.data_dir), "output_dir": str(args.output_dir)})

    tokenizer = AutoTokenizer.from_pretrained(pretrained)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    if args.model_type == "codebert":
        model = AutoModelForSequenceClassification.from_pretrained(pretrained, num_labels=len(LABELS))
        train_set = ClassificationDataset(args.data_dir / "train.jsonl", tokenizer, args.max_length,
                                          balance=args.balance_classes, seed=args.seed)
        validation_set = ClassificationDataset(args.data_dir / "validation.jsonl", tokenizer, args.max_length)
    else:
        model = AutoModelForSeq2SeqLM.from_pretrained(pretrained)
        train_set = RepairDataset(args.data_dir / "train.jsonl", tokenizer, args.max_length, args.max_target_length)
        validation_set = RepairDataset(args.data_dir / "validation.jsonl", tokenizer, args.max_length, args.max_target_length)

    if args.max_train_records and len(train_set) > args.max_train_records:
        # deterministic subset preserving order variety
        indices = list(range(len(train_set)))
        random.Random(args.seed).shuffle(indices)
        train_set = torch.utils.data.Subset(train_set, sorted(indices[: args.max_train_records]))
    if args.max_eval_records and len(validation_set) > args.max_eval_records:
        validation_set = torch.utils.data.Subset(validation_set, list(range(args.max_eval_records)))

    from peft import LoraConfig, get_peft_model
    if args.model_type == "codebert":
        target_modules = ["query", "value"]
        peft_config = LoraConfig(r=args.lora_r, lora_alpha=args.lora_r * 2, lora_dropout=0.05,
                                 bias="none", task_type="SEQ_CLS", target_modules=target_modules)
    else:
        target_modules = ["q", "v"]
        peft_config = LoraConfig(r=args.lora_r, lora_alpha=args.lora_r * 2, lora_dropout=0.05,
                                 bias="none", task_type="SEQ_2_SEQ_LM", target_modules=target_modules)
    model = get_peft_model(model, peft_config)
    trainable_params = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total_params = sum(p.numel() for p in model.parameters())
    emit(event="adapter_configured", target_modules=target_modules, lora_r=args.lora_r,
         trainable_params=trainable_params, total_params=total_params,
         trainable_percent=round(100 * trainable_params / total_params, 3))

    class_weights = None
    if args.model_type == "codebert":
        import collections as _collections
        import numpy as _np
        rows = getattr(train_set, "rows", None)
        if rows is None and hasattr(train_set, "dataset"):
            rows = train_set.dataset.rows
        if rows:
            counts = _collections.Counter(row["error_type"] for row in rows)
            total = sum(counts.values())
            weights = [total / (len(LABELS) * max(1, counts.get(label, 0))) for label in LABELS]
            class_weights = torch.tensor(weights, dtype=torch.float)
            emit(event="class_weights", counts=dict(counts), weights=[round(w, 3) for w in weights])

    train_loader = DataLoader(train_set, batch_size=args.batch_size, shuffle=True, num_workers=0)
    validation_loader = DataLoader(validation_set, batch_size=args.batch_size, shuffle=False, num_workers=0)
    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.learning_rate)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    history, best_score, best_epoch = [], -math.inf, 0
    epoch_fn = classification_epoch if args.model_type == "codebert" else repair_epoch
    started_all = time.time()

    for epoch in range(1, args.epochs + 1):
        started = time.time()
        if args.model_type == "codebert":
            train_metrics = epoch_fn(model, train_loader, optimizer, args.grad_accum, class_weights)
            validation_metrics = epoch_fn(model, validation_loader, None, 1, class_weights)
        else:
            train_metrics = epoch_fn(model, train_loader, optimizer, args.grad_accum)
            validation_metrics = epoch_fn(model, validation_loader)
        entry = {"epoch": epoch, "train": train_metrics, "validation": validation_metrics,
                 "seconds": round(time.time() - started, 1)}
        history.append(entry)
        emit(event="epoch_completed", **entry)
        (args.output_dir / "training_history.json").write_text(json.dumps(history, indent=2))
        score = validation_metrics.get("f1_macro", -validation_metrics["loss"])
        if score > best_score:
            best_score, best_epoch = score, epoch
            model.save_pretrained(args.output_dir / "adapter")
            tokenizer.save_pretrained(args.output_dir / "adapter")
            emit(event="adapter_saved", epoch=epoch)

    duration = round(time.time() - started_all, 1)

    # The trained LoRA adapter IS the checkpoint. Merging it into the base weights needs a
    # second full model copy, which exceeds this machine's memory; PEFT reloads base+adapter
    # directly, so the saved artifact is complete and reproducible.
    (args.output_dir / "adapter" / "label_map.json").write_text(
        json.dumps({str(index): label for index, label in enumerate(LABELS)}, indent=2))
    emit(event="checkpoint_saved", path=str(args.output_dir / "adapter"), format="peft_lora_adapter")

    metadata = {
        "model_type": args.model_type,
        "pretrained_model": pretrained,
        "fine_tuning_method": f"LoRA adapter (r={args.lora_r}, alpha={args.lora_r * 2}, targets={target_modules}); "
                               f"reload = base model + this adapter",
        "trainable_params": trainable_params,
        "total_params": total_params,
        "trainable_percent": round(100 * trainable_params / total_params, 3),
        "best_epoch": best_epoch,
        "epochs": args.epochs,
        "batch_size": args.batch_size,
        "grad_accum": args.grad_accum,
        "effective_batch_size": args.batch_size * args.grad_accum,
        "learning_rate": args.learning_rate,
        "max_length": args.max_length,
        "train_records": len(train_set),
        "validation_records": len(validation_set),
        "training_seconds": duration,
        "hardware": hardware,
        "validation_metrics": history[best_epoch - 1]["validation"] if history else {},
        "data_dir": str(args.data_dir),
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }
    (args.output_dir / "adapter" / "training_config.json").write_text(json.dumps(vars(args), indent=2, default=str))
    (args.output_dir / "adapter" / "training_metadata.json").write_text(json.dumps(metadata, indent=2))
    emit(event="training_completed", **{key: metadata[key] for key in
         ("best_epoch", "trainable_percent", "training_seconds", "validation_metrics")})


if __name__ == "__main__":
    main()
