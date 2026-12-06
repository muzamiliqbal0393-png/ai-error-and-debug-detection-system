# GitHub + Production Deployment

## Live demo — verified, and one build behind

What the public URLs actually return, checked 2026-11-07 (not quoted from a manifest):

| URL / route | Result |
|---|---|
| `https://debugmind-ai-alpha.vercel.app/` | **200** `text/html`, 0.42 s |
| `https://debugmind-ai-api.vercel.app/api/health` | **200** JSON, `database: PostgreSQL`, `models.enabled=false`, `mode: static_with_labeled_fallbacks` |
| `/api/models`, `/api/metrics` | **200** |
| `POST /api/analyze` | **201**, one real finding ("Division by zero") |
| `/api/auth/status`, `/api/analytics/summary`, `/api/projects`, `/api/issues`, `/api/reports` | **404** |

**Therefore: the demo is live and working, and it serves the pre-session build.** The five 404 routes
were added in the current code and are verified locally (`tests/`, `scripts/qa_end_to_end.py`) and in
CI, but they are *not* on that URL until it is redeployed. Do not read the demo as evidence for them.

Redeploying requires Vercel write access (the connected token was refused with
`Access denied. Your token may not have the required permissions`). Either grant that scope, or push
`HEAD` to the GitHub repository the project is linked to; Vercel rebuilds on push.

Deployment shape:

- **GitHub:** <https://github.com/muzamiliqbal0393-png/Ai-error-and-debug-dedication-system->
- **Frontend:** Vercel, root directory `frontend`, `VITE_API_BASE=https://debugmind-ai-api.vercel.app`
- **API:** Vercel FastAPI preset, `api/index.py` exporting the existing app, root `requirements.txt`
- **Database:** managed Neon PostgreSQL (`free_v3`, Singapore), credentials only as secrets

API environment:

```text
DEBUG_ENVIRONMENT=production
DEBUG_DATABASE_URL=<secret Neon SQLAlchemy/psycopg URL>
DEBUG_SERVERLESS_MODE=true
DEBUG_CORS_ORIGINS=https://debugmind-ai-alpha.vercel.app
DEBUG_JWT_SECRET=<32+ random bytes>     # without it, sessions die on every cold start
DEBUG_AI_ENABLED=false
DEBUG_SANDBOX_EXECUTION_ENABLED=false
DEBUG_ANALYZER_TIMEOUT_SECONDS=8
```

**This is a limited serverless demo, not durable analyzer/training infrastructure.** Training and
dataset preprocessing return `503` before creating a job; there is no resident model
(`models.enabled=false`, so the API is static-only by its own report); compiler/tool availability is
reported per analysis; untrusted code is never executed. `/api/health → limitations` states all of
this in the product itself, so a reader never has to consult this file to learn it.

## Recommended full architecture

- **GitHub:** source repository and version control.
- **Vercel:** `frontend/` React/Vite static deployment.
- **Render/Railway/Fly/VPS:** persistent FastAPI backend, analyzers, SQLite/PostgreSQL, and controlled training workers.
- **Managed PostgreSQL:** recommended for production history/feedback.

Vercel serverless is not a safe substitute for the persistent analyzer/training service: subprocess tools, compilers, writable databases, long jobs, and model checkpoints require appropriate infrastructure. Do not enable training on a serverless function.

## Frontend on Vercel

`frontend/vercel.json` is included with Vite build settings and SPA rewrites.

1. Push the repository to GitHub.
2. In Vercel choose **Add New → Project** and import the repository.
3. Set **Root Directory** to `frontend`.
4. Vercel should use `npm ci`, `npm run build`, and `dist` from the included config.
5. Add this environment variable for Production and Preview (use each preview's explicit backend URL as appropriate):

```text
VITE_API_BASE=https://your-backend-api.example.com
```

Do not include a trailing `/api`; the frontend appends `/api/...` itself. Do not use `localhost`, `127.0.0.1`, or an Arena sandbox URL in production.

6. Deploy and verify `/`, `/analyzer`, and the backend health through the deployed frontend.

## Backend on Railway

The root `backend/Dockerfile` starts Uvicorn on `0.0.0.0` and honors Railway's injected `PORT` (falling back to `8000` for local Docker runs).

1. Push this repository to GitHub, then in Railway choose **New Project → Deploy from GitHub Repo** and select it.
2. Use the repository root as the service source. In **Settings → Build**, select Dockerfile deployment and set the Dockerfile path to `backend/Dockerfile` if Railway does not detect it automatically.
3. In **Settings → Deploy**, set the health-check path to `/api/health` and a timeout of 300 seconds. Keep the Dockerfile start command; it already uses `$PORT`.
4. Create a Railway volume and mount it at `/data` so SQLite history survives redeployments. Do not treat the container filesystem as durable storage.
5. Add these service variables:

```text
DEBUG_ENVIRONMENT=production
DEBUG_DATABASE_URL=sqlite:////data/debugmind.db
DEBUG_CORS_ORIGINS=https://your-frontend.vercel.app
DEBUG_AI_ENABLED=false
DEBUG_SANDBOX_EXECUTION_ENABLED=false
```

Replace the CORS value with the final Vercel domain. For multiple exact origins, separate them with commas; do not add paths or trailing slashes. For managed PostgreSQL, use the appropriate `DEBUG_DATABASE_URL` and add its driver to `requirements.txt` before deployment.

6. In **Settings → Networking**, generate a public Railway domain. Verify `https://<railway-domain>/api/health` before connecting the frontend.
7. Set `VITE_API_BASE=https://<railway-domain>` in Vercel, redeploy, and test the analyzer. Do not include `/api` or a trailing slash in `VITE_API_BASE`.

Railway no longer lets new services opt into legacy `railway.json`/`railway.toml` Config as Code. These instructions intentionally use the current service settings; teams that want versioned project infrastructure can instead use Railway's current `.railway/railway.ts` IaC workflow. See [Railway Infrastructure as Code](https://docs.railway.com/infrastructure-as-code).

## Backend on Render example

Use the repository root and `backend/Dockerfile`, or a Python service with:

```text
Build: pip install -r requirements.txt
Start: python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT
```

Configure:

```text
DEBUG_ENVIRONMENT=production
DEBUG_DATABASE_URL=postgresql+psycopg://...  # after installing the PostgreSQL driver
DEBUG_CORS_ORIGINS=https://your-frontend.vercel.app
DEBUG_AI_ENABLED=false
DEBUG_SANDBOX_EXECUTION_ENABLED=false
```

For SQLite-only demonstrations, attach a persistent disk and use `sqlite:////data/debugmind.db`. A container's ephemeral filesystem is not durable history storage. Set `DEBUG_DATABASE_URL` and install the appropriate PostgreSQL driver before production migration.

After the backend is live, set `VITE_API_BASE` in Vercel and redeploy the frontend. Add the final Vercel domain to backend `DEBUG_CORS_ORIGINS`.

## GitHub CLI commands

Run locally where GitHub CLI is installed and authorized:

```bash
cd ai-software-debug-system
git init
git add .
git commit -m "feat: complete DebugMind AI debugging platform"
git branch -M main
gh repo create debugmind-ai --private --source=. --remote=origin --push
```

To use an existing repository instead:

```bash
git remote add origin https://github.com/YOUR_USERNAME/YOUR_REPOSITORY.git
git push -u origin main
```

Never commit `.env`, credentials, model weights without a storage policy, or unreviewed user source/history databases. The supplied `.gitignore` excludes runtime secrets/dependencies and large local artifacts.

## Post-deployment verification

Run these after any deploy; the second line is the one that would have caught the stale build.

```bash
API=https://debugmind-ai-api.vercel.app
curl -s -o /dev/null -w "%{http_code} health\n" $API/api/health
for r in /api/auth/status /api/analytics/summary /api/projects /api/issues /api/reports; do
  curl -s -o /dev/null -w "%{http_code} $r\n" "$API$r"
done
curl -s -X POST $API/api/analyze -H 'content-type: application/json' \
  -d '{"code":"def f(a):\n    return a / 0\n","language":"python","filename":"a.py"}'
```

Expected on a current build: `200` for all five routes, and `201` with a `findings` array.
`404` means the deployment is older than the code — redeploy before citing any feature.

Also check, by hand or in the UI:

- `GET /api/health` reports `database: PostgreSQL`, `runtime_mode: vercel_serverless`, and the
  `limitations` array; `accounts.secret` must **not** be `ephemeral` in production.
- The frontend calls the production API, not localhost (browser devtools → network).
- Upload limits, history, feedback review and the md/pdf/csv downloads work against the managed DB.
- Training stays `503` unless a durable worker is deployed.
- HTTPS, rate limiting, authentication for training/review, backups and secret rotation are reviewed
  before public exposure. Logout revocation and rate-limit counters now live in the database, so
  they span instances; the earlier in-process version did not — see
  `SECURITY.md` and `/api/auth/status`.
