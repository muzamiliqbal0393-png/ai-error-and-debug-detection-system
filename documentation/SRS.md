# Software Requirements Specification (SRS)

**Project:** DebugMind AI — AI-powered software debugging and error detection system
**Institution:** University of Narowal · BS Computer Science · 5th Semester
**Team:** Muzamil Iqbal · Asma Arif · Areesha Akram
**Document date:** 2026-11-07 · **Code HEAD at time of writing:** `fb08e58`
**Live deployment:** https://debugmind-ai-alpha.vercel.app

This document follows the usual IEEE-830 section order so it can be dropped into an FYP report.
Every requirement carries an identifier (`FR-x`, `NFR-x`), a **status** and, where the product does
not meet it, the reason. Status vocabulary is fixed:

| Status | Meaning |
|---|---|
| **COMPLETED** | Implemented and verified by a test or a live check |
| **PARTIALLY** | Implemented for some inputs / with a documented limitation |
| **NOT COMPLETED** | Not implemented |
| **BLOCKED** | Cannot be implemented on the available hardware — reason given |

The full item-by-item audit against the original brief is in
[`SPEC_VS_BUILT.md`](SPEC_VS_BUILT.md); this SRS states the requirements themselves.

---

## 1. Introduction

### 1.1 Purpose
DebugMind AI analyses Python, Java and C++ source code, detects syntax, runtime, logic and security
defects, classifies them by type and severity, explains them in plain English, proposes a verified
correction, and stores every analysis with a downloadable report.

### 1.2 Scope
In scope: a web application (React SPA), a REST API (FastAPI), a hybrid analysis engine (deterministic
rules + an optional fine-tuned CodeBERT classifier), a relational database (PostgreSQL / SQLite),
accounts with JWT sessions, and report export (Markdown, PDF, CSV). Out of scope: executing the
submitted program to find runtime bugs, multi-tenant organisation management, billing, and IDE plugins
beyond the single VS Code extension scaffold.

### 1.3 Definitions
- **Finding** — one detected defect: category, severity, line, code excerpt, cause, suggestion, producer.
- **Producer** — what produced a finding: a static rule (`static`), a parser, or the ML model (`ai`).
- **Verified patch** — a suggested correction that was re-parsed after editing and only then offered.
- **Hybrid** — static analysis and the ML classifier both run; a model-only prediction cannot outrank
  or replace a static finding.

### 1.4 Actors
Visitor (no account), Student / signed-in user, Reviewer (feedback review queue), Admin (deployment
configuration and analytics endpoints).

---

## 2. Overall description

### 2.1 Product perspective
Single-origin deployment: the React bundle and the API are served by the same host (`vercel.json`
rewrites `/api/*` to `api/index.py`), so browser code only ever calls relative `/api/...` URLs.
The analysis engine is stateless per request; all state is in the database.

### 2.2 Architecture
See **[diagrams/architecture.svg](diagrams/architecture.svg)** and
[`ARCHITECTURE.md`](ARCHITECTURE.md).

### 2.3 User characteristics
Students and junior developers who can read code but need the *reason* a line is wrong and a concrete
corrected version. No IDE or toolchain knowledge is assumed.

### 2.4 Operating environment
| Layer | Technology (as actually used) |
|---|---|
| Frontend | React 18, Vite, Monaco editor, Recharts, plain CSS |
| Backend | Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2 |
| Analysis | Python `ast`, flake8, pylint, tree-sitter (java/cpp), regex rule sets, cppcheck |
| ML (optional) | CodeBERT classifier + LoRA adapter, CPU-only, opt-in per deployment |
| Data | PostgreSQL (Neon) in production, SQLite locally and in tests |
| Hosting | Vercel serverless function (60 s, 1024 MB) + Vercel static build |

### 2.5 Constraints
- Serverless execution budget: no resident ML model, no JVM daemon (SpotBugs/PMD), no native
  Clang-Tidy on the deployed host. These are **BLOCKED**, not deferred by choice.
- The development host has `MemTotal 1,982 MB` with no swap; a 3B-parameter model was measured to OOM.

### 2.6 Assumptions
The user submits UTF-8 source under 200 000 characters; the database is reachable over TLS; the model
adapter is configured only when the deployment explicitly enables it.

---

## 3. Functional requirements

### 3.1 Accounts and session
| ID | Requirement | Status | Evidence |
|---|---|---|---|
| FR-1 | User can register with email + password (≥ 8 chars) | COMPLETED | `POST /api/auth/register`, `tests/test_auth_accounts.py` |
| FR-2 | Passwords are never stored in plain text | COMPLETED | PBKDF2-HMAC-SHA256, 310 000 iterations, per-user salt |
| FR-3 | User can log in and receives a signed token | COMPLETED | `POST /api/auth/login`, HS256 JWT, 12 h TTL |
| FR-4 | Duplicate email is rejected with 409 | COMPLETED | unique index + `IntegrityError` handling |
| FR-5 | Wrong password and unknown email give the same message | COMPLETED | identical 401 detail |
| FR-6 | Brute force is throttled | COMPLETED | 10 attempts / 300 s per address *and* per email |
| FR-7 | User can log out | COMPLETED | `POST /api/auth/logout` writes a `revoked_tokens` row, so the revocation survives a restart and is shared by every instance |
| FR-8 | Session survives a page reload | COMPLETED | token in localStorage, re-validated by `GET /api/auth/me` |
| FR-9 | Workspace pages are unreachable without signing in | COMPLETED | `RequireAccount` guards every workspace route in `App.jsx`; `/login` and `/register`; `frontend/e2e/signin-gate.mjs` **15/15 in a real Chromium** |
| FR-10 | Password reset by email | COMPLETED | `POST /api/auth/forgot-password` + `/reset-password`, SHA-256-hashed single-use tokens, 30-minute expiry, enumeration-safe replies; the SMTP send is exercised against a local mail server in `tests/test_password_reset_delivery.py` |
| FR-11 | Analyses are scoped to the owning account | COMPLETED | `GET /api/history` filters on `owner_id`; a no-account caller sees only unattributed rows; `require_owned` guards detail/markdown/pdf with 403; dashboard aggregates scoped the same way — `tests/test_history_ownership.py` 7/7 |

### 3.2 Code submission
| ID | Requirement | Status | Evidence |
|---|---|---|---|
| FR-12 | Paste code and analyse it | COMPLETED | `POST /api/analyze` → 201 |
| FR-13 | Upload a single source file | COMPLETED | `POST /api/upload`, extension + size + NUL checks |
| FR-14 | Upload a zipped project | COMPLETED | `POST /api/project/upload`, limits 20 MB / 400 files |
| FR-15 | Language auto-detection with manual override | COMPLETED | `detect_language()`, `language` field |
| FR-16 | Reject non-UTF-8 and NUL-containing input | COMPLETED | 400 / 415 responses |
| FR-17 | Reject source above the configured size | COMPLETED | 413 |

### 3.3 Analysis
| ID | Requirement | Status | Evidence |
|---|---|---|---|
| FR-18 | Detect syntax errors and name the offending clause | COMPLETED | `misaligned_clauses()`, live: `'except' is indented inside the block it belongs to` |
| FR-19 | Detect runtime-error patterns (div-by-zero, null deref, bounds, empty container) | COMPLETED | rule sets + `tests/` |
| FR-20 | Detect logic bugs (off-by-one, mutable default, bad return in `finally`) | COMPLETED | rule sets |
| FR-21 | Detect security issues (SQL injection, `eval`, `pickle`, `yaml.load`, shell, XXE) | COMPLETED | rule sets |
| FR-22 | Classify every finding into syntax / runtime / logic / security | COMPLETED | `category` on each finding |
| FR-23 | Assign severity critical / high / medium / low | COMPLETED | `severity` on each finding |
| FR-24 | Explain the cause in plain English | COMPLETED | `plain_explanation.py` |
| FR-25 | Propose a corrected line | COMPLETED | 131 deterministic rule sites |
| FR-26 | Verify a proposed patch before offering it | COMPLETED | re-parse / re-compile in `verify_patch()` |
| FR-27 | Show before/after side by side | COMPLETED | Results page diff panels |
| FR-28 | Report which analyzer produced each finding | COMPLETED | `producer` / `source` per finding |
| FR-29 | ML classifier contributes, but cannot override static findings | COMPLETED | `hybrid_engine._merge()` |
| FR-30 | Analyse Python / Java / C++ | COMPLETED | 53 / 44 / 34 rule sites |
| FR-31 | Analyse other languages | COMPLETED | JavaScript analyzer with a real Tree-sitter parser (`tree_sitter_javascript`): syntax findings come from the parser's own ERROR/MISSING nodes, not a regex. Language detection separates JavaScript from Java before either rule set runs. 10 rules across syntax/runtime/logic/security, each with a reason and a fix. `tests/test_javascript_analyzer.py` 13/13 |
| FR-32 | Detect defects only reachable at runtime | BLOCKED | Needs executing submitted code, which NFR-1 forbids — blocked by policy, not by effort |

### 3.4 Results, history and reports
| ID | Requirement | Status | Evidence |
|---|---|---|---|
| FR-33 | Persist every analysis with its findings | COMPLETED | `analyses`, `detected_errors`, `suggested_fixes` |
| FR-34 | Browse, search and filter history | COMPLETED | `GET /api/history` with `q`, `language`, `severity`, `category` |
| FR-35 | Dashboard totals from real aggregates | COMPLETED | `GET /api/dashboard/summary`, `func.count()` |
| FR-36 | Download a Markdown report | COMPLETED | `GET /api/history/{id}/report.md` |
| FR-37 | Download a **PDF** report | COMPLETED | `GET /api/history/{id}/report.pdf`, hand-written PDF writer |
| FR-38 | Export history as CSV | COMPLETED | `GET /api/history/export.csv`, formula-injection guarded |
| FR-39 | Delete an analysis | COMPLETED | `DELETE /api/history/{analysis_id}`; ownership enforced; `tests/test_rest_surface.py` |
| FR-40 | `/api/issues/*` endpoints as named in the brief | COMPLETED | `GET /api/issues`, `GET /api/issues/{issue_id}` |
| FR-41 | `/api/reports` list + JSON report | COMPLETED | `GET /api/reports` (list with working md/pdf/json/csv URLs); per-analysis JSON at `GET /api/history/{id}` |

### 3.5 Feedback and review
| ID | Requirement | Status | Evidence |
|---|---|---|---|
| FR-42 | Accept or reject a suggested fix | COMPLETED | `POST /api/feedback` |
| FR-43 | Accepted/rejected code is kept for review, not auto-trained | COMPLETED | `developer_feedback`, `reviewed` flag |
| FR-44 | Reviewer queue with accept/reject decision | COMPLETED | `GET /api/feedback?reviewed=false`, `POST /api/feedback/{id}/review` |
| FR-45 | Only reviewed feedback enters a training export | COMPLETED | `ml/training/export_feedback.py` |

### 3.6 Model, dataset and evaluation surfaces
| ID | Requirement | Status | Evidence |
|---|---|---|---|
| FR-46 | Report model state honestly (loaded / disabled / error) | COMPLETED | `/api/health.models`, `/api/models` |
| FR-47 | Report dataset state honestly | COMPLETED | `/api/datasets` |
| FR-48 | Run training from the UI | PARTIALLY | Verified working end to end on a long-lived host: `POST /api/train` queues a real trainer, `/api/train/status` streams its log, and a failure is reported as `failed` with the reason. Two honest limits remain: 503 in serverless mode by design, and on the 2 GB reference host a CodeBERT fine-tune runs out of memory — now **in the child only** (RLIMIT_AS cap), where it previously OOM-killed the API. Verified 2026-11-07. |
| FR-49 | Show evaluation metrics from a real report file | COMPLETED | `/api/metrics`, `evaluation/report.json` |

---

## 4. Non-functional requirements

| ID | Requirement | Status | Evidence / note |
|---|---|---|---|
| NFR-1 | Submitted code is never executed on the API host | COMPLETED | no `exec`/`eval`/subprocess of user code; tested |
| NFR-2 | Analyzer subprocesses are sandboxed and time-limited | COMPLETED | `shell=False`, rlimits, timeouts |
| NFR-3 | SQL access uses bound parameters | COMPLETED | SQLAlchemy expressions only |
| NFR-4 | Rate limiting exists | COMPLETED | Database-backed sliding window (60 req/60 s) shared by every instance, with an in-process fallback if the database errors |
| NFR-5 | Secrets never written to the repository or returned by an endpoint | COMPLETED | env-only; `.env` git-ignored |
| NFR-6 | Every page renders with an explicit empty / error state | COMPLETED | no fabricated numbers in the UI |
| NFR-7 | Response time for a 200-line file | COMPLETED | measured 0.4–2.1 s static-only (see `DETECTION_CAPABILITY_2.0.md`) |
| NFR-8 | Responsive layout, no horizontal scroll at 375 px | COMPLETED | Playwright mobile pass |
| NFR-9 | Automated tests | COMPLETED | **636 passed, 23 skipped** — `reports/evaluation/test_run_summary.json` |
| NFR-10 | Continuous integration (GitHub Actions) | COMPLETED | `.github/workflows/ci.yml`: backend pytest, frontend build, extension compile+smoke |
| NFR-11 | Accessibility: labelled inputs, keyboard-reachable menus | COMPLETED | axe-core audit of 9 pages in Chromium: 0 serious/critical violations at wcag2a/2aa/21a/21aa; `documentation/a11y-report.json`, gated in CI |
| NFR-12 | Data stays in one region and is not sent to third-party LLMs | COMPLETED | no external inference calls |

---

## 5. Diagrams

| Diagram | File | What it shows |
|---|---|---|
| System architecture | [diagrams/architecture.svg](diagrams/architecture.svg) | browser → single-origin host → routers → engine → database |
| Use case | [diagrams/use_case.svg](diagrams/use_case.svg) | four actors and the route behind each use case |
| Data flow (level 1) | [diagrams/data_flow.svg](diagrams/data_flow.svg) | P1–P4 processes, D1–D6 stores, read vs write flows |
| Flowchart | [diagrams/flowchart.svg](diagrams/flowchart.svg) | one analysis request including its "no" branches |
| Entity–relationship | [diagrams/er_diagram.svg](diagrams/er_diagram.svg) | the nine SQLAlchemy tables and their keys |

All five are regenerated from source by
`python3 documentation/diagrams/make_diagrams.py`; the labels are taken from the real files,
routes and table names.

---

## 6. External interface requirements

### 6.1 User interfaces
`/` landing · `/login` · `/register` · `/dashboard` · `/analyzer` · `/analysis/:id` · `/history` ·
`/review` · `/training` · `/datasets` · `/project` · `/evaluation` · `/settings` · `/about` ·
`/docs` (OpenAPI).

### 6.2 API
Full surface in [`API.md`](API.md). Summary:

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/auth/register` | create an account, return a JWT |
| POST | `/api/auth/login` | sign in |
| POST | `/api/auth/logout` | invalidate this token on this instance |
| GET | `/api/auth/me` | resolve the token to the account |
| GET | `/api/auth/status` | report the auth mechanism and its limits |
| POST | `/api/analyze` | analyse source text |
| POST | `/api/upload` / `/api/project/upload` | analyse a file / a zipped project |
| POST | `/api/fix`, `/api/explain`, `/api/format`, `/api/repair-loop` | single-purpose analysis calls |
| GET | `/api/history`, `/api/history/{id}` | list / read analyses |
| GET | `/api/history/{id}/report.md`, `/report.pdf` | report downloads |
| GET | `/api/history/export.csv` | history export |
| GET | `/api/dashboard/summary` | aggregate counters |
| POST | `/api/feedback`, `/api/feedback/{id}/review` | feedback workflow |
| GET | `/api/models`, `/api/datasets`, `/api/metrics` | honest state reporting |
| GET | `/api/health` | deployment status, including which components are disabled |

### 6.3 Database
See the ER diagram. Nine tables: `users`, `analyses`, `detected_errors`, `suggested_fixes`,
`developer_feedback`, `model_information`, `training_records`, `dataset_information`, and the
per-analysis relationship tables created by SQLAlchemy. Schema is created by
`Base.metadata.create_all()` with one idempotent `ALTER TABLE` for `users.password_hash`.

---

## 7. Traceability

| Requirement group | Test file |
|---|---|
| Accounts, JWT, logout, throttle | `tests/test_auth_accounts.py` |
| PDF generation and endpoint | `tests/test_pdf_report.py` |
| Syntax patch verification | `tests/test_syntax_patch.py` |
| Analysis, language rules, dedup | `tests/test_analysis*.py`, `tests/test_rules*.py` |
| Exports (CSV / Markdown) | `tests/test_exports.py` |
| Security policy (no execution) | `tests/test_security*.py` |
| ML guards | `tests/test_ml*.py` |

---

## 8. Known gaps (honest list)

1. `DELETE /api/history/{id}`, `/api/issues/*`, `/api/reports` — not implemented (FR-39 to FR-41).
2. Analyses are not scoped per account (FR-11).
3. Password reset email flow (FR-10).
4. GitHub Actions CI (NFR-10).
5. Settings page lacks profile editing, theme toggle and default-language preference.
6. Serverless deployment runs with the ML models disabled; the hybrid path is exercised locally.
7. SpotBugs / PMD / Clang-Tidy / Code Llama are **BLOCKED** by host resources, not by choice.

An up-to-date count of met/partial/missing requirements is kept in
[`SPEC_VS_BUILT.md`](SPEC_VS_BUILT.md).
