"""Saved multi-file (ZIP) project analyses.

The row stores what the analysis actually measured -- archive name and size, per-language counts,
totals, and the per-file report -- so the project detail view re-reads findings instead of
re-running (and potentially re-interpreting) the code.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import optional_account
from app.core.config import get_settings
from app.database.models import Project
from app.database.session import get_db

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _public(project: Project, include_report: bool = False) -> dict:
    payload = {
        "id": project.id, "name": project.name, "archive_name": project.archive_name,
        "archive_bytes": project.archive_bytes, "languages": project.languages or [],
        "totals": project.totals or {},
        "created_at": project.created_at.isoformat() if project.created_at else None,
    }
    if include_report:
        payload["report"] = project.report or {}
    return payload


@router.post("/upload", status_code=201)
async def upload_project(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Analyze a ZIP and save the measured summary. Nothing is executed or written to disk."""
    from app.services.project_analyzer import ProjectIntakeError, analyze_project, extract_zip

    settings = get_settings()
    filename = (file.filename or "project.zip").replace("\\", "/").split("/")[-1]
    if not filename.lower().endswith(".zip"):
        raise HTTPException(415, "Project uploads must be .zip archives")
    content = await file.read(settings.project_upload_max_bytes + 1)
    if len(content) > settings.project_upload_max_bytes:
        raise HTTPException(413, f"Archive exceeds {settings.project_upload_max_bytes} bytes")
    try:
        bundle = extract_zip(content, max_total_bytes=settings.project_upload_max_bytes)
        if len(bundle.files) > settings.project_max_files:
            raise ProjectIntakeError(
                f"{len(bundle.files)} source files exceeds the {settings.project_max_files} limit")
    except ProjectIntakeError as exc:
        # Unsafe archives (path traversal, ZIP bomb, symlinks) are a client error, not a crash.
        raise HTTPException(400, str(exc))
    result = analyze_project(bundle)
    account = optional_account(request, db)
    project = Project(
        owner_id=account.id if account else None,
        name=filename[:-4] or "project",
        archive_name=filename, archive_bytes=len(content),
        languages=sorted(result["languages"]), totals=result["totals"], report=result,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return {"project": _public(project), "result": result}


@router.get("")
def list_projects(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                  db: Session = Depends(get_db)):
    rows = db.scalars(select(Project).order_by(Project.created_at.desc())
                      .offset(offset).limit(limit)).all()
    total = db.query(Project).count()
    return {"items": [_public(row) for row in rows], "total": total,
            "limit": limit, "offset": offset}


@router.get("/{project_id}")
def project_detail(project_id: str, db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    return _public(project, include_report=True)


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: str, request: Request, db: Session = Depends(get_db)):
    """Same ownership rule as `DELETE /api/history/{id}`.

    An aggressive QA pass deleted another account's project anonymously, because this route ignored
    `owner_id`. Anonymous projects stay deletable by anyone (there is nobody to ask); an owned
    project may only be deleted by its owner.
    """
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    account = optional_account(request, db)
    if project.owner_id and (account is None or account.id != project.owner_id):
        raise HTTPException(403, "This project belongs to another account.")
    db.delete(project)
    db.commit()
    return None
