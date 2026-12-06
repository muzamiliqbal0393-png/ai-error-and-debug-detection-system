"""Export only accepted feedback that a reviewer explicitly marked eligible."""
import argparse
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.database.models import DeveloperFeedback
from app.database.session import SessionLocal
from ml.datasets.schema import make_record
from ml.preprocessing.preprocess import enrich, split_records, write_jsonl
from sqlalchemy import select


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    with SessionLocal() as db:
        records = db.scalars(select(DeveloperFeedback).where(DeveloperFeedback.eligible_for_training.is_(True), DeveloperFeedback.reviewed.is_(True), DeveloperFeedback.action == "accepted")).all()
        samples = [make_record(dataset="reviewed_developer_feedback", source_id=r.id, language="Python",
            buggy_code=r.original_code, fixed_code=r.fixed_code, error_type=r.error_type,
            explanation="Developer-accepted fix approved by a separate reviewer.", label_source="reviewed_feedback") for r in records]
    samples = [enrich(r) for r in samples if r]
    if not samples:
        raise SystemExit("No reviewed, eligible accepted fixes found; no training records were created")
    splits = split_records(samples)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, items in splits.items():
        write_jsonl(args.output_dir / f"{name}.jsonl", items)
    print(json.dumps({"exported": len(samples), "splits": {k: len(v) for k, v in splits.items()}}))


if __name__ == "__main__":
    main()
