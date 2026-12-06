import json
from pathlib import Path
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import require_role
from app.core.registry import DATASETS
from app.database.models import DatasetInformation, TrainingRecord
from app.database.session import get_db
from app.services.job_manager import run_preprocessing_job

router = APIRouter(prefix="/api", tags=["datasets"])

# Directory name each adapter expects under ml/data/raw (see ml/datasets/adapters/).
RAW_DIRECTORIES = {
    "bugsinpy": "BugsInPy",
    "defects4j": "defects4j",
    "quixbugs": "QuixBugs",
    "juliet": "Juliet",
    "codexglue": "CodeXGLUE",
    "devign": "devign",
    "big-vul": "Big-Vul",
    "manysstubs4j": "ManySStuBs4J",
}


@router.get("/datasets")
def datasets(db: Session = Depends(get_db)):
    records = db.scalars(select(DatasetInformation).order_by(DatasetInformation.name)).all()
    root = get_settings().project_root
    items = []
    for item in records:
        stats = root / "ml" / "data" / "processed" / item.slug / "statistics.json"
        count = item.records_count
        status = item.status
        if stats.exists():
            data = json.loads(stats.read_text())
            count = data.get("total_records", count)
            if status == "not_imported":
                status = "processed"
        # A dataset is only "processed" when the statistics file AND the processed rows
        # both exist. Reporting a count from a statistics file whose records were deleted
        # would claim data the system does not have.
        processed_rows = None
        rows_path = root / "ml" / "data" / "processed" / item.slug / "all.jsonl"
        if rows_path.exists():
            processed_rows = sum(1 for line in rows_path.open(encoding="utf-8") if line.strip())
        elif stats.exists():
            status = "statistics_only"
            count = None

        # Raw files: tell the user whether they must still download the release.
        # The registry's documented clone location is the only authoritative path; a
        # fallback search would let one dataset's files answer for another.
        raw_dir = root / "ml" / "data" / "raw" / RAW_DIRECTORIES.get(item.slug, item.slug)
        raw_files = sum(1 for path in raw_dir.rglob("*") if path.is_file()) if raw_dir.is_dir() else 0

        items.append({"slug": item.slug, "name": item.name, "source_url": item.source_url,
            "languages": item.languages, "status": status, "records_count": count,
            "processed_rows": processed_rows, "raw_files_present": raw_files,
            "needs_download": raw_files == 0 and processed_rows is None,
            "description": item.description, "capabilities": item.capabilities,
            "import_hint": item.import_hint, "processed_path": item.processed_path})
    return {"items": items, "notice": "Status reflects local files only; inclusion in the registry does not mean a dataset has been downloaded."}


@router.get("/datasets/{slug}/samples")
def samples(slug: str, db: Session = Depends(get_db)):
    item = db.scalar(select(DatasetInformation).where(DatasetInformation.slug == slug))
    if not item:
        raise HTTPException(404, "Dataset not found")
    path = get_settings().project_root / "ml" / "data" / "processed" / slug / "train.jsonl"
    if not path.exists():
        raise HTTPException(404, "No processed training samples exist locally. Import and preprocess the dataset first.")
    records = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                records.append(json.loads(line))
            if len(records) == 5:
                break
    return {"dataset": slug, "samples": records, "actual_local_records": True}


@router.post("/datasets/{slug}/prepare", status_code=202, dependencies=[Depends(require_role("admin"))])
def prepare(slug: str, background: BackgroundTasks, db: Session = Depends(get_db)):
    if get_settings().serverless_mode:
        raise HTTPException(503, "Background dataset preprocessing is disabled in the limited serverless demo. Run the documented persistent preprocessing workflow locally or on a worker; no job was queued.")
    item = db.scalar(select(DatasetInformation).where(DatasetInformation.slug == slug))
    if not item:
        raise HTTPException(404, "Dataset not found")
    raw_root = get_settings().project_root / "ml" / "data" / "raw"
    if not raw_root.exists() or not any(raw_root.iterdir()):
        raise HTTPException(409, f"No local raw data found. Import instructions: {item.import_hint}")
    job = TrainingRecord(model_name=f"dataset:{slug}", dataset_path=str(raw_root), parameters={"adapter": slug})
    db.add(job)
    db.commit()
    background.add_task(run_preprocessing_job, job.id, slug)
    return {"job_id": job.id, "status": "queued", "message": "Real preprocessing job queued; poll /api/train/status."}
