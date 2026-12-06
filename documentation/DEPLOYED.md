# Live deployment — verified

**URL:** https://debugmind-ai-alpha.vercel.app
**Deployed:** 2026-11-07 · frontend + backend dono ek hi deployment par

## Kya chal raha hai (naapa hua)

| check | nateeja |
|---|---|
| `/` | 200 · built UI |
| `/api/health` | 200 · `status: ok` · **PostgreSQL connected** · `vercel_serverless` |
| `/analyzer` (refresh) | 200 · SPA fallback |
| `/docs` | 200 · **Swagger UI** (content verified, sirf status nahi) |
| `/openapi.json` | 200 · **asli schema, 22 paths** |
| `POST /api/analyze` | 201 · asli findings (python/java/cpp) |
| `/api/history` | rows persist — **durable, Neon Postgres** |
| asli browser journey | landing → Launch workspace → paste → report · **0 console errors** |

## Jo deploy karte waqt theek karna pada (sab asli defects)

| # | masla | hal |
|---|---|---|
| 1 | project `rootDirectory: frontend` tha → **Python function upload hi nahi hui**, API 404 | project settings clear kiye, `vercel.json` hi control karta hai |
| 2 | commit author team member nahi → build `TEAM_ACCESS_REQUIRED` se block | git author aap ke account par set |
| 3 | SPA rewrite `/docs` aur `/openapi.json` ko nigal raha tha | dono ko function par rewrite kiya |
| 4 | Neon integration ke `DATABASE_URL` `DEBUG_` prefix ke baghair → **Postgres maujood tha magar use nahi ho raha** | `DEBUG_DATABASE_URL` banaya + code mein fallback chain |
| 5 | `VITE_API_BASE` purane alag API host par point karta tha → UI aur API drift | deploy ki gayi — bundle ab same-origin `/api/...` |
| 6 | language metadata `to_dict()` ke baad set hoti thi → Python finding par **Java snippet** | pehle attach, phir explain; Python snippet bhi add kiya |

## Vercel par kya nahi chalega (health khud batata hai)

- **AI models** — torch/model resident nahi reh sakta serverless mein → `static_rules_only`
- **training / dataset preprocessing** — background jobs nahi
- **native analyzers** (SpotBugs, clang-tidy) — tool status per-analysis report hota hai
- **host execution** — by design band (`untrusted_code_execution: false`)

History **durable** hai (Postgres), `/tmp` par nahi.

## Dobara deploy karna ho to

```bash
cd ai-software-debug-system
VERCEL_TOKEN=xxx ./scripts/deploy_vercel.sh
```
Script deploy karti hai, readiness ka wait karti hai, 6 checks (content samet) karti hai aur live API
par asli analysis chala kar findings print karti hai. Pehli failure par ruk jati hai.
