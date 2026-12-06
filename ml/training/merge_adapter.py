"""Merge a trained LoRA adapter into base weights, producing a standalone checkpoint.

Run as its own process so the merge peak memory does not stack on top of training.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

import torch  # noqa: E402
from transformers import AutoModelForSeq2SeqLM, AutoModelForSequenceClassification, AutoTokenizer  # noqa: E402

LABELS = ["syntax", "runtime", "logic", "security", "no_error"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-type", choices=["codebert", "codet5"], required=True)
    parser.add_argument("--pretrained-model", required=True)
    parser.add_argument("--adapter", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(1)

    from peft import PeftModel
    if args.model_type == "codebert":
        base = AutoModelForSequenceClassification.from_pretrained(args.pretrained_model, num_labels=len(LABELS))
    else:
        base = AutoModelForSeq2SeqLM.from_pretrained(args.pretrained_model)
    merged = PeftModel.from_pretrained(base, args.adapter).merge_and_unload()
    args.output.mkdir(parents=True, exist_ok=True)
    merged.save_pretrained(args.output)
    tokenizer = AutoTokenizer.from_pretrained(args.adapter if (args.adapter / "tokenizer_config.json").exists()
                                              else args.pretrained_model)
    tokenizer.save_pretrained(args.output)
    if args.model_type == "codebert":
        (args.output / "label_map.json").write_text(
            json.dumps({str(i): label for i, label in enumerate(LABELS)}, indent=2))
    print(json.dumps({"event": "merged", "output": str(args.output),
                      "completed_at": datetime.now(timezone.utc).isoformat()}))


if __name__ == "__main__":
    main()
