# DebugMind AI 2.0 — Phase 1 Complete Audit

**Date:** 2026-11-07
**Scope:** Full inspection of `ai-software-debug-system/` against the DebugMind AI 2.0 master specification (Phases 1–14).
**Rule applied:** Nothing below is marked complete unless it was executed and observed in this environment.

---

## 0. Environment reality check (measured, not assumed)

| Resource | Measured value | Consequence |
|---|---|---|
| CPU | 2 vCPU | Fine-tuning is possible only on tiny data |
| RAM | 1.98 GB total, ~0.5–0.9 GB available | **Hard ceiling** — CodeBERT-base training at seq-len 256 is out of reach |
| GPU | none (`nvidia-smi` absent) | CPU-only training |
| Disk | 19 GB free | Enough for torch + weights |
| Docker | **not installed** | Phase 7 container sandbox cannot be built or verified here |
| `javac` / `java` | present | Java compile checks can be genuinely tested |
| `g++` / `gcc` | present | C++ compile checks can be genuinely tested |
| `clang`, `cppcheck`, `clang-tidy` | **absent** | Those analyzer lanes stay unavailable and must say so |
| `flake8` / `pylint` | installed in `.venv` | Python lint lane is real |
| Hugging Face network | 22.8 MB/s measured, HTTP 200 | Model downloads are feasible |
| PyPI / PyTorch index | working, ~1 MB/s sustained | torch CPU wheel (209 MB) installable |

**Verdict:** a *small but genuine* fine-tune is achievable here (CodeT5-small ≈ 220 M params, and a
distil/roberta-style classifier). This must be stated honestly in the FYP report with the exact
hardware, wall-clock time and data size — not hidden.

---

## 1. What genuinely exists today (verified)

### Backend (2,213 LOC, 30 passing tests)
| File | Reality |
|---|---|
| `app/main.py` | FastAPI app, CORS, `/api/health` (+ `database_engine` added today), lifespan DB init |
| `app/core/config.py` | Pydantic settings, env-prefixed `DEBUG_*`, upload/analyzer limits, `sandbox_execution_enabled` |
| `app/analyzers/python_analyzer.py` (242) | AST visitor + flake8 + pylint lanes; syntax/runtime/logic/security categories |
| `app/analyzers/java_analyzer.py` (151) | javac-based compile diagnostics + structural checks |
| `app/analyzers/cpp_analyzer.py` (152) | g++ syntax-only diagnostics + structural checks |
| `app/services/hybrid_engine.py` | Merges static findings, optional CodeBERT agreement, ranking |
| `app/services/ai_runtime.py` | **Honest** lazy runtime: `disabled` / `dependencies_missing` / `not_configured` / `configured_lazy` / `load_error` |
| `app/services/deterministic_fixes.py` | Real, reviewable patches for known patterns |
| `app/services/sandbox.py` | **Contract only** — raises `NotImplementedError`. Execution is disabled by design. |
| `app/api/*` | analyze, upload (single file), fix, explain, feedback+review, history, datasets, models, metrics, train (503 serverless) |
| `app/database/models.py` | Analysis, DetectedError, SuggestedFix, ModelInformation, TrainingRecord, DatasetInformation, DeveloperFeedback |
| `tests/` | 30 tests: API, analyzers, exports, preprocessing, serverless safeguards |

### ML (`ml/`, ~1,100 LOC) — pipelines are real, **artifacts are absent**
| File | Reality |
|---|---|
| `training/train.py` (143) | Genuine HF Trainer-style loop: AMP, grad clip, LR schedule, per-epoch JSONL logging, best-checkpoint save |
| `inference/inference.py` (64) | Real `from_pretrained` classification + seq2seq repair, requires `label_map.json` from training |
| `evaluation/evaluate.py` (135) | Held-out metrics, confusion matrix, Static vs AI vs Hybrid comparison |
| `training/dataset_loader.py` (50) | Classification + repair datasets, 5 labels |
| `preprocessing/preprocess.py` (211) | Adapters, dedupe, stratified group split |
| `datasets/adapters/*.py` (8) | Real adapters for QuixBugs, BugsInPy, Defects4J, Juliet, CodeXGLUE, Devign, Big-Vul, ManySStuBs4J |
| `ml/checkpoints/` | **README only** — no trained checkpoint exists |

### Frontend (20 files)
Routes: `/`, `/dashboard`, `/analyzer`, `/analysis/:id`, `/history`, `/training`, `/datasets`, `/about`.
Monaco editor, charts, filters, before/after diff, export (JSON/Markdown/CSV), share links, responsive layout.
**Verified live in production today** (desktop + mobile + analyzer, 3/3 Playwright).

---

## 2. Gap analysis against the 2.0 specification

Legend: ✅ real · 🟡 partial · ❌ missing

### Phase 2 — Universal input
| Requirement | State | Evidence / gap |
|---|---|---|
| Python / Java / C++ single file | ✅ | analyzers + `/api/analyze` |
| Multiple files | ❌ | no multi-file model; analysis is one source string |
| **ZIP project upload** | ❌ | zero `zipfile` references in backend or frontend |
| Large source files | 🟡 | `max_source_chars=200_000` exists; no large-file UI path tested |
| Automatic language detection | 🟡 | heuristic keyword sniffing; no per-file detection in a project |
| Path-traversal / zip-bomb guards | ❌ | nothing to guard yet |
| Project dependency map | ❌ | missing |

### Phase 3 — Multi-layer detection
| Layer | State | Gap |
|---|---|---|
| A Syntax | ✅ | Python `SyntaxError`, javac/g++ diagnostics |
| B Static | 🟡 | undefined/unused vars, imports, unreachable code partially covered; no type checking |
| C Runtime | 🟡 | patterns only (div-by-zero, index, null). **No execution evidence** — spec explicitly forbids claiming runtime proof without it |
| D Logic | 🟡 | heuristics (infinite loops, off-by-one) — cannot be proven statically, must be labelled as suspicion |
| E Security | ✅ | SQL injection, hardcoded secrets, `eval`, buffer risk, unsafe file ops |
| Column numbers | 🟡 | field exists in `Finding`, mostly `None` for Python AST except syntax errors |

### Phase 4 — Real ML
| Requirement | State |
|---|---|
| CodeBERT fine-tune + metrics + checkpoint | ❌ code exists, **no checkpoint, no metrics** |
| CodeT5 fine-tune + repair eval | ❌ same |
| StarCoder2 | ❌ optional, unconfigured |
| Never present base model as trained | ✅ already enforced by `ai_runtime` states + `label_map.json` requirement |

### Phase 5 — Datasets
| Dataset | State |
|---|---|
| QuixBugs | ✅ 90 genuine records (50 Python / 40 Java), 72/9/9 split |
| BugsInPy, Defects4J, Juliet, CodeXGLUE, Devign, Big-Vul, ManySStuBs4J | ❌ adapters exist, **data not imported** |
| Duplicate removal / group split / leakage control | ✅ implemented |
| 5,000–10,000 examples | ❌ **73 training records today** |
| C++ records | ❌ **zero C++ records in any dataset** |

### Phase 6 — Advanced debugging loop
Repair loop, test generation, sandbox validation, compare original vs corrected: ❌ **entirely missing**
(only single-shot `deterministic_fix` + optional CodeT5 string exists).

### Phase 7 — Secure execution engine
❌ Docker absent; `sandbox.py` deliberately raises. **Cannot be built or verified in this sandbox.**

### Phase 8 — Automated test generation
❌ missing entirely.

### Phases 9–10 — Frontend pages
| Page | State |
|---|---|
| Dashboard, Analyzer, Results, Training, Datasets, History, About | ✅ |
| **Project Upload** | ❌ |
| **AI Auto Repair** | 🟡 (before/after exists, no repair loop UI) |
| **Model Management** | 🟡 (`/api/models` exists, no page) |
| **Evaluation Results** | ❌ no page consumes `comparison.json` |
| **Project Settings** | ❌ |

### Phase 11 — Evaluation
❌ code exists, **never executed** — no held-out results, no Static/AI/Hybrid table.

### Phase 12 — Security & reliability
| Item | State |
|---|---|
| Authentication / roles | ❌ absent (single-user academic demo) |
| Rate limiting | ❌ |
| Input validation, safe uploads | ✅ |
| Secret management | ✅ env-based, no secrets committed |
| Logging | 🟡 basic |
| Backup/recovery | ❌ |

### Phase 13 — QA
✅ 30 backend tests, 3 local + 3 production Playwright, production build.
❌ No ML inference test, no repair test, no sandbox test (nothing to test).

### Phase 14 — FYP package
🟡 architecture/training SVGs, final report, testing docs exist. ❌ no training graphs, no evaluation tables, no dataset documentation with real counts.

---

## 3. Severity-ranked repair plan (file by file)

### P0 — Blocking acceptance criteria, feasible here
| # | Target file(s) | Change |
|---|---|---|
| 1 | new `ml/data/build_corpus.py` | Merge all importable sources into **one verified corpus** with language, category, buggy/fixed, source, source-id, dedupe, stratified **group** split (leakage-safe), distribution report. No invented records. |
| 2 | `ml/training/train.py` | Add `--max-train-records`, `--grad-accum`, gradient checkpointing, class-weighting, early stop, and honest hardware/time logging so it can run in ~1–2 GB RAM. |
| 3 | run training | Genuine CodeBERT fine-tune + CodeT5 fine-tune on this machine, saving real checkpoints. |
| 4 | `ml/evaluation/evaluate.py` | Execute held-out evaluation; write real confusion matrices, per-class metrics, repair exact-match, and Static/AI/Hybrid comparison. |
| 5 | `backend/app/services/ai_runtime.py` | Wire verified checkpoints through env config; expose real per-model provenance in API. |
| 6 | `backend/app/api/analysis.py` + new `services/project_analyzer.py` | **ZIP upload**: safe extraction (path traversal, symlink, zip-bomb ratio/size/count guards), ignore build/binary dirs, per-file language detection, dependency map, combined multi-file analysis. |
| 7 | new `backend/app/services/repair_loop.py` | Bounded repair loop: analyze → fix → re-analyze → report, with honest "manual suggestion" when confidence is low. |
| 8 | new `tests/` | ZIP security (traversal/bomb), multi-file analysis, repair loop, ML inference smoke. |

### P1 — High value, feasible
| # | Target | Change |
|---|---|---|
| 9 | `frontend/src/pages/ProjectUpload.jsx` | Upload page: ZIP/file drop, per-file results, dependency summary |
| 10 | `frontend/src/pages/ModelManagement.jsx` | Real model registry: provenance, checkpoint path, config, load state |
| 11 | `frontend/src/pages/Evaluation.jsx` | Render real `comparison.json` + confusion matrix images |
| 12 | `frontend/src/pages/Results.jsx` | Repair-loop panel with per-iteration evidence |
| 13 | `backend/app/core/rate_limit.py`, `auth.py` | Simple token auth for write/training endpoints + in-memory rate limit |
| 14 | `documentation/*` | Real dataset tables, training methodology, hardware, limitations, presentation scenarios |

### P2 — Not possible in this environment (must be declared, not faked)
| # | Requirement | Blocking reason |
|---|---|---|
| 15 | Docker sandbox execution (Phase 7) | No Docker daemon; cannot build image, cannot verify isolation |
| 16 | Automated test-run validation (Phase 8 runtime part) | Depends on 15 |
| 17 | 5,000–10,000 record corpus | Only QuixBugs, CodeXGLUE (Java) and Devign (C) are importable; the corpus is 2,920 records, not 5,000+ |
| 18 | C++ training data | No C++ bug corpus available locally or importable offline |
| 19 | CodeBERT-base full fine-tune | 1.98 GB RAM / 2 vCPU → will use a smaller genuinely fine-tuned configuration and report it exactly |

---

## 4. Honest success definition for this iteration

The following will be *actually executed* and reported with real numbers:

1. A merged, deduplicated, leakage-safe corpus with a printed distribution table.
2. A completed CodeBERT fine-tune: real loss curve, real validation F1, saved checkpoint, reload test.
3. A completed CodeT5 fine-tune: real loss curve, real exact-match / syntax-validity repair metrics.
4. A held-out evaluation table: Static vs AI vs Hybrid — whatever the real numbers are, even if unflattering.
5. Live inference through the FastAPI `/api/analyze` path using the trained checkpoint.
6. ZIP project upload with real security tests.
7. A bounded repair loop with before/after evidence.

Anything that cannot be executed here will be reported as **not implemented / not verified**, with the
exact blocking reason — never as complete.

---

## 5. Explicit non-claims

- No model accuracy is claimed until `evaluate.py` prints it from the saved checkpoint.
- No sandbox/execution claim is made; execution stays disabled and labelled.
- No dataset is claimed present unless files exist in `ml/data/`.
- StarCoder2 remains optional and unconfigured.
