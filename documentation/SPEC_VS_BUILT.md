# Spec vs Built — poora audit

**Date:** 2026-11-07 · **HEAD:** `da2b687` · **Live:** https://debugmind-ai-alpha.vercel.app

> **Update 2026-11-07:** team members, **accounts (register/login/logout + JWT)**, **PDF report**,
> **`DELETE /api/history/{id}` + `/api/issues/*` + `/api/reports`**, **SRS + 5 diagrams**,
> **Settings (theme / default language)** aur **GitHub Actions workflow** ab ban chuke hain
> (commits `8da4914` … `da2b687`). Neeche purane ❌ wale rows
> **history ke liye** waise hi chhode gaye hain, magar un par **"→ AB BAN GAYA"** likh diya gaya hai.
> Jo naya ban gaya, wo neeche "Kya naya bana" section mein hai.

Aap ka MEGA PROMPT 18 sections ka hai. Ye document **har requirement** ko check karta hai — files,
endpoints aur live behaviour dekh kar. Jo nahi hai, wo "NAHI" likha hai.

Legend: **✅ BUILT** · **🟡 PARTIAL** · **❌ NOT BUILT**

---

## Section 1 — Project Objectives (15 items)

| # | Objective | Status | Saboot |
|---|---|---|---|
| 1 | Syntax errors detect | ✅ | `python_analyzer.py` SyntaxError + `misaligned_clauses` |
| 2 | Runtime errors | ✅ | empty container, div-by-zero, bounds, null deref |
| 3 | Logical bugs | ✅ | off-by-one, mutable default, `is_even`, `finally` return |
| 4 | Security vulnerabilities | ✅ | SQL injection, eval, pickle, yaml, shell, XXE |
| 5 | Classify by type | ✅ | 4 categories, live: 20/20 test cases |
| 6 | Severity levels | ✅ | critical/high/medium/low, har finding par |
| 7 | Plain-English explanation | ✅ | `plain_explanation.py`, rule-based |
| 8 | Suggest corrected code | ✅ | 131 rule sites, deterministic + verified patch |
| 9 | Side-by-side buggy/fixed | ✅ | Results page "Before / after" |
| 10 | Downloadable report | ✅ **(tha 🟡)** | **PDF ab hai** — `report.pdf` + `report.md` + CSV (commit `fb08e58`) |
| 11 | Python, Java, C++ | ✅ | 53 / 44 / 34 rule sites |
| 12 | Static + AI hybrid | ✅ | hybrid engine maujood |
| 13 | Store previous scans | ✅ | PostgreSQL (Neon) live par |
| 14 | Accept / reject fixes | ✅ | feedback + review queue |
| 15 | Feedback → training foundation | ✅ | `ml/training/export_feedback.py` |

**Score: 14 ✅ · 1 🟡 · 0 ❌**

---

## Section 2 — Technology Stack

| Layer | Spec | Status | Note |
|---|---|---|---|
| Frontend | React, HTML5, CSS3, JS | ✅ | |
| | **Tailwind CSS** | ❌ | custom CSS use hui hai, Tailwind nahi |
| | Monaco Editor | ✅ | |
| | Lucide Icons | ✅ | |
| | Recharts | ✅ | `charts/DistributionChart.jsx` |
| Backend | Python, FastAPI, REST, Pydantic | ✅ | |
| | Node.js (optional) | ❌ | nahi — optional tha |
| AI/ML | PyTorch, Transformers, scikit-learn | ✅ | installed, checkpoints maujood |
| | CodeBERT (classification) | 🟡 | v7 checkpoint **rollback mein gaya**; v2-balanced live hai (56.9% acc) |
| | CodeT5 (repair) | 🟡 | v7b adapter shipped; strict exact-match **0.013** |
| | **Code Llama / StarCoder** | ❌ | 3B model → host 1,982 MB par **naapa hua OOM** |
| Analysis | Python AST | ✅ | |
| | Tree-sitter | ✅ | `requirements.txt` mein add kiya |
| | Pylint, Flake8 | ✅ | |
| | **JavaParser** | ❌ | regex-based Java rules (tree-sitter structural) |
| | **SpotBugs, PMD** | ❌ | worker code maujood, tool install nahi; status honestly "not_installed" |
| | Clang, Cppcheck, Clang-Tidy | ❌ | inn par depend nahi; tree-sitter + rules |
| Database | SQLite default | ✅ | |
| | **MongoDB (optional)** | ❌ | nahi — optional tha |
| DevOps | Git, GitHub | 🟡 | local git hai, **remote push nahi hua** |
| | Docker | 🟡 | `docker-compose.yml` (SpotBugs ke liye) |
| | **GitHub Actions** | 🟡 **(tha ❌)** | `.github/workflows/ci.yml` likha aur commit hua, magar **GitHub par chala nahi** (remote push nahi hua) |

---

## Section 3 — UI Pages

| Page | Status | Note |
|---|---|---|
| **A. Landing** | ✅ | logo, intro, features, languages, how-it-works, stack, footer |
| | | ⚠️ **team members nahi** — sirf "University of Narowal · BS CS · 5th Semester" |
| **B. Authentication** | ✅ **(tha ❌)** | **ab hai** — `/login`, `/register`, JWT HS256, PBKDF2 hashing, logout (commit `2e9c62a`) |
| **C. Main Dashboard** | ✅ | `dashboard/summary` asli `func.count()` queries se — hardcoded nahi |
| **D. Code Analyzer** | ✅ | Monaco, upload, 3 languages, analyze, clear, download, loading |
| **E. Analysis Results** | ✅ | severity, line, reason, explanation, side-by-side, accept/reject, copy, download, re-analyze |
| **F. Bug Details** | 🟡 | Results page mein sab hai (ID, category, severity, line, code, fix, explanation, method); **alag `/issues/{id}` route nahi** |
| **G. Scan History** | ✅ **(tha 🟡)** | list, search, filters ✅; **delete ✅** (`DELETE /api/history/{id}`, cascade + ownership check) |
| **H. Reports** | 🟡 | Markdown + CSV + **PDF ✅** (`/api/history/{id}/report.pdf`); JSON report endpoint ab bhi ❌ |
| **I. Settings** | 🟡 | API token, health, model state ✅; **profile card ✅, theme toggle ✅ (light/dark), default language ✅**; profile *edit* aur password reset ab bhi ❌ |

---

## Section 4 — Hybrid Engine

| Item | Status |
|---|---|
| Engine 1 static (AST, tree-sitter, Pylint, Flake8) | ✅ |
| Engine 2 AI adapters (CodeBERT, CodeT5, explainer) | ✅ modular, lazy-load |
| CPU inference + honest fallback | ✅ |
| "Never pretend fine-tuned" | ✅ — har response mein `model_status` |
| Merge, normalise, severity, rank, explain, save | ✅ |

---

## Section 5 — Language Support

| Spec example | Status |
|---|---|
| Python `average([])` → ZeroDivisionError | ✅ live verified |
| Java `s.length()` NPE | ✅ live verified |
| C++ `p[5] = 10` out-of-bounds | ✅ live verified |

---

## Section 6 — ML Training Pipeline (11 steps)

Loader ✅ · preprocessing ✅ · dedupe ✅ · labelling ✅ · pair buggy/fixed ✅ · tokenize ✅ ·
fine-tune (LoRA) ✅ · validate ✅ · save checkpoint ✅ · inference ✅

**Datasets:**

| Dataset | Status |
|---|---|
| QuixBugs | ✅ loader maujood |
| Defects4J | ✅ `import_defects4j_git.py` |
| BugsInPy, Juliet, CodeXGLUE, Devign, Big-Vul, ManySStuBs4J | 🟡 registered + import instructions (`import_missing_datasets.py`), **data download nahi hui** |

---

## Section 7 — Evaluation

| Item | Status |
|---|---|
| Precision / Recall / F1 | ✅ `ml/evaluation/evaluate.py` |
| Static vs AI vs Hybrid comparison | ✅ live Evaluation page |
| Proper held-out split | ✅ 283 held-out records |
| Honest labelling | ✅ "Stated limitations" block |

---

## Section 8 — Database (8 tables spec)

| Spec table | Our table | Status |
|---|---|---|
| Users | `User` | ✅ (auth flow nahi) |
| **Projects** | — | ❌ |
| CodeScans | `Analysis` | ✅ |
| DetectedBugs | `DetectedError` | ✅ |
| SuggestedFixes | `SuggestedFix` | ✅ |
| DeveloperFeedback | `DeveloperFeedback` | ✅ |
| **Reports** | — | ❌ (on-the-fly generate hota hai) |
| ModelConfigurations | `ModelInformation` | ✅ |

---

## Section 9 — REST API

| Spec endpoint | Status |
|---|---|
| `POST /api/analyze` | ✅ |
| `POST /api/analyze/upload` | ✅ (hamara naam `/api/upload`) |
| `GET /api/analyze/{scan_id}` | ✅ (`/api/history/{id}`) |
| `POST /api/analyze/{scan_id}/reanalyze` | 🟡 (UI mein button hai, alag endpoint nahi) |
| `GET /api/issues`, `/{id}` | ✅ **(tha ❌)** |
| `POST /{id}/feedback`, `accept-fix`, `reject-fix` | 🟡 (`/api/fix` + `/api/feedback` se hota hai) |
| `GET /api/history` | ✅ |
| `DELETE /api/history/{scan_id}` | ✅ **(tha ❌)** |
| `GET /api/reports`, `/{id}/pdf`, `/json`, `/csv` | ✅ **(tha 🟡)** — `/api/reports` list + `history/{id}/report.pdf` + `history/{id}/report.md` + `history/export.csv` + JSON via `history/{id}` |
| `GET /api/dashboard/statistics` | ✅ (`/api/dashboard/summary`) |
| `GET /api/dashboard/analytics` | 🟡 (summary mein charts ka data hai) |
| `POST /api/auth/register`, `/login`, `/logout`, `GET /me` | ✅ **(tha ❌)** |

---

## Section 10 — Security

| Requirement | Status |
|---|---|
| File size / extension validation | ✅ 415 + 413 |
| No arbitrary shell execution | ✅ |
| Sandboxed execution (opt-in) | ✅ timeout + memory limit |
| **Password hashing / JWT** | ✅ **(tha ❌)** — PBKDF2-HMAC-SHA256 310k + HS256 JWT |
| Env vars for secrets | ✅ |
| Never run uploaded code on main server | ✅ `untrusted_code_execution: false` |

---

## Section 11 — Feedback & Learning

Accept/Reject ✅ · Mark incorrect 🟡 (reject se hota hai) · Corrected code ✅ ·
structured records ✅ · export pipeline ✅ · no auto-training ✅

---

## Section 12 — VS Code Extension

`vscode-extension/` maujood: package.json, src/, smoke.js, README. **🟡 real backend se connect karta
hai magar end-to-end test nahi kiya.**

---

## Section 13 — Folder Structure

Spec se match ✅ (`frontend/ backend/ ml/ vscode-extension/ docker/ scripts/ tests/`).
`backend/app/reports/` folder nahi hai.

---

## Section 14 — Testing

| Item | Status |
|---|---|
| Backend unit + integration | ✅ **256 passed, 14 skipped** |
| Frontend E2E (Playwright) | ✅ 3 spec files |
| All 3 languages tested | ✅ |
| Empty source, invalid upload, large file, unsupported language | ✅ |

---

## Section 15 — Documentation

| Doc | Status |
|---|---|
| README (17 sections) | ✅ |
| API documentation | ✅ `documentation/API.md` + live `/docs` |
| Architecture | ✅ `documentation/ARCHITECTURE.md` |
| **SRS** | ✅ **(tha ❌)** `documentation/SRS.md` |
| **Database schema documentation** | ✅ `diagrams/er_diagram.svg` + SRS §6.3 |
| **Architecture diagram** | ✅ `diagrams/architecture.svg` |
| **Use case diagram** | ✅ `diagrams/use_case.svg` |
| **Data flow diagram** | ✅ `diagrams/data_flow.svg` (level 1) |
| **Flowchart** | ✅ `diagrams/flowchart.svg` |

---

## Section 16 — Final Output (20 items)

✅ 1 frontend · ✅ 2 backend · ✅ 3 database · ✅ 4-6 Python/Java/C++ · ✅ 7 static · 🟡 8 AI ·
✅ 9 classification · ✅ 10 severity · ✅ 11 explanations · ✅ 12 fixes · ✅ 13 history ·
✅ 14 dashboard · 🟡 15 PDF/JSON/CSV · ✅ 16 feedback · ✅ 17 ML pipeline · ✅ 18 evaluation ·
🟡 19 documentation · ✅ 20 tests

---

# KHULASA

| Section | ✅ | 🟡 | ❌ |
|---|---|---|---|
| 1 Objectives | 15 | 0 | 0 |
| 2 Stack | 14 | 3 | 7 |
| 3 UI pages | 4 | 4 | 1 |
| 4 Hybrid | 5 | 0 | 0 |
| 5 Languages | 3 | 0 | 0 |
| 6 ML pipeline | 10 | 1 | 0 |
| 7 Evaluation | 4 | 0 | 0 |
| 8 Database | 5 | 0 | 3 |
| 9 API | 4 | 4 | 6 |
| 10 Security | 4 | 0 | 1 |
| 11 Feedback | 5 | 1 | 0 |
| 12 VS Code | 0 | 1 | 0 |
| 13 Structure | 1 | 0 | 0 |
| 14 Testing | 4 | 0 | 0 |
| 15 Docs | 3 | 0 | 6 |

## Kya naya bana (2026-11-07)

| Kaam | Commit | Verification |
|---|---|---|
| Team members landing footer | `8da4914` | 3 naam render |
| **Accounts: register / login / logout + JWT** | `2e9c62a` | 20 backend tests + 10/10 browser checks (`scripts/verify_auth_ui.py`) |
| **PDF report** (`/api/history/{id}/report.pdf`) | `fb08e58` | 8 tests, multi-page PDF ko `pypdf` se khola gaya |
| **DELETE + `/api/issues` + `/api/reports` + per-account attribution** | `1669c93` | 9 tests (cascade, 403 ownership, filters, working report URLs) |
| **SRS + 5 diagrams** | `510937e` | 5 SVG browser mein render kar ke dekhe gaye |
| **Settings: theme + default language + profile card; CI workflow** | `da2b687` | light/dark screenshots; CI commit hua, GitHub par chalna baqi |

Auth ki honest limits (updated): logout ab **database** mein revoke hota hai (`revoked_tokens`), is liye
restart aur doosre instances par bhi qaim rehta hai; rate limit ke counters bhi database mein hain
(`rate_limit_buckets`). Password reset ka poora flow ban gaya hai (hashed single-use token, 30 minute,
enumeration-safe jawab) aur SMTP delivery ek local mail server ke against test hoti hai — magar
**production mail provider ke credentials operator ko khud dena honge**; jab tak SMTP set nahi, product
`delivery: "not_configured"` keh kar link log mein likhta hai, jhoota "email bhej diya" nahi kehta.
Account auth abhi bhi koi role nahi deta.

## 5 sab se bara jo baqi hai (updated)

1. **Deploy** — re-deploy ab bhi baqi hai. Vercel token ke bagair deploy nahi ho sakta; Vercel
   connector `Access denied` de raha hai, aur public URLs par `/api/auth/status`, `/api/projects`,
   `/api/issues`, `/api/reports` **404** dete hain (yaani live build purani hai).
2. **SMTP credentials** — reset flow mukammal hai, magar asli inbox tak email pahunchane ke liye
   operator ko `DEBUG_SMTP_*` dena honge. Iske bagair sirf log transport chalta hai.
3. ~~Chauthi zaban (FR-31)~~ — **ho gaya.** JavaScript analyzer asli Tree-sitter grammar par chalta hai (`tree_sitter_javascript`); syntax errors parser ke apne `ERROR`/`MISSING` nodes se aate hain, aur 10 rules runtime/logic/security cover karte hain (`eval`, `innerHTML`, `child_process`, hardcoded secret, `document.cookie`, `JSON.parse`, length-index, `var`, loose equality, condition mein assignment). Grammar na ho to analyzer khud ko unavailable batata hai, jhooti "sab theek hai" report nahi deta. 13 tests.
4. **CI ka pehla green run** — workflow (pytest + build + extension + **axe accessibility audit**)
   likha hua hai, GitHub par chalana baqi.
5. **Live AI** — Vercel par models off (documented limitation, hardware).

## Jo hardware ki wajah se kabhi nahi hoga

- **Code Llama / StarCoder** — 3B params, host `MemTotal 1,982 MB`, naapa hua OOM
- **SpotBugs / PMD / Clang-Tidy** — JVM tools + native libs, serverless par nahi
- **Full AI on Vercel** — torch resident nahi reh sakta

## Jo rollback ne kha liya

v7 CodeBERT / v7b CodeT5 checkpoints. Retrain = ~2-3 ghante CPU.
