# DebugMind AI — Requirement-to-File Mapping (Phase 3)

Repo inspected at HEAD `7df1f5c`, working tree clean, 231 tests passing.
Ye document implementation se **pehle** likha gaya hai: har requirement ke saamne wo file hai
jo usko implement karti hai, aur us ka verified status.

---

## A. Repository structure (asli)

```
backend/app/
  api/          analysis.py (analyze, upload, format, fix, explain, repair-loop, project)
                datasets.py  feedback.py  history.py  models.py  training.py
  analyzers/    python_analyzer.py  java_analyzer.py  cpp_analyzer.py
                treesitter.py  base.py
  services/     hybrid_engine.py  ai_runtime.py  deterministic_fixes.py
                spotbugs_worker.py  execution_runner.py  sandbox.py
                plain_explanation.py  repair_loop.py  job_manager.py
                project_analyzer.py  reporting.py  language.py
  core/         config.py  security.py  registry.py
  database/     models.py  session.py
ml/
  training/     train_codebert_lowmem.py  train_codet5_lowmem.py  tune_decision.py
                run_v5_durable.sh  validate_checkpoint.py  export_feedback.py
                train.py  job hooks
  evaluation/   evaluate_classifier.py  evaluate_probes.py  evaluate_repair.py
                probe_set.py  verify_probe_set.py  metrics.py
  data/         import_missing_datasets.py  import_defects4j_git.py
                build_corpus_v5.py  merge_v6_classification.py  audit_corpus.py
frontend/src/pages/
                Analyzer Results Dashboard History ReviewQueue Training Datasets
                Evaluation Settings About ProjectUpload Landing
tests/          20 files, 231 tests
docker/spotbugs/ Dockerfile + entrypoint.sh
```

---

## B. Requirement → file → status

### R1. CodeBERT — improve bug classification

| # | Requirement | File(s) | Status (before this phase) |
|---|---|---|---|
| 1.1 | Dataset / language-class imbalance investigate | `ml/data/audit_corpus.py`, `corpus_v6/statistics.json` | COMPLETED — confound measured |
| 1.2 | Python/Java/C++ training coverage improve | `merge_v6_classification.py`, `import_missing_datasets.py` | **PARTIAL** — crosstab: py security **0**, py logic 40, cpp logic **0**, cpp runtime **2**, py no_error 40, syntax 8/lang |
| 1.3 | More genuinely verified examples per category × language | importers | **PARTIAL** — same holes above |
| 1.4 | Class-language confounding address | corpus design | **PARTIAL** — logic 94.6 % java, security 100 % cpp |
| 1.5 | `no_error` improve, false positives reduce | corpus + `decision.json` | COMPLETED — F1 0.17 → 0.639, spec ~0.10 → 0.60 |
| 1.6 | Group-safe splits | `build_corpus_v5.py`, `merge_v6_classification.py` | COMPLETED — 0 leakage verified |
| 1.7 | Duplicate / leakage prevent | `audit_corpus.py` | COMPLETED — 0 duplicates |
| 1.8 | Fine-tune via existing LoRA pipeline | `train_codebert_lowmem.py` | COMPLETED |
| 1.9 | Real checkpoints + integrity manifest | `validate_checkpoint.py --write-manifest` | COMPLETED — 3,564,732 B VALID |
| 1.10 | Precision/recall/macro-F1/weighted-F1/CM/accuracy | `evaluate_classifier.py` | COMPLETED |
| 1.11 | **Test on completely unseen code** | `evaluate_probes.py` | **NOT COMPLETED — 13/56 = 23.2 %** (v4: 14/56) |
| 1.12 | Clean-code tests for all 3 languages | `probe_set.py` | PARTIAL — probes only: py 7, java 4, cpp 3; corpus: py 40, java 700, cpp 775 |

**Acceptance criterion:** "measurable improvement on independent unseen code tests".
**Before: FAIL** (23.2 % vs 25.0 % baseline).

### R2. CodeT5 — complete automatic code repair

| # | Requirement | File(s) | Status |
|---|---|---|---|
| 2.1 | Inspect repair dataset | `repair_v6/statistics.json` | COMPLETED — 3,111 pairs |
| 2.2 | Retrain `Salesforce/codet5-small` on verified pairs | `train_codet5_lowmem.py` | **NOT COMPLETED** — adapter trained on 900 old pairs, never on repair_v6 |
| 2.3 | buggy/fixed preprocessing improve | `build_repair_corpus.py` | PARTIAL |
| 2.4 | Remove duplicate / invalid pairs | importers | COMPLETED — pair-hash dedup, both sides non-empty |
| 2.5 | Language-aware validation | `evaluate_repair.py --split` | PARTIAL — split exists, no per-language reporting |
| 2.6 | Train via existing LoRA pipeline | `train_codet5_lowmem.py` | exists, not run on v6 |
| 2.7 | Save checkpoints + training logs | save_pretrained | COMPLETED |
| 2.8 | **Real inference through backend** | `ai_runtime.repair()` | **PARTIAL** — loads `AutoModelForSeq2SeqLM` directly from adapter dir, which holds only `adapter_model.safetensors`; LoRA adapter is never applied ⇒ base-model output, not the trained one. Bugs: no adapter attach, no timeout, no compile check |
| 2.9 | Generate corrected source | same | PARTIAL |
| 2.10 | Compare original vs generated | `Results.jsx` | COMPLETED (UI side) |
| 2.11 | Validate syntax / compilation | `deterministic_fixes.verify` | **NOT COMPLETED for AI patches** — only deterministic patches are verified |
| 2.12 | exact/normalised/syntax/plausible/edit-distance | `evaluate_repair.py` | COMPLETED |
| 2.13 | Never auto-apply unverified patch | `analysis.py` fix path | COMPLETED |
| 2.14 | Deterministic engine stays fallback | `hybrid_engine.py` | COMPLETED |
| 2.15 | Reject invalid patches | — | **NOT COMPLETED** — no rejection path for AI output |
| 2.16 | Clear explanation when AI patch rejected | — | **NOT COMPLETED** |

**Acceptance criterion:** "must produce demonstrably useful fixes on independent test examples".
**Before: FAIL** (1/30 plausible).

### R3. StarCoder2 — explanation generation

| # | Requirement | File(s) | Status |
|---|---|---|---|
| 3.1 | Inspect existing integration | `ai_runtime.explain()` | COMPLETED — code exists |
| 3.2 | Genuine model loading + inference | `ai_runtime.explain()` | **PARTIAL** — never executed; model not present |
| 3.3 | Beginner-friendly explanation | prompt in `explain()` | PARTIAL — untested |
| 3.4 | Explain why / affected code / correct solution / short example | prompt | **PARTIAL** — prompt asks for issue+fix, not the 4-part structure |
| 3.5 | **Timeout + memory handling** | — | **NOT COMPLETED** — no timeout, no memory cap; a 3B causal LM would OOM the 2 GB host |
| 3.6 | Deterministic fallback preserved | `plain_explanation.py` | COMPLETED |
| 3.7 | Clearly identify AI vs deterministic | `explain()` returns `model_generated` | COMPLETED |

### R4. Complete hybrid detection engine

| # | Requirement | File(s) | Status |
|---|---|---|---|
| 4.1 | Python AST + Flake8 + Pylint | `python_analyzer.py` | COMPLETED |
| 4.2 | Java analysis + SpotBugs | `java_analyzer.py`, `spotbugs_worker.py` | COMPLETED (docker verified) |
| 4.3 | C++ analysis + compiler diagnostics | `cpp_analyzer.py` | COMPLETED |
| 4.4 | cppcheck + clang-tidy when installed | `cpp_analyzer.py` | PARTIAL — code exists; binaries absent here |
| 4.5 | **CodeBERT classification into engine** | `hybrid_engine.analyze` | **PARTIAL** — classification computed and shown, but only appends a finding above threshold; AI never overrides static (good) |
| 4.6 | **CodeT5 repair into engine** | `hybrid_engine` line ~82 | PARTIAL — attaches unverified patch |
| 4.7 | **StarCoder2 explanation into engine** | — | **NOT COMPLETED** — no explanation field in analyze response |
| 4.8 | Merge without duplicating | `_merge()` | COMPLETED |
| 4.9 | Rank by severity | `SEVERITY_RANK` sort | COMPLETED |
| 4.10 | Preserve exact line numbers | analyzers | COMPLETED |
| 4.11 | Show source + confidence | `to_dict()` | COMPLETED |
| 4.12 | AI must not override static | engine | COMPLETED |
| 4.13 | Missing models/tools graceful | `ai_runtime.status()` | COMPLETED |

### R5. Developer feedback learning loop

| # | Requirement | File(s) | Status |
|---|---|---|---|
| 5.1 | Preserve `/review` interface | `ReviewQueue.jsx`, `feedback.py` | COMPLETED |
| 5.2 | Accept + Reject | `feedback.py` | COMPLETED |
| 5.3 | Validate every accepted correction | `feedback.py` (whitespace-insensitive, non-empty) | PARTIAL — no compile check at accept time |
| 5.4 | Reject empty/unchanged/invalid | `feedback.py`, `export_feedback.py` | PARTIAL — invalid (non-compiling) not checked |
| 5.5 | Export only approved+verified | `export_feedback.py` | PARTIAL — same gap |
| 5.6 | Controlled retraining from exported data | `training.py`, `job_manager.py` | COMPLETED |
| 5.7 | Training history + dataset versions | `TrainingRecord`, `statistics.json` | COMPLETED |
| 5.8 | Training status + logs in dashboard | `Training.jsx`, `/api/train/status` | COMPLETED |
| 5.9 | Never train on unreviewed feedback | `export_feedback.py` | COMPLETED — 14 tests |

### R6. Live deployment and backend

| # | Requirement | File(s) | Status |
|---|---|---|---|
| 6.1 | Preserve Vercel frontend | `frontend/.vercel` | COMPLETED — live 200 |
| 6.2 | Inspect FastAPI deployment | `backend/`, `api/` | COMPLETED |
| 6.3 | **Persistent backend for inference + long jobs** | — | **NOT COMPLETED** — serverless disables AI/training; no worker host configured |
| 6.4 | Model checkpoints + dependencies | `requirements-ml.txt` | COMPLETED (documented) |
| 6.5 | Database connectivity | `database/session.py` | COMPLETED |
| 6.6 | Secure env vars | `core/config.py` | COMPLETED |
| 6.7 | Health + model availability checks | `/api/health`, `/api/models` | COMPLETED |
| 6.8 | Background training workers separate | `job_manager.py` | PARTIAL — in-process `BackgroundTasks`; dies with the request process |
| 6.9 | Enable AI only after verification | `ai_enabled` flag | COMPLETED |
| 6.10 | Sandbox execution disabled by default | `sandbox_execution_enabled=False` | COMPLETED |
| 6.11 | No secrets exposed | `.env` not committed | COMPLETED |

### R7. Frontend — preserve and complete

| # | Requirement | File(s) | Status |
|---|---|---|---|
| 7.1 | Editor works | `Analyzer.jsx` (Monaco) | COMPLETED |
| 7.2 | Py/Java/C++ selection | `Analyzer.jsx` | COMPLETED |
| 7.3 | File upload | `/api/upload` | COMPLETED |
| 7.4 | Analyze → real backend | `Analyzer.jsx` | COMPLETED |
| 7.5 | Exact line numbers | `Results.jsx` | COMPLETED |
| 7.6 | Severity badges | `UI.jsx` | COMPLETED |
| 7.7 | Explanations | `Results.jsx`, `/api/explain` | COMPLETED |
| 7.8 | Suggested fixes | `Results.jsx` | COMPLETED |
| 7.9 | Before/After | `Results.jsx` | COMPLETED |
| 7.10 | Verified patch status shown | `Results.jsx` (patch_verified) | COMPLETED |
| 7.11 | Reports exportable | `/api/history/{id}/report.md` | COMPLETED |
| 7.12 | Dashboard + history | `Dashboard.jsx`, `History.jsx` | COMPLETED |
| 7.13 | Model availability + AI fallback visible | `Dashboard.jsx` | COMPLETED |
| 7.14 | Review + feedback pages | `ReviewQueue.jsx` | COMPLETED |
| 7.15 | Responsive | CSS | COMPLETED (verified 15/15 smoke) |
| 7.16 | **AI patch rejection reason visible** | — | **NOT COMPLETED** — no UI for a rejected AI patch |

### R8. Testing and verification

| Requirement | File | Status |
|---|---|---|
| Backend suite | `tests/` | COMPLETED — 231 pass |
| Frontend build | `npm run build` | COMPLETED |
| Frontend e2e | `frontend/e2e/*.spec.js` | PARTIAL — Playwright specs exist; not run in this environment |
| Python/Java/C++ detection | `test_python_analyzer`, `test_java_cpp_analyzer`, `test_detection_breadth` | COMPLETED |
| CodeBERT evaluation | `evaluate_classifier.py`, `evaluate_probes.py` | COMPLETED |
| CodeT5 evaluation | `evaluate_repair.py` | COMPLETED |
| **StarCoder2 inference tests** | — | **NOT COMPLETED** — no test, model absent |
| Hybrid integration | `test_ml_inference.py` | PARTIAL — 5 tests |
| Patch verification | `test_patch_engine.py` | COMPLETED — 20 |
| Feedback learning | `test_learning_loop.py`, `test_feedback_export_gate.py` | COMPLETED — 22 |
| Deployment health | `test_serverless.py` | PARTIAL — 2 |

---

## C. Gap summary — implementation order

Ye wo cheezein hain jo **asli** missing/partial hain, priority ke saath:

**Phase 3.1 — CodeBERT data (biggest lever for R1)**
- `syntax` 8/lang → hundreds; `cpp runtime` 2; `py logic` 40; `cpp logic` 0; `py security` 0
- teeno languages mein har class ka verified data

**Phase 3.2 — CodeT5 (R2)**
- backend inference mein LoRA adapter attach karna (abhi base model chalta hai)
- AI patch ka compile/syntax verification + rejection + reason
- `repair_v6` par retrain (3,111 pairs)

**Phase 3.3 — StarCoder2 (R3)**
- timeout + memory cap
- 4-part prompt structure
- 2 GB par chalne wala model (ya honest "too large, not run" report)

**Phase 3.4 — Hybrid wiring (R4)**
- explanation field analyze response mein
- AI patch rejection reason metadata mein

**Phase 3.5 — Feedback validation (R5)**
- accept/export par compile check

**Phase 3.6 — Deployment (R6)**
- separate worker process for training

**Phase 3.7 — Frontend (R7)**
- AI patch rejection reason display

**Phase 3.8 — Tests (R8)**
- StarCoder2 inference test (skip-with-reason agar model na ho)
- hybrid per-language tests
