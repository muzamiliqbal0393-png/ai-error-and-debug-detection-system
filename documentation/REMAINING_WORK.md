# Remaining Work — Mega Prompt Gap Audit

**Date:** 2026-11-07
**Repo HEAD:** `92f893b` (verified via `git log`)
**Live site:** https://debugmind-ai-alpha.vercel.app — old build, still running the pre-auth API surface
**Baseline:** `pytest tests` → 5 collection errors + **17 failing tests**; `cppcheck` / `clang` / `clang-tidy` **not installed** in this environment

> This audit was produced by reading the code, not from memory. Every ✅ below has a file/route/test
> behind it. Every ❌ was confirmed missing by grep or by an import error.

---

## 1. Honest snapshot: what is genuinely built

| Area | Evidence | Verdict |
|---|---|---|
| Three static analyzers | `backend/app/analyzers/{python,java,cpp}_analyzer.py`, tree-sitter bridge `treesitter.py` | ✅ real |
| Hybrid engine + merging | `services/hybrid_engine.py`, `analysis_service.py` | ✅ real |
| Deterministic fix/repair loop | `services/deterministic_fixes.py`, `repair_loop.py`, `/api/fix`, `/api/repair-loop` | ✅ real |
| Execution evidence (sandboxed) | `services/sandbox.py`, `execution_runner.py`, `sandbox_execution_enabled=False` gate | ✅ real, opt-in |
| DB models | 8 tables: `users`, `code_analyses`, `detected_errors`, `suggested_fixes`, `model_information`, `training_records`, `dataset_information`, `developer_feedback` | ✅ matches mega-prompt §8 |
| 8 dataset adapters | `ml/datasets/adapters/` — BugsInPy, Defects4J, QuixBugs, Juliet, CodeXGLUE, Devign, BigVul, ManySStuBs4J | ✅ matches §6 |
| Training pipeline | `ml/preprocessing`, `ml/training` (LoRA, low-mem, merge, validate), `ml/inference` | ✅ real scripts |
| Evaluation harness | `ml/evaluation/*` (classifier, repair, explanation, hybrid probes, metrics) | ✅ real |
| Real model checkpoints | `ml/checkpoints/` 42 MB — codebert-v2…v7, codet5-v2…v5 | ✅ actually trained |
| Frontend | 13 pages, Monaco editor, Recharts charts, Lucide icons, landing page | ✅ real |
| REST surface | 22 routes (see §10) | 🟡 partial |

**Measured model results that must be reported honestly (do not inflate):**

- CodeBERT classifier (`reports/evaluation/codebert_metrics.json`, 283 records):
  accuracy **0.5689**, macro-F1 **0.4422**, weighted-F1 **0.4411**
- CodeT5 repair (`codet5_metrics.json`, 20 records): exact-match **0.0**, normalised-match **0.0**,
  identity output rate **0.9** → the repair model currently copies its input; it is **not** usable as a fixer

These numbers belong in SRS/README/thesis as-is. Never quote them as high-accuracy.

---

## 2. Gap checklist by mega-prompt section

### §1 Objectives

| # | Objective | Status | Missing |
|---|---|---|---|
| 1 | Syntax errors | ✅ | — |
| 2 | Runtime errors | ✅ (execution evidence, gated) | — |
| 3 | Logical bugs | ✅ | — |
| 4 | Security vulnerabilities | ✅ | — |
| 5 | Classify error type | ✅ | — |
| 6 | Severity (Critical/High/Medium/Low) | ✅ | — |
| 7 | Plain-English explanation | ✅ `plain_explanation.py` | — |
| 8 | Suggest corrected code | ✅ deterministic | AI repair is copy-only (see above) |
| 9 | Buggy/fixed side by side | ✅ `Results.jsx` | buggy snippet vs *actually applied* patch needs verification |
| 10 | Downloadable report | 🟡 Markdown + CSV only | **PDF + JSON missing** |
| 11 | Python / Java / C++ | ✅ | — |
| 12 | Static + AI combined | ✅ | — |
| 13 | Store previous scans | ✅ | — |
| 14 | Accept / reject fixes | 🟡 `developer_feedback` table + `/api/feedback` exist | **accept-fix / reject-fix / reject-detection endpoints missing** |
| 15 | Feedback → model improvement foundation | 🟡 `export_feedback.py` exists | **review queue UI wiring not verified** |

### §2 Technology stack

| Item | Status |
|---|---|
| React, HTML5, CSS3, JS, Monaco, Lucide, Recharts | ✅ |
| **Tailwind CSS** | ❌ removed by decision (deleted along with the theme work — see Decisions below) |
| Python, FastAPI, REST, Pydantic | ✅ |
| PyTorch, Transformers, scikit-learn, CodeBERT, CodeT5 | ✅ |
| **Code Llama / StarCoder** | ➖ documented as hardware-impossible (1982 MB > RAM); `starcoder_model` config exists but unset |
| Python AST, Tree-sitter, Pylint, Flake8, Cppcheck | ✅ |
| **JavaParser, SpotBugs, PMD** | 🟡 `docker/spotbugs`, `spotbugs_worker.py`, config commands exist; **no JVM tool installed here**, fallback path only |
| **Clang / Clang-Tidy** | ❌ not installed; config points at binaries that do not exist |
| SQLite | ✅ MongoDB ➖ optional, not implemented (acceptable: prompt says optional) |
| Git, GitHub, Docker | 🟡 `.github/workflows` **does not exist** → **no CI** |
| GitHub Actions | ❌ see above |

### §3 UI pages

| Page | Status | Missing |
|---|---|---|
| A. Landing — logo, intro, features, languages, how-it-works, stack, **team members**, footer | 🟡 | **only "University of Narowal · BS CS · 5th Semester" — Muzamil / Asma / Areesha not listed** |
| B. Authentication — login, register, logout, hashing, profile, protected dashboard | ❌ | **entire auth layer gone**: `core/accounts.py`, `api/auth.py`, `services/auth.jsx`, `AuthPage.jsx` missing; no hashing, no JWT, no route guards |
| C. Dashboard — 7 counters, recent activity, distribution, language-wise, weekly | 🟡 | counts exist via `/api/dashboard/summary`; **`/api/dashboard/analytics` (weekly + per-language series) missing**; "bugs fixed" needs a definition (accepted-fix count) |
| D. Code Analyzer — paste, upload, language select, highlighting, line numbers, analyze/clear/download, loading | ✅ | — |
| E. Results — totals, type, severity, line, description, root cause, AI explanation, suggestion, confidence-when-available, side-by-side, accept/reject/copy/download, analyze again | 🟡 | accept/reject not persisted; **"Analyze Again" not wired** (`/api/analyze/{id}/reanalyze` missing) |
| F. **Bug Details page** (`/issues/{id}`) — issue id, language, category, severity, file, line, original, fixed, explanation, detection method, recommendations | ❌ | **no separate route**; buried inside `Results.jsx`; `/api/issues/{id}` missing |
| G. Scan History — view, search, filter language, filter severity, open report, delete | 🟡 | list/search/filter ✅; **`DELETE /api/history/{id}` missing**; **history is not per-account** (all accounts see all scans) |
| H. Reports — PDF, JSON, CSV with project/scan/date/language/totals/classification/severity/descriptions/fixes/summary | ❌ | **Markdown + CSV only**; no PDF, no JSON, no `/api/reports` listing |
| I. Settings — profile, theme, default language, analysis prefs, DB info, about | 🟡 | page exists; **profile edit / password change / reset missing** (no backend); theme toggle lost with `theme.js` |

### §4 Hybrid engine
✅ Two engines, merge, normalise, severity, rank, explain, fix, persist — all present and exercised by tests.
🟡 "Merge duplicates" — worth one explicit test asserting an issue reported by both engines appears once.

### §5 Language support
✅ Python, Java, C++. Example detections (zero-division, null-deref, out-of-bounds/leak) covered by `tests/test_python_analyzer.py`, `test_java_cpp_analyzer.py`.

### §6 ML training pipeline
✅ Dataset loaders, preprocessing, tokenisation, training, validation, evaluation, save/load, inference — all exist.
🟡 **Training JSONL schema** — prompt specifies `language, buggy_code, fixed_code, error_type, severity, explanation`; verify `ml/datasets/schema.py` accepts exactly this and document a converter.

### §7 Evaluation system
🟡 Per-component reports exist (classifier, repair, explanation, capability probes).
❌ **The side-by-side comparison "static only vs AI only vs hybrid" with a chart is missing** (`reports/evaluation/` has no hybrid metrics file).

### §8 Database
✅ All 8 entity types exist.
❌ **Missing tables:** `projects` + project documents, `reports`, `model_configurations` as first-class rows (currently folded into `model_information`).
❌ No per-account scoping (`owner_id`) → violates "secure access controls".

### §9 Backend API
See §10 route table — 18 of the prompt's ~30 endpoints are missing.

### §10 API route gaps (verified by grep of live code)

**Exists (22):** `POST /api/analyze`, `POST /api/upload`, `POST /api/format`, `POST /api/fix`, `POST /api/explain`,
`POST /api/feedback`, `POST /api/project/upload`, `POST /api/repair-loop`, `GET /api/datasets`,
`GET /api/datasets/{slug}/samples`, `POST /api/datasets/{slug}/prepare`, `GET /api/feedback`,
`POST /api/feedback/{id}/review`, `GET /api/history`, `GET /api/history/export.csv`, `GET /api/dashboard/summary`,
`GET /api/history/{id}/report.md`, `GET /api/history/{id}`, `GET /api/models`, `GET /api/metrics`,
`POST /api/train`, `GET /api/train/status`

**Missing — required:**

| Prompt endpoint | Why it matters |
|---|---|
| `POST /api/auth/register` | page B |
| `POST /api/auth/login` | page B |
| `GET /api/auth/profile` | page B, I |
| `PUT /api/auth/profile` + password change | page I |
| `POST /api/auth/forgot-password` / `reset-password` | page I |
| `POST /api/analyze/{scan_id}/reanalyze` | page E "Analyze Again" |
| `GET /api/issues` | page F |
| `GET /api/issues/{id}` | page F |
| `POST /api/issues/{id}/feedback` | §11 |
| `POST /api/issues/{id}/accept-fix` | §11, "bugs fixed" counter |
| `POST /api/issues/{id}/reject-fix` | §11 |
| `POST /api/issues/{id}/reject-detection` | §11 "Mark as Incorrect Detection" |
| `DELETE /api/history/{id}` | page G |
| `GET /api/reports` | page H |
| `GET /api/reports/{id}/pdf` | page H |
| `GET /api/reports/{id}/json` | page H |
| `GET /api/reports/{id}/csv` | page H (CSV exists but under a different path) |
| `GET /api/dashboard/analytics` | page C weekly + language series |
| `GET /api/projects`, `GET /api/projects/{id}`, project report | mega-prompt §8 "Projects" |

### §11 Security
✅ File size cap (`max_upload_bytes` 1 MB), extension allow-list, no shell execution, sandboxed execution opt-in, timeouts, env-var config, rate limiting.
❌ **Password hashing and JWT authentication — nothing** (`core/security.py` is bearer-token roles only).
❌ Per-user authorisation on scans/issues (no `owner_id`).
🟡 "Never run uploaded code on the main server" — satisfied by default-off gate, but the code path lives in-process; document this clearly.

### §12 VS Code extension
🟡 `vscode-extension/` exists with commands + `debugmind.apiUrl` (default `http://127.0.0.1:8000`) and `debugmind.apiToken`.
❌ Not pointed at the deployed backend; no published settings docs; no smoke test against the live URL.

### §13 Folder structure
🟡 Close, but `backend/app/reports/` and `backend/app/security/` are missing as directories (PDF lives at `services/pdf_report.py` when rebuilt), `docs/` is `documentation/` (fine), `ml/checkpoints` present.

### §14 Testing
| Required test area | Status |
|---|---|
| Correct code / syntax / runtime / logical / security per language | ✅ largely covered |
| Empty source, invalid upload, large file, unsupported language | 🟡 partial |
| AI model unavailable | ✅ capability probes |
| **DB failure** | ❌ |
| **API authentication** | ❌ (`tests/test_auth_accounts.py` exists but imports a deleted module) |
| **Report generation** | ❌ (`tests/test_pdf_report.py` exists but module is gone) |
| Frontend tests | 🟡 `frontend/e2e`, `frontend/tools` present; Playwright harness needs `browser/libroot` |
| **Current suite health** | ❌ 17 failed + 5 collection errors |

### §15 Documentation
✅ README, `SRS.md`, `ARCHITECTURE.md`, `API.md`, `SECURITY.md`, `TESTING.md`, `DATASETS.md`, `TRAINING_PIPELINE.md`, `TRACEABILITY.md`, 2 SVGs (`architecture.svg`, `training_pipeline.svg`).
❌ **Missing diagrams:** use-case, data-flow, flowchart (the generated set was lost), DB schema doc.
🟡 `API.md` is now out of date relative to actual routes.

### §16–§18
Everything in §16/§18 maps onto the gaps already listed. No extra blocker.

---

## 3. Build order (next work, smallest-risk first)

Each step ends with a commit + test run. This is deliberately ordered so nothing depends on a
large surface at once, because three workspace rollbacks have already destroyed work.

| # | Step | Files | Verify |
|---|---|---|---|
| 0 | **Stop the bleeding** | fix `SAFE_BACKUP.sh` (disk check, real bundle), mirror branch push to local bare repo, generate a downloadable zip each phase | `git bundle verify`, zip opens |
| 1 | Repair suite to green | write `services/pdf_report.py`, `services/deterministic_fixes.misaligned_clauses`, `frontend` serving helper, `no_path_leaks` target | `pytest` 0 errors |
| 2 | Accounts + auth | `core/accounts.py`, `api/auth.py`, `frontend/services/auth.jsx`, `pages/AuthPage.jsx`, route guards, `owner_id` on `Analysis` | `tests/test_auth_accounts.py` + manual login/register/logout |
| 3 | Profile, password change, reset | same files + `DEBUG_RESET_TOKEN_IN_RESPONSE` gate (no mail provider) | new tests |
| 4 | Issues REST | `api/issues.py` — list, detail, feedback, accept-fix, reject-fix, reject-detection | `tests/test_rest_surface.py` |
| 5 | Reports | `api/reports.py` + PDF/JSON/CSV for one analysis | `tests/test_pdf_report.py` |
| 6 | History delete + per-account filter; reanalyze | `api/history.py` | isolation test: user A cannot see/delete user B |
| 7 | Projects | `projects` + `project_documents` tables, `/api/projects`, project report | project upload → list → detail |
| 8 | Analytics | `/api/dashboard/analytics` (severity, category, language, last 7 days) + Recharts wiring | numbers equal a hand-computed fixture |
| 9 | Bug Details page | `routes: /issues/:id` + page; deep link from Results | direct URL load works |
| 10 | Frontend wiring | Settings profile/prefs/theme, dashboard charts, Analyze Again, accept/reject buttons | Playwright `verify_auth_ui.py` + `verify_features_ui.py` 10/10 |
| 11 | Extension + CI + docs | `vscode-extension` default URL, `.github/workflows/ci.yml`, diagrams (use-case/DFD/flowchart), API.md refresh, landing team members | CI green locally via `act`-free dry run, `npm run lint` |
| 12 | Deploy | needs `VERCEL_TOKEN`; Vercel build (not local — local build gets OOM-killed) | `/api/auth/status` returns 200 on live |

**Estimated size:** ~30 backend files touched, ~15 frontend files, 3 diagrams, 1 CI workflow.
Steps 1–4 are the critical path; step 12 is blocked on a credential.

---

## 4. Decisions I need from you (or I will take the default)

1. **Tailwind CSS.** Mega-prompt lists it, but it was deliberately removed when the design moved to
   a hand-written design-token stylesheet — and the dark theme that replaced it was lost in the rollback.
   Default if you stay silent: **hand-written CSS, no Tailwind** (fewer moving parts, no build risk).
   Pick Tailwind only if your presentation slides show Tailwind explicitly.

2. **JavaParser / SpotBugs / PMD and Clang-Tidy/Clang.** These need JDK tooling and native LLVM
   binaries that are not installed and add hundreds of MB. Current behaviour is an honest fallback
   (tree-sitter + own rules) with the tool hooks configurable.
   Default: **keep the fallback, document "optional integration"** in SRS limitations.

3. **Datasets.** The adapters exist but datasets are not bundled (licences + size). The prompt says
   "provide download instructions, respect licences" — that is the current state.
   Default: **document only, do not download.**

4. **Report the real numbers.** CodeBERT 0.57 accuracy and CodeT5 0.0 exact-match are the truth.
   Default: **they go into the thesis/SRS unchanged**, with the hybrid static engine carrying detection.

---

## 5. The thing you should actually worry about

Three separate times this workspace has been rolled back to an older state and took a phase of work
with it. Nothing in the sandbox is safe, including `backups/` and `SAFE_BACKUP.sh`, because those live
inside the same snapshot. Until the repo is on GitHub, **every phase I finish can vanish**.

So the order above starts with a real backup mechanism and ends with push + CI. If you can provide a
GitHub PAT (scoped to this one repo, revoked after the push), steps 2–12 survive a rollback because
they will be on the remote.
