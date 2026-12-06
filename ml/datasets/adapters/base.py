import csv
import json
from pathlib import Path


class BaseAdapter:
    name = "base"

    def __init__(self, root: Path):
        self.root = Path(root)

    def records(self):
        raise NotImplementedError

    def files(self, patterns):
        for pattern in patterns:
            yield from self.root.rglob(pattern)


def read_json_records(path: Path):
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
            yield from csv.DictReader(handle)
        return
    if path.suffix.lower() == ".jsonl":
        with path.open(encoding="utf-8-sig", errors="replace") as handle:
            for number, line in enumerate(handle, 1):
                if line.strip():
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"Invalid JSONL at {path}:{number}: {exc}") from exc
        return
    data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    if isinstance(data, list):
        yield from data
    elif isinstance(data, dict):
        for key in ("records", "data", "samples", "sstubs", "functions"):
            if isinstance(data.get(key), list):
                yield from data[key]
                return
        yield data


def first(item: dict, *keys, default=None):
    for key in keys:
        if key in item and item[key] is not None:
            return item[key]
    return default
