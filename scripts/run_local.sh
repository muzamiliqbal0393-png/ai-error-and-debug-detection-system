#!/usr/bin/env bash
# One command, one URL: builds the frontend if needed and serves UI + API together.
#
# The product is only "workable" if a single process answers on a single port: the built bundle
# calls relative /api/... paths, so uvicorn serving frontend/dist means no proxy, no CORS, no
# second terminal. Idempotent: re-running it skips whatever is already in place.
#
# AI models: if the checkpoints in this repository exist, they are switched on automatically.
# Running the launcher and then showing a judge a UI that says "models: disabled" was a real
# failure mode -- the models were present on disk the whole time. Set DEBUG_AI_ENABLED=false to
# opt out deliberately (useful when the host is too small for a transformer).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)
PORT=${PORT:-8000}

echo "[1/4] python dependencies"
python3 -c "import fastapi, uvicorn, pydantic_settings, tree_sitter, tree_sitter_java" 2>/dev/null || \
  pip install -q -r requirements.txt

# The transformers stack is checked separately: without it the app still runs, but every AI
# request returns a labelled fallback. Detecting it here turns "the demo is mysteriously dumb"
# into one visible line before the server starts.
HAVE_TORCH=$(python3 -c "import torch, transformers, peft" 2>/dev/null && echo yes || echo no)

echo "[2/4] frontend dependencies"
[ -d frontend/node_modules ] || (cd frontend && npm install --no-audit --no-fund)

echo "[3/4] frontend build"
[ -f frontend/dist/index.html ] || (cd frontend && npm run build)

echo "[4/4] serving UI + API on http://127.0.0.1:$PORT"
export DEBUG_FRONTEND_DIST_DIR="$ROOT/frontend/dist"
export PYTHONPATH="$ROOT:$ROOT/backend"

# --- AI models -------------------------------------------------------------------------------
# Auto-enable only when the adapter actually exists on disk. A checkpoint path that does not
# resolve would leave the runtime reporting `load_error`, which is worse than saying "disabled".
if [ "${DEBUG_AI_ENABLED:-auto}" != "false" ]; then
  CLASSIFIER="$ROOT/ml/checkpoints/codebert-v14/adapter"
  REPAIRER="$ROOT/ml/checkpoints/codet5-v7/adapter"
  if [ -f "$CLASSIFIER/adapter_model.safetensors" ]; then
    export DEBUG_CODEBERT_CHECKPOINT="$CLASSIFIER"
    export DEBUG_AI_ENABLED=true
    echo "      codebert-v14 : on  ($CLASSIFIER)"
  else
    echo "      codebert-v14 : not found, classifier stays disabled"
  fi
  if [ -f "$REPAIRER/adapter_model.safetensors" ]; then
    export DEBUG_CODET5_CHECKPOINT="$REPAIRER"
    export DEBUG_AI_ENABLED=true
    echo "      codet5-v7    : on  ($REPAIRER)"
  else
    echo "      codet5-v7    : not found, repair suggestions stay disabled"
  fi
  if [ "$HAVE_TORCH" = "no" ]; then
    echo "      !! torch/transformers/peft are NOT installed."
    echo "         The models on disk cannot be loaded, so AI stays off."
    echo "         Fix: pip install -r requirements-ml.txt --extra-index-url https://download.pytorch.org/whl/cpu"
    export DEBUG_AI_ENABLED=false
  fi
  if [ "${DEBUG_AI_ENABLED:-false}" = "true" ]; then
    echo "      note: the first AI request loads a transformer (30-40 s); later ones are ~27 s"
  fi
else
  echo "      AI disabled on purpose (DEBUG_AI_ENABLED=false)"
fi

exec python3 -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --workers 1
