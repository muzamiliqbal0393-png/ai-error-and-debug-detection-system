"""Normalize actual dataset files into unified JSONL with deterministic, grouped splits."""
import argparse
import ast
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import re
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from ml.datasets.adapters.big_vul import BigVulAdapter
from ml.datasets.adapters.bugsinpy import BugsInPyAdapter
from ml.datasets.adapters.codexglue import CodeXGLUEAdapter
from ml.datasets.adapters.defects4j import Defects4JAdapter
from ml.datasets.adapters.devign import DevignAdapter
from ml.datasets.adapters.juliet import JulietAdapter
from ml.datasets.adapters.manysstubs4j import ManySStuBs4JAdapter
from ml.datasets.adapters.quixbugs import QuixBugsAdapter
from ml.datasets.schema import content_hash

ADAPTERS = {
    "bugsinpy": (BugsInPyAdapter, ("bugsinpy",)),
    "defects4j": (Defects4JAdapter, ("defects4j",)),
    "quixbugs": (QuixBugsAdapter, ("quixbugs",)),
    "juliet": (JulietAdapter, ("juliet",)),
    "codexglue": (CodeXGLUEAdapter, ("codexglue", "code_x_glue")),
    "devign": (DevignAdapter, ("devign",)),
    "big-vul": (BigVulAdapter, ("big-vul", "big_vul", "bigvul")),
    "manysstubs4j": (ManySStuBs4JAdapter, ("manysstubs4j", "many_sstubs_4j", "minesstubs")),
}


def discover_root(raw_root: Path, slug: str):
    aliases = ADAPTERS[slug][1]
    direct = [p for p in raw_root.iterdir() if p.is_dir() and any(alias in p.name.lower() for alias in aliases)] if raw_root.exists() else []
    if direct:
        return sorted(direct, key=lambda p: len(p.name))[0]
    if raw_root.exists() and any(raw_root.iterdir()):
        # Allows --raw-root to point directly to a dataset root.
        return raw_root
    raise FileNotFoundError(f"No raw directory for {slug} under {raw_root}")


def tokenize_code(code: str):
    return re.findall(r"[A-Za-z_]\w*|\d+(?:\.\d+)?|==|!=|<=|>=|->|::|\+\+|--|&&|\|\||[^\s]", code)


def ast_representation(code: str, language: str):
    if language == "python":
        try:
            return ast.dump(ast.parse(code), annotate_fields=False, include_attributes=False)
        except (SyntaxError, ValueError) as exc:
            return None
    try:
        from tree_sitter import Language, Parser
        if language == "java":
            import tree_sitter_java
            grammar = Language(tree_sitter_java.language())
        elif language in {"cpp", "c"}:
            import tree_sitter_cpp
            grammar = Language(tree_sitter_cpp.language())
        else:
            return None
        try:
            parser = Parser(grammar)
        except TypeError:
            parser = Parser()
            parser.set_language(grammar)
        return str(parser.parse(code.encode("utf-8")).root_node)
    except (ImportError, AttributeError, TypeError):
        return None


def enrich(record):
    record = dict(record)
    record["tokens"] = tokenize_code(record["buggy_code"])
    if record.get("fixed_code"):
        record["fixed_tokens"] = tokenize_code(record["fixed_code"])
    tree = ast_representation(record["buggy_code"], record["language"])
    record["ast"] = tree
    record["ast_status"] = "generated" if tree else ("invalid_python" if record["language"] == "python" else "parser_unavailable_or_unsupported")
    record["content_hash"] = content_hash(record["language"], record["buggy_code"], record.get("fixed_code") or "")
    record["group_hash"] = hashlib.sha256((record["language"] + re.sub(r"\s+", " ", record["buggy_code"])).encode()).hexdigest()
    return record


def split_records(records, seed=42, validation_ratio=0.1, test_ratio=0.1):
    """Stratify by label and keep identical buggy code in one split to reduce leakage."""
    groups = defaultdict(list)
    for record in records:
        groups[(record["error_type"], record["group_hash"])].append(record)
    by_label = defaultdict(list)
    for (label, group), items in groups.items():
        by_label[label].append((group, items))
    splits = {"train": [], "validation": [], "test": []}
    rng = random.Random(seed)
    for label, label_groups in by_label.items():
        rng.shuffle(label_groups)
        n = len(label_groups)
        if n >= 3:
            test_n = max(1, int(n * test_ratio))
            validation_n = max(1, int(n * validation_ratio))
        elif n == 2:
            test_n, validation_n = 0, 1
        else:
            test_n, validation_n = 0, 0
        for index, (_, items) in enumerate(label_groups):
            target = "test" if index < test_n else "validation" if index < test_n + validation_n else "train"
            splits[target].extend(items)
    for items in splits.values():
        rng.shuffle(items)
    return splits


def write_jsonl(path, records):
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def process(slug, raw_root, output_dir, max_records=0, seed=42):
    adapter_class, _ = ADAPTERS[slug]
    dataset_root = discover_root(raw_root, slug)
    print(json.dumps({"event": "adapter_started", "dataset": slug, "root": str(dataset_root)}), flush=True)
    seen = set()
    records, duplicates, missing_code, missing_fixed = [], 0, 0, 0
    for index, raw in enumerate(adapter_class(dataset_root).records()):
        if max_records and index >= max_records:
            break
        if not raw or not raw.get("buggy_code"):
            missing_code += 1
            continue
        identity = content_hash(raw["language"], raw["buggy_code"], raw.get("fixed_code") or "")
        if identity in seen:
            duplicates += 1
            continue
        seen.add(identity)
        if raw["error_type"] != "no_error" and not raw.get("fixed_code"):
            missing_fixed += 1
        records.append(enrich(raw))
    if not records:
        raise RuntimeError(f"The {slug} adapter produced no valid records; inspect the raw release layout and logs.")
    splits = split_records(records, seed=seed)
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, items in splits.items():
        write_jsonl(output_dir / f"{name}.jsonl", items)
    write_jsonl(output_dir / "all.jsonl", records)
    stats = {
        "dataset": slug, "generated_at": datetime.now(timezone.utc).isoformat(),
        "raw_root": str(dataset_root), "total_records": len(records), "duplicates_removed": duplicates,
        "missing_buggy_code_dropped": missing_code, "classification_only_records": missing_fixed,
        "split_counts": {name: len(items) for name, items in splits.items()},
        "languages": dict(Counter(r["language"] for r in records)),
        "error_types": dict(Counter(r["error_type"] for r in records)),
        "severities": dict(Counter(r["severity"] for r in records)),
        "label_sources": dict(Counter(r["label_source"] for r in records)),
        "ast_generated": sum(r["ast_status"] == "generated" for r in records),
        "repair_pairs": sum(bool(r.get("fixed_code")) for r in records),
        "split_seed": seed, "split_method": "label-stratified group split on normalized buggy code",
        "notes": "No missing fixed code is synthesized. Severity values marked deterministic_heuristic are not official dataset annotations.",
    }
    (output_dir / "statistics.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(json.dumps({"event": "preprocessing_completed", **stats}, default=str), flush=True)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, choices=[*ADAPTERS, "all"])
    parser.add_argument("--raw-root", type=Path, default=PROJECT_ROOT / "ml" / "data" / "raw")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "ml" / "data" / "processed")
    parser.add_argument("--max-records", type=int, default=0, help="Optional import cap for hardware-constrained experiments; 0 means all")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.dataset == "all":
        combined = args.output_dir / "combined"
        all_records = []
        for slug in ADAPTERS:
            try:
                stats = process(slug, args.raw_root, args.output_dir / slug, args.max_records, args.seed)
                all_records.extend(read_jsonl(args.output_dir / slug / "all.jsonl"))
            except Exception as exc:
                print(json.dumps({"event": "dataset_skipped", "dataset": slug, "reason": str(exc)}), flush=True)
        if not all_records:
            raise RuntimeError("None of the eight datasets could be imported")
        unique = list({r["content_hash"]: r for r in all_records}.values())
        splits = split_records(unique, args.seed)
        combined.mkdir(parents=True, exist_ok=True)
        for name, items in splits.items():
            write_jsonl(combined / f"{name}.jsonl", items)
        write_jsonl(combined / "all.jsonl", unique)
        stats = {"dataset": "combined", "total_records": len(unique), "split_counts": {k: len(v) for k, v in splits.items()},
                 "languages": dict(Counter(r["language"] for r in unique)), "error_types": dict(Counter(r["error_type"] for r in unique))}
        (combined / "statistics.json").write_text(json.dumps(stats, indent=2))
    else:
        output = args.output_dir if args.output_dir.name == args.dataset else args.output_dir / args.dataset
        process(args.dataset, args.raw_root, output, args.max_records, args.seed)


def read_jsonl(path):
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


if __name__ == "__main__":
    main()
