"""Inference smoke test for a saved checkpoint.

Proves that a checkpoint which passed file-level validation can actually be *loaded and
used*: the adapter is attached to its base model, a real code snippet is classified, and
the label comes back as one of the five classes.

The honest failure modes are distinguished on purpose:

* dependencies missing (torch/peft/transformers) -> exit 2, "cannot verify here"
* checkpoint invalid                              -> exit 1, with the validator's reasons
* checkpoint valid but loading fails              -> exit 1, with the real exception
* loading works but the prediction is nonsense    -> exit 1

It never prints a fabricated label. If it cannot run, it says so and exits non-zero.

Usage:
    python -m ml.training.smoke_inference ml/checkpoints/codebert-v4/adapter
    python -m ml.training.smoke_inference --all ml/checkpoints
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ml.training.validate_checkpoint import CLASSIFICATION_CLASSES, validate

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_UNVERIFIABLE = 2

# One snippet per class so a broken label map cannot look healthy by accident.
PROBES = [
    ("def mean(nums):\n    return sum(nums) / len(nums)\n", "runtime"),
    ("import pickle\n\ndef load(blob):\n    return pickle.loads(blob)\n", "security"),
    ("def find(items, want):\n    for i in range(len(items) + 1):\n        if items[i] == want:\n            return i\n", "logic"),
    ("def add(a, b)\n    return a + b\n", "syntax"),
    ("def add(a, b):\n    return a + b\n", "no_error"),
]


def dependencies() -> tuple[bool, str]:
    missing = []
    for module in ("torch", "transformers", "peft"):
        try:
            __import__(module)
        except Exception:  # ImportError or a broken binary wheel
            missing.append(module)
    if missing:
        return False, f"missing dependencies: {', '.join(missing)}"
    return True, "ok"


def adapter_task(adapter_dir: Path) -> str:
    """'classification' or 'repair', read from the adapter config, not guessed."""
    config = json.loads((adapter_dir / "adapter_config.json").read_text(encoding="utf-8"))
    task_type = str(config.get("task_type") or "").upper()
    if task_type == "SEQ_2_SEQ_LM":
        return "repair"
    return "classification"


def load_checkpoint(adapter_dir: Path):
    """Attach the LoRA adapter to its base model. Raises on any failure."""
    import torch
    from peft import PeftModel

    config = json.loads((adapter_dir / "adapter_config.json").read_text(encoding="utf-8"))
    base_name = config.get("base_model_name_or_path")
    if not base_name:
        raise ValueError("adapter_config.json has no base_model_name_or_path")

    task = adapter_task(adapter_dir)
    if task == "repair":
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
        tokenizer = AutoTokenizer.from_pretrained(adapter_dir)
        base = AutoModelForSeq2SeqLM.from_pretrained(base_name)
        model = PeftModel.from_pretrained(base, str(adapter_dir))
        model.eval()
        device = "cuda" if torch.cuda.is_available() else "cpu"
        model.to(device)
        return model, tokenizer, {}, base_name, device

    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    label_map = json.loads((adapter_dir / "label_map.json").read_text(encoding="utf-8"))
    tokenizer = AutoTokenizer.from_pretrained(adapter_dir)
    base = AutoModelForSequenceClassification.from_pretrained(base_name, num_labels=len(label_map))
    model = PeftModel.from_pretrained(base, str(adapter_dir))
    model.eval()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)
    return model, tokenizer, label_map, base_name, device


def run_repair_probe(model, tokenizer, device, code: str, verbose: bool) -> dict:
    """Generate a patch for one snippet and report whether it is usable.

    Usable means: the output differs from the input AND the result still parses.
    A model that echoes its input is reported as an identity output, not a repair.
    """
    import ast

    import torch

    encoded = tokenizer(code, truncation=True, max_length=96, return_tensors="pt").to(device)
    with torch.no_grad():
        generated = model.generate(**encoded, num_beams=2, max_new_tokens=96)
    output = tokenizer.decode(generated[0], skip_special_tokens=True)

    identity = output.strip() == code.strip()
    parses = True
    try:
        ast.parse(output)
    except SyntaxError:
        parses = False

    entry = {"input": code.strip()[:80], "output": output.strip()[:200],
             "identity_output": identity, "parses": parses,
             "usable": (not identity) and parses}
    if verbose:
        print(f"  generated: {output.strip()[:100]!r}")
        print(f"  identity={identity} parses={parses} usable={entry['usable']}")
    return entry


def run(adapter_dir: Path, *, verbose: bool = True) -> dict:
    report = validate(adapter_dir)
    result = {
        "checkpoint": str(adapter_dir),
        "valid": report.valid,
        "problems": report.problems,
        "status": "unknown",
        "base_model": None,
        "device": None,
        "predictions": [],
        "matches": 0,
        "probes": len(PROBES),
    }
    if not report.valid:
        result["status"] = "checkpoint_invalid"
        return result

    ready, detail = dependencies()
    if not ready:
        result["status"] = "unverifiable_here"
        result["problems"] = report.problems + [detail]
        return result

    # A classification adapter without a label map cannot be interpreted, so say that
    # up front instead of surfacing a raw FileNotFoundError from inside the loader.
    if adapter_task(adapter_dir) == "classification" and not (adapter_dir / "label_map.json").is_file():
        result["status"] = "checkpoint_invalid"
        result["problems"] = report.problems + [
            "label_map.json is missing, so a predicted index cannot be mapped to a class"]
        return result

    try:
        import torch
        model, tokenizer, label_map, base_name, device = load_checkpoint(adapter_dir)
    except Exception as exc:  # noqa: BLE001 - the real message must reach the user
        result["status"] = "load_failed"
        result["problems"] = report.problems + [f"{type(exc).__name__}: {exc}"]
        return result

    result["base_model"] = base_name
    result["device"] = device

    if adapter_task(adapter_dir) == "repair":
        # A seq2seq checkpoint is judged by the patch it produces, not by a class label.
        probe = run_repair_probe(model, tokenizer, device, PROBES[0][0], verbose)
        result["predictions"] = [probe]
        result["matches"] = int(probe["usable"])
        result["probes"] = 1
        result["status"] = "loaded_and_ran"
        if not probe["usable"]:
            reason = "identity output" if probe["identity_output"] else "generated code does not parse"
            result["problems"] = report.problems + [
                f"generation ran but produced no usable patch: {reason}"]
        return result

    # Honour a tuned decision bias if the checkpoint has one, so this smoke test measures
    # the same model the product would use.
    decision_path = Path(adapter_dir) / "decision.json"
    decision = json.loads(decision_path.read_text(encoding="utf-8")) if decision_path.is_file() else None
    bias_index, bias = None, 0.0
    if decision:
        bias = float(decision.get("bias", 0.0))
        bias_index = next((int(k) for k, v in label_map.items()
                           if v == decision.get("target_class", "no_error")), None)

    matches = 0
    with torch.no_grad():
        for code, expected in PROBES:
            encoded = tokenizer(code, truncation=True, max_length=96,
                                padding="max_length", return_tensors="pt").to(device)
            logits = model(**encoded).logits
            if bias_index is not None:
                logits = logits.clone()
                logits[:, bias_index] += bias
            index = int(torch.argmax(logits, dim=-1).item())
            predicted = str(label_map.get(str(index), label_map.get(index, f"<unmapped:{index}>")))
            if predicted not in CLASSIFICATION_CLASSES:
                result["status"] = "prediction_not_in_label_map"
                result["problems"] = report.problems + [
                    f"predicted label {predicted!r} is not one of {CLASSIFICATION_CLASSES}"]
                return result
            entry = {"expected": expected, "predicted": predicted, "match": predicted == expected}
            if verbose:
                mark = "match" if entry["match"] else "differs"
                print(f"  {mark:<8} expected={expected:<9} predicted={predicted}")
            result["predictions"].append(entry)
            matches += int(entry["match"])

    result["matches"] = matches
    result["status"] = "loaded_and_ran"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?")
    parser.add_argument("--all", metavar="ROOT")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.all:
        targets = sorted(Path(args.all).glob("*/adapter"))
    elif args.path:
        targets = [Path(args.path)]
    else:
        parser.error("give a checkpoint path or --all ROOT")

    if not targets:
        print("no adapter directories found", file=sys.stderr)
        return EXIT_FAILED

    worst = EXIT_OK
    results = []
    for target in targets:
        print(f"\n== {target}")
        result = run(target, verbose=not args.json)
        results.append(result)
        print(f"   status: {result['status']}  matches: {result['matches']}/{result['probes']}")
        for problem in result["problems"]:
            print(f"   problem: {problem}")

        if result["status"] == "unverifiable_here":
            worst = max(worst, EXIT_UNVERIFIABLE)
        elif result["status"] != "loaded_and_ran":
            worst = EXIT_FAILED

    if args.json:
        print(json.dumps(results, indent=2))

    # An honest summary line: a smoke test that did not run is not a pass.
    ran = sum(1 for r in results if r["status"] == "loaded_and_ran")
    print(f"\n{ran}/{len(results)} checkpoints actually loaded and ran inference")
    if ran < len(results):
        print("The rest were NOT verified. Missing dependencies or a bad checkpoint is not a pass.")
    return worst


if __name__ == "__main__":
    sys.exit(main())
