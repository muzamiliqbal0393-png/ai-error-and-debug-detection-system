# Requirements Traceability Matrix

No documentation attachment was present in the workspace. This matrix maps the supplied master brief to concrete implementation and explicitly identifies external run requirements.

| Brief requirement | Implementation | Verification / status |
|---|---|---|
| Four error categories and five model classes | `core/registry.py`, findings schema, CodeBERT label map | Unit/API tested |
| Severity, exact line, code, cause, solution | `analyzers/base.py`, report UI | Exact-line tests; model-inferred locations labeled |
| Corrected code + before/after | Conservative fix service, CodeT5 adapter, results editors | E2E patch flow passed; CodeT5 needs checkpoint |
| CodeBERT multi-class fine-tuning | `ml/training/train.py`, `dataset_loader.py`, lazy backend runtime | Executable; no checkpoint trained here |
| CodeT5 pair-based repair | `CodeRepairDataset`, trainer, generation inference | Executable; requires real pairs/checkpoint |
| Code Llama or StarCoder explanation | StarCoder2 causal-lm runtime with labeled fallback | Implemented; disabled/unloaded by default |
| Unified model pipeline | `HybridDetectionEngine`, `ModelRuntime` | Static path tested; AI path requires configured weights |
| Eight datasets | Eight adapters + registry/import instructions | QuixBugs actual; seven not imported |
| Cleaning/dedup/missing values | `ml/datasets/schema.py`, `preprocess.py` | Unit tested; stats generated |
| Labels and severity | Dataset labels + recorded heuristics | Provenance fields included |
| Tokenization and AST | Code tokenizer, Python AST, optional Tree-sitter Java/C++ | 50 Python ASTs from QuixBugs |
| Split and statistics | Group-safe stratified split + `statistics.json` | 72/9/9 actual split |
| train/preprocess/loader/evaluate/inference | `ml/` modules | Python compilation passed; training not run |
| Config/checkpoints/logs | JSON configs, checkpoint utility, streamed job logs | Disk discovery implemented; no checkpoint claimed |
| Precision/recall/F1/report/matrix | `ml/evaluation/` | Implemented; no metrics displayed before a run |
| Loss/model charts/comparison | Training history, evaluator, Recharts UI | Actual artifacts only |
| Python AST/Pylint/Flake8 | `python_analyzer.py` | Installed and tested |
| JavaParser/SpotBugs/PMD | JSON adapters; SpotBugs isolation policy | JavaParser/PMD need external tools; SpotBugs not host-run |
| Clang/Tree-sitter/Cppcheck/Clang-Tidy | Compiler syntax-only, optional parsers/tool adapters | GCC path tested; optional tools report availability |
| Merge/dedup/rank | `HybridDetectionEngine` | Same-line regression tests |
| Premium responsive frontend | React design system, Lucide, animations, charts | Build + desktop/mobile E2E passed |
| Eight required pages | `frontend/src/pages/` | All visited by E2E except dedicated landing/dashboard etc. all included |
| Monaco features | Local Monaco, markers, syntax modes, formatting action, copy/download | E2E loaded; results markers applied |
| Required FastAPI endpoints | `backend/app/api/` + OpenAPI | OpenAPI route test passed |
| Validation/upload/security | Schemas, multipart validation, safe analyzers | Unit/API/security tests passed |
| Database tables | SQLAlchemy entities | Initialized and persisted in tests |
| Sandbox execution | Disabled service contract + security design | No execution occurs; worker not falsely claimed |
| Accept/reject and controlled retraining | Feedback API/review queue/export script | E2E/API review tests passed; no auto-retraining |
| Python/Java/C++ | Analyzer registry and Monaco | Tests for each language |
| Future language extensibility | Common `Finding`/`AnalyzerResult` contract | Documented extension steps |
| Actual buggy/correct sample testing | 27 Python tests + local/deployed browser flows | Passed; not an accuracy benchmark |
| Architecture/training diagrams | SVG + Mermaid docs | Included |
| Final report/API docs/README/screenshots | `documentation/`, `/docs`, `reports/screenshots/` | Included |
| Saved model checkpoints/evaluation results | Generated only by actual training/evaluation | **Not produced in this environment; explicitly pending** |

## Phase completion summary

1. **Architecture/setup:** complete.
2. **Backend/static engine:** complete for built-in rules; external tool availability varies.
3. **Dataset/preprocessing:** complete workflow; one actual source imported.
4. **CodeBERT training:** executable implementation; training run pending data/dependencies/hardware.
5. **CodeT5 training:** executable implementation; training run pending dependencies/hardware.
6. **StarCoder explanation:** integration complete; model run pending configuration/hardware.
7. **Hybrid AI pipeline:** complete code path; default verified static fallback.
8. **Frontend:** complete required views and interactions.
9. **Integration:** live API/proxy/browser workflow verified.
10. **Testing/evaluation/docs:** functional tests/docs complete; ML numerical evaluation intentionally pending a real checkpoint.
