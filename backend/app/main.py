from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api import (analysis, analytics, auth, datasets, feedback, history, issues, models,
                     projects, training)
from app.core import accounts
from app.core.config import get_settings
from app.core.security import auth_status, rate_limit
from app.database.session import SessionLocal, init_db
from app.services.ai_runtime import get_runtime

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    try:
        from app.services.self_learning import get_learner
        with SessionLocal() as db:
            get_learner().sync_from_database(db)
    except Exception:
        pass
    yield


app = FastAPI(
    title="DebugMind AI API", version=settings.version,
    description="Hybrid static/ML software debugging. Submitted code is parsed and analyzed but never executed on the API host.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_origin_regex=settings.cors_origin_regex or None,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Accept", "Authorization"],
)

for router in (analysis.router, history.router, models.router, datasets.router, training.router,
               feedback.router, auth.router, projects.router, analytics.router,
               issues.issues_router, issues.reports_router):
    app.include_router(router, dependencies=[Depends(rate_limit)])


def analyzer_status() -> dict:
    """Optional tool availability, reported instead of assumed."""
    status = {}
    try:
        from app.analyzers import treesitter
        status["tree_sitter"] = treesitter.availability()
    except Exception as exc:  # pragma: no cover - import guard only
        status["tree_sitter"] = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        from app.services import spotbugs_worker
        status["spotbugs"] = spotbugs_worker.summary()
    except Exception as exc:  # pragma: no cover
        status["spotbugs"] = {"error": f"{type(exc).__name__}: {exc}"}
    return status


@app.get("/api/health", tags=["system"])
def health():
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        database = "connected"
    except Exception:
        database = "unavailable"
    database_engine = {
        "postgresql": "PostgreSQL",
        "sqlite": "SQLite",
    }.get(settings.database_url.split(":", 1)[0].split("+", 1)[0], "SQL")
    limitations = [
        "Training and background dataset preprocessing are disabled.",
        "Execution time and memory are bounded by Vercel Functions.",
        "Java/C++ compilers and optional native analyzers may be unavailable; tool status is reported per analysis.",
        "This is not persistent analyzer or training infrastructure.",
    ] if settings.serverless_mode else []
    return {"status": "ok" if database == "connected" else "degraded", "version": settings.version,
        "database": database, "database_engine": database_engine, "models": get_runtime().status(), "untrusted_code_execution": False,
        "sandbox_execution_enabled": settings.sandbox_execution_enabled,
        "runtime_mode": "vercel_serverless" if settings.serverless_mode else "persistent",
        "security": auth_status(),
        "accounts": {"jwt_algorithm": accounts.JWT_ALGORITHM, "secret": accounts.secret_source(),
                     "token_ttl_seconds": accounts.TOKEN_TTL_SECONDS},
        "frontend": getattr(app.state, "frontend_status", "disabled"),
        "analyzers": analyzer_status(),
        "limitations": limitations}


@app.get("/api", include_in_schema=False)
def api_index():
    return {"name": settings.app_name, "documentation": "/docs", "health": "/api/health"}


def mount_frontend(app: FastAPI, directory: str) -> str:
    """Serve the built single-page UI from the same origin as the API.

    Returns a status string rather than raising, because "no UI built" is a normal state in
    development and an operator should be able to see it in `/api/health`:

    * ``disabled``           -- no directory configured;
    * ``not_found:<path>``   -- configured, but the build is missing;
    * ``serving:<path>``     -- mounted.

    The catch-all is registered last, so real API routes always win; anything else falls back to
    ``index.html`` for client-side routing. ``candidate.is_file()`` alone would allow
    ``/../../etc/passwd``, so every resolved path must stay under the root.
    """
    if not directory:
        return "disabled"
    root = Path(directory).expanduser().resolve()
    index = root / "index.html"
    if not index.is_file():
        return f"not_found:{root}"
    assets = root / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        candidate = (root / full_path).resolve()
        if full_path and candidate.is_file() and (candidate == root or root in candidate.parents):
            return FileResponse(candidate)
        return FileResponse(index)

    return f"serving:{root}"


# The configured build directory (empty by default: Vite dev server and the API run separately).
app.state.frontend_status = mount_frontend(app, settings.frontend_dist_dir)
