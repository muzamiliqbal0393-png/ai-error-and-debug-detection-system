"""Checkpoint integrity validation.

The rule this module enforces: **a checkpoint that cannot be verified is not usable.**
Nothing here manufactures files or defaults a missing metric to a plausible number.

A checkpoint is only reported as `valid` when every one of these holds:

1. the directory exists and is readable
2. the weights file is present and non-trivial in size
3. a tokenizer is present (a model that cannot tokenise cannot serve a request)
4. `label_map.json` exists for classification checkpoints and maps every expected class
5. `metrics.json` (when required) exists and the numbers in it are finite and in range
6. the base model recorded in `adapter_config.json` is a real identifier

Integrity metadata is written next to the weights so a later reader can detect truncation
or corruption without re-running training:

    {"files": {"adapter_model.safetensors": {"sha256": "...", "bytes": 123}}, ...}

Usage:
    python -m ml.training.validate_checkpoint ml/checkpoints/codebert-v4/adapter
    python -m ml.training.validate_checkpoint --all ml/checkpoints
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path

CLASSIFICATION_CLASSES = ("syntax", "runtime", "logic", "security", "no_error")

# A weights file smaller than this cannot contain a trained adapter for any supported
# base model; used to catch truncated downloads and empty commits.
MIN_WEIGHT_BYTES = 100 * 1024

WEIGHT_FILES = ("adapter_model.safetensors", "adapter_model.bin", "pytorch_model.bin")
TOKENIZER_FILES = (
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.json",
    "merges.txt",
    "special_tokens_map.json",
)
REQUIRED_FILES = ("adapter_config.json",)


@dataclass
class CheckpointReport:
    path: str
    kind: str
    valid: bool
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    files: dict[str, int] = field(default_factory=dict)
    weights_bytes: int = 0
    class_count: int = 0
    metrics_present: bool = False
    integrity_matches: bool | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def write_integrity_manifest(checkpoint_dir: Path) -> dict:
    """Record sha256 + byte size for every file worth protecting."""
    checkpoint_dir = Path(checkpoint_dir)
    entries: dict[str, dict] = {}
    for name in sorted(p.name for p in checkpoint_dir.iterdir() if p.is_file()):
        if name in {"integrity.json"}:
            continue
        path = checkpoint_dir / name
        entries[name] = {"sha256": sha256_of(path), "bytes": path.stat().st_size}
    manifest = {"algorithm": "sha256", "files": entries}
    (checkpoint_dir / "integrity.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def _finite_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate(checkpoint_dir: str | Path, *, require_metrics: bool = False,
             expected_classes: tuple[str, ...] = CLASSIFICATION_CLASSES) -> CheckpointReport:
    """Inspect a checkpoint directory. Never raises for a bad checkpoint: it reports."""
    path = Path(checkpoint_dir)
    if not path.exists():
        return CheckpointReport(str(path), "missing", False, problems=["directory does not exist"])
    if not path.is_dir():
        return CheckpointReport(str(path), "invalid", False, problems=["path is not a directory"])

    files = {p.name: p.stat().st_size for p in path.iterdir() if p.is_file()}
    config_path = path / "adapter_config.json"

    report = CheckpointReport(path=str(path), kind="unknown", valid=True, files=files)

    # --- 1. adapter configuration -------------------------------------------------
    if not config_path.is_file():
        report.problems.append("adapter_config.json is missing: this is not a PEFT adapter directory")
        report.valid = False
        return report

    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        report.problems.append(f"adapter_config.json is not valid JSON: {exc}")
        report.valid = False
        return report

    base = config.get("base_model_name_or_path")
    if not base or not isinstance(base, str) or "/" not in base:
        report.problems.append(
            f"adapter_config.json has no usable base_model_name_or_path (got {base!r})")
        report.valid = False
    else:
        report.kind = f"lora:{base}"

    # --- 2. weights ---------------------------------------------------------------
    weights = [name for name in WEIGHT_FILES if name in files]
    if not weights:
        report.problems.append("no adapter weights found (expected adapter_model.safetensors)")
        report.valid = False
    else:
        report.weights_bytes = files[weights[0]]
        if report.weights_bytes < MIN_WEIGHT_BYTES:
            report.problems.append(
                f"{weights[0]} is only {report.weights_bytes} bytes; a trained adapter is larger than "
                f"{MIN_WEIGHT_BYTES} bytes — this looks truncated or placeholder")
            report.valid = False

    # --- 3. tokenizer -------------------------------------------------------------
    if not any(name in files for name in TOKENIZER_FILES):
        report.problems.append("no tokenizer files: the model could not tokenise a request")
        report.valid = False

    # --- 4. label map -------------------------------------------------------------
    label_path = path / "label_map.json"
    if label_path.is_file():
        try:
            label_map = json.loads(label_path.read_text(encoding="utf-8"))
            labels = set(str(value) for value in label_map.values())
            report.class_count = len(label_map)
            missing = set(expected_classes) - labels
            if missing:
                report.problems.append(
                    f"label_map.json is missing classes: {sorted(missing)}")
                report.valid = False
            if len(label_map) != len(labels):
                report.warnings.append("label_map.json has duplicate class names")
        except (OSError, json.JSONDecodeError) as exc:
            report.problems.append(f"label_map.json is not valid JSON: {exc}")
            report.valid = False
    elif require_metrics:
        report.problems.append("label_map.json is missing for a classification checkpoint")
        report.valid = False

    # --- 5. metrics ---------------------------------------------------------------
    metrics_path = path / "metrics.json"
    report.metrics_present = metrics_path.is_file()
    if report.metrics_present:
        try:
            metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
            for key in ("accuracy", "f1_macro"):
                if key in metrics:
                    if not _finite_number(metrics[key]):
                        report.problems.append(f"metrics.json {key} is not a finite number")
                        report.valid = False
                    elif not 0.0 <= metrics[key] <= 1.0:
                        report.problems.append(f"metrics.json {key}={metrics[key]} is outside 0..1")
                        report.valid = False
            for key in ("accuracy", "f1_macro", "precision_macro", "recall_macro"):
                if key in metrics and _finite_number(metrics[key]) and metrics[key] == 0.0:
                    report.warnings.append(
                        f"metrics.json {key} is 0.0 — this checkpoint is not useful as a detector")
        except (OSError, json.JSONDecodeError) as exc:
            report.problems.append(f"metrics.json is not valid JSON: {exc}")
            report.valid = False
    elif require_metrics:
        report.problems.append("metrics.json is missing: training has not been evaluated")
        report.valid = False

    # --- 6. integrity manifest (advisory) -----------------------------------------
    integrity_path = path / "integrity.json"
    if integrity_path.is_file():
        try:
            manifest = json.loads(integrity_path.read_text(encoding="utf-8"))["files"]
            mismatches = []
            for name, expected in manifest.items():
                candidate = path / name
                if not candidate.is_file():
                    mismatches.append(f"{name} missing")
                    continue
                if candidate.stat().st_size != expected.get("bytes"):
                    mismatches.append(f"{name} size changed")
                    continue
                if sha256_of(candidate) != expected.get("sha256"):
                    mismatches.append(f"{name} hash changed")
            report.integrity_matches = not mismatches
            if mismatches:
                report.problems.append("integrity check failed: " + "; ".join(mismatches))
                report.valid = False
        except (OSError, KeyError, json.JSONDecodeError) as exc:
            report.warnings.append(f"integrity.json could not be read: {exc}")
    else:
        report.integrity_matches = None
        report.warnings.append(
            "no integrity.json: run `python -m ml.training.validate_checkpoint --write-manifest DIR` "
            "to make truncation detectable")

    return report


def validate_all(root: str | Path, *, require_metrics: bool = False) -> list[CheckpointReport]:
    root = Path(root)
    reports = []
    for adapter in sorted(root.glob("*/adapter")):
        reports.append(validate(adapter, require_metrics=require_metrics))
    return reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", help="checkpoint directory (…/adapter)")
    parser.add_argument("--all", metavar="ROOT", help="validate every */adapter under ROOT")
    parser.add_argument("--require-metrics", action="store_true",
                        help="fail when metrics.json is absent (use after a real training run)")
    parser.add_argument("--write-manifest", action="store_true",
                        help="write integrity.json for the given checkpoint, then validate")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    if args.write_manifest:
        if not args.path:
            parser.error("--write-manifest needs a path")
        write_integrity_manifest(Path(args.path))
        print(f"wrote {Path(args.path) / 'integrity.json'}")

    if args.all:
        reports = validate_all(args.all, require_metrics=args.require_metrics)
    elif args.path:
        reports = [validate(args.path, require_metrics=args.require_metrics)]
    else:
        parser.error("give a path or --all ROOT")

    if args.json:
        print(json.dumps([r.as_dict() for r in reports], indent=2))
    else:
        for report in reports:
            status = "VALID  " if report.valid else "INVALID"
            print(f"{status} {report.path}")
            print(f"        kind={report.kind} weights={report.weights_bytes} bytes "
                  f"classes={report.class_count} metrics={report.metrics_present} "
                  f"integrity={report.integrity_matches}")
            for problem in report.problems:
                print(f"        FAIL: {problem}")
            for warning in report.warnings:
                print(f"        warn: {warning}")

    return 0 if all(r.valid for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
