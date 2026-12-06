# GitHub Push Guide — step by step

Everything below is verified against `DebugMind-GitHub-Push.zip` (62.7 MB, extracted and
tested: **43/43 tests pass**, `git status` clean, weights correctly absent).

---

## What changed, and why

| | Before | After |
|---|---|---|
| Tracked working tree | 50.5 MB | **28.0 MB** |
| Adapter weights in git | 22.6 MB | **untracked** (still on disk, still in the full ZIP) |
| Commit history | 22 commits, weights in every clone | **1 clean commit** |
| Fresh clone size | 56 MB | **~41 MB compressed** |

**Why the history was squashed:** the weights were committed early, so even after removing them
from the index every clone still downloaded 22 MB of dead history. A single clean root commit is
the only way to get a genuinely small repo. The full narrative history is gone — the *code*,
tests, reports and documentation are all identical, and `documentation/` still records every
measurement.

**Why the weights stay on disk:** `pytest` still loads real adapters in `tests/test_ml_inference.py`.
Deleting them would make ML tests unrunnable. They are reproducible by re-running the training
script, and they ship inside `DebugMind-AI-Complete.zip`.

---

## Step 1 — Create the repository

1. Go to <https://github.com/new>
2. Repository name: `Ai-error-and-debug-dedication-system-`
3. **Public** or **Private** — either works with Vercel
4. Do **not** tick "Add a README", ".gitignore" or "license" — the archive already has them

## Step 2 — Create an access token

1. GitHub → **Settings** → **Developer settings** → **Personal access tokens** → **Tokens (classic)**
2. **Generate new token (classic)**
3. Scope: tick **`repo`** (nothing else is needed)
4. Copy the token — it is shown once

> If your account has 2FA-only or SSO restrictions, authorise the token for the org first.

## Step 3 — Extract and push

```bash
# extract the archive
unzip DebugMind-GitHub-Push.zip
cd ai-software-debug-system          # note: the folder may be named "pushpack"

# point it at YOUR repository
git remote add origin https://github.com/<YOUR-USERNAME>/Ai-error-and-debug-dedication-system-.git

# the archive is already on branch "main" with one clean commit
git push -u origin main
```

When git asks for a password, paste the **token**, not your account password.

### If `git push` says the remote already has commits

```bash
git push -u origin main --force
```
Only do this on the **new empty** repository you just created.

## Step 4 — Verify the push actually worked

```bash
git remote show origin            # should show main tracking origin/main
git log --oneline -1              # one commit
```

On GitHub, open the repo and confirm:
- `backend/app/analyzers/cpp_analyzer.py` exists
- `frontend/src/pages/ReviewQueue.jsx` exists ← this is the newest screen
- `ml/checkpoints/codebert-v4/adapter/` exists but contains **no** `.safetensors`

---

## Step 5 — Connect Vercel

You have two projects to wire up, matching the existing deployment:

| Vercel project | Repo Root Directory | Framework | Build |
|---|---|---|---|
| `debugmind-ai-alpha` (frontend) | `frontend` | Vite | `npm run build` → `dist` |
| `debugmind-ai-api` (API) | *(repository root)* | Other | serverless via `api/index.py` |

In **Vercel → Project → Settings → Git**, connect the new repository. Then in
**Settings → Environment Variables** copy these from the old project (they already exist there):

```
DEBUG_DATABASE_URL   = <your Neon PostgreSQL connection string>
DEBUG_AUTH_ENABLED   = false
```

Do **not** set `DEBUG_AI_ENABLED=true` on Vercel: the model checkpoints are not deployed, so the
API would advertise models it cannot load. Leaving it false is what the "no fabricated AI
results" rule requires.

---

## Step 6 — Verify the deployment (run these, don't trust the green check)

Replace `<api>` and `<frontend>` with your domains.

```bash
# 1) new detection rule is live -> expect 1 finding with a compiling fix
curl -s -X POST https://<api>/api/analyze -H 'Content-Type: application/json' \
  -d '{"code":"public class T { public static int avg(java.util.List<Integer> v){int s=0; for(int x:v) s+=x; return s/v.size();} }","language":"java","filename":"T.java"}'

# 2) project upload route exists -> expect 201 (the old deployment returned 404)
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://<api>/api/project/upload -F 'file=@project.zip'

# 3) new frontend bundle shipped -> expect a number greater than 0
curl -s https://<frontend>/assets/index-*.js | grep -c "Review Queue"
```

All three must pass. When they do, the deployment matches the local project.

---

## Honest limits

- **I could not push this myself.** This environment has no GitHub credentials, no `gh` CLI and
  no configured remote. There is no GitHub connector available here. The push happens from your
  machine with your token — that is not a workflow choice, it is a hard limit of where I run.
- **The squash removed the old commit messages.** If your supervisor wants to see the
  development history, `documentation/` and `DELIVERY_MANIFEST.json` carry the evidence instead
  (measurements, test counts, screenshots, hashes).
- **Serverless remains a demo.** Training and background preprocessing stay disabled on Vercel
  (HTTP 503 by design); the durable analyzer needs a real host.
- **Weights are not in the repo by choice.** A fresh clone can run every backend test except the
  ones that need real adapters; those need `DebugMind-AI-Complete.zip` or a re-training run.
