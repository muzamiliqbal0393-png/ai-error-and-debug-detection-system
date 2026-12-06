# Deployment Status — measured, not assumed

Generated: 2026-11-07 (Asia/Karachi)
Local HEAD: **afc11d2**

## The honest summary

A deployment **already exists and is live**, but it is **stale**: it was built before the
reviewer screen, the frontend polish pass, and the detection-breadth fixes. I could not
redeploy it from here because the connected Vercel token is read-only for this account
(`list_projects`, `get_project` and `list_deployments` all return *Access denied*).

So: **live URL exists, but it is not the current project.** This page records exactly how far
behind it is, and the three commands that fix it.

## What is live right now

| | URL | State |
|---|---|---|
| Frontend | https://debugmind-ai-alpha.vercel.app | 200 OK — old bundle `index-DU04mAbg.js` (203 KB) |
| API | https://debugmind-ai-api.vercel.app | 200 OK, ~1.0 s warm, PostgreSQL (Neon) connected |
| Health | https://debugmind-ai-api.vercel.app/api/health | `{"status":"ok","database":"connected"}` |

The live API runs with `models.enabled=false` — the static engine only, exactly as the
"no fabricated AI results" rule requires.

## How stale, measured

I grepped the live JavaScript bundle and probed the live API for features that exist locally.

| Feature | Live | Local |
|---|---|---|
| "Review Queue" in the shipped bundle | absent | present |
| "Approve for training" | absent | present |
| "In plain words" beginner panel | absent | present |
| History pagination ("Showing 1–25 of N") | absent | present |
| Severity legend shares | absent | present |
| `POST /api/project/upload` | **404** | **201** |
| Java `sum / values.size()` | **0 findings** | **1 finding + compiling fix** |
| C++ `printf("%s", std::string)` | **0 findings** | **1 finding + compiling fix** |

That last pair matters most: the deployed analyzer **misses two of the three real defects**
fixed in commit `afc11d2`.

## Why the connection cannot deploy

| Attempt | Result |
|---|---|
| `get_authenticated_user` | works — `muzamiliqbal0393-5501` |
| `list_teams` | works — returns `[]` |
| `list_projects` (no team) | **Access denied** |
| `list_projects` (default team scope) | **Access denied** |
| `get_project debugmind-ai-alpha` | **Access denied** |
| `list_deployments` | **Access denied** |

A read-only or project-scoped token cannot create a deployment, so I stopped rather than
firing write calls that would fail.

## To deploy the current project — pick one

### Option A: redeploy from GitHub (recommended)

The repo is already wired to Vercel, so a push is the whole deploy:

```bash
cd /home/user/ai-software-debug-system
git remote add origin https://github.com/muzamiliqbal0393-png/Ai-error-and-debug-dedication-system-.git
git push origin HEAD:main        # requires a GitHub token with repo write
```

Vercel then rebuilds both projects automatically. Expected build: ~2 min.

### Option B: Vercel CLI from this machine

```bash
npm i -g vercel
vercel login                     # interactive, or set VERCEL_TOKEN
cd frontend && vercel --prod --yes
cd ../ && vercel --prod --yes    # the api/ project
```

### Option C: fix the connector token

In Vercel → Account Settings → Tokens, create a token with **full account** scope, reconnect it
in this chat, and I will do the deployment end to end (create deployment, set env vars, verify
the three probes above against the new URL).

## Two things the deployment needs besides code

1. **`DEBUG_DATABASE_URL`** — Neon connection string. The live API already reports PostgreSQL,
   so this variable exists in the Vercel project; keep it.
2. **`DEBUG_AUTH_ENABLED`** — leave **false** for the demo, or the reviewer screen will demand a
   bearer token. If you set it true, also set `DEBUG_API_TOKEN` and paste the same token into
   Project Settings in the UI.

## Verification after deploy (run these, do not trust the green check)

```bash
# must return 1 finding with a compiling fix
curl -s -X POST https://<api>/api/analyze -H 'Content-Type: application/json' \
  -d '{"code":"public class T { public static int avg(java.util.List<Integer> v){int s=0; for(int x:v) s+=x; return s/v.size();} }","language":"java","filename":"T.java"}'

# must return 201, not 404
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://<api>/api/project/upload -F 'file=@project.zip'

# the shipped bundle must mention the reviewer screen
curl -s https://<frontend>/assets/index-*.js | grep -c "Review Queue"   # expect > 0
```

## Limits I will not paper over

- **Serverless is a demo, not durable infrastructure.** Vercel function limits apply; training
  and background preprocessing return 503 there by design.
- **Model checkpoints are not deployed.** The hybrid lane stays disabled in production, so the
  live system is static-analysis only. No accuracy is claimed there.
- **The free Neon database is shared with the old deployment.** Once the new build is live it will
  read the same persistent analyses and feedback — which is what you want.
