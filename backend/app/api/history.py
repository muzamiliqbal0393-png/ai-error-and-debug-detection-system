from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.auth import optional_account
from app.database.models import Analysis, DetectedError
from app.database.session import get_db
from app.services.analysis_service import get_analysis, serialize_analysis
from app.services.reporting import analysis_markdown, download_stem, history_csv

router = APIRouter(prefix="/api", tags=["history"])


def require_owned(request: Request, db: Session, analysis_id: str) -> Analysis:
    """Fetch an analysis the caller is allowed to read.

    A row owned by another account is a 403, never a 404: pretending it does not exist hides the
    existence of the record but makes debugging a share link impossible. A row owned by nobody is
    readable by anyone, which is what makes a share link work without an account.
    """
    analysis = get_analysis(db, analysis_id)
    if not analysis:
        raise HTTPException(404, "Analysis not found")
    if analysis.owner_id:
        account = optional_account(request, db)
        if account is None or account.id != analysis.owner_id:
            raise HTTPException(403, "This analysis belongs to another account.")
    return analysis


def filtered_history(q: str, category: str, language: str, severity: str, account=None):
    """The history query, scoped to one account.

    Requirement FR-11: an analysis submitted while signed in belongs to that account and appears only
    in that account's history. Anonymous analyses (owner_id NULL) are *not* listed to a signed-in
    user, because there is no way to prove they were theirs; they stay reachable by direct id for
    the share-link flow. Passing scope_to=None keeps the old whole-table view for callers that are
    explicitly anonymous-aware (the dashboard is NOT one of them -- see below).
    """
    query = select(Analysis).options(selectinload(Analysis.errors)).order_by(Analysis.created_at.desc())
    if account is not None:
        query = query.where(Analysis.owner_id == account.id)
    else:
        # No account: only rows that belong to nobody. Returning the whole table here would publish
        # every other user's source code to anyone who opens the API without a token.
        query = query.where(Analysis.owner_id.is_(None))
    if q:
        like = f"%{q[:100]}%"
        query = query.where(or_(Analysis.filename.like(like), Analysis.source_code.like(like)))
    if language:
        query = query.where(Analysis.language == language)
    if category:
        query = query.where(Analysis.errors.any(DetectedError.category == category))
    if severity:
        query = query.where(Analysis.errors.any(DetectedError.severity == severity))
    return query


@router.get("/history")
def history(request: Request, q: str = "", category: str = "", language: str = "", severity: str = "",
            limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
            db: Session = Depends(get_db)):
    account = optional_account(request, db)
    records = db.scalars(filtered_history(q, category, language, severity, account)
                         .offset(offset).limit(limit)).unique().all()
    return {"items": [serialize_analysis(item, include_code=False) for item in records],
            "limit": limit, "offset": offset,
            "scope": "account" if account else "anonymous"}


@router.get("/history/export.csv")
def export_history(request: Request, q: str = "", category: str = "", language: str = "", severity: str = "",
                   db: Session = Depends(get_db)):
    records = db.scalars(filtered_history(q, category, language, severity,
                                          optional_account(request, db)).limit(5000)).unique().all()
    filename = f"debugmind-history-{download_stem(language, 'all')}.csv"
    return Response(
        content=history_csv(records), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/dashboard/summary")
def dashboard_summary(request: Request, db: Session = Depends(get_db)):
    account = optional_account(request, db)
    # Every aggregate is scoped the same way as the history list, so the numbers on the dashboard
    # add up to the rows the same user can see. A signed-in user never sees another account's totals.
    owned = (Analysis.owner_id == account.id) if account is not None else Analysis.owner_id.is_(None)
    def count(statement):
        return db.scalar(statement.where(owned) if owned is not None else statement) or 0
    total = count(select(func.count(Analysis.id)))
    bugs = count(select(func.count(DetectedError.id)).join(Analysis, DetectedError.analysis_id == Analysis.id))
    critical = count(select(func.count(DetectedError.id)).join(Analysis, DetectedError.analysis_id == Analysis.id)
                     .where(DetectedError.severity == "critical"))
    fixed = count(select(func.count(Analysis.id)).where(Analysis.corrected_code.is_not(None)))
    category_query = select(DetectedError.category, func.count(DetectedError.id)).join(
        Analysis, DetectedError.analysis_id == Analysis.id).group_by(DetectedError.category)
    severity_query = select(DetectedError.severity, func.count(DetectedError.id)).join(
        Analysis, DetectedError.analysis_id == Analysis.id).group_by(DetectedError.severity)
    category_query = category_query.where(owned)
    severity_query = severity_query.where(owned)
    categories = dict(db.execute(category_query).all())
    severities = dict(db.execute(severity_query).all())
    recent_query = select(Analysis).options(selectinload(Analysis.errors)).order_by(Analysis.created_at.desc()).limit(6)
    recent_query = recent_query.where(owned)
    recent = db.scalars(recent_query).unique().all()
    return {"totals": {"analyses": total, "bugs": bugs, "critical": critical, "fixed": fixed},
            "categories": categories, "severities": severities,
            "recent": [serialize_analysis(item, include_code=False) for item in recent],
            "source": "sqlalchemy_aggregate_queries"}


@router.get("/history/{analysis_id}/report.md")
def export_analysis(analysis_id: str, request: Request, db: Session = Depends(get_db)):
    analysis = require_owned(request, db, analysis_id)
    filename = f"{download_stem(analysis.filename, 'analysis')}-report-{analysis.id[:8]}.md"
    return Response(
        content=analysis_markdown(analysis), media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/history/{analysis_id}")
def history_detail(analysis_id: str, request: Request, db: Session = Depends(get_db)):
    return serialize_analysis(require_owned(request, db, analysis_id))


@router.get("/history/{analysis_id}/report.pdf")
def export_analysis_pdf(analysis_id: str, request: Request, db: Session = Depends(get_db)):
    """The same report as `report.md`, rendered as a real PDF from the persisted analysis."""
    from app.services.pdf_report import markdown_to_pdf

    analysis = require_owned(request, db, analysis_id)
    pdf = markdown_to_pdf(analysis_markdown(analysis), title="DebugMind AI Analysis Report")
    filename = f"{download_stem(analysis.filename, 'analysis')}-report-{analysis.id[:8]}.pdf"
    return Response(
        content=pdf, media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/history/{analysis_id}")
def delete_analysis(analysis_id: str, request: Request, db: Session = Depends(get_db)):
    """Delete an analysis and, by cascade, its findings and fixes.

    Ownership rule: an analysis submitted while signed in belongs to that account and only that
    account may delete it; an analysis submitted anonymously belongs to nobody and anybody may
    delete it. A present-but-invalid token is treated as anonymous here -- the alternative is
    letting a stale browser token block a delete it should be allowed to make.
    """
    analysis = db.get(Analysis, analysis_id)
    if analysis is None:
        raise HTTPException(404, "Analysis not found")
    account = optional_account(request, db)
    if analysis.owner_id and (account is None or account.id != analysis.owner_id):
        raise HTTPException(403, "This analysis belongs to another account.")
    db.delete(analysis)
    db.commit()
    return {"deleted": True, "id": analysis_id}
