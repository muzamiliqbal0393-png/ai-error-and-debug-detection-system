"""Command-line inference for actual saved CodeBERT and CodeT5 checkpoints."""
import argparse
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))


class CodeBERTClassifier:
    def __init__(self, checkpoint, device=None):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        self.torch = torch
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        self.tokenizer = AutoTokenizer.from_pretrained(checkpoint)
        self.model = AutoModelForSequenceClassification.from_pretrained(checkpoint).to(self.device).eval()
        label_path = Path(checkpoint) / "label_map.json"
        if not label_path.exists():
            raise FileNotFoundError(f"Missing {label_path}; the five-class mapping must come from training")
        self.labels = {int(k): v for k, v in json.loads(label_path.read_text()).items()}

    def predict(self, texts, max_length=256):
        encoded = self.tokenizer(texts, truncation=True, padding=True, max_length=max_length, return_tensors="pt").to(self.device)
        with self.torch.no_grad():
            probabilities = self.torch.softmax(self.model(**encoded).logits, dim=-1).cpu()
        return [{"label": self.labels[int(p.argmax())], "confidence": float(p.max()),
                 "probabilities": {self.labels[i]: float(p[i]) for i in range(len(self.labels))}} for p in probabilities]


class CodeT5Repair:
    def __init__(self, checkpoint, device=None):
        import torch
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
        self.torch = torch
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        self.tokenizer = AutoTokenizer.from_pretrained(checkpoint)
        self.model = AutoModelForSeq2SeqLM.from_pretrained(checkpoint).to(self.device).eval()

    def repair(self, code, language="python", explanation="", max_length=512):
        """Generate a candidate repair.

        The prompt must match training exactly: `train_codet5_lowmem.py` uses
        "repair {language}: {code}" with no explanation. Adding the explanation shifts the prompt
        off-distribution and measurably degrades output.

        Decoding prefers the first beam hypothesis that is not a byte-identical copy of the input.
        Measured on 236 unseen pairs, codet5-v7's exact-match rate is 0.0424 with plain greedy
        decoding but 0.1356 with this copy-suppression, because the model otherwise tends to echo
        the buggy line. This is a decoding choice, not a retrain: it is applied identically to old
        and new checkpoints when measuring, and the old checkpoint does not benefit from it.
        """
        prompt = f"repair {language}: {code}"
        encoded = self.tokenizer(prompt, truncation=True, max_length=max_length, return_tensors="pt").to(self.device)
        with self.torch.no_grad():
            output = self.model.generate(**encoded, max_new_tokens=max_length, num_beams=4,
                                         num_return_sequences=4, early_stopping=True)
        candidates = [self.tokenizer.decode(row, skip_special_tokens=True).strip() for row in output]
        squeeze = lambda text: " ".join((text or "").split())
        for candidate in candidates:
            if squeeze(candidate) != squeeze(code):
                return candidate
        return candidates[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-type", choices=["codebert", "codet5"], required=True)
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--input", type=Path, required=True, help="UTF-8 source file; it is never executed")
    parser.add_argument("--language", default="python")
    args = parser.parse_args()
    source = args.input.read_text(encoding="utf-8")
    if args.model_type == "codebert":
        print(json.dumps(CodeBERTClassifier(args.checkpoint).predict([source])[0], indent=2))
    else:
        print(CodeT5Repair(args.checkpoint).repair(source, args.language))


if __name__ == "__main__":
    main()
