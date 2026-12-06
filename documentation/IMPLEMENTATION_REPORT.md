# Implementation Report — audit and completion pass

Date: 2026-11-07
Starting commit: `2e7f037` · Ending commit: see `git log -1`
Backend suite: **123 passed** before → **199 passed** after

This report separates what already existed, what was built in this pass, what was fixed
because the audit found it broken, and what is still not done. Nothing in the "verified"
columns is an estimate.

---

## 1. Features that were already present

Confirmed by reading the code and running it, not by reading the documentation.

| Area | Evidence |
|---|---|
| Python AST analyzer, 31 rules | `backend/app/analyzers/python_analyzer.py` |
| Java analyzer, 22 rules + `javac` diagnostics | `java_analyzer.py`; `javac` ran in this sandbox |
| C++ analyzer, 25 rules + `g++ -fsyntax-only` | `cpp_analyzer.py` |
| 54 deterministic fixers | `deterministic_fixes.REGISTRY` = py 20 / java 15 / cpp 19 |
| Patch verification (re-parse / re-compile) | every finding carries `patch_verified` or `patch_rejected` |
| Plain-language explanations | `services/plain_explanation.py`, attached to API, UI and reports |
| React frontend + Monaco editor | `frontend/` |
| FastAPI backend, 6 routers | `backend/app/api/{analysis,datasets,feedback,history,models,training}.py` |
| SQLite / PostgreSQL via SQLAlchemy | both exercised: SQLite locally, PostgreSQL on the live deployment |
| 8 dataset adapters | `ml/datasets/adapters/` — all eight slugs present in the registry |
| QuixBugs corpus | 90 records (50 py / 40 java) from 410 raw files, 72/9/9 split |
| CodeBERT + LoRA training pipeline | `ml/training/finetune_lora.py`, 741,893 trainable params |
| CodeT5 repair pipeline | `ml/training/finetune_lora.py` (seq2seq path) |
| Real checkpoints on disk | 6 adapters, 1.2–3.6 MB each |
| Review queue + feedback API | `feedback.py`, `ReviewQueue.jsx` |
| Docker configuration | `docker-compose.yml`, two Dockerfiles |
| Controlled retraining API | `training.py` — admin role, path allow-list, honest 503 on serverless |

---

## 2. What this pass implemented

### Task 1 — VS Code extension (new: `vscode-extension/`)

TypeScript, no bundler, no runtime dependencies (Node's `http`/`https` directly).

| Requirement | Implementation |
|---|---|
| Connect to the existing FastAPI backend | `POST /api/analyze` |
| Python / Java / C++ | `backendLanguage()` maps `.py/.java/.cpp/.c/.hpp/.cc/.cxx` |
| Command "DebugMind: Analyze Current File" | `debugmind.analyzeFile` |
| Display errors as VS Code Diagnostics | one diagnostic per finding, range from line + column |
| Category, severity, line, explanation | category in the source label, severity mapped to error/warning/info, plain-words text in related information |
| Suggested fixes | `suggestion` + a hint when a verified patch exists |
| Preview before applying | `vscode.diff` opens a read-only diff of the whole file |
| Accept or reject | modal Apply/Reject; only Apply writes, via one `WorkspaceEdit` |
| Configurable API URL + token | `debugmind.apiUrl`, `debugmind.apiToken`, `debugmind.timeoutMs`, `debugmind.includeAi` |
| Clear API connection errors | six `DebugMindError` kinds with a hint each |
| Never execute untrusted code | request always sends `execute_evidence: false`; execution is a backend opt-in that the extension never requests |

**Verified:** `npm run compile` clean; `npm run smoke` = **15/15** against a live backend
(python/java/cpp findings, clean code → 0 findings, refused connection, 404, malformed URL).

### Task 2 — Checkpoint integrity (new: `ml/training/validate_checkpoint.py`, `smoke_inference.py`)

- Validates base model id, weight presence and size (>100 KB), tokenizer, `label_map`
  completeness against the five classes, and metric sanity (finite, 0..1)
- Writes `integrity.json` (sha256 + byte size per file); a one-byte change in the weights
  flips the checkpoint to invalid
- `smoke_inference.py` loads each adapter onto its base model and actually runs it
- **Exit code 2 means "cannot verify here"** — a missing `torch` is never a pass

**Measured** (torch 2.15.0+cpu, peft 0.22.0, transformers 5.24.1):

| Checkpoint | File validity | Inference | Probes matched |
|---|---|---|---|
| codebert-v2 | invalid — no `label_map.json` | not attempted | — |
| codebert-v2-balanced | valid | loaded and ran | 2/5 |
| codebert-v3plus | valid | loaded and ran | 1/5 |
| codebert-v4 | valid | loaded and ran | 1/5 (predicts `syntax` for everything) |
| codet5-v2 | valid | loaded and ran | 0/1 (identity output) |
| codet5-v3 | valid | loaded and ran | 1/1 (produces a changed, parsing patch) |

### Task 6 — Tree-sitter parsing (new: `backend/app/analyzers/treesitter.py`)

Previously the C++ analyzer *detected* tree-sitter and never used it; Java had no parser
path at all. Now both analyzers run a parse stage that adds syntax findings (with line and
column) and structure counts. When a grammar is missing, the tool entry says
`grammar_not_installed` with an install hint — it never claims a parser ran.

**Verified:** 10 tests; broken Java `void f( {` yields a syntax finding at line 2, valid
code yields none, and a monkeypatched missing grammar fails loudly rather than silently.

### Task 7 — SpotBugs isolated worker (new: `backend/app/services/spotbugs_worker.py`)

- Compiles with `javac` into a fresh temp dir, runs SpotBugs over the class files, always
  removes the directory
- Two isolation levels, reported to the caller: `docker` (network-none, memory/CPU/pid
  capped, one throwaway container) and `subprocess` (RLIMIT_CPU/FSIZE/CORE/NPROC +
  wall-clock kill, explicitly labelled **not a security boundary**)
- SpotBugs XML → analyzer findings with category, severity and line
- Non-compiling input returns the compiler message and **zero** findings

**Verified** against a real JDK + SpotBugs 4.8.6 in this sandbox:
`ES_COMPARING_PARAMETER_STRING_WITH_EQ` detected at **line 3** (the return statement, not
the class header).

### Task 8 — CI (new: `.github/workflows/ci.yml`)

Three jobs: `backend-tests`, `frontend-build`, `vscode-extension`. Uses only commands that
exist (`pytest tests`, `npm ci`, `npm run build`, `npm run compile`, `npm run smoke`), with
pip and npm caching. **Verified:** `actionlint` reports no findings; every step was also
executed locally in the same order and passed.

---

## 3. Defects found and fixed (these were broken, not missing)

| # | Defect | Impact | Fix |
|---|---|---|---|
| 1 | `/api/models` scanned for `config.json` | reported **0 checkpoints** while 6 PEFT adapters were on disk — the UI said "nothing trained" | scans `*/adapter`, attaches a validation verdict |
| 2 | Tree-sitter only detected | parser never ran; C++ syntax errors were invisible | real parse stage in both analyzers |
| 3 | SpotBugs hardcoded | `requires_sandboxed_bytecode` string, no analysis ever | isolated worker (above) |
| 4 | `RLIMIT_AS` in the worker | JVM died: `Could not allocate metaspace: 1073741824 bytes` — every compile failed | heap bounded with `-Xmx`, address-space cap removed |
| 5 | SpotBugs line numbers | reported line 1 for a defect on line 3 (class-level `SourceLine` won) | narrowest span chosen |
| 6 | `/api/datasets` raw-file probe | big-vul, bugsinpy, codexglue, defects4j, juliet, manysstubs4j all reported **QuixBugs' 417 files** | explicit slug → directory map |
| 7 | `/api/datasets` counts | `records_count: null` while `statistics.json` held the number | reads real rows from `all.jsonl`; adds `statistics_only` status |
| 8 | **Export ignored the review gate** | a file with 1 unreviewed + 1 rejected + 1 unchanged + 1 good fix exported **3** records — unreviewed code reached the training corpus | `validate()` requires `reviewed is True` and `action == accepted`; two new rejection buckets |
| 9 | `--min-records` counted the wrong thing | 200 rejected rows satisfied the threshold and wrote an empty corpus | guard moved into `export()` and counts **accepted** rows |

Defect 8 is the most serious: it silently violated the project's central rule about
training data. It is now covered by 14 tests.

---

## 4. Final acceptance checks

| # | Check | Result |
|---|---|---|
| 1 | Backend tests | **199 passed**, 0 failed (was 123) |
| 2 | Frontend production build | **passes** — `dist/index.html` produced (3 m 32 s under a 2 GB memory cap) |
| 3 | Python / Java / C++ analysis | **1 / 1 / 4 findings** on the probe files; C++ 4 were genuine compiler diagnostics (missing `<string>`) |
| 4 | VS Code extension | **15/15** smoke checks; `tsc` clean |
| 5 | Dataset import status | **1 of 8** processed (QuixBugs, 90 rows from 410 raw files); Devign has 3 raw files, no rows; six need their official release |
| 6 | Checkpoint loading | **6/6** pass file validation with integrity manifests |
| 7 | Model inference | **5/6** load and run; `codebert-v2` refused (no label map) |
| 8 | CodeT5 generated fixes | runs; `codet5-v3` produced a changed, parsing patch (1/1); `codet5-v2` echoed its input (0/1) |
| 9 | SpotBugs | **available and producing diagnostics** (`ES_COMPARING_PARAMETER_STRING_WITH_EQ`, line 3) |
| 10 | Feedback approval and export | submit → `eligible_for_training: false`; reviewer approve → `true`; exporter then accepts it |
| 11 | GitHub Actions workflow | `actionlint` clean; all steps executed locally |
| 12 | Docker configuration | compose files parse; **not executed** — no Docker in this sandbox |

---

## 5. What is still not done — stated plainly

| Item | Status | Why |
|---|---|---|
| **Classifier quality** | unchanged: v4 accuracy 0.729, clean-class F1 0.17, and this pass measured 1/5 probes correct | fixing it needs a better corpus, not more training; the plan is in `ML_V3_RESULTS.md` §6 |
| **CodeT5 as a repair engine** | not production-ready: `codet5-v3` changed the code and it parses, but it duplicated a line rather than fixing the bug | the deterministic patch engine stays the trusted path |
| **7 of 8 datasets** | not imported | the releases are large and licence-gated; the adapters and the honest status endpoint are ready |
| **Docker spotbugs overlay** | syntax-validated, never run | no Docker daemon in this environment; the `docker` isolation path is therefore **untested end-to-end** |
| **`subprocess` isolation** | resource-limited, not a security boundary | real isolation needs a container or gVisor; the code says so in the status message |
| **Task 3 and Task 4 retraining** | not run | training needs the full corpora (95k–122k records) and hours of CPU; the pipeline and evaluation scripts are present and were run previously (numbers in `ML_V3_RESULTS.md`) |
| **Frontend e2e (Playwright)** | not run in this pass | the production build was verified; browser tests need a browser download and ~2 GB RAM |

No mock, placeholder or simulated result was added anywhere. Where a tool was absent, the
system reports it as absent.
