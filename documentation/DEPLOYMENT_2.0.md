# DebugMind AI 2.0 — Deployment Guide

Honest status of what is and is not deployed, and exactly how to finish it.

## 1. What is deployable, and what is not

| Component | Deployable on Vercel? | Why |
|---|---|---|
| Frontend (Vite + React, static) | **Yes** | Plain static build in `frontend/dist` (~7.4 MB, 37 files) |
| FastAPI backend | **No (not as-is)** | It is a long-lived process: it loads PyTorch + CodeBERT weights, runs `javac` / `g++` subprocesses, spawns a sandboxed test runner, and writes SQLite. Vercel serverless functions have a 250 MB bundle limit, a 10 s (Hobby) / 60 s execution limit, a read-only filesystem except `/tmp`, and no persistent child processes. |
| ML inference (CodeBERT / CodeT5) | **No** | ~440 MB of torch + transformers + checkpoints, far over the function bundle limit. |
| Code analysis API | **Needs a container host** | Render / Railway / Fly.io / a VPS with Docker. `backend/` already ships a `Dockerfile`-friendly layout. |

**Therefore: the frontend can be hosted on Vercel; the API must be hosted somewhere that runs
containers.** Pointing the Vercel frontend at an API is done with the `VITE_API_BASE` environment
variable (see §3). Until that variable points at a live API, the deployed frontend shows its
backend-unavailable state — by design, it does not fake data.

## 2. Current deployment attempt (2026-11-07)

Attempted through the Vercel connector with the account `muzamiliqbal0393@gmail.com`
(team `team_VPdn35xkQtwNO3FQZovqlDx9`):

| Operation | Result |
|---|---|
| `validate_credential` | ✅ success |
| `get_authenticated_user` | ✅ success (`"limited": true`) |
| `list_teams` | ✅ returns `[]` |
| `list_projects` (personal scope) | ❌ `Access denied` |
| `list_projects` (team scope) | ❌ `Access denied` |
| `create_project` | ❌ `Access denied` (token lacks project-create scope) |
| `create_deployment` | ❌ `Access denied` |
| `list_deployments` | ❌ `Access denied` |

**No Vercel deployment was created.** The token is read-scoped to the user profile only, so this
could not be completed from here. Nothing is reported as deployed that is not deployed.

### To finish it (5 minutes, in the Vercel dashboard)

1. **Add the token scope**, or do the import in the UI instead of the API.
2. Dashboard → **Add New → Project → Import Git Repository**, or drag-and-drop the
   `frontend/` folder.
3. Settings:

   | Setting | Value |
   |---|---|
   | Framework Preset | Vite |
   | Root Directory | `frontend` |
   | Build Command | `npm run build` |
   | Output Directory | `dist` |
   | Install Command | `npm install` |
   | Node version | 20.x |

4. Environment variable (Production + Preview):

   ```
   VITE_API_BASE = https://<your-api-host>
   ```

   Leave it empty only if the frontend is served by the same origin as the API (the local dev
   setup already proxies `/api`).

5. Deploy. `frontend/vercel.json` is already committed and supplies the SPA rewrite
   (`/anything → /index.html`, `/api/*` excluded) and immutable asset caching.

### Hosting the API (required for a working deployment)

```bash
# on any container host (Render, Railway, Fly.io, VPS)
cd ai-software-debug-system
docker build -t debugmind-api -f backend/Dockerfile .   # or use the existing Procfile-style start
# environment:
DEBUG_AUTH_ENABLED=true
DEBUG_API_TOKENS='{"admin-token":"admin","review-token":"reviewer","view-token":"viewer"}'
DEBUG_RATE_LIMIT_ENABLED=true
DEBUG_RATE_LIMIT_REQUESTS=60
DEBUG_RATE_LIMIT_WINDOW_SECONDS=60
DEBUG_CORS_ORIGINS='["https://<your-vercel-domain>"]'
```

Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT` from `backend/`.

**Limitations to state in the FYP report:**

- Model weights are too large for serverless; the API must be a container or VM.
- The CPU-only analysis path (`javac`, `g++`, test runner) needs at least 1 GB RAM per request
  in flight; the reference machine here is 2 vCPU / 2 GB and that is the practical floor.
- Checkpoints (`.safetensors`, `ml/checkpoints/**`) are deliberately **not** bundled in the
  delivery ZIP or committed to git; retrain or supply them separately.

## 3. Git remote

`git push` from this sandbox fails with:

```
fatal: could not read Username for 'https://github.com': No such device or address
```

No GitHub credentials are available here. From a machine where you are logged in:

```bash
cd ai-software-debug-system
git push origin HEAD
```

The local history is ready to push — the most recent commits are:

```
066ee15 Add bearer-token auth, RBAC guards, rate limiting, Settings UI; train CodeT5 v3 ...
0dab6c2 chore: refresh delivery manifest with verified detection coverage
9a47953 fix: real Java compiler lane, SQL injection detection, C++ runtime rules
```

## 4. Local run (verified working)

```bash
# backend
cd ai-software-debug-system
PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000

# frontend
cd frontend && npm install && npm run dev -- --host 0.0.0.0 --port 5173
```

Verified on 2026-11-07: `pytest tests` → **64 passed**; Playwright E2E → **6 passed**;
`npm run build` → succeeded in 15.66 s.
