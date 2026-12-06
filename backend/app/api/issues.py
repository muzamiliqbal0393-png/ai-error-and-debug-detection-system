"""Flat issue list over stored findings, and the report catalogue.

`/api/issues` exists because a reviewer wants one queue of defects across analyses, not a tree.
`/api/reports` never stores a file: it lists the download URLs the API already serves, so a
listed URL always works.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.database.models import Analysis, DetectedError
from app.database.session import get_db

issues_router = APIRouter(prefix="/api/issues", tags=["issues"])
reports_router = APIRouter(prefix="/api/reports", tags=["reports"])

ISSUE_NOTE = ("Flat view over detected_errors joined to their analysis. Read-only: findings are "
              "produced by analysis runs, and fixes are suggested there.")


def _issue(error: DetectedError) -> dict:
    return {
        "id": error.id, "analysis_id": error.analysis_id, "fingerprint": error.fingerprint,
        "category": error.category, "severity": error.severity, "line": error.line,
        "column": error.column, "code": error.code, "description": error.description,
        "reason": error.reason, "suggestion": error.suggestion, "source": error.source,
        "confidence": error.confidence,
        "language": error.analysis.language if error.analysis else None,
        "filename": error.analysis.filename if error.analysis else None,
        "created_at": error.analysis.created_at.isoformat() if error.analysis and error.analysis.created_at else None,
        "report_url": f"/analysis/{error.analysis_id}",
    }


@issues_router.get("")
def list_issues(severity: str = "", category: str = "", language: str = "", source: str = "",
                q: str = "", limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                db: Session = Depends(get_db)):
    query = (select(DetectedError)
             .join(Analysis, Analysis.id == DetectedError.analysis_id)
             .options(selectinload(DetectedError.analysis))
             .order_by(Analysis.created_at.desc(), DetectedError.line))
    if severity:
        query = query.where(DetectedError.severity == severity)
    if category:
        query = query.where(DetectedError.category == category)
    if source:
        query = query.where(DetectedError.source == source)
    if language:
        query = query.where(Analysis.language == language)
    if q:
        like = f"%{q[:100]}%"
        query = query.where(DetectedError.description.like(like))
    rows = db.scalars(query.offset(offset).limit(limit)).all()
    return {"items": [_issue(row) for row in rows], "note": ISSUE_NOTE,
            "limit": limit, "offset": offset}


@issues_router.get("/{issue_id}")
def issue_detail(issue_id: str, db: Session = Depends(get_db)):
    error = db.get(DetectedError, issue_id)
    if error is None:
        raise HTTPException(404, "Issue not found")
    payload = _issue(error)
    payload["suggested_fixes"] = [
        {"id": fix.id, "original_code": fix.original_code, "fixed_code": fix.fixed_code,
         "source": fix.fix_source, "status": fix.status,
         "created_at": fix.created_at.isoformat() if fix.created_at else None}
        for fix in sorted(error.fixes, key=lambda item: item.created_at, reverse=True)
    ]
    payload["note"] = ISSUE_NOTE
    return payload


@reports_router.get("")
def list_reports(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                 db: Session = Depends(get_db)):
    rows = db.scalars(select(Analysis).order_by(Analysis.created_at.desc())
                      .offset(offset).limit(limit)).all()
    items = []
    for row in rows:
        items.append({
            "analysis_id": row.id,
            "filename": row.filename,
            "language": row.language,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "findings": (row.summary or {}).get("total", len(row.errors)),
            "pdf": f"/api/history/{row.id}/report.pdf",
            "markdown": f"/api/history/{row.id}/report.md",
        })
    return {"items": items, "limit": limit, "offset": offset, "storage": "generated_on_demand",
            "note": "No report file is stored; each URL renders the persisted analysis when requested."}
