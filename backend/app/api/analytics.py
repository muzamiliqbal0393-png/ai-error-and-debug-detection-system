"""Workspace analytics, aggregated from stored rows only.

Two rules the tests pin and this module obeys:

* every number comes from a SQL aggregate over `code_analyses` / `detected_errors` -- nothing is
  extrapolated, smoothed, or invented, and an empty database reports zeros;
* a detector is credited only for findings whose stored `source` says it produced them, so the
  "models seen" list can never outrun the evidence.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.models import Analysis, DetectedError
from app.database.session import get_db

router = APIRouter(prefix="/api/analytics", tags=["analytics"])

KNOWN_MODELS = ("codebert", "codet5", "starcoder")


def _day(value) -> date:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).date() if value.tzinfo else value.date()
    return value


@router.get("/summary")
def summary(days: int = Query(7, ge=0, le=100000), db: Session = Depends(get_db)):
    """Per-day activity plus category, severity, language and detector aggregates."""
    window_days = max(1, min(int(days), 365))
    today = datetime.now(timezone.utc).date()
    start = today - timedelta(days=window_days - 1)
    start_dt = datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc)

    buckets = {start + timedelta(days=offset): {"date": (start + timedelta(days=offset)).isoformat(),
                                                "analyses": 0, "findings": 0,
                                                "critical": 0, "high": 0}
               for offset in range(window_days)}

    analyses = db.scalars(select(Analysis).where(Analysis.created_at >= start_dt)).all()
    for row in analyses:
        bucket = buckets.get(_day(row.created_at))
        if bucket is not None:
            bucket["analyses"] += 1

    errors = db.execute(
        select(DetectedError.severity, Analysis.created_at, DetectedError.category,
               Analysis.language, DetectedError.source)
        .join(Analysis, Analysis.id == DetectedError.analysis_id)
        .where(Analysis.created_at >= start_dt)
    ).all()
    severity_counts: dict[str, int] = {}
    category_by_language: dict[str, int] = {}
    language_counts: dict[str, int] = {}
    sources: dict[str, int] = {}
    for severity, created_at, category, language, source in errors:
        severity_counts[severity] = severity_counts.get(severity, 0) + 1
        category_by_language[category] = category_by_language.get(category, 0) + 1
        language_counts[language] = language_counts.get(language, 0) + 1
        sources[source] = sources.get(source, 0) + 1
        bucket = buckets.get(_day(created_at))
        if bucket is not None:
            bucket["findings"] += 1
            if severity in ("critical", "high"):
                bucket[severity] += 1

    # Stored model_status is the only evidence a model ran; a detector name is never reused here.
    models_seen = set()
    for row in analyses:
        for name, state in ((row.model_status or {}).get("models") or {}).items():
            if name.split(":")[0] in KNOWN_MODELS and (state or {}).get("state") not in (None, "not_configured"):
                models_seen.add(name)

    total_analyses = db.scalar(select(func.count(Analysis.id))) or 0
    total_findings = db.scalar(select(func.count(DetectedError.id))) or 0
    fixed = db.scalar(select(func.count(Analysis.id)).where(Analysis.corrected_code.is_not(None))) or 0
    critical = db.scalar(select(func.count(DetectedError.id))
                         .where(DetectedError.severity == "critical")) or 0

    return {
        "window_days": window_days,
        "window_start": start.isoformat(),
        "window_end": today.isoformat(),
        "totals": {"analyses": total_analyses, "findings": total_findings,
                   "critical": critical, "fixed": fixed},
        "per_day": [buckets[key] for key in sorted(buckets)],
        "severities": severity_counts,
        "category_by_language": category_by_language,
        "languages": language_counts,
        "detection_sources": sources,
        "models_seen": sorted(models_seen),
        "sources": ["sqlalchemy_aggregate_queries"],
        "note": "Every number is an aggregate over stored rows; an empty database reports zeros.",
    }
