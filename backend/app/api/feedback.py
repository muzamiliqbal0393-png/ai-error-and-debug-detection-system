from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from app.core.security import require_role
from sqlalchemy.orm import Session

from app.database.models import DeveloperFeedback
from app.database.session import get_db

router = APIRouter(prefix="/api", tags=["controlled feedback review"])


class ReviewRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str | None = None


def _serialize(db: Session, record: DeveloperFeedback) -> dict:
    """Everything a reviewer needs to judge a fix: language, diff, and why it is in the queue."""
    from app.database.models import Analysis

    analysis = db.get(Analysis, record.analysis_id)
    original = record.original_code or ""
    fixed = record.fixed_code or ""
    changed = [line for line in fixed.splitlines() if line not in original.splitlines()]
    removed = [line for line in original.splitlines() if line not in fixed.splitlines()]
    return {
        "id": record.id,
        "analysis_id": record.analysis_id,
        "analysis_filename": analysis.filename if analysis else None,
        "language": analysis.language if analysis else None,
        "action": record.action,
        "error_type": record.error_type,
        "original_code": original,
        "fixed_code": fixed,
        "added_lines": changed[:40],
        "removed_lines": removed[:40],
        "diff_lines": len(changed) + len(removed),
        "comment": record.comment,
        "reviewed": record.reviewed,
        "eligible_for_training": record.eligible_for_training,
        "created_at": record.created_at.isoformat() if record.created_at else None,
    }


@router.get("/feedback")
def list_feedback(reviewed: bool = False, db: Session = Depends(get_db)):
    records = db.scalars(select(DeveloperFeedback).where(DeveloperFeedback.reviewed == reviewed).order_by(DeveloperFeedback.created_at.desc()).limit(200)).all()
    return {"items": [_serialize(db, r) for r in records]}


@router.post("/feedback/{feedback_id}/review", dependencies=[Depends(require_role("reviewer"))])
def review(feedback_id: str, request: ReviewRequest, db: Session = Depends(get_db)):
    record = db.get(DeveloperFeedback, feedback_id)
    if not record:
        raise HTTPException(404, "Feedback record not found")
    record.reviewed = True
    # Must match ml/training/export_feedback.py exactly, or the queue would promise a fix into
    # the corpus that the exporter then throws away. Comparison is whitespace-insensitive:
    # re-indenting a line is not a fix.
    fixed, original = (record.fixed_code or "").strip(), (record.original_code or "").strip()
    record.eligible_for_training = (request.decision == "approve"
                                    and record.action == "accepted"
                                    and bool(fixed)
                                    and fixed != original)
    if request.comment:
        record.comment = (record.comment + "\n" if record.comment else "") + f"[review] {request.comment}"
    db.commit()
    if record.eligible_for_training:
        try:
            from app.services.self_learning import get_learner
            get_learner().learn_from_feedback(
                record.original_code or "", record.fixed_code or "", record.error_type or "runtime", "accepted", origin="review"
            )
        except Exception:
            pass
    return {"id": record.id, "reviewed": True, "eligible_for_training": record.eligible_for_training}
