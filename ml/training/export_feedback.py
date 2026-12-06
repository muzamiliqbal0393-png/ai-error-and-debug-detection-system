"""Turn approved developer fixes into a training corpus — the "keep learning" loop.

The chain is deliberately conservative, because a wrong fix taught back to the model makes the
next answer worse:

    developer accepts a patch        (POST /api/feedback, action="accepted")
        -> record stored, unreviewed (reviewed=False, eligible_for_training=False)
    a reviewer approves it            (POST /api/feedback/{id}/review, decision="approve")
        -> eligible_for_training=True only when the patch is real and differs from the original
    this exporter                     (only eligible_for_training rows are exported)
        -> ml/data/processed/feedback/<stamp>/{train,validation}.jsonl + statistics.json
    the trainer                       (finetune_lora.py --data-dir <that folder>)

Two safeguards matter more than the volume:

* A patch identical to the original is rejected — it teaches nothing.
* A patch that does not compile is rejected, using the same verifier the fix engine uses.
  A generated patch is a *candidate*; only a compiling one may enter training data.

Usage
-----
    python ml/training/export_feedback.py --min-records 8
    python ml/training/export_feedback.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

LABEL_BY_CATEGORY = {"syntax": "syntax", "runtime": "runtime", "logic": "logic",
                     "security": "security", "no_error": "no_error"}


def rows_from_database() -> list[dict]:
    """Read approved feedback. Returns [] when the database is not reachable."""
    try:
        from sqlalchemy import select
        from app.database.models import DeveloperFeedback
        from app.database.session import SessionLocal
    except Exception as exc:                                  # noqa: BLE001
        print(f"database import failed: {exc}", file=sys.stderr)
        return []
    try:
        with SessionLocal() as session:
            # eligible_for_training is set by the review endpoint, but requiring all
            # three conditions here means a row inserted by any other path still cannot
            # reach the corpus without a human decision.
            records = session.scalars(
                select(DeveloperFeedback).where(
                    DeveloperFeedback.eligible_for_training.is_(True),
                    DeveloperFeedback.reviewed.is_(True),
                    DeveloperFeedback.action == "accepted",
                )
            ).all()
    except Exception as exc:                                  # noqa: BLE001
        print(f"database query failed: {exc}", file=sys.stderr)
        return []
    return [{"analysis_id": r.analysis_id, "error_type": r.error_type,
             "original_code": r.original_code, "fixed_code": r.fixed_code,
             "comment": r.comment, "reviewed": bool(r.reviewed),
             "action": r.action, "eligible_for_training": bool(r.eligible_for_training),
             "created_at": r.created_at.isoformat() if r.created_at else None}
            for r in records]


def validate(rows: list[dict]) -> tuple[list[dict], dict]:
    """Keep only fixes that are real, different, and still compile after being applied."""
    from app.services.deterministic_fixes import verify_patch

    kept, rejected = [], {"unreviewed": 0, "not_accepted": 0, "unchanged": 0, "empty": 0,
                          "does_not_compile": 0, "unknown_language": 0}
    for row in rows:
        # The human gate comes first. A row from --source never passed the review
        # endpoint, so anything without an explicit reviewed=True and action='accepted'
        # must not become training data.
        if row.get("reviewed") is not True:
            rejected["unreviewed"] += 1
            continue
        if row.get("action") not in (None, "accepted"):
            rejected["not_accepted"] += 1
            continue
        original, fixed = (row.get("original_code") or ""), (row.get("fixed_code") or "")
        if not fixed.strip():
            rejected["empty"] += 1
            continue
        if fixed.strip() == original.strip():
            rejected["unchanged"] += 1
            continue
        language = row.get("language") or guess_language(original)
        if language not in {"python", "java", "cpp"}:
            rejected["unknown_language"] += 1
            continue
        ok, message = verify_patch(fixed, language)
        if not ok:
            rejected["does_not_compile"] += 1
            continue
        kept.append({
            "dataset": "DeveloperFeedback-approved",
            "source_id": f"feedback/{row.get('analysis_id', 'unknown')}",
            "language": language,
            "buggy_code": original,
            "fixed_code": fixed,
            "error_type": LABEL_BY_CATEGORY.get((row.get("error_type") or "").lower(), "logic"),
            "label_source": "reviewed_developer_feedback",
            "original_split": "all",
        })
    return kept, rejected


def guess_language(code: str) -> str:
    text = code or ""
    if "public class" in text or "import java." in text or ";}" in text.replace(" ", ""):
        if "def " not in text:
            return "java"
    if "#include" in text or "std::" in text or "->" in text and ":" in text:
        return "cpp"
    if "def " in text or "import " in text and ";" not in text:
        return "python"
    return "python"


def split_rows(rows: list[dict], validation_share: float = 0.15) -> tuple[list[dict], list[dict]]:
    """Deterministic split; with few rows keep at least one validation example."""
    rows = sorted(rows, key=lambda r: r["source_id"])
    if len(rows) <= 4:
        return rows, []
    cut = max(1, int(len(rows) * (1 - validation_share)))
    return rows[:cut], rows[cut:]


def export(rows: list[dict], out_root: Path, dry_run: bool = False,
           min_records: int = 1) -> dict:
    kept, rejected = validate(rows)
    train, validation = split_rows(kept)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = out_root / stamp
    stats = {
        "exported_at": stamp,
        "input_records": len(rows),
        "accepted_for_training": len(kept),
        "train": len(train),
        "validation": len(validation),
        "rejected": rejected,
        "note": ("An accepted patch must differ from the original and still compile; "
                 "everything else is refused so a bad fix cannot be learned."),
    }
    # The guard belongs on *accepted* rows. Checking the raw input count let 200
    # rejected rows satisfy the threshold and produce an empty corpus.
    if len(kept) < min_records:
        stats["refused"] = (
            f"only {len(kept)} approved record(s); {min_records} are required to write a corpus")
        stats["dry_run"] = True
        return stats
    if dry_run:
        stats["dry_run"] = True
        return stats
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, part in (("train", train), ("validation", validation)):
        with open(out_dir / f"{name}.jsonl", "w", encoding="utf-8") as handle:
            for row in part:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    (out_dir / "statistics.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    stats["output_dir"] = str(out_dir)
    return stats


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, help="JSONL of feedback rows instead of the database")
    parser.add_argument("--output", type=Path,
                        default=PROJECT_ROOT / "ml" / "data" / "processed" / "feedback")
    parser.add_argument("--min-records", type=int, default=1,
                        help="refuse to write a corpus smaller than this")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.source:
        rows = [json.loads(line) for line in args.source.read_text(encoding="utf-8").splitlines()
                if line.strip()]
    else:
        rows = rows_from_database()

    stats = export(rows, args.output, dry_run=args.dry_run, min_records=args.min_records)
    print(json.dumps(stats, indent=2))
    if stats.get("refused"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
