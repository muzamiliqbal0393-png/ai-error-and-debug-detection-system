# Final Project Report
## AI Software Debug and Detection System (DebugMind AI)

**Institution:** University of Narowal  
**Program:** BS Computer Science, 5th Semester  
**Course:** Machine Learning  
**Report date:** 7 November 2026

## Abstract

DebugMind AI is a full-stack debugging and detection platform that combines deterministic static analysis with optional pretrained code-model inference. It accepts Python, Java, and C++ source, identifies syntax/runtime/logic/security risks, assigns severity and source locations, explains causes and solutions, offers reviewable corrections, and persists analysis/feedback history. Its ML subsystem implements real dataset adapters, preprocessing, CodeBERT fine-tuning, CodeT5 repair training, StarCoder2 explanation generation, inference, and held-out evaluation. The default deployment remains honest when heavyweight models or datasets are unavailable: static analysis continues and each fallback is labeled.

## 1. Problem statement

Compiler and linter messages are often fragmented, terse, and disconnected from a safe next action. Logical and security defects may not stop parsing, and AI demos frequently conceal whether a real model produced a result. A useful academic system must therefore combine detection, explanation, correction, and measurable ML while preserving source provenance and secure handling of untrusted code.

## 2. Objectives achieved

- Implemented a responsive React/Monaco workspace and FastAPI/OpenAPI backend.
- Implemented four error categories, four severities, locations, code excerpts, causes, solutions, source/confidence, and before/after correction views.
- Added persistent reports, findings, fixes, model/dataset/job information, controlled feedback, shareable report URLs, and genuine JSON/Markdown/filtered-CSV exports.
- Added actual static tools and optional integrations for Python, Java, and C++.
- Added eight dataset adapters and a unified, deduplicated, AST/token-enriched, group-split training format.
- Added executable CodeBERT/CodeT5 training and evaluation plus lazy StarCoder2 generation.
- Prevented host execution of untrusted programs and labeled every model/fallback state.

## 3. Methodology

### 3.1 Data

The canonical registry contains BugsInPy, Defects4J, QuixBugs, Juliet, CodeXGLUE, Devign, Big-Vul, and ManySStuBs4J. Adapters preserve the difference between repair-pair and classification-only data. Cleaning normalizes source, handles missing fields, removes duplicates, records label/severity provenance, tokenizes code, generates AST representations where supported, and splits by normalized-code groups.

Only official QuixBugs was downloaded for this workspace. It yielded 90 unique pairs: 50 Python and 40 Java, split 72/9/9. Its single `logic` label makes it suitable for an executable repair pipeline demonstration, not a meaningful five-class classifier evaluation.

### 3.2 Static and hybrid detection

Python uses AST rules plus Flake8/Pylint. Java uses source-level checks and optional JSON JavaParser/PMD adapters; SpotBugs is reserved for isolated bytecode analysis. C++ uses source rules, compiler syntax-only diagnostics, and optional Cppcheck/Clang-Tidy. Findings are merged using category, line, normalized code, and issue signatures; severity and confidence determine ranking. Distinct issues on the same line are retained.

When explicitly configured, CodeBERT produces file and line-region probabilities. Agreement enriches static findings. A model-only finding is labeled as model-inferred and requiring validation. Deterministic patches take precedence for conservative known patterns; otherwise a configured CodeT5 checkpoint may generate a patch. StarCoder2 is called on demand for detailed explanations. Rule-based explanations are marked fallback.

### 3.3 Learning and evaluation

The trainer performs actual optimization with AdamW, warmup, clipping, validation, and best-checkpoint selection on CPU/GPU. Classification evaluation computes macro/weighted precision, recall, F1, per-class reports, support, and confusion matrices. Repair evaluation computes exact match and Python syntax validity and stores generations. Static, AI-only, and hybrid comparisons evaluate top-ranked categories on the same held-out records. The frontend reads artifacts only when files exist.

## 4. System implementation

- **Frontend:** React, React Router, locally bundled Monaco, Recharts, Lucide icons, responsive CSS.
- **Backend:** FastAPI, Pydantic, SQLAlchemy, validated multipart upload, background subprocess jobs.
- **Persistence:** SQLite initially; PostgreSQL-compatible SQLAlchemy entities and URL configuration.
- **ML:** PyTorch, Hugging Face Transformers, scikit-learn, optional Tree-sitter and Matplotlib.
- **Security:** upload limits/type checks, source validation, safe subprocess arguments/timeouts/resource limits, no host execution, controlled feedback review.

## 5. Results

### 5.1 Functional verification

The supplied build passed 30 Python tests, 3 local Playwright workflows, and a separate deployed Chromium workflow. Production frontend compilation, live API/proxy checks, and real QuixBugs preprocessing also passed. Browser workflows verify analysis, patch application, feedback persistence, dashboard/history, actual dataset samples, language scenarios, finding controls, sharing, and content-validated Markdown/CSV downloads. Twelve genuine screenshots are included.

A limited public deployment was also verified at `https://debugmind-ai-alpha.vercel.app` with FastAPI at `https://debugmind-ai-api.vercel.app`. Live checks confirmed Neon PostgreSQL connectivity and history readback, CORS/preflight, real Black formatting, Flake8/Pylint diagnostics, deterministic fixes, reviewed feedback, and explicit HTTP 503 responses for training/preprocessing jobs. The deployed health response labels the runtime `vercel_serverless`; it is not presented as durable training or analyzer infrastructure.

### 5.2 ML results

**No CodeBERT, CodeT5, or StarCoder2 checkpoint was trained/loaded in this environment, and no held-out model accuracy is reported.** Installing the ML requirements and running the supplied scripts will create real metrics. This is an intentional integrity choice, not missing UI data. `reports/evaluation/README.md` documents the empty state.

## 6. Discussion and limitations

- Static runtime findings are risks inferred without execution, not proof of reachability.
- Source heuristics can produce false positives/negatives and must be evaluated per language.
- Model quality depends on representative labels, deduplication, and multi-class coverage. A small single-class corpus is not evidence of broad performance.
- CodeT5 output can be syntactically or semantically wrong; patches always require review.
- StarCoder2 is hardware-intensive and may produce imperfect explanations; generated text must be reviewed.
- JavaParser/PMD need trusted external installations and documented JSON output. SpotBugs needs an isolated bytecode worker.
- The public serverless demo disables training/background preprocessing and has function resource limits; full native analyzers and durable jobs require the persistent deployment documented separately.
- The original referenced documentation attachment was not available. The supplied prompt was used as the requirements baseline and mapped in `TRACEABILITY.md`.
- Team member names/contributions were not invented and must be added before academic submission.

## 7. Future work

Add a hardened runtime-test worker, complete project-aware Java/Clang compilation databases, additional language adapters, authentication/RBAC, PostgreSQL migration automation, quantization/parameter-efficient fine-tuning, patch test validation in isolation, richer AST/graph models, inter-procedural analysis, and multi-dataset benchmark evaluation.

## 8. Conclusion

The project demonstrates a complete, functioning static-first debugging product and a real ML engineering path rather than a simulated AI demo. Its principal strength is traceability: datasets, findings, fixes, logs, checkpoints, metrics, and feedback retain explicit provenance. Heavy training and broad performance claims remain contingent on running the supplied workflows with suitable data and hardware.
