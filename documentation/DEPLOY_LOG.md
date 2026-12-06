# Deployment — LIVE and verified

Date: 2026-11-07 (Asia/Karachi)
Commit deployed: **`03162ef`** (`docs: where the API URL comes from and where it must be set`)

## The two URLs

| | URL | Status |
|---|---|---|
| **Frontend** | <https://debugmind-ai-alpha.vercel.app> | 200, new bundle `index-DjJ27_ka.js` |
| **API** | <https://debugmind-ai-api.vercel.app> | 200, `/api/health` ok |
| Health | <https://debugmind-ai-api.vercel.app/api/health> | `{"status":"ok","database":"connected","database_engine":"PostgreSQL"}` |

Both projects were stale (built from `cf35ea6`, before the reviewer screen and the
detection-breadth fixes). They now run `03162ef`.

## Why the push alone did not deploy anything

Each Vercel project had Git deploys turned **off**:

```
gitProviderOptions: { "createDeployments": "disabled", "disableRepositoryDispatchEvents": true }
```

Vercel rejects pushes for projects in that state, which is why the frontend bundle did not change
after the GitHub push. I set `createDeployments: "enabled"` on both projects and triggered the
deployments explicitly.

Vercel-connected GitHub also could not be used to verify this: the fine-grained PAT returns
`Resource not accessible by personal access token` for the deployments and check-runs APIs, and
GitHub reported **0 commit statuses**. Verification below therefore comes from the Vercel API and
from HTTP requests against the live URLs, not from a green checkmark.

## Deployments created

| Project | Deployment | Commit | State |
|---|---|---|---|
| `debugmind-ai-api` | `dpl_49KbCLmabrDZvekS1GD8wfGv1tGh` | `03162ef` | READY |
| `debugmind-ai` (frontend) | `dpl_ButF76cirXSgZVw23kewTvkB8ZhU` | `03162ef` | READY |

## Verification — real requests against the live URLs

### Frontend

| Check | Result |
|---|---|
| Bundle name | `index-DU04mAbg.js` → **`index-DjJ27_ka.js`** (changed) |
| `VITE_API_BASE` baked into bundle | `https://debugmind-ai-api.vercel.app` ✅ |
| "Review Queue" across 30 JS chunks | present in **2** files |
| "In plain words" | present |
| "Approve for training" | present |
| History pagination | present |
| Routes `/`, `/review`, `/history`, `/analyzer` | all **200** |

### API — the real project proof

`POST /api/project/upload` with the 3-file test project (`/tmp/newproject.zip`):

```
HTTP 201 in 1.48 s
files 3 | findings 9 | skipped 0
severity {critical: 3, high: 5, medium: 1}
category {security: 3, runtime: 5, logic: 1}
```

| file | line | sev | finding | fix_kind | patch check |
|---|---|---|---|---|---|
| src/buffer_ops.cpp | 6 | critical | Unbounded memory operation (CWE-120) | cpp_strcpy | rejected — no g++ |
| src/inventory.py | 7 | critical | Deserialization with pickle | py_pickle_json | **parses** |
| src/inventory.py | 22 | critical | SQL injection, string-built query | py_sql_variable | **parses** |
| src/buffer_ops.cpp | 14 | high | Division by `count`, no zero guard | cpp_divide_guard | rejected — no g++ |
| src/buffer_ops.cpp | 18 | high | `printf("%s", std::string)` | cpp_printf_string | rejected — no g++ |
| src/Billing.java | 14 | high | Unchecked cast | java_checked_cast | rejected — no javac |
| src/Billing.java | 22 | high | Division by `values.size()`, no empty guard | java_divide_guard | rejected — no javac |
| src/inventory.py | 15 | high | Off-by-one loop boundary | range_len_plus_one | **parses** |
| src/inventory.py | 11 | medium | Division by zero, empty collection | guard_empty_sequence | **parses** |

**Same 9 findings as the local run.** The two rules that were silent before the fixes are both
reported in production now (`java_divide_guard` on Billing.java:22, `cpp_printf_string` on
buffer_ops.cpp:18).

### CORS (frontend → API must actually work in a browser)

```
OPTIONS /api/analyze   Origin: https://debugmind-ai-alpha.vercel.app
  -> HTTP 200
     access-control-allow-origin: https://debugmind-ai-alpha.vercel.app
     access-control-allow-methods: GET, POST, DELETE, OPTIONS
POST /api/analyze (same Origin)  -> HTTP 201, allow-origin echoed
```

### Data layer

| Endpoint | Result |
|---|---|
| `/api/health` | 200, PostgreSQL connected |
| `/api/dashboard/summary` | 200, `{analyses: 19, bugs: 26, critical: 1, fixed: 4}` |
| `/api/history` | 200, 19 items |
| `/api/models` | 200, model registry listed |

Analyses from the live deployment are being persisted to Neon PostgreSQL.

---

## Honest limits of this deployment

1. **Patches are not compile-verified in production.** The Vercel Python runtime has no `g++`,
   `javac`, `cppcheck`, or `clang-tidy`. Detection is unaffected — all 9 findings fire — but 5 of 9
   patches come back with `patch_rejected: "g++ is not installed, so the patch was not verified"`
   and only 4/9 reach a verified state (`parses`). Locally all 9 verified against real compilers.
   A host with a toolchain restores that.
2. **The ML classifier is not in the path.** `models.enabled: false`,
   `mode: static_with_labeled_fallbacks`. The health endpoint says so itself; nothing is
   pretending a model made these findings.
3. **Serverless is a demo.** Training and background preprocessing stay disabled (503 by design);
   function timeouts and memory limits apply.
4. **`/api/project/upload` returns 422 without a file** — that is a correct validation error, not
   a break. With the file it returns 201.
5. **The old history is gone from GitHub `main`.** It is preserved at branch
   `backup/pre-deploy` (`cf35ea6`).

## Security follow-ups

- The GitHub PAT pasted in chat should be **revoked** (GitHub → Settings → Developer settings → Tokens).
- The Vercel token `vcp_7Qbj…` should be **revoked** at <https://vercel.com/account/tokens>.
  Nothing persists it outside this session, but a pasted token should be treated as leaked.
