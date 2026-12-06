# DebugMind AI
## AI Software Debug and Detection System

**University of Narowal · BS Computer Science · 5th Semester · Machine Learning**

A full-stack, static-first hybrid debugging workspace for **Python, Java, and C++**. It combines language-aware static analysis with optional, genuine **CodeBERT**, **CodeT5**, and **StarCoder2** inference; executable fine-tuning/evaluation pipelines; FastAPI; SQLite/PostgreSQL-compatible SQLAlchemy models; a bundled Monaco editor; reviewed fixes; and persistent developer feedback.

**Stack, stated plainly:** React 18 + Vite frontend · Python FastAPI backend · SQLAlchemy over SQLite (local) or PostgreSQL (deployed) · PyTorch + Hugging Face Transformers for the ML lane · a TypeScript **VS Code extension** that talks to the same API. There is no Node.js API backend and no MongoDB; anything that says otherwise is wrong.

> **Implementation integrity:** the default runtime is the working static analyzer with clearly labeled fallbacks. No AI class, generated repair, model download, training run, checkpoint, accuracy, or dataset import is invented. Every number below was produced by a command in this repository and the negative results are kept: the classifier was retrained on 32x more data and still fails on clean code, so it is *not* wired in as a detection path. Read `documentation/ML_V3_RESULTS.md` before quoting any ML figure.

## ML environment: the version that actually works

`requirements-ml.txt` pins `transformers>=4.44,<5.0` and that pin is load-bearing, not
decorative. With transformers 5.x installed:

* `AutoTokenizer.from_pretrained("Salesforce/codet5-small")` raises
  `TypeError: Input must be a List[Union[str, AddedToken]]`
* `tokenizer.as_target_tokenizer()` no longer exists

Both failures look like broken checkpoints and are not. Verified working combination:

```
torch 2.15.0+cpu · transformers 4.57.6 · peft 0.22.0 · tokenizers 0.22 · protobuf · sentencepiece
```

Training on a 2 GB machine also needs the low-memory trainers
(`ml/training/train_codebert_lowmem.py`, `ml/training/train_codet5_lowmem.py`); the stock
`finetune_lora.py` is OOM-killed at ~936 MB resident. See
[documentation/PHASE2_ML_REPORT.md](documentation/PHASE2_ML_REPORT.md).

## What works immediately

- Paste, edit, drag/drop, and validate Python/Java/C++ source files, with curated defect scenarios and live editor statistics.
- Detect and rank syntax, runtime-risk, logical, and security findings with line/column locations.
- Python AST + Flake8 + Pylint; Java source rules + optional JSON JavaParser/PMD adapters; C++ source rules + compiler syntax-only + optional Cppcheck/Clang-Tidy.
- **Tree-sitter parsing for Java and C++** when the optional grammars are installed: real syntax errors with line numbers plus structure counts. When they are not, every response says so instead of implying a parser ran.
- **Isolated SpotBugs bytecode analysis** for Java: the file is compiled in a throwaway directory and analysed with CPU/heap/wall-clock limits, in a network-less container when Docker is available and in a resource-limited child process otherwise. Compile failures are reported as compiler messages, never as findings.
- **A VS Code extension** (`vscode-extension/`) that shows findings as diagnostics, explains them in plain words, and offers a diff preview before applying a verified patch.
- Structured reports with cause, suggestion, severity, confidence/source, deterministic patches, and before/after editors.
- Accept/reject fixes, persist feedback, and approve/reject training eligibility in a separate review queue.
- SQLite/PostgreSQL-backed history, dashboard aggregates/charts, shareable report links, finding search/filter/sort controls, and genuine JSON, Markdown, filtered CSV, and corrected-code downloads.
- Real preprocessing/training subprocess APIs with durable status, streamed logs, and disk checkpoints.
- Eight dataset adapters, unified JSONL, deduplication, token/AST enrichment, and group-safe splits.
- Actual CodeBERT/CodeT5 training and held-out evaluation scripts when ML dependencies and suitable data are installed.
- Responsive SaaS interface with landing, dashboard, analyzer, results, training, datasets, history, and about pages.

## Verified evidence in this workspace

Every number below was produced by a command in this repository. Where a result is weak it is
reported weak — that is the point of the table.

| Check | Command | Actual result |
|---|---|---|
| Backend test suite | `python -m pytest tests` | **352 passed, 14 skipped, 0 failed** (~113 s) |
| End-to-end acceptance gate | `PYTHONPATH=$PWD:$PWD/backend python3 scripts/qa_end_to_end.py` | **24 passed, 0 failed** (register → analyse Py/Java/C++ → fix → PDF/MD → project ZIP → analytics → logout), exits non-zero on failure |
| VS Code extension | `cd vscode-extension && npm ci && npm run compile && node smoke.js` (needs a live server) | **15 passed, 0 failed** |
| Frontend production build | `cd frontend && npm ci && npm run build` | **builds in ~5 s**, entry chunk **206 kB** (Monaco and recharts are lazy-loaded) |
| Python compilation | `python -m compileall -q backend ml api tests scripts` | passes |
| Analyzer false positives on this repo | own 107 files through `PythonAnalyzer` | **41 findings, 0 crashes** (was 214 + crashes before the QA pass) |
| Deterministic patch fuzz | 11 buggy Python/Java/C++ files, every finding patched and re-parsed/compiled | **0 broken, 0 no-op, 0 crashes** |
| Info-leak scan | 7 JSON endpoints scanned for `/home/*`, `/Users/`, `/tmp/debugmind*`, `site-packages` | **0 leaks** |
| QuixBugs preprocessing | documented in `documentation/DATASETS.md` | 90 repair pairs (50 Python / 40 Java) |
| Classification corpus | `ml/data/processed/corpus_v2/statistics.json` | 2,920 records (train 2,252 / val 281 / test 283) |
| CodeBERT (LoRA, trained here) | `reports/evaluation/codebert_metrics.json` | 283 held-out records: accuracy **0.5689**, macro-F1 **0.4422** |
| Static vs AI vs hybrid | `reports/evaluation/comparison.json` | macro-F1 static **0.1558**, AI **0.4422**, hybrid **0.4689** |
| CodeT5 repair (LoRA, trained here) | `reports/evaluation/codet5_metrics.json` | exact match **0.0**, identity output **0.90** — repair therefore runs on the deterministic engine |
| Deterministic repair rules | `backend/app/services/deterministic_fixes.py` | **58** rules (22 Python / 16 Java / 20 C++) |
| API surface | `GET /openapi.json` | **41 operations** |
| Live demo URL | `curl https://debugmind-ai-api.vercel.app/api/health` | **200**, PostgreSQL connected — but it serves the **pre-session build** (see *Deployment* below) |

> **Rule for every number in this project:** it comes from a file a training or evaluation run
> wrote. No accuracy figure is typed in by hand, no model is called "fine-tuned" without a
> loadable checkpoint, and a fallback is never presented as AI inference.

See [REQUIREMENTS_COMPLETION_TABLE.md](documentation/REQUIREMENTS_COMPLETION_TABLE.md) for the
requirement-by-requirement status, [QA_PASS_2026-11-07.md](documentation/QA_PASS_2026-11-07.md) for
the independent QA pass, [TESTING.md](documentation/TESTING.md) for the full test map, and
[FINAL_PROJECT_REPORT.md](documentation/FINAL_PROJECT_REPORT.md) for the narrative report.

---

# Windows installation

## Prerequisites

- Windows 10/11, Python **3.11 or 3.12** recommended
- Node.js **20 LTS** and npm
- Git
- Optional: Visual Studio Build Tools with a C++ compiler, Cppcheck, Clang-Tidy, PMD, JavaParser, SpotBugs
- Optional for training: 16 GB RAM; NVIDIA GPU + suitable PyTorch CUDA build recommended for larger models

## 1. Backend

Open **Command Prompt** in the project root:

```bat
py -3.11 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
copy .env.example .env
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --reload
```

API: <http://127.0.0.1:8000/api/health>  
Interactive OpenAPI docs: <http://127.0.0.1:8000/docs>

## 2. Frontend

Open a second terminal:

```bat
cd frontend
npm install
npm run dev
```

Open <http://localhost:5173>. Vite proxies `/api`, `/docs`, and `/openapi.json` to the backend. Monaco and its worker are bundled locally; no CDN is required.

## 3. Optional one-click start

After completing both installations, run:

```bat
start_windows.bat
```

## 4. Run verification

```bat
set PYTHONPATH=backend;.
pytest
cd frontend
npm run build
npx playwright install chromium
npm run test:e2e
```

PowerShell uses:

```powershell
$env:PYTHONPATH = "backend;."
pytest
Remove-Item Env:\PYTHONPATH
```

---

# Real ML setup and training

The runtime requirements deliberately exclude heavy model packages so static analysis remains lightweight. Install ML dependencies into the same virtual environment when you are ready to train.

## CPU-only PyTorch

```bat
.venv\Scripts\activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-ml.txt
```

For NVIDIA, install the PyTorch build matching your CUDA version from the official PyTorch selector **before** installing `requirements-ml.txt`.

## Dataset status and import

All eight sources are registered with official links and import hints in the UI and [DATASETS.md](documentation/DATASETS.md). Do not treat registry entries as downloaded data.

This workspace includes:

```text
ml/data/raw/QuixBugs/
ml/data/processed/quixbugs/{train,validation,test,all}.jsonl
ml/data/processed/quixbugs/statistics.json
```

Reprocess it:

```bat
python ml/preprocessing/preprocess.py --dataset quixbugs --raw-root ml/data/raw --output-dir ml/data/processed/quixbugs
```

Process another imported release:

```bat
python ml/preprocessing/preprocess.py --dataset big-vul --raw-root ml/data/raw --output-dir ml/data/processed/big-vul
```

`--dataset all` processes every source that is actually available and logs any skipped source with its reason. Missing fixed code is **not** synthesized. CodeXGLUE and Devign are classification-only in the implemented adapters. Defects4J requires genuine buggy/fixed checkout exports.

## CodeBERT fine-tuning

Use a **multi-class, correctly labeled combined dataset** for a meaningful five-class classifier. QuixBugs contains only the `logic` class and is not sufficient for a useful five-class evaluation.

```bat
python ml/training/train.py --model-type codebert --data-dir ml/data/processed/combined --output-dir ml/checkpoints/codebert-best --pretrained-model microsoft/codebert-base --epochs 3 --batch-size 8 --learning-rate 2e-5 --max-length 256
```

Output classes: `syntax`, `runtime`, `logic`, `security`, `no_error`. The trainer uses GPU when available, CPU otherwise, saves the best validation checkpoint, tokenizer, `label_map.json`, `training_history.json`, and actual validation metrics.

## CodeT5 fine-tuning

QuixBugs has real buggy/fixed pairs and can be used for an executable repair-training demonstration:

```bat
python ml/training/train.py --model-type codet5 --data-dir ml/data/processed/quixbugs --output-dir ml/checkpoints/codet5-best --pretrained-model Salesforce/codet5-small --epochs 3 --batch-size 4 --learning-rate 2e-5 --max-length 512
```

A small academic dataset does not imply production repair quality. Evaluate on its held-out split and inspect generations manually.

## Held-out evaluation

```bat
python ml/evaluation/evaluate.py --model-type codebert --data-dir ml/data/processed/combined --checkpoint ml/checkpoints/codebert-best --output-dir reports/evaluation --compare
python ml/evaluation/evaluate.py --model-type codet5 --data-dir ml/data/processed/quixbugs --checkpoint ml/checkpoints/codet5-best --output-dir reports/evaluation
```

Artifacts can include `codebert_metrics.json`, `codet5_metrics.json`, `comparison.json`, `predictions.json`, `repair_generations.json`, `confusion_matrix.png`, and `loss_curves.png`. The UI reads actual JSON artifacts only.

## Enable trained inference

Edit `.env` using absolute paths or paths resolved by your deployment:

```dotenv
DEBUG_AI_ENABLED=true
DEBUG_MODEL_DEVICE=auto
DEBUG_CODEBERT_CHECKPOINT=C:\path\to\ml\checkpoints\codebert-best
DEBUG_CODET5_CHECKPOINT=C:\path\to\ml\checkpoints\codet5-best
DEBUG_STARCODER_MODEL=bigcode/starcoder2-3b
```

Restart the API. CodeBERT requires a local fine-tuned checkpoint and `label_map.json`; the base model is not falsely used as a trained five-class classifier. StarCoder2 generation is opt-in and hardware-intensive. Without it, explanations are explicitly marked **rule-based fallback**.

## Train from the UI

Open **Model Training → Training workspace**, select CodeBERT/CodeT5, provide a processed directory, and start the run. The API validates dependencies and data, launches the same `train.py` script, streams logs, records epoch metrics, and discovers checkpoints. Missing dependencies/data produce a setup error, not a simulated job.

---

# Docker Compose

```bat
docker compose up --build
```

Frontend: <http://localhost:5173>; API: <http://localhost:8000/docs>. The default image is static-runtime only. Train in a managed ML environment and mount reviewed checkpoints. See `docker-compose.yml` for non-root, capability-dropping, tmpfs, and persistent volumes.

---

# Project structure

```text
ai-software-debug-system/
├── frontend/
│   ├── src/{components,pages,editor,charts,services,styles}
│   ├── e2e/{workspace,production}.spec.js
│   ├── package.json
│   └── vite.config.js
├── api/index.py              # limited Vercel FastAPI entrypoint
├── backend/
│   ├── app/
│   │   ├── api/              # analyze/history/models/datasets/training/feedback
│   │   ├── analyzers/        # Python, Java, C++ and safe tool adapters
│   │   ├── core/             # configuration and canonical registries
│   │   ├── database/         # SQLAlchemy models/session
│   │   ├── schemas/          # validated API requests
│   │   └── services/         # hybrid engine, AI runtime, fixes, jobs, sandbox contract
│   └── main.py
├── ml/
│   ├── datasets/adapters/    # all eight dataset sources
│   ├── preprocessing/        # normalize/split/export reviewed feedback
│   ├── training/             # loaders, train.py, checkpoint management
│   ├── evaluation/           # metrics and Static/AI/Hybrid evaluation
│   ├── inference/            # CodeBERT/CodeT5 CLI inference
│   ├── checkpoints/
│   └── data/{raw,processed}
├── tests/                    # 27 unit/integration tests
├── reports/{evaluation,training,screenshots}
├── documentation/            # diagrams, API, security, report, traceability
├── docker-compose.yml
├── requirements.txt
├── requirements-ml.txt
└── .env.example
```

# API summary

**41 operations** are live (see `/openapi.json` or [API.md](documentation/API.md) for the full table):

- analysis: `POST /api/analyze`, `/api/upload`, `/api/format`, `/api/fix`, `/api/fixes/validate`, `/api/fixes/apply`, `/api/explain`, `/api/repair-loop`, `/api/project/upload`
- accounts: `POST /api/auth/register|login|logout`, `GET /api/auth/me`, `/api/auth/status`
- history & reports: `GET /api/history`, `GET|DELETE /api/history/{id}`, `/report.md`, `/report.pdf`, `/export.csv`, `GET /api/reports`, `GET /api/issues`, `GET /api/issues/{id}`
- projects & analytics: `POST /api/projects/upload`, `GET /api/projects`, `GET|DELETE /api/projects/{id}`, `GET /api/analytics/summary`
- ML: `GET /api/models`, `/api/metrics`, `/api/evaluation/benchmarks`, `POST /api/train`, `GET /api/train/status`, `GET /api/datasets`, `POST /api/datasets/{slug}/prepare`, `GET /api/datasets/{slug}/samples`
- feedback: `POST /api/feedback`, `GET /api/feedback`, `POST /api/feedback/{id}/review`
- system: `GET /api/health`, `/api/dashboard/summary`

# Safety and limitations

- Submitted programs are **never imported or executed** by the API. C++ uses `-fsyntax-only`; no runnable binary is produced.
- Optional Java bytecode analysis is not run on the host because compilation and annotation processors can be dangerous. SpotBugs requires an isolated worker.
- Static findings are potential defects, not a proof of runtime reachability. “No findings” does not prove correctness.
- Deterministic patches and model generations both require human review.
- External JavaParser/PMD adapters must emit the documented JSON contract. Unavailable tools are reported in `model_status.tools`.
- The default SQLite schema can migrate to PostgreSQL through `DEBUG_DATABASE_URL`; production migrations/backups remain deployment responsibilities.
- No separate project documentation attachment was available during implementation. The supplied brief is tracked in [TRACEABILITY.md](documentation/TRACEABILITY.md).

# Deployment

## Live demo (verified, and its honest boundary)

- **Frontend:** <https://debugmind-ai-alpha.vercel.app> — `200`, 0.42 s
- **FastAPI:** <https://debugmind-ai-api.vercel.app> — health `200`, PostgreSQL connected
- **GitHub:** <https://github.com/muzamiliqbal0393-png/Ai-error-and-debug-dedication-system->

Checked on 2026-11-07: `POST /api/analyze` on the public API returned `201` with a real finding, and
`/api/health` reports `models.enabled=false`, `mode=static_with_labeled_fallbacks` — a static-only
deployment that never claims AI inference.

**Boundary you should know:** `/api/auth/status`, `/api/analytics/summary`, `/api/projects`,
`/api/issues` and `/api/reports` answer **404** on that URL. The deployment predates the current
build; those features are verified locally and in CI. Redeploy with the steps in
[DEPLOYMENT.md](documentation/DEPLOYMENT.md) to bring the public URL up to `HEAD`.

Serverless limits (reported by the API itself in `/api/health → limitations`): training and dataset
preprocessing return `503`, no resident ML model, execution time/memory bounded, optional native
tools reported per analysis.

See [GitHub + Production Deployment](documentation/DEPLOYMENT.md) for deployment evidence, environment variables, production verification, and the recommended persistent FastAPI architecture.

# Documentation index

Start here if you are marking or reviewing this project:

- **[Install and environment](documentation/INSTALL_AND_ENVIRONMENT.md)** — run it in 5 minutes, every
  environment variable with its default, and a troubleshooting table
- **[Requirement completion table](documentation/REQUIREMENTS_COMPLETION_TABLE.md)** — every requirement,
  its previous vs current status, and the artefact that proves it
- **[Testing](documentation/TESTING.md)** — every suite, the exact command, the measured result, and the
  gaps we did not close
- **[Deployment](documentation/DEPLOYMENT.md)** — what the live URL returns today, including the routes
  that are 404 there because the deployment is one build behind
- **[Training pipeline](documentation/TRAINING_PIPELINE.md)** · [Colab notebook](ml/notebooks/DebugMind_Colab_Training.ipynb)
- **[QA pass 2026-11-07](documentation/QA_PASS_2026-11-07.md)** — the adversarial review, 18 defects found
  and fixed, and what the pass did not prove
- **[Project report (PDF)](reports/DebugMind_Project_Report.pdf)** — regenerated; rows whose artefacts are
  missing print *NOT MEASURED* instead of a number

Original index:

- [Architecture](documentation/ARCHITECTURE.md) · [SVG](documentation/architecture.svg)
- [Training pipeline](documentation/TRAINING_PIPELINE.md) · [SVG](documentation/training_pipeline.svg)
- [Dataset import contracts](documentation/DATASETS.md)
- [API reference](documentation/API.md)
- [Security](documentation/SECURITY.md)
- [Testing](documentation/TESTING.md)
- [Requirements traceability](documentation/TRACEABILITY.md)
- [Final project report](documentation/FINAL_PROJECT_REPORT.md)
