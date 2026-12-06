#!/usr/bin/env bash
# Unattended R1 -> R2 pipeline for the 2 GB sandbox.
#
# Steps run strictly one after another on purpose: CodeBERT training peaked at ~1.7 GB RSS and
# the host has 1982 MB, so anything running in parallel gets OOM-killed (this happened earlier
# in the project). Every step appends to its own log and the script never overwrites a result:
# if a step fails, the next one still runs and the failure stays visible in logs/.
#
#   1. CodeBERT LoRA on corpus_v7   -> ml/checkpoints/codebert-v7/adapter
#   2. probe evaluation (56 unseen) -> logs/r1_probes_v7.json
#   3. held-out corpus evaluation   -> logs/r1_holdout_v7.json
#   4. CodeT5 LoRA on repair_v7     -> ml/checkpoints/codet5-v7/adapter
#   5. repair evaluation on unseen  -> logs/r2_repair_v7.json
#
# Usage: bash ml/training/run_r1_r2.sh   (from the repo root)
set -u
cd "$(dirname "$0")/../.." || exit 1
mkdir -p logs
export TOKENIZERS_PARALLELISM=false
export OMP_NUM_THREADS=1

step() { echo "=== $1 ==="; }

step "1/5 codebert-v7 training"
if [ ! -f ml/checkpoints/codebert-v7/adapter/training_metadata.json ]; then
  timeout 12000 python3 ml/training/train_codebert_lowmem.py \
    --data-dir ml/data/processed/corpus_v7/classification \
    --output-dir ml/checkpoints/codebert-v7 \
    --epochs 3 --max-train-records 2100 --max-length 128 \
    --grad-accum 8 --learning-rate 8e-5 >> logs/r1_train_v7.log 2>&1
  echo "codebert exit=$?"
else
  echo "checkpoint already present, skipping training"
fi

step "2/5 probe evaluation"
if [ -d ml/checkpoints/codebert-v7/adapter ]; then
  python3 ml/evaluation/evaluate_probes.py \
    --adapter ml/checkpoints/codebert-v7/adapter \
    --output logs/r1_probes_v7.json 2>&1 | tee logs/r1_probes_v7.log | tail -40
fi

step "3/5 held-out corpus evaluation"
if [ -d ml/checkpoints/codebert-v7/adapter ]; then
  python3 ml/evaluation/evaluate_classifier.py \
    --data-dir ml/data/processed/corpus_v7/classification \
    --adapter ml/checkpoints/codebert-v7/adapter \
    --split test --output-dir logs/r1_holdout_v7 2>&1 | tail -30
fi

step "4/5 codet5-v7 training"
if [ ! -f ml/checkpoints/codet5-v7/adapter/adapter_model.safetensors ]; then
  timeout 12000 python3 ml/training/train_codet5_lowmem.py \
    --data-dir ml/data/processed/repair_v7 \
    --output-dir ml/checkpoints/codet5-v7 \
    --epochs 4 --max-train-records 600 --max-input-length 320 \
    --grad-accum 4 --learning-rate 1e-3 --lora-r 16 >> logs/r2_train_v7.log 2>&1
  echo "codet5 exit=$?"
else
  echo "checkpoint already present, skipping training"
fi

step "5/5 repair evaluation"
if [ -d ml/checkpoints/codet5-v7/adapter ]; then
  python3 ml/evaluation/evaluate_repair.py \
    --data-dir ml/data/processed/repair_v7 \
    --adapter ml/checkpoints/codet5-v7/adapter \
    --split test --output-dir logs/r2_repair_v7 2>&1 | tail -30
fi

echo "=== pipeline finished at $(date -u +%FT%TZ) ==="
