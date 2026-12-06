"""Real subprocess jobs for preprocessing and fine-tuning, with durable status/log records."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from app.core.config import get_settings
from app.database.models import DatasetInformation, TrainingRecord
from app.database.session import SessionLocal

# A fine-tune needs far more memory than the web process serving the request. On the 2 GB reference
# host, starting a training subprocess from the UI took the whole server down with exit 137 (OOM)
# -- reproduced, and it is exactly the kind of failure an exhibition demo cannot afford. The child
# is therefore capped: it may use at most this share of RAM, and if it exceeds the cap it is killed
# with MemoryError while the API keeps serving. Raising the cap is a host decision, not a code one.
TRAINING_MEMORY_LIMIT_BYTES = 1_200 * 1024 * 1024


def _limit_child_resources() -> None:
    """Cap the training child's address space so it cannot OOM-kill the API.

    `RLIMIT_AS` is enforced by the kernel: the child gets MemoryError and dies on its own, with a
    readable traceback in the job log, instead of the OOM killer choosing a victim by heuristic
    (which, measured, was the API process).
    """
    try:
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        limit = TRAINING_MEMORY_LIMIT_BYTES
        if hard != resource.RLIM_INFINITY:
            limit = min(limit, hard)
        resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
    except Exception:
        # Never let the guard itself prevent a legitimate run; the job still gets a timeout.
        pass




def _utcnow():
    return datetime.now(timezone.utc)


def run_training_job(job_id: str):
    root = get_settings().project_root
    log_path = root / "reports" / "training" / f"{job_id}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as db:
        job = db.get(TrainingRecord, job_id)
        if not job:
            return
        job.status = "running"
        job.started_at = _utcnow()
        parameters = dict(job.parameters)
        dataset_path = job.dataset_path
        model_name = job.model_name
        output_dir = root / "ml" / "checkpoints" / f"{model_name}-{job_id[:8]}"
        db.commit()
    command = [
        sys.executable, str(root / "ml" / "training" / "train.py"),
        "--model-type", model_name, "--data-dir", dataset_path,
        "--output-dir", str(output_dir), "--epochs", str(parameters["epochs"]),
        "--batch-size", str(parameters["batch_size"]), "--learning-rate", str(parameters["learning_rate"]),
        "--max-length", str(parameters["max_length"]),
    ]
    if parameters.get("pretrained_model"):
        command += ["--pretrained-model", parameters["pretrained_model"]]
    status = "completed"
    process = None
    try:
        with log_path.open("w", encoding="utf-8") as log:
            log.write("COMMAND: " + " ".join(command) + "\n")
            log.flush()
            process = subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True, bufsize=1,
                                       preexec_fn=_limit_child_resources if os.name == "posix" else None)
            started = last_update = time.monotonic()
            for line in process.stdout:
                log.write(line)
                log.flush()
                now = time.monotonic()
                if now - last_update >= 1.0:
                    with SessionLocal() as progress_db:
                        progress_job = progress_db.get(TrainingRecord, job_id)
                        progress_job.logs = (log_path.read_text(errors="replace"))[-80_000:]
                        progress_db.commit()
                    last_update = now
                if now - started > 86400:
                    process.terminate()
                    raise TimeoutError("Training exceeded the 24-hour job limit")
            return_code = process.wait()
        if return_code != 0:
            status = "failed"
    except Exception as exc:
        status = "failed"
        if process and process.poll() is None:
            process.kill()
        with log_path.open("a", encoding="utf-8") as log:
            log.write(f"\nJOB ERROR: {exc}\n")
    with SessionLocal() as db:
        job = db.get(TrainingRecord, job_id)
        job.status = status
        job.completed_at = _utcnow()
        job.logs = log_path.read_text(errors="replace")[-80_000:] if log_path.exists() else ""
        metrics_file = output_dir / "metrics.json"
        if metrics_file.exists():
            job.metrics = json.loads(metrics_file.read_text())
        if status == "completed" and (output_dir / "config.json").exists():
            job.checkpoint_path = str(output_dir)
        db.commit()


def run_preprocessing_job(job_id: str, slug: str):
    root = get_settings().project_root
    log_path = root / "reports" / "training" / f"{job_id}.log"
    output_dir = root / "ml" / "data" / "processed" / slug
    command = [sys.executable, str(root / "ml" / "preprocessing" / "preprocess.py"),
               "--dataset", slug, "--raw-root", str(root / "ml" / "data" / "raw"),
               "--output-dir", str(output_dir)]
    with SessionLocal() as db:
        job = db.get(TrainingRecord, job_id)
        job.status = "running"
        job.started_at = _utcnow()
        dataset = db.query(DatasetInformation).filter_by(slug=slug).first()
        if dataset:
            dataset.status = "preprocessing"
        db.commit()
    status = "completed"
    try:
        with log_path.open("w", encoding="utf-8") as log:
            completed = subprocess.run(command, cwd=root, stdout=log, stderr=subprocess.STDOUT, text=True, timeout=21600)
        if completed.returncode != 0:
            status = "failed"
    except Exception as exc:
        status = "failed"
        log_path.write_text(f"JOB ERROR: {exc}\n")
    with SessionLocal() as db:
        job = db.get(TrainingRecord, job_id)
        job.status = status
        job.completed_at = _utcnow()
        job.logs = log_path.read_text(errors="replace")[-80_000:] if log_path.exists() else ""
        dataset = db.query(DatasetInformation).filter_by(slug=slug).first()
        stats_file = output_dir / "statistics.json"
        if dataset:
            dataset.status = "processed" if status == "completed" else "preprocessing_failed"
            dataset.processed_path = str(output_dir)
            if stats_file.exists():
                stats = json.loads(stats_file.read_text())
                dataset.records_count = stats.get("total_records", 0)
                job.metrics = stats
        db.commit()
