FROM python:3.11-slim

# Inference-capable image for a *persistent* host (Railway / Fly / any VM), NOT for Vercel:
# Vercel's serverless functions cap the bundle and cannot keep a 500 MB model resident between
# requests, which is why the deployed API reports `models.enabled=false` rather than pretending
# to have AI. This image installs the ML stack and copies the trained checkpoints, so
# DEBUG_AI_ENABLED=true is a real switch here.
#
# Measured requirement: the three checkpoints need ~1.3 GB RSS together on this size of input
# (CodeBERT 125 M, CodeT5-small 61 M, explainer 0.5 B in bfloat16). Do not schedule this on a
# 512 MB plan and expect it to load: `explain()` refuses a checkpoint above
# DEBUG_EXPLAINER_MAX_PARAM_GB instead of being OOM-killed.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    TOKENIZERS_PARALLELISM=false \
    OMP_NUM_THREADS=1 \
    HF_HOME=/home/debugmind/.cache/huggingface

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        g++ openjdk-17-jdk-headless curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements-ml.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu -r requirements-ml.txt

COPY backend ./backend
COPY ml ./ml
COPY reports ./reports

COPY ml/checkpoints ./ml/checkpoints

# The trained adapters are part of the image: without them the API correctly reports
# `not_configured` and falls back to the deterministic engine.
#
# IMPORTANT: a workspace rollback removed the v7 adapters (only their training_history.json
# survived), so this COPY ships the newest checkpoints that still have real weights on disk.
# Pointing DEBUG_*_CHECKPOINT at a directory that has no adapter_model.safetensors makes the API
# report `not_configured` at runtime -- a silent downgrade that looks like a bug in a screenshot.

RUN mkdir -p /data /home/debugmind/.cache/huggingface \
    && useradd --system --uid 10001 --home /home/debugmind debugmind \
    && chown -R debugmind:debugmind /app /data /home/debugmind \
    && chmod 777 /data

USER 10001
ENV PYTHONPATH=/app:/app/backend \
    DEBUG_AI_ENABLED=true \
    DEBUG_DATABASE_URL=sqlite:////data/debugmind.db \
    DEBUG_CORS_ORIGIN_REGEX="https://.*\.vercel\.app" \
    DEBUG_CODEBERT_CHECKPOINT=/app/ml/checkpoints/codebert-v14/adapter \
    DEBUG_CODET5_CHECKPOINT=/app/ml/checkpoints/codet5-v7/adapter \
    DEBUG_STARCODER_MODEL=Qwen/Qwen2.5-Coder-0.5B-Instruct \
    DEBUG_EXPLAINER_TIMEOUT_SECONDS=90 \
    DEBUG_SANDBOX_EXECUTION_ENABLED=false \
    DEBUG_EXECUTION_EVIDENCE_ENABLED=false

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT:-8000}/api/health" || exit 1

# One worker on purpose: each worker loads its own copy of every checkpoint.
CMD ["sh", "-c", "python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
