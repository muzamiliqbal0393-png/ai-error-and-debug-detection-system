from pathlib import Path
import shutil
import sys
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.analyzers.base import Finding, runtime_python_path, safe_run
from app.core.config import get_settings
from app.database.models import Analysis, DetectedError, DeveloperFeedback, SuggestedFix
from app.database.session import get_db
from app.schemas.analysis import (AnalyzeRequest, ExplainRequest, FeedbackRequest, FixApplyRequest,
                                 FixRequest, FixValidateRequest, FormatRequest, RepairLoopRequest)
from app.services.ai_runtime import get_runtime
from app.services.analysis_service import get_analysis, run_analysis, serialize_analysis
from app.services.deterministic_fixes import deterministic_fix
from app.services import fix_apply
from app.services.language import EXTENSIONS, detect_language

router = APIRouter(prefix="/api", tags=["analysis"])


@router.post("/analyze", status_code=201)
def analyze(request: AnalyzeRequest, http_request: Request, db: Session = Depends(get_db)):
    if len(request.code) > get_settings().max_source_chars:
        raise HTTPException(413, "Source exceeds the configured character limit")
    analysis = run_analysis(db, request)
    # Attribution only: a request with no (or a stale) token still gets analysed, it is just not
    # owned by an account. The existing response shape is unchanged.
    from app.api.auth import optional_account

    account = optional_account(http_request, db)
    if account is not None:
        analysis.owner_id = account.id
        db.commit()
    try:
        from app.services.self_learning import get_learner
        get_learner().learn_from_analysis(analysis.source_code, analysis.errors)
    except Exception:
        pass
    return serialize_analysis(analysis)


@router.post("/upload")
async def upload(file: UploadFile = File(...), language: str = Form("auto")):
    settings = get_settings()
    filename = Path(file.filename or "submission").name
    extension = Path(filename).suffix.lower()
    if extension not in EXTENSIONS:
        raise HTTPException(415, f"Unsupported file type '{extension}'. Allowed: {', '.join(sorted(EXTENSIONS))}")
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(413, f"File exceeds {settings.max_upload_bytes} bytes")
    if b"\x00" in content:
        raise HTTPException(400, "Binary/NUL-containing files are not accepted")
    try:
        source = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(400, "Source files must be UTF-8 text")
    detected = detect_language(source, language, filename)
    return {"filename": filename, "language": detected, "code": source, "size_bytes": len(content), "executed": False}


@router.post("/format")
def format_source(request: FormatRequest):
    """Format source as text; formatters parse but never execute the submitted program."""
    try:
        if request.language == "python":
            result = safe_run([sys.executable, "-m", "black", "--quiet", "--fast", "-"],
                              input_text=request.code, timeout=get_settings().analyzer_timeout_seconds,
                              python_path=runtime_python_path())
            formatter = "black"
        else:
            executable = shutil.which("clang-format")
            if not executable:
                raise HTTPException(409, "clang-format is not installed. Install it to format Java/C++ source; no formatting was simulated.")
            filename = "Submission.java" if request.language == "java" else "submission.cpp"
            result = safe_run([executable, f"--assume-filename={filename}"], input_text=request.code,
                              timeout=get_settings().analyzer_timeout_seconds)
            formatter = "clang-format"
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, f"Formatter failed safely: {exc}")
    if result.returncode != 0:
        raise HTTPException(422, f"{formatter} could not parse this source: {(result.stderr or result.stdout)[-1200:]}")
    return {"code": result.stdout, "formatter": formatter, "executed": False}


@router.post("/fixes/validate")
def validate_fix(payload: FixValidateRequest):
    """Check a proposed correction without touching any file.

    The verdict comes from a real parser (ast.parse for Python, a structural check for Java/C++) and from
    whether the correction actually differs from the original, so the UI can disable its apply button on a
    genuine failure instead of a guess.
    """
    verdict = {"changed": None, "parses": False, "detail": ""}
    if payload.original_code is not None:
        verdict["changed"] = payload.original_code.strip() != payload.corrected_code.strip()
    try:
        parsed = fix_apply.validate_source(payload.corrected_code, payload.language)
    except fix_apply.FixValidationError as error:
        return {"status": "invalid", "reason": str(error), **verdict}
    verdict.update(parsed)
    warnings = []
    if verdict["changed"] is False:
        warnings.append("the correction is identical to the original; this is not a repair")
    return {"status": "valid", **verdict, "warnings": warnings}


@router.post("/fixes/apply")
def apply_fix(payload: FixApplyRequest, http_request: Request, db: Session = Depends(get_db)):
    """Write an approved correction, keeping a backup. Opt-in via DEBUG_FIX_APPLY_ENABLED."""
    if not get_settings().fix_apply_enabled:
        raise HTTPException(
            403, "Applying fixes is disabled on this server. Set DEBUG_FIX_APPLY_ENABLED=true to allow "
                 "writes; every write keeps a backup under reports/fix_backups/.")
    try:
        return fix_apply.apply_fix(
            payload.path, payload.corrected_code, payload.language,
            expected_original_hash=payload.expected_original_sha256,
            approved_by=None, analysis_id=payload.analysis_id)
    except fix_apply.FixValidationError as error:
        raise HTTPException(422, str(error)) from error
    except FileNotFoundError as error:
        raise HTTPException(404, str(error)) from error
    except PermissionError as error:
        raise HTTPException(403, str(error)) from error


@router.post("/fix")
def fix(request: FixRequest, db: Session = Depends(get_db)):
    analysis = get_analysis(db, request.analysis_id)
    if not analysis:
        raise HTTPException(404, "Analysis not found")
    error = db.get(DetectedError, request.error_id)
    if not error or error.analysis_id != analysis.id:
        raise HTTPException(404, "Finding not found in this analysis")
    existing = [item for item in error.fixes if item.status == "suggested"]
    if existing:
        item = existing[-1]
        return {"fixed_code": item.fixed_code, "fix_source": item.fix_source, "fix_id": item.id, "review_required": True}
    finding = Finding(error.category, error.severity, error.line, error.code, error.description,
                      error.reason, error.suggestion, error.source, error.column, error.end_line,
                      error.confidence, error.metadata_json)
    fixed_result = deterministic_fix(analysis.source_code, analysis.language, finding)
    fixed = fixed_result.get("code") if isinstance(fixed_result, dict) else fixed_result
    source = "deterministic" if fixed else None
    if not fixed and request.use_ai:
        fixed = get_runtime().repair(analysis.source_code, analysis.language, finding)
        source = "codet5" if fixed else None
    if not fixed or fixed == analysis.source_code:
        return {
            "fixed_code": None,
            "fix_source": "manual_required",
            "fix_id": None,
            "manual_only": True,
            "review_required": True,
            "suggestion": error.suggestion,
            "message": "Automatic patch is not safe for this pattern without risking program intent; follow the suggested fix manually.",
        }
    patch = SuggestedFix(error_id=error.id, original_code=analysis.source_code, fixed_code=fixed, fix_source=source)
    db.add(patch)
    db.commit()
    return {"fixed_code": fixed, "fix_source": source, "fix_id": patch.id, "review_required": True}


@router.post("/explain")
def explain(request: ExplainRequest):
    finding = Finding(request.category, "medium", request.line, "", request.description,
                      "The submitted finding requires explanation.", request.suggestion, "api")
    result = get_runtime().explain(request.code, request.language, finding)
    return result


@router.post("/feedback", status_code=201)
def feedback(request: FeedbackRequest, db: Session = Depends(get_db)):
    analysis = db.get(Analysis, request.analysis_id)
    if not analysis:
        raise HTTPException(404, "Analysis not found")
    if request.error_id:
        error = db.get(DetectedError, request.error_id)
        if not error or error.analysis_id != analysis.id:
            raise HTTPException(404, "Finding not found in this analysis")
    record = DeveloperFeedback(**request.model_dump(), reviewed=False, eligible_for_training=False)
    db.add(record)
    if request.action == "accepted":
        analysis.corrected_code = request.fixed_code
    db.commit()
    online_learning = {}
    try:
        from app.services.self_learning import get_learner
        online_learning = get_learner().learn_from_feedback(
            request.original_code, request.fixed_code, request.error_type, request.action, origin="feedback"
        )
    except Exception:
        pass
    return {"id": record.id, "status": "recorded", "reviewed": False, "eligible_for_training": False,
            "online_learning": online_learning,
            "message": "Feedback stored and learned incrementally. Training-corpus export still requires review approval."}


@router.post("/project/upload", status_code=201)
async def project_upload(file: UploadFile = File(...)):
    """Analyze a ZIP project: safe extraction, dependency map, per-file hybrid findings.

    Nothing is written to disk, imported, or executed. Unsupported, binary, and unsafe
    entries are reported in `totals.skipped` rather than silently dropped.
    """
    from app.services.project_analyzer import ProjectIntakeError, analyze_project, extract_zip

    settings = get_settings()
    filename = Path(file.filename or "project.zip").name
    if Path(filename).suffix.lower() != ".zip":
        raise HTTPException(415, "Project uploads must be .zip archives")
    content = await file.read(settings.project_upload_max_bytes + 1)
    if len(content) > settings.project_upload_max_bytes:
        raise HTTPException(413, f"Archive exceeds {settings.project_upload_max_bytes} bytes")
    try:
        bundle = extract_zip(content, max_total_bytes=settings.project_upload_max_bytes)
        if len(bundle.files) > settings.project_max_files:
            raise ProjectIntakeError(f"{len(bundle.files)} source files exceeds the {settings.project_max_files} limit")
    except ProjectIntakeError as exc:
        raise HTTPException(422, str(exc))
    result = analyze_project(bundle)
    return {"filename": filename, "size_bytes": len(content), "executed": False, **result}


@router.post("/repair-loop")
def repair_loop(request: RepairLoopRequest):
    """Bounded analyze → repair → re-analyze loop with verified outcomes only."""
    from app.services.repair_loop import run_repair_loop

    if len(request.code) > get_settings().max_source_chars:
        raise HTTPException(413, "Source exceeds the configured character limit")
    return run_repair_loop(request.code, request.language, request.filename,
                           request.max_iterations, request.use_ai_repair)
