import json
from pathlib import Path
from fastapi import APIRouter
from sqlalchemy import select

from app.core.config import get_settings
from app.database.models import ModelInformation
from app.database.session import SessionLocal
from app.services.ai_runtime import get_runtime
from ml.training.validate_checkpoint import validate as validate_checkpoint

router = APIRouter(prefix="/api", tags=["models and metrics"])

_ABSOLUTE_HINTS = ("/ml/checkpoints/", "/ml/data/", "/Users/", "/home/", "/vercel/path0", "/var/folders/")


def _public_checkpoint_name(value: str | None) -> str:
    """Reduce a checkpoint or dataset path to a name that is safe to publish.

    Found by walking the live site: /api/metrics was publishing absolute host paths. A reader of the API
    needs to know *which* checkpoint was measured, not where the server keeps it.
    """
    if not value:
        return ""
    text = str(value).replace("\\", "/").rstrip("/")
    for hint in _ABSOLUTE_HINTS:
        marker = hint.rstrip("/")
        index = text.find(marker)
        if index != -1:
            text = text[index + len(marker) + 1:]
            break
    parts = [part for part in text.split("/") if part and part not in {".", ".."}]
    if not parts:
        return ""
    # A dataset file is published by its own name; a checkpoint keeps its parent so two adapters named
    # "adapter" stay distinguishable.
    if parts[-1] != "adapter":
        return parts[-1]
    return f"{parts[-2]}/{parts[-1]}" if len(parts) >= 2 else parts[-1]


@router.get("/models")
def models():
    runtime = get_runtime().status()
    with SessionLocal() as db:
        records = db.scalars(select(ModelInformation)).all()
        items = []
        for record in records:
            items.append({"name": record.name, "provider_id": record.provider_id, "task": record.task,
                          "database_status": record.status, "checkpoint_path": record.checkpoint_path,
                          "fallback": record.metadata_json.get("fallback"), "runtime": runtime["models"].get(record.name)})
    root = get_settings().project_root
    checkpoints = []
    # A PEFT LoRA checkpoint is an `adapter/` directory containing adapter_config.json.
    # Scanning for `config.json` here reported zero checkpoints even though six adapters
    # were present, which made the UI look like nothing had ever been trained.
    for adapter in sorted((root / "ml" / "checkpoints").glob("*/adapter")):
        if not adapter.is_dir() or not (adapter / "adapter_config.json").exists():
            continue
        metadata = adapter / "metrics.json"
        report = validate_checkpoint(adapter)
        checkpoints.append({
            "name": adapter.parent.name,
            "path": adapter.relative_to(root).as_posix(),
            "kind": report.kind,
            "valid": report.valid,
            "problems": report.problems,
            "warnings": report.warnings,
            "weights_bytes": report.weights_bytes,
            "class_count": report.class_count,
            "integrity_matches": report.integrity_matches,
            "metrics": json.loads(metadata.read_text()) if metadata.exists() else None,
        })
    return {"items": items, "runtime": runtime, "checkpoints": checkpoints}


def _scrub_paths(value):
    """Recursively replace host paths with checkpoint-relative names, keeping every measured number."""
    if isinstance(value, dict):
        return {key: _scrub_paths(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub_paths(item) for item in value]
    if isinstance(value, str) and any(hint.rstrip("/") in value for hint in _ABSOLUTE_HINTS):
        return _public_checkpoint_name(value)
    return value


@router.get("/evaluation/benchmarks")
def benchmarks():
    """The measured comparisons, read from the evaluation artefacts — never recomputed or estimated.

    Each block names the file it came from and the split it was measured on, so a reader of the UI can go
    and check it. When a file is absent the block is omitted and the response says what is missing, rather
    than showing a placeholder number.
    """
    root = get_settings().project_root / "reports" / "evaluation"
    wanted = {
        "baseline_full_test": root / "baseline_metrics.json",
        "codebert_full_test": root / "codebert_metrics.json",
        "codet5_repair": root / "codet5_metrics.json",
        "hybrid_codebert": root / "full_test_codebert" / "comparison.json",
        "hybrid_tfidf": root / "full_test_tfidf" / "comparison.json",
        "python_tfidf": root / "python_tfidf" / "comparison.json",
        "python_codebert": root / "python" / "comparison.json",
        "python_parseable_codebert": root / "python_parseable" / "comparison.json",
    }
    blocks, missing = {}, []
    for name, path in wanted.items():
        if path.is_file():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                missing.append(f"{name}: {path.name} is not valid JSON")
                continue
            payload["_source"] = str(path.relative_to(get_settings().project_root))
            blocks[name] = payload
        else:
            missing.append(f"{name}: {path.relative_to(get_settings().project_root)} not produced yet")

    summary = []
    for name, block in blocks.items():
        if "systems" in block:                      # a three-way comparison
            for system, values in block["systems"].items():
                summary.append({
                    "run": name, "system": system, "records": block.get("records"),
                    "accuracy": values.get("accuracy"), "f1_macro": values.get("f1_macro"),
                    "f1_weighted": values.get("f1_weighted"),
                    "source": block["_source"]})
        elif "accuracy" in block:                   # a single classifier report
            summary.append({
                "run": name, "system": block.get("model", name), "records": block.get("records"),
                "accuracy": block.get("accuracy"), "f1_macro": block.get("f1_macro"),
                "f1_weighted": block.get("f1_weighted"), "source": block["_source"]})
        elif "exact_match" in block:                # the repair report
            summary.append({
                "run": name, "system": "codet5 repair", "records": block.get("records"),
                "exact_match": block.get("exact_match"), "parse_rate": block.get("parse_rate"),
                "source": block["_source"]})

    return {
        "status": "evaluated" if blocks else "not_evaluated",
        "generated_from": str((root).relative_to(get_settings().project_root)),
        "summary": summary,
        "blocks": blocks,
        "missing": missing,
        "note": ("Every value is copied from a JSON file written by ml/evaluation/*.py on an unseen split. "
                 "Nothing here is estimated, and a missing run is listed under 'missing' instead of being "
                 "filled in."),
    }


@router.get("/metrics")
def metrics():
    project_root = get_settings().project_root
    root = project_root / "reports" / "evaluation"
    files = {"codebert": root / "codebert_metrics.json", "codet5": root / "codet5_metrics.json", "comparison": root / "comparison.json"}
    result = {}
    for name, path in files.items():
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        # Paths inside a report are reduced to names before they leave the server.
        result[name] = _scrub_paths(payload)

    ckpt_dir = project_root / "ml" / "checkpoints"
    latest_models = {}
    cb_hist = ckpt_dir / "codebert-v14" / "training_history.json"
    if cb_hist.exists():
        epochs = json.loads(cb_hist.read_text(encoding="utf-8"))
        if isinstance(epochs, list) and epochs:
            val = epochs[-1].get("validation") or {}
            latest_models["CodeBERT LoRA (codebert-v14, Colab T4)"] = {
                "scope": "5-class classification (syntax, runtime, logic, security, no_error)",
                "records": val.get("records"),
                "accuracy": val.get("accuracy"),
                "f1_macro": val.get("f1_macro"),
                "precision_macro": val.get("precision_macro"),
                "recall_macro": val.get("recall_macro"),
            }
    for key, fname, title in (
        ("security_3lang", "security-3lang-tfidf.json", "3-Lang Security Classifier (Python, Java, C++)"),
        ("defect_3lang", "defect-3lang-tfidf.json", "3-Lang 5-Class Defect Classifier (Python, Java, C++)"),
    ):
        meta_file = ckpt_dir / fname
        if meta_file.exists():
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            held = (meta.get("metrics") or {}).get("heldout_split") or {}
            latest_models[title] = {
                "scope": meta.get("scope"),
                "records": held.get("records"),
                "accuracy": held.get("accuracy"),
                "f1_macro": held.get("f1_macro") or held.get("f1_security"),
                "precision_macro": held.get("precision_security"),
                "recall_macro": held.get("recall_security"),
            }
    if latest_models:
        result["latest_models"] = _scrub_paths(latest_models)

    if not result:
        return {"status": "not_evaluated", "message": "No evaluation report exists. Run ml/evaluation/evaluate.py on a held-out test set; no performance values are shown.", "artifacts": {}}
    return {"status": "evaluated", **result, "artifacts": result}


@router.get("/learning/status")
def learning_status():
    """Report real incremental self-learning progress from user analyses & accepted fixes."""
    from app.services.self_learning import get_learner
    return get_learner().status()


@router.post("/learning/sync")
def learning_sync():
    """Synchronize the online adaptive learner from stored PostgreSQL/SQLite analyses and accepted fixes."""
    from app.services.self_learning import get_learner
    with SessionLocal() as db:
        return get_learner().sync_from_database(db)
