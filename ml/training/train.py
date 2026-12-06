"""Actual CodeBERT/CodeT5 fine-tuning with validation and checkpoint selection."""
import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

import numpy as np
import torch
from sklearn.metrics import precision_recall_fscore_support
from torch.utils.data import DataLoader
from transformers import (AutoModelForSeq2SeqLM, AutoModelForSequenceClassification,
                          AutoTokenizer, get_linear_schedule_with_warmup)

from ml.training.checkpoints import atomic_json, save_checkpoint
from ml.training.dataset_loader import CodeClassificationDataset, CodeRepairDataset, LABELS


def emit(**payload):
    print(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), **payload}), flush=True)


def validate_data_dir(path):
    path = Path(path)
    for name in ("train.jsonl", "validation.jsonl"):
        if not (path / name).exists():
            raise FileNotFoundError(f"Missing {path / name}; run the preprocessing pipeline first")
    return path


def run_epoch(model, loader, device, optimizer=None, scheduler=None, scaler=None):
    training = optimizer is not None
    model.train(training)
    loss_total, batches, predictions, targets = 0.0, 0, [], []
    for batch in loader:
        batch = {key: value.to(device) for key, value in batch.items()}
        with torch.set_grad_enabled(training):
            with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=device.type == "cuda"):
                output = model(**batch)
                loss = output.loss
            if training:
                optimizer.zero_grad(set_to_none=True)
                if scaler:
                    scaler.scale(loss).backward()
                    scaler.unscale_(optimizer)
                    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                    scaler.step(optimizer)
                    scaler.update()
                else:
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                    optimizer.step()
                scheduler.step()
        loss_total += float(loss.detach().cpu())
        batches += 1
        if hasattr(output, "logits") and output.logits is not None and output.logits.dim() == 2:
            predictions.extend(output.logits.argmax(dim=-1).detach().cpu().tolist())
            targets.extend(batch["labels"].detach().cpu().tolist())
    result = {"loss": loss_total / max(1, batches)}
    if predictions:
        precision, recall, f1, _ = precision_recall_fscore_support(targets, predictions, average="macro", labels=list(range(len(LABELS))), zero_division=0)
        weighted = precision_recall_fscore_support(targets, predictions, average="weighted", labels=list(range(len(LABELS))), zero_division=0)
        result.update({"precision_macro": precision, "recall_macro": recall, "f1_macro": f1,
                       "precision_weighted": weighted[0], "recall_weighted": weighted[1], "f1_weighted": weighted[2]})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-type", choices=["codebert", "codet5"], required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--pretrained-model", default=None)
    parser.add_argument("--resume-from", default=None)
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--learning-rate", type=float, default=2e-5)
    parser.add_argument("--max-length", type=int, default=256)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.epochs < 1 or args.batch_size < 1:
        raise ValueError("epochs and batch-size must be positive")
    random.seed(args.seed); np.random.seed(args.seed); torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    data_dir = validate_data_dir(args.data_dir)
    default_model = "microsoft/codebert-base" if args.model_type == "codebert" else "Salesforce/codet5-small"
    pretrained = args.resume_from or args.pretrained_model or default_model
    emit(event="training_started", model_type=args.model_type, pretrained_model=pretrained,
         device=str(device), torch_version=torch.__version__, data_dir=str(data_dir))
    tokenizer = AutoTokenizer.from_pretrained(pretrained)
    if args.model_type == "codebert":
        model = AutoModelForSequenceClassification.from_pretrained(pretrained, num_labels=len(LABELS),
            id2label={i: label for i, label in enumerate(LABELS)}, label2id={label: i for i, label in enumerate(LABELS)})
        train_set = CodeClassificationDataset(data_dir / "train.jsonl", tokenizer, args.max_length)
        validation_set = CodeClassificationDataset(data_dir / "validation.jsonl", tokenizer, args.max_length)
    else:
        model = AutoModelForSeq2SeqLM.from_pretrained(pretrained)
        train_set = CodeRepairDataset(data_dir / "train.jsonl", tokenizer, args.max_length)
        validation_set = CodeRepairDataset(data_dir / "validation.jsonl", tokenizer, args.max_length)
    if not len(validation_set):
        raise ValueError("Validation split is empty; import more data or adjust the split")
    model.to(device)
    train_loader = DataLoader(train_set, batch_size=args.batch_size, shuffle=True, num_workers=0)
    validation_loader = DataLoader(validation_set, batch_size=args.batch_size, shuffle=False, num_workers=0)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.learning_rate)
    steps = max(1, len(train_loader) * args.epochs)
    scheduler = get_linear_schedule_with_warmup(optimizer, max(1, int(steps * 0.06)), steps)
    scaler = torch.amp.GradScaler("cuda") if device.type == "cuda" else None
    args.output_dir.mkdir(parents=True, exist_ok=True)
    history, best_score, best_epoch = [], -math.inf, 0
    for epoch in range(1, args.epochs + 1):
        started = time.time()
        train_metrics = run_epoch(model, train_loader, device, optimizer, scheduler, scaler)
        validation_metrics = run_epoch(model, validation_loader, device)
        entry = {"epoch": epoch, "train": train_metrics, "validation": validation_metrics, "seconds": round(time.time() - started, 3)}
        history.append(entry)
        emit(event="epoch_completed", **entry)
        atomic_json(args.output_dir / "training_history.json", history)
        score = validation_metrics.get("f1_macro", -validation_metrics["loss"])
        if score > best_score:
            best_score, best_epoch = score, epoch
            metadata = {"metrics.json": {"model_type": args.model_type, "pretrained_model": default_model,
                "best_epoch": epoch, "validation": validation_metrics, "train_records": len(train_set),
                "validation_records": len(validation_set), "evaluated_at": datetime.now(timezone.utc).isoformat()},
                "training_config.json": vars(args) | {"data_dir": str(data_dir), "output_dir": str(args.output_dir)},
            }
            if args.model_type == "codebert":
                metadata["label_map.json"] = {str(i): label for i, label in enumerate(LABELS)}
            save_checkpoint(model, tokenizer, args.output_dir, metadata)
            emit(event="checkpoint_saved", epoch=epoch, output_dir=str(args.output_dir))
    emit(event="training_completed", best_epoch=best_epoch, best_score=best_score, output_dir=str(args.output_dir))


if __name__ == "__main__":
    main()
