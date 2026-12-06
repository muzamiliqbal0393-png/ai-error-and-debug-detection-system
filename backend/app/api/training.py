import importlib.util
from pathlib import Path
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import require_role
from app.database.models import TrainingRecord
from app.database.session import get_db
from app.schemas.analysis import TrainRequest
from app.services.job_manager import run_training_job

router = APIRouter(prefix="/api", tags=["training"])


@router.post("/train", status_code=202, dependencies=[Depends(require_role("admin"))])
def train(request: TrainRequest, background: BackgroundTasks, db: Session = Depends(get_db)):
    if get_settings().serverless_mode:
        raise HTTPException(503, "Training is disabled in the limited serverless demo. Use a persistent worker with the documented ML environment; no training job was queued.")
    missing = [name for name in ("torch", "transformers", "sklearn") if not importlib.util.find_spec(name)]
    if missing:
        raise HTTPException(409, f"Training dependencies are not installed: {', '.join(missing)}. Install requirements-ml.txt in the ML virtual environment.")
    root = get_settings().project_root.resolve()
    candidate = (root / request.dataset_path).resolve() if not Path(request.dataset_path).is_absolute() else Path(request.dataset_path).resolve()
    allowed = (root / "ml" / "data" / "processed").resolve()
    if allowed not in candidate.parents and candidate != allowed:
        raise HTTPException(400, "dataset_path must be inside ml/data/processed")
    if not candidate.is_dir() or not (candidate / "train.jsonl").exists() or not (candidate / "validation.jsonl").exists():
        raise HTTPException(409, "The dataset directory must contain actual train.jsonl and validation.jsonl files")
    parameters = request.model_dump()
    job = TrainingRecord(model_name=request.model_type, dataset_path=str(candidate), parameters=parameters)
    db.add(job)
    db.commit()
    background.add_task(run_training_job, job.id)
    return {"job_id": job.id, "status": "queued", "message": "Real training subprocess queued. Epochs and metrics appear only after the trainer emits them."}


@router.get("/train/status")
def status(training_id: str | None = Query(None), db: Session = Depends(get_db)):
    if training_id:
        job = db.get(TrainingRecord, training_id)
        if not job:
            raise HTTPException(404, "Training job not found")
        return serialize_job(job)
    jobs = db.scalars(select(TrainingRecord).order_by(TrainingRecord.created_at.desc()).limit(30)).all()
    return {"items": [serialize_job(job) for job in jobs]}


def serialize_job(job):
    return {"id": job.id, "model_name": job.model_name, "dataset_path": job.dataset_path,
        "status": job.status, "parameters": job.parameters, "logs": job.logs,
        "metrics": job.metrics, "checkpoint_path": job.checkpoint_path,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None}
