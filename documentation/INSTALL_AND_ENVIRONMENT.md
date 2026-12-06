# Install and environment

Two paths: **run the product** (analysis UI + API, no ML stack) and **train/evaluate the models**
(needs PyTorch + the datasets). The product path is what a marker or a reviewer needs; it is small
and quick. Nothing here downloads a model automatically.

---

## 0. What you need

| Path | Requirements | Time |
|---|---|---|
| Run the product | Python **3.11–3.13**, Node **20+**, ~1 GB disk | 3–5 min |
| Train / evaluate | the above + `requirements-ml.txt` (CPU torch), datasets on disk, 8 GB RAM minimum | 20 min – hours |
| Optional native analyzers | JDK 17+ (`javac`), `g++`, `cppcheck`, `clang-tidy` | optional, reported per analysis when missing |

Nothing else is required. There is no Docker requirement, no paid API, and no GPU requirement —
a GPU is only an accelerator for training (see the Colab notebook).

---

## 1. Run the product (recommended first step)

```bash
git clone <repo> ai-software-debug-system && cd ai-software-debug-system

# Python env
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt      # backend + static analyzers (no torch)

# config
cp .env.example .env                 # optional; every key has a safe default

# backend
cd backend
PYTHONPATH=..:.. uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
#   -> http://127.0.0.1:8000/docs
```

In a second terminal:

```bash
cd frontend
npm ci
npm run dev                          # -> http://127.0.0.1:5173 (proxies /api to :8000)
```

Windows users can run `start_windows.bat` instead of the two commands.

### One URL instead of two (single-process mode)

```bash
cd frontend && npm ci && npm run build          # produces frontend/dist
cd ../backend
DEBUG_FRONTEND_DIST_DIR=../frontend/dist PYTHONPATH=..:.. uvicorn app.main:app --port 8000
#   -> http://127.0.0.1:8000 serves the built UI *and* /api on the same origin
```

`GET /api/health` reports `frontend: "serving:<path>"`, `"disabled"`, or `"not_found:<path>"` — a
missing build is visible, never silently served.

### Verify the install

```bash
python -m pytest tests -q                          # expect: 352 passed, 14 skipped
PYTHONPATH=$PWD:$PWD/backend python3 scripts/qa_end_to_end.py   # expect: 24 passed, 0 failed
```

---

## 2. Environment variables

Every key below is optional; the defaults are the ones printed in `backend/app/core/config.py`.
Set them in `.env` (repo root) or in the process environment.

### Core

| Variable | Default | Effect |
|---|---|---|
| `DEBUG_ENVIRONMENT` | `development` | label only |
| `DEBUG_DATABASE_URL` | `sqlite:///<repo>/backend/debugmind.db` | any SQLAlchemy URL; PostgreSQL works (`postgresql://user:pass@host/db`) |
| `DEBUG_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | comma-separated allowed origins |
| `DEBUG_MAX_UPLOAD_BYTES` | `1000000` | `/api/upload` cap |
| `DEBUG_MAX_SOURCE_CHARS` | `200000` | `/api/analyze` source cap |
| `DEBUG_ANALYZER_TIMEOUT_SECONDS` | `12` | per-subprocess (flake8/pylint/javac) timeout |
| `DEBUG_FRONTEND_DIST_DIR` | *(empty)* | path to a built `dist/`; enables single-URL mode |
| `DEBUG_PROJECT_UPLOAD_MAX_BYTES` | `20000000` | ZIP project cap |
| `DEBUG_PROJECT_MAX_FILES` | `400` | files per project after extraction |

### Accounts

| Variable | Default | Effect |
|---|---|---|
| `DEBUG_JWT_SECRET` | *(unset)* | HS256 signing key. **Unset ⇒ a random per-process key**: tokens work but die on restart, and `/api/health` reports `accounts.secret: "ephemeral"`. Set this in any real deployment. |
| `DEBUG_AUTH_ENABLED` | `false` | deployment API-token auth (separate from student accounts, which are always available) |
| `DEBUG_API_TOKENS` | *(empty)* | `token:role,token:role` pairs (`viewer`/`reviewer`/`admin`) |
| `DEBUG_RATE_LIMIT_ENABLED` | `true` | per-client sliding window |
| `DEBUG_RATE_LIMIT_REQUESTS` | `60` | requests per window |
| `DEBUG_RATE_LIMIT_WINDOW_SECONDS` | `60` | window length |

### AI (opt-in, never downloaded implicitly)

| Variable | Default | Effect |
|---|---|---|
| `DEBUG_AI_ENABLED` | `false` | master switch. Off ⇒ responses say static-only, and no fallback is labelled "AI" |
| `DEBUG_CODEBERT_CHECKPOINT` | *(empty)* | local adapter directory; **use `ml/checkpoints/codebert-v14/adapter`** — macro-F1 0.7423 on the 432-row natural split vs 0.6291 for v9 |
| `DEBUG_CODET5_CHECKPOINT` | *(empty)* | local adapter dir or HF id used by `/api/fix` |
| `DEBUG_STARCODER_MODEL` | *(empty)* | local causal-LM path or HF id for `/api/explain` |
| `DEBUG_AI_CONFIDENCE_THRESHOLD` | `0.72` | below this the model finding is advisory (`insight`) |
| `DEBUG_MODEL_DEVICE` | `auto` | `cpu`, `cuda`, `mps`, or `auto` |
| `DEBUG_EXPLAINER_MAX_PARAM_GB` | `2.0` | refuse to load a textbook bigger than this |

### Execution and native tools

| Variable | Default | Effect |
|---|---|---|
| `DEBUG_SANDBOX_EXECUTION_ENABLED` | `false` | run trusted snippets for evidence. **Keep false on a public host** |
| `DEBUG_EXECUTION_TIMEOUT_SECONDS` / `_MEMORY_MB` | `8` / `512` | sandbox limits |
| `DEBUG_JAVAPARSER_COMMAND`, `DEBUG_PMD_COMMAND`, `DEBUG_SPOTBUGS_COMMAND` | *(empty)* | optional JSON-contract adapters |
| `DEBUG_CPPCHECK_COMMAND`, `DEBUG_CLANG_TIDY_COMMAND`, `DEBUG_CXX_COMMAND` | `cppcheck`, `clang-tidy`, `c++` | binaries used when present |
| `DEBUG_FIX_APPLY_ENABLED` | `false` | `POST /api/fixes/apply` writes to disk (always with a backup); off by default |
| `DEBUG_SERVERLESS_MODE` | `false` | disables training/preprocessing jobs and adds limit notices |

---

## 3. Training and evaluation environment

```bash
pip install -r requirements-ml.txt      # torch (CPU wheel), transformers, peft, datasets, sklearn
python -c "import torch, transformers, peft; print(torch.__version__, transformers.__version__)"
```

`requirements-ml.txt` pins `transformers>=4.44,<5.0`. The pin is load-bearing: with transformers 5.x
`AutoTokenizer.from_pretrained("Salesforce/codet5-small")` raises
`TypeError: Input must be a List[Union[str, AddedToken]]` and `as_target_tokenizer()` is gone.

Datasets are **not** downloaded by the install. Build the corpus you need:

```bash
python ml/data/import_missing_datasets.py      # fetches the public sources (QuixBugs, Devign, ...)
python ml/data/build_corpus_v5.py              # -> ml/data/processed/corpus_v5/*.jsonl + statistics.json
python ml/training/train_classifier.py --model codebert --data ml/data/processed/corpus_v5 --epochs 3
python ml/evaluation/evaluate.py --checkpoint ml/checkpoints/<run>/adapter --split test
```

Full walkthrough: [TRAINING_PIPELINE.md](TRAINING_PIPELINE.md) and
[TRAINING_AND_DETECTION_GUIDE.md](TRAINING_AND_DETECTION_GUIDE.md). GPU/Colab:
`ml/notebooks/DebugMind_Colab_Training.ipynb`.

**Hardware reality on the reference machine** (2 vCPU / 2 GB sandbox, 8 GB laptop): LoRA only, small
batches, gradient accumulation, CPU preprocessing. The shipped adapters are small on purpose and the
metrics reflect that.

---

## 4. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `No module named 'ml'` | started uvicorn from `backend/` without the path | `PYTHONPATH=..:..` (as above) |
| `No module named 'app'` | started from repo root | run uvicorn from `backend/` or add `backend` to `PYTHONPATH` |
| `/api/health` shows `frontend: disabled` | no build configured | `npm run build` then set `DEBUG_FRONTEND_DIST_DIR` |
| `accounts.secret: ephemeral` | no `DEBUG_JWT_SECRET` | set one; otherwise logins reset on restart |
| `vite build` killed | low memory | Monaco/recharts are already lazy; build in CI or on a machine with ≥2 GB free. `npm run build:low-memory` disables minification |
| Monaco does not render, textarea appears | CDN blocked/offline | expected fallback; serve `monaco-editor/min/vs` locally and call `configureMonacoLoader('/static/monaco/vs')` |
| `pytest` fails with "readonly database" | tests run in parallel on one SQLite file | run pytest serially |
| Java/C++ findings missing | no `javac`/`g++` on PATH | install a JDK/compiler, or accept the `tools` block that says the lane is unavailable |
