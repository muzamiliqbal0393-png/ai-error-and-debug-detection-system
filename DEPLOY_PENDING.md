# Deploy pending — checked again 2026-12-02

**Verdict: still blocked, and not by this repository.** The Vercel connector is now reachable, so this was
re-tested rather than assumed:

| Call | Result |
|---|---|
| `validate_credential` | `success: true` — the token itself is accepted |
| `get_authenticated_user` | `muzamiliqbal0393-5501`, `defaultTeamId: team_VPdn35xkQtwNO3FQZovqlDx9`, **`limited: true`** |
| `list_teams` | `{"teams": []}` — the account reports no teams |
| `list_projects` (personal scope) | **Access denied** |
| `list_projects` (default team scope) | **Access denied** |

So the token authenticates but carries no read access to projects or deployments. Nothing in this
workspace can change that; the fix is token/scope permissions on the Vercel account. No `VERCEL_TOKEN`
exists in the sandbox either (the earlier one was revoked, as instructed).

## What is waiting to go live

Everything below is implemented, tested and committed locally (HEAD after this round):

* 15 commits' worth of product work, including **accounts** (`/login`, `/register`, JWT sessions),
  **PDF reports**, `DELETE /api/history/{id}`, **`/api/issues`**, **`/api/reports`**, Settings,
  and this round's **Projects persistence** (`/api/projects`) and **workspace analytics**
  (`/api/analytics/summary`).
* The ML round: dataset pipeline, training scripts, checkpoints, evaluation reports.
* Local state: **321 passed, 13 skipped**; browser checks **17/17** for the new pages.

## Once a token with project scope is available

```bash
cd /home/user/ai-software-debug-system
VERCEL_TOKEN=<paste-from-https://vercel.com/account/tokens> ./scripts/deploy_vercel.sh
```

Or, with the connector working, a single `create_deployment` call against the `debugmind-ai` project.

### Before the deploy, set one environment variable (recommended)

| Variable | Why | If you skip it |
|---|---|---|
| `DEBUG_JWT_SECRET` | Long random string; signs the account JWTs | A random per-instance secret is generated, so sessions die on every cold start. `/api/health` reports `accounts.secret: "ephemeral"`, so this is visible rather than silent. |

## Post-deploy checklist

```bash
B=https://debugmind-ai-alpha.vercel.app
curl -s $B/api/health | grep -o '"accounts":{[^}]*}'
curl -s -o /dev/null -w '%{http_code}\n' $B/api/analytics/summary      # 200 once deployed
curl -s -o /dev/null -w '%{http_code}\n' $B/api/projects               # 200 once deployed
```

## Note on the build

`npm run build` (vite production build) is killed on this sandbox at 2 vCPU / 1,982 MB — measured again
this round: `vite build` reaches "2654 modules transformed" and the OOM killer takes it, with or without
`--minify false`. The dev server (`npm run dev`, what the verification uses) runs fine, and Vercel builds
remotely, so this does not block the deploy — it only means the production bundle cannot be produced here.
