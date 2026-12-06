import json
from pathlib import Path
from torch.utils.data import Dataset

LABELS = ["syntax", "runtime", "logic", "security", "no_error"]


def read_jsonl(path):
    with Path(path).open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


class CodeClassificationDataset(Dataset):
    def __init__(self, path, tokenizer, max_length=256, label_to_id=None):
        self.records = read_jsonl(path)
        self.tokenizer = tokenizer
        self.max_length = max_length
        self.label_to_id = label_to_id or {label: i for i, label in enumerate(LABELS)}
        invalid = {r.get("error_type") for r in self.records} - set(self.label_to_id)
        if invalid:
            raise ValueError(f"Unknown labels in {path}: {sorted(invalid)}")

    def __len__(self):
        return len(self.records)

    def __getitem__(self, index):
        record = self.records[index]
        encoded = self.tokenizer(record["buggy_code"], truncation=True, max_length=self.max_length, padding="max_length", return_tensors="pt")
        return {key: value.squeeze(0) for key, value in encoded.items()} | {"labels": self.label_to_id[record["error_type"]]}


class CodeRepairDataset(Dataset):
    def __init__(self, path, tokenizer, max_length=512):
        self.records = [r for r in read_jsonl(path) if r.get("fixed_code") and r.get("error_type") != "no_error"]
        if not self.records:
            raise ValueError(f"No genuine buggy/fixed pairs exist in {path}; CodeT5 repair training cannot use classification-only records.")
        self.tokenizer = tokenizer
        self.max_length = max_length

    def __len__(self):
        return len(self.records)

    def __getitem__(self, index):
        record = self.records[index]
        prompt = f"repair {record['language']}: {record.get('explanation', '')}\n{record['buggy_code']}"
        source = self.tokenizer(prompt, truncation=True, max_length=self.max_length, padding="max_length", return_tensors="pt")
        target = self.tokenizer(text_target=record["fixed_code"], truncation=True, max_length=self.max_length, padding="max_length", return_tensors="pt")
        labels = target["input_ids"].squeeze(0)
        labels[labels == self.tokenizer.pad_token_id] = -100
        return {key: value.squeeze(0) for key, value in source.items()} | {"labels": labels}
