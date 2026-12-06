#!/usr/bin/env bash
# Train CodeBERT v5 again and commit after every epoch.
#
# The sandbox in this project has been recycled four times mid-run; twice it took finished
# weights with it. So the durability rule is: the moment an epoch's weights exist, they go
# into git. A reset can then cost at most one epoch instead of the whole run.
set -uo pipefail

cd "$(dirname "$0")/../.." || exit 1
LOG="${1:-/home/user/train_v5d.log}"
OUT="ml/checkpoints/codebert-v5"
rm -f "$OUT/adapter/adapter_model.safetensors" 2>/dev/null

echo "[$(date -u +%H:%M:%S)] training start" | tee -a "$LOG"

# Commit each epoch's weights the moment they land. Runs beside the trainer, not after it.
(
  for _ in $(seq 1 360); do
    sleep 30
    if [ -f "$OUT/adapter/adapter_model.safetensors" ]; then
      if ! cmp -s "$OUT/adapter/adapter_model.safetensors" "/tmp/.last_committed"; then
        cp "$OUT/adapter/adapter_model.safetensors" "/tmp/.last_committed" 2>/dev/null
        git add -f "$OUT" >/dev/null 2>&1 && git commit -q -m "chore(ml): codebert-v5 epoch weights" >/dev/null 2>&1
        echo "[$(date -u +%H:%M:%S)] committed epoch weights" >> "$LOG"
      fi
    fi
    pgrep -f train_codebert_lowmem >/dev/null || break
  done
) &
WATCHER=$!

python3 ml/training/train_codebert_lowmem.py \
  --data-dir ml/data/processed/corpus_v5/classification \
  --output-dir "$OUT" \
  --base-model microsoft/codebert-base \
  --epochs 3 --grad-accum 8 --learning-rate 3e-5 --max-length 128 --seed 42 2>&1 | tee -a "$LOG"
TRAIN_RC=${PIPESTATUS[0]}
kill $WATCHER 2>/dev/null

echo "[$(date -u +%H:%M:%S)] training finished rc=$TRAIN_RC" | tee -a "$LOG"
