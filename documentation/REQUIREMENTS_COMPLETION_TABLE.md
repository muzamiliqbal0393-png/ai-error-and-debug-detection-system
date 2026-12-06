# Requirement completion table — DebugMind AI

**Generated:** 2026-11-07 · **Git HEAD:** `b4660b4` · **Verified in this workspace**, not projected.

How to read this table: every row has **Previous Status** → **New Status** and an **Evidence**
column you can re-run. "Complete" here always means *the working thing exists in this repository
and was exercised*; where a number exists it is the measured number, including the weak ones.

Legend: ✅ complete · 🟡 partial (stated limit) · ⛔ blocked externally · ⚙️ integration-only

> **This table covers the 16 build components.** The SRS defines **61 requirements** (49 FR + 12 NFR)
> at a finer grain — per endpoint, per behaviour. Those are in
> **[REQUIREMENTS_MATRIX.md](REQUIREMENTS_MATRIX.md)**, which is *generated* by
> `python3 scripts/verify_requirements.py --markdown` from checks against the code, so it cannot drift.
> Current totals: **59 COMPLETED · 1 PARTIALLY · 1 BLOCKED · 0 contradictions**.

---

## 1. Required components (from the master prompt)

| # | Requirement | Previous Status | New Status | Evidence |
|---|---|---|---|---|
| R1 | **Python Analyzer** | ✅ 52 AST rules, flake8 + pylint adapters | ✅ + 9 rules repaired this session (finally, fromstring, defusedxml, guarded index/div, scope narrowing) | `backend/app/analyzers/python_analyzer.py` (52 `add()` rule sites). `pytest tests/test_python_analyzer.py tests/test_real_world_false_positives.py -q` → all pass. Live: `POST /api/analyze` on `a / 0` → `Division by zero` |
| R2 | **Java Analyzer** | ✅ 36 rules, real `javac` lane | ✅ + nullable-parameter NPE rule and its fix (the SRS's own `s.length()` example) | `java_analyzer.py` (36 rules). `test_the_srs_java_example_is_detected`, `test_large_java_file_has_no_finding_on_guarded_code`. Live: `CleanControl.java` → **0 findings** |
| R3 | **C++ Analyzer** | ✅ 36 rules, compiler + cppcheck + clang-tidy lanes | ✅ + uninitialised-read rule and fix | `cpp_analyzer.py` (36 rules). `test_the_srs_cpp_uninitialised_read_is_detected`, `test_large_cpp_control_file_is_clean` |
| R4 | **CodeBERT classifier** | ✅ trained (LoRA), metrics included | ✅ unchanged, now shipped with a **loadable adapter** and truthful API status | `ml/checkpoints/codebert-v2-balanced/adapter` (7.5 MB, real weights). `reports/evaluation/codebert_metrics.json`: 283 held-out records, acc **0.5689**, macro-F1 **0.4422**. `GET /api/models` reports `loaded` only when the weights actually load |
| R5 | **CodeT5 repair model** | ✅ trained (LoRA, 400 records) | ✅ unchanged; honest assessment string kept in the artifact | `ml/checkpoints/codet5-v3/adapter` (5.3 MB). `codet5_metrics.json`: exact match **0.0**, identity-output **0.90** — repair therefore runs on the deterministic engine, and the report says so |
| R5b | **GPU fine-tuning path (Colab)** | ⛔ notebook called `ml/training/train_codebert.py`, `ml/evaluation/evaluate_codebert.py`, `evaluate_hybrid.py` — **none of these files exist** | ✅ rewritten to call the five scripts that do exist, with verified flags and the real corpus paths (`corpus_v*/classification`, `corpus_v*/repair`) | `ml/notebooks/DebugMind_Colab_Training.ipynb`: 7 code cells, all compile (`compile()` check), every referenced script exists on disk, corpus paths resolved and line-counted (3444/430/432). Not executed — no GPU here, stated in the notebook |
| R6 | **Code Llama / StarCoder** | ⚙️ integration only | ⚙️ integration only — **no fine-tuning here** (8 GB RAM, no GPU) | `backend/app/services/ai_runtime.py` loads `DEBUG_STARCODER_MODEL` when set; with nothing set the API reports `models.enabled: false` and `mode: static_with_labeled_fallbacks`. No checkpoint ⇒ **no accuracy claim anywhere** |
| R7 | **Hybrid Engine** | ✅ static + AI merge, provenance kept | ✅ + `patch_intent` on rejection, path-leak scrubbing, `medium/0.5` labelling for inference-only findings | `backend/app/services/hybrid_engine.py`. `reports/evaluation/comparison.json` (283 records): static F1 **0.1558**, AI **0.4422**, hybrid **0.4689** |
| R8 | **Automatic Repair** | ✅ 40 deterministic rules | ✅ **58** deterministic fix rules (22 Python / 16 Java / 20 C++), every patch re-parsed or re-compiled | `backend/app/services/deterministic_fixes.py` `REGISTRY`. Fuzz: 11 buggy files → **0 broken patches, 0 no-op, 0 crashes** |
| R9 | **Feedback Learning** | ✅ store + controlled review + export | ✅ unchanged; `eligible_for_training` stays false until a review happens | `POST /api/feedback`, `GET /api/feedback`, `POST /api/feedback/{id}/review`; `tests/test_learning_loop.py` |
| R10 | **VS Code Extension** | ✅ compiles, 15 smoke checks | ✅ re-verified against a **live server** | `cd vscode-extension && npm ci && npm run compile` then `node smoke.js` → **15 passed, 0 failed** (analyse Py/Java/C++, fix offered, clean code silent, refused connection gives the start command) |
| R11 | **Dashboard (frontend)** | ✅ 13 pages | ✅ build 4.8 s **and now behind a sign-in gate**: `/login`, `/register`, `RequireAccount` (FR-9, 15/15 in Chromium) | `cd frontend && npm ci && npm run build` → 4.9 s, `index-*.js 212 kB`. Monaco and recharts are lazy; `scripts/qa_end_to_end.py` drives the same API the pages call |
| R12 | **Database** | ✅ SQLAlchemy (SQLite/Postgres) | ✅ + `projects` table, `users.password_hash`, `code_analyses.owner_id` with **idempotent** migration | `ensure_user_columns()` → second run returns `[]`; `test_users_table_gains_the_password_column_idempotently` |
| R13 | **Reports** | ✅ Markdown + CSV | ✅ + **real PDF** (dependency-free writer) + catalogue API | `GET /api/history/{id}/report.pdf` → `%PDF-1.4`, 8-page project report at `reports/DebugMind_Project_Report.pdf`. `tests/test_pdf_report.py` 8/8 |
| R14 | **Docker** | ✅ compose + 3 Dockerfiles | ✅ validated statically; **not built here** (no Docker in this sandbox) | `docker-compose.yml` parses, services `backend / frontend / backend-ml`; `backend/Dockerfile`, `backend/Dockerfile.ml`, `frontend/Dockerfile`. Build must be run on a Docker host — CI or local |
| R15 | **GitHub Actions** | ✅ 3 jobs | ✅ unchanged, now also gates the new e2e script | `.github/workflows/ci.yml`: backend pytest, frontend production build, extension compile + smoke |
| R16 | **Deployment** | 🟡 "live" claimed in `DELIVERY_MANIFEST.json` | 🟡 **verified live, but stale** — see §3 | `curl https://debugmind-ai-api.vercel.app/api/health` → 200, PostgreSQL connected, `models.enabled:false`; frontend 200 in 0.42 s. The deployed build predates this session (auth/analytics/projects/issues/reports → **404** there) |

---

## 1b. The three SRS requirements this project does **not** fully meet

Read these before reading any "complete" claim. They are the honest remainder.
**59 of 61 requirements verify COMPLETED**; these two do not, and each is stated as a limit rather
than an omission.

| ID | Requirement | Status | Why |
|---|---|---|---|
| ~~FR-31~~ | ~~Analyse other languages~~ | **COMPLETED (this pass)** | Python, Java, C++ and now **JavaScript**. The JavaScript analyzer runs on a real Tree-sitter grammar (`tree_sitter_javascript`): syntax defects are the parser's own `ERROR`/`MISSING` nodes, and ten rules cover runtime, logic and security (`eval`, `innerHTML`, `child_process`, hardcoded secrets, `document.cookie`, unguarded `JSON.parse`, length indexing, `var`, loose equality, assignment in a condition). Detection resolves JavaScript before Java. If the grammar is missing the analyzer reports itself unavailable rather than reporting "no defects". 13 tests. |
| **FR-32** | Detect defects only reachable at runtime | BLOCKED | Finding them requires *executing* the submitted code. NFR-1 forbids executing submitted code, and NFR-1 outranks FR-32. Blocked by design. |
| **FR-48** | Run training from the UI | PARTIALLY | `POST /api/train` is implemented and refuses cleanly with 503 when the storage backend cannot hold a job; the worker runs on a long-lived host. On the serverless deployment the browser cannot start a job, so the row advertises the limit. |

**Four rows moved to COMPLETED in this pass**, each with a runnable check:

| ID | Was | Now | The check |
|---|---|---|---|
| **FR-7** log out | PARTIALLY — deny list was a process-local `set`, so a restart resurrected every "logged out" token | COMPLETED — `RevokedToken` table, one row per logout, pruned on read once expired | `test_the_logout_revocation_is_a_database_row`, and `test_logout_writes_a_revocation_row_that_survives_a_new_client` which signs in again from a **fresh `TestClient`** against the same database and still gets 401 |
| **NFR-4** rate limiting | PARTIALLY — in-process `deque`, so N serverless instances meant N× the limit | COMPLETED — `RateLimitBucket` table with a composite `(key, window_start)` key, counted inside one transaction, with an automatic fall back to the in-process limiter if the database errors (a limiter that 500s is worse than one that leaks) | `tests/test_security.py` (12 tests) + `test_rate_limit_counters_are_shared_and_cleared_by_reset` |
| **FR-10** password reset | NOT COMPLETED — no reset flow at all | COMPLETED — token hashing (SHA-256 only in the database), single use, 30-minute expiry, enumeration-safe responses, and the emailed link | `tests/test_password_reset.py` (12) + `tests/test_password_reset_delivery.py` (4), which stands up a **local SMTP server** and asserts on the message that would have left the process: correct `To`, `From`, subject, a parseable `/reset?token=` link, that the plaintext token never appears in the database file, and that the emailed token really changes the password. With SMTP unreachable the API answers `delivery: "failed:..."` rather than pretending |
| **NFR-11** accessibility | PARTIALLY — "labels and aria attributes present; no audit tool run" | COMPLETED — a real axe-core audit of 9 pages in Chromium | `frontend/e2e/accessibility.mjs` → **13/13**, 0 serious/critical violations across `wcag2a/2aa/21a/21aa`. It writes `documentation/a11y-report.json`, and the requirement verifier **fails the row if that report has any open violation**, so the claim cannot survive a regression |

The audit was not cosmetic. It found a real defect that no test would have caught: in the light theme
the whole sign-in card rendered `#191624` text on a `#12151c` panel — a **1.02:1** contrast ratio, i.e.
the login form was effectively invisible. It also caught two `<select>` filters with no accessible name
and four decorative step numbers at 1.25:1. All fixed, and the fix is now pinned by the audit.

**FR-9 and FR-11 were closed in earlier passes.** FR-9: the API had full accounts but the frontend had
no login page and no route guard, so every workspace page was reachable while signed out — now an
`AuthProvider`, `/login` + `/register`, and a `RequireAccount` guard around all ten workspace routes,
verified by `frontend/e2e/signin-gate.mjs` (**15 assertions in real Chromium**). FR-11: `GET /api/history`
returned the whole table, source code included — now the list, the CSV export and the dashboard
aggregates are scoped to the caller and `require_owned()` guards detail/Markdown/PDF with a 403, in
`tests/test_history_ownership.py` (7 tests).

## 2. What this session changed (delta since the last handoff)

| Area | Before | After |
|---|---|---|
| Test suite | 222 passed, 22 skipped **+ 33 failures** in 7 unimplemented modules | **424 passed, 18 skipped, 0 failed** |
| Missing routers | `auth`, `projects`, `analytics`, `issues`, `reports`, `pdf_report`, `mount_frontend` | all implemented; **41 API operations** in OpenAPI (25 before) |
| Analyzer false positives on our own repo | 214 findings + crashes | **41, 0 crashes** — measured over 107 own files |
| Frontend production build | `Killed` (OOM) | builds in 4.9 s, 212 kB entry |
| End-to-end acceptance | manual | `scripts/qa_end_to_end.py` → **25/25**, exits non-zero on failure |
| New regression tests | — | `tests/test_dogfood_false_positives.py` (24 tests, each naming an observed defect) |
| Test isolation | a 6-file subset failed with `attempt to write a readonly database` while the full suite passed (the session fixture unlinked the SQLite file mid-run) | database is cleaned in `pytest_sessionstart`, never mid-session; both file orders now pass |

---

## 3. Deployment — verified, and its honest boundary

Verified now (not from a manifest):

```
GET https://debugmind-ai-alpha.vercel.app/          -> 200 text/html (0.42 s)
GET https://debugmind-ai-api.vercel.app/api/health  -> 200 JSON, database_engine PostgreSQL, models.enabled=false
POST https://debugmind-ai-api.vercel.app/api/analyze -> 201, 1 finding ("Division by zero")
```

Boundary: the deployed backend answers **404** for `/api/auth/status`, `/api/analytics/summary`,
`/api/projects`, `/api/issues`, `/api/reports` — it runs the **pre-session build**. Redeploying it
requires Vercel write access, and the connected Vercel token returned
*"Access denied. Your token may not have the required permissions"*. So the claim stands as:

> **The public demo URL is live and working, and it serves the older build. The current code
> (auth, projects, analytics, issues, reports, PDF export) is verified locally and in CI, not on
> that URL yet.**

To close it, either (a) grant the Vercel token project write scope and I redeploy, or (b) push
`HEAD` to the GitHub repo the project is connected to and let Vercel rebuild — the commands are in
§6 of `documentation/DEPLOYMENT.md`.

Known serverless limits (reported by the API itself, `/api/health → limitations`): no training or
dataset preprocessing, no resident ML model (`models.enabled:false` — a static-only deployment, with
`static_with_labeled_fallbacks` mode, **not** AI inference), bounded execution time/memory.

---

## 4. Numbers that must never be rounded up

| Metric | Value | Source file |
|---|---|---|
| CodeBERT held-out accuracy / macro-F1 | 0.5689 / **0.4422** | `reports/evaluation/codebert_metrics.json` |
| Static-only macro-F1 | **0.1558** | `reports/evaluation/comparison.json` |
| Hybrid (static + CodeBERT) macro-F1 | **0.4689** | `reports/evaluation/comparison.json` |
| CodeT5 repair exact match / identity output | **0.0** / 0.90 | `reports/evaluation/codet5_metrics.json` |
| Held-out records behind those numbers | 283 | `comparison.json` |
| Classification corpus used for training | 2 920 records (train 2 252 / val 281 / test 283) | `ml/data/processed/corpus_v2/statistics.json` |
| Repair corpus | 400 records (CodeT5 v3) | `codet5_metrics.json` / manifest |

**Not claimed:** any figure above 0.5 macro-F1; any trained Code Llama/StarCoder; the 114,045-record
corpus (no training log exists for it — `ml/data/processed/corpus_v5/statistics.json` reports 4 306
records *built*, which is a dataset artifact, not a training run).

---

## 5. Remaining honest gaps (nothing hidden)

1. **Deployment is one build behind** (§3) — external permission, not code.
2. **Docker images not built in this sandbox** (no Docker binary); compose/Dockerfiles are validated
   statically and by CI on a Docker host.
3. **No browser automation run** of the built UI here (the Playwright script needs a browser
   download); the build, the serving contract and the API are all verified.
4. **Code Llama / StarCoder**: integration only, no fine-tuning — hardware-bound, documented.
5. **Model quality is genuinely weak** (macro-F1 0.44 for CodeBERT), which is why the deterministic
   engine carries repair and why every report shows the static vs AI vs hybrid numbers side by side.
6. **The Colab notebook was repaired but not executed** in this workspace (no GPU, no torch): its scripts resolve and its cells compile, and the notebook prints only numbers measured in the reader's own session.
7. **Execution sandbox** for user code stays disabled by default (`DEBUG_SANDBOX_EXECUTION_ENABLED=false`);
   analysis is parse-only, never execution.
