from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.database.models import Analysis, DetectedError, SuggestedFix
from app.services.hybrid_engine import HybridDetectionEngine


engine = HybridDetectionEngine()


def _explanation_for(error, original_code: str):
    """Rebuild the beginner block from the stored finding (it is derived, not stored)."""
    from app.analyzers.base import Finding
    from app.services.plain_explanation import explain_for_beginners
    finding = Finding(
        category=error.category, severity=error.severity, line=error.line, column=error.column,
        code=error.code, description=error.description, reason=error.reason,
        suggestion=error.suggestion, source=error.source, confidence=error.confidence,
        metadata=error.metadata_json or {},
    )
    try:
        return explain_for_beginners(finding, (error.metadata_json or {}).get("language", ""))
    except Exception:                                        # never break the response
        return None


def serialize_analysis(analysis: Analysis, include_code: bool = True):
    findings = []
    for error in sorted(analysis.errors, key=lambda e: e.line):
        fixes = sorted(error.fixes, key=lambda f: f.created_at, reverse=True)
        latest_fix = fixes[0] if fixes else None
        findings.append({
            "id": error.id, "fingerprint": error.fingerprint, "category": error.category,
            "severity": error.severity, "line": error.line, "column": error.column,
            "end_line": error.end_line, "code": error.code, "description": error.description,
            "reason": error.reason, "suggestion": error.suggestion, "source": error.source,
            "confidence": error.confidence, "metadata": error.metadata_json,
            "corrected_code": latest_fix.fixed_code if latest_fix else None,
            "fix_source": latest_fix.fix_source if latest_fix else None,
            "fix_id": latest_fix.id if latest_fix else None,
            "explanation": _explanation_for(error, analysis.source_code),
        })
    result = {
        "id": analysis.id, "created_at": analysis.created_at.isoformat() if analysis.created_at else None,
        "filename": analysis.filename, "language": analysis.language, "status": analysis.status,
        "duration_ms": analysis.duration_ms, "summary": analysis.summary,
        "model_status": analysis.model_status, "findings": findings,
    }
    if include_code:
        result.update({"source_code": analysis.source_code, "corrected_code": analysis.corrected_code})
    return result


def run_analysis(db, request):
    report = engine.analyze(request.code, request.language, request.filename, request.include_ai,
                            getattr(request, "execute_evidence", False),
                            getattr(request, "verify_fixes", True))
    analysis = Analysis(
        filename=request.filename, language=report["language"], source_code=request.code,
        duration_ms=report["duration_ms"], summary=report["summary"], model_status={
            **report["model_status"], "tools": report["tools"],
            "ai_classification": report["ai_classification"],
            "security_classification": report.get("security_classification"),
        },
    )
    db.add(analysis)
    db.flush()
    for item in report["findings"]:
        error = DetectedError(
            analysis_id=analysis.id, fingerprint=item["fingerprint"], category=item["category"],
            severity=item["severity"], line=item["line"], column=item["column"], end_line=item["end_line"],
            code=item["code"], description=item["description"], reason=item["reason"],
            suggestion=item["suggestion"], source=item["source"], confidence=item["confidence"],
            metadata_json=item["metadata"],
        )
        db.add(error)
        db.flush()
        item["id"] = error.id
        if item.get("corrected_code"):
            db.add(SuggestedFix(error_id=error.id, original_code=request.code,
                fixed_code=item["corrected_code"], fix_source=item["fix_source"]))
    db.commit()
    return get_analysis(db, analysis.id)


def get_analysis(db, analysis_id: str):
    return db.scalar(select(Analysis).options(selectinload(Analysis.errors).selectinload(DetectedError.fixes)).where(Analysis.id == analysis_id))
