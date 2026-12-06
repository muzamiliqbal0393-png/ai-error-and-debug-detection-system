#!/usr/bin/env python3
"""Load every shipped checkpoint and measure what it actually does. Writes a JSON artifact.

Why this exists
---------------
`reports/evaluation/checkpoint_smoke.json` already recorded a load test, but it was produced
before a workspace rollback deleted the v7 adapters, and it predates the current ML stack in this
image. Re-running the check against the checkpoints that are on disk *now* is the difference
between "checkpoints exist" and "checkpoints load and predict".

Honesty notes baked into the output:
  * A checkpoint with no weights is reported as `no_adapter`, never as a working model.
  * Probe accuracy is reported as measured, including weak results. The shipped CodeBERT adapter
    was trained on a small generated corpus and its per-class accuracy on hand-written probes is
    low; that number is the point, not a bug to be tuned away.
  * This is not a test-suite score. The held-out metrics live in codebert_metrics.json.

Usage:
    python3 scripts/verify_checkpoints.py                # all checkpoints with adapters
    python3 scripts/verify_checkpoints.py --json PATH    # write the artifact somewhere else

Requires the ML stack (requirements-ml.txt). Without torch it exits 2 with a clear message rather
than writing a fake "verified" row.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CHECKPOINT_DIR = ROOT / "ml" / "checkpoints"
DEFAULT_OUT = ROOT / "reports" / "evaluation" / "checkpoint_load_verified.json"

# Hand-written probes, one per label. Deliberately plain: if a model needs exotic input to get a
# label right, it has not learned the label.
PROBES = [
    ("syntax", "def broken(x)\n    return x + 1\n"),
    ("syntax", "public class A {\n    void f() {\n        int x = ;\n    }\n}\n"),
    ("runtime", "def f(a, b):\n    return a / b\n\nprint(f(1, 0))\n"),
    ("runtime", "def head(items):\n    return items[0]\n\nprint(head([]))\n"),
    ("logic", "def total(items):\n    s = 0\n    for i in items:\n        s += items[0]\n    return s\n"),
    ("security", "import pickle\ndef f(data):\n    return pickle.loads(data)\n"),
    ("security", "char *f(char *src) {\n    char buf[8];\n    strcpy(buf, src);\n    return buf;\n}\n"),
    ("no_error", "def add(a, b):\n    return a + b\n"),
]


def _git_commit() -> str:
    import subprocess
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return "unknown"


def classify_codebert(adapter: Path) -> dict:
    """Attach the LoRA adapter to its base model and predict the probes."""
    import torch
    from peft import PeftModel
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    config = json.loads((adapter / "adapter_config.json").read_text())
    base_id = config["base_model_name_or_path"]
    label_map = {int(k): v for k, v in json.loads((adapter / "label_map.json").read_text()).items()}

    started = time.time()
    tokenizer = AutoTokenizer.from_pretrained(adapter)
    base = AutoModelForSequenceClassification.from_pretrained(base_id, num_labels=len(label_map))
    model = PeftModel.from_pretrained(base, str(adapter)).eval()
    load_seconds = round(time.time() - started, 1)

    lora_params = sum(p.numel() for name, p in model.named_parameters() if "lora" in name)
    predictions, correct = [], 0
    for expected, code in PROBES:
        inputs = tokenizer(code, return_tensors="pt", truncation=True, max_length=96)
        with torch.no_grad():
            logits = model(**inputs).logits
        probs = torch.softmax(logits, -1)[0]
        index = int(probs.argmax())
        predicted = label_map[index]
        correct += predicted == expected
        predictions.append({"expected": expected, "predicted": predicted,
                            "confidence": round(float(probs[index]), 4), "correct": predicted == expected})

    return {
        "status": "loaded_and_ran",
        "base_model": base_id,
        "label_map": label_map,
        "lora_parameters": lora_params,
        "total_parameters": sum(p.numel() for p in model.parameters()),
        "load_seconds": load_seconds,
        "probes": len(PROBES),
        "correct": correct,
        "probe_accuracy": round(correct / len(PROBES), 4),
        "predictions": predictions,
    }


def verify_codet5(adapter: Path) -> dict:
    """Load the repair adapter and run one generation, so 'integrated' is a measured claim."""
    import torch
    from peft import PeftModel
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

    config_path = adapter / "adapter_config.json"
    if not config_path.exists():
        return {"status": "no_adapter", "reason": "adapter_config.json missing"}
    config = json.loads(config_path.read_text())
    base_id = config.get("base_model_name_or_path", "Salesforce/codet5-small")

    started = time.time()
    tokenizer = AutoTokenizer.from_pretrained(adapter)
    base = AutoModelForSeq2SeqLM.from_pretrained(base_id)
    model = PeftModel.from_pretrained(base, str(adapter)).eval()
    load_seconds = round(time.time() - started, 1)

    buggy = "def divide(a, b):\n    return a / b\n"
    inputs = tokenizer(buggy, return_tensors="pt", truncation=True, max_length=96)
    with torch.no_grad():
        output = model.generate(**inputs, num_beams=2, max_new_tokens=96)
    generated = tokenizer.decode(output[0], skip_special_tokens=True)
    return {
        "status": "loaded_and_ran",
        "base_model": base_id,
        "load_seconds": load_seconds,
        "input": buggy,
        "output": generated,
        # The honest signal: an unchanged output means the adapter generated nothing useful.
        "changed": generated.strip() != buggy.strip(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default=str(DEFAULT_OUT))
    args = parser.parse_args()

    try:
        import torch  # noqa: F401
    except ImportError:
        print("torch is not installed. Install requirements-ml.txt first:\n"
              "  pip install -r requirements-ml.txt\n"
              "No artifact was written, because an unverified checkpoint is not a result.",
              file=sys.stderr)
        return 2

    results: dict[str, dict] = {}
    for checkpoint in sorted(CHECKPOINT_DIR.iterdir()):
        if not checkpoint.is_dir():
            continue
        adapter = checkpoint / "adapter"
        if not adapter.is_dir() or not any(adapter.glob("*.safetensors")):
            results[checkpoint.name] = {
                "status": "no_adapter",
                "reason": "no adapter_model.safetensors on disk (a workspace rollback removed the "
                          "v7 weights; only training_history.json survived)",
            }
            print(f"{checkpoint.name:22s} no_adapter")
            continue
        kind = "codet5" if checkpoint.name.startswith("codet5") else "codebert"
        try:
            results[checkpoint.name] = (verify_codet5(adapter) if kind == "codet5"
                                        else classify_codebert(adapter))
            status = results[checkpoint.name]["status"]
            extra = (f"{results[checkpoint.name]['correct']}/{len(PROBES)} probes"
                     if kind == "codebert" else f"changed={results[checkpoint.name]['changed']}")
            print(f"{checkpoint.name:22s} {status}  {extra}")
        except Exception as exc:  # a checkpoint that cannot load is a finding, not a crash
            results[checkpoint.name] = {"status": "load_failed",
                                        "error": f"{type(exc).__name__}: {exc}"}
            print(f"{checkpoint.name:22s} load_failed: {type(exc).__name__}")

    payload = {
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "commit": _git_commit(),
        "python": sys.version.split()[0],
        "tool": "scripts/verify_checkpoints.py",
        "checkpoints": results,
        "summary": {
            "with_weights": sum(1 for r in results.values() if r["status"] == "loaded_and_ran"),
            "without_weights": sum(1 for r in results.values() if r["status"] == "no_adapter"),
            "failed": sum(1 for r in results.values() if r["status"] == "load_failed"),
        },
        "reproduce": "pip install -r requirements-ml.txt && python3 scripts/verify_checkpoints.py",
    }
    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    print(f"\nwrote {out.relative_to(ROOT)}")
    print(json.dumps(payload["summary"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
