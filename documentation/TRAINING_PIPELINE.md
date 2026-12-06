# Training and Evaluation Pipeline

![Training pipeline diagram](training_pipeline.svg)

```mermaid
flowchart TD
    A[Actual dataset release] --> B[Source-specific adapter]
    B --> C[Clean code + handle missing fields]
    C --> D[Normalize labels + transparent severity heuristic]
    D --> E[Deduplicate by language/code/pair hash]
    E --> F[Tokenize + AST where parser available]
    F --> G[Label-stratified group split\n80/10/10 default]
    G --> H{Training task}
    H -->|Five classes| CB[CodeBERT classification head]
    H -->|Genuine pairs only| T5[CodeT5 seq2seq repair]
    CB --> V[Actual train/validation loops]
    T5 --> V
    V --> K[Best checkpoint + tokenizer + logs]
    K --> E1[Held-out predictions]
    E1 --> M[Precision / Recall / F1\nClassification report / matrix]
    E1 --> R[Repair exact match + syntax validity]
    M --> CMP[Static vs AI vs Hybrid]
    CMP --> UI[Training and evaluation dashboards]
```

## Unified record

```json
{
  "language": "python",
  "buggy_code": "return sum(nums) / len(nums)",
  "fixed_code": "if not nums:\n    return 0\nreturn sum(nums) / len(nums)",
  "error_type": "runtime",
  "severity": "medium",
  "explanation": "Division by zero on an empty list"
}
```

Actual processed records additionally include `dataset`, `source_id`, `label_source`, `severity_source`, `metadata`, `tokens`, optional `fixed_tokens`, `ast`, `ast_status`, `content_hash`, and `group_hash`.

## Data leakage controls

- Exact normalized code/pair duplicates are removed.
- Splitting groups normalized buggy code so variants of the same function cannot cross train/validation/test partitions.
- Splits are stratified by error label and deterministic under `--seed`.
- Small label groups remain in train when there are too few groups for valid evaluation.
- Empty test data causes evaluation to fail rather than produce zero-filled metrics.

## Training behavior

- Seed Python, NumPy, and PyTorch; use CUDA when present, CPU otherwise.
- Mixed precision and gradient scaling only on CUDA.
- AdamW, linear warmup/decay, gradient clipping, no background animation.
- CodeBERT selects the best macro-F1 validation checkpoint; CodeT5 selects lowest validation loss.
- Save model config/weights, tokenizer, training configuration, epoch history, label map where applicable, and actual best validation metrics.

## Metrics

Classification reports macro and weighted precision, recall, and F1, per-class metrics, support, and a confusion matrix over `syntax/runtime/logic/security/no_error`. Repair evaluation reports exact match and Python syntax validity, and saves generated/reference pairs for inspection. These metrics are computed only from held-out records.

## Controlled continuous learning

1. Accept/reject a fix in the report.
2. Inspect pending records in **Model Training → Feedback review**.
3. Approve eligibility only for verified accepted fixes.
4. Export explicitly:

```bash
python ml/preprocessing/export_feedback.py --output-dir ml/data/processed/reviewed-feedback
```

5. Combine/review records, run preprocessing checks, and launch a separate training job. No step triggers automatic retraining.

---

## The scripts, with the flags they actually take

Every command below was run or `--help`-checked in this repository. Nothing here is aspirational.

### 1. Build the corpus

```bash
python ml/data/import_missing_datasets.py                     # public sources -> ml/data/raw/
python ml/data/build_corpus_v5.py                             # -> ml/data/processed/corpus_v5/
python ml/data/audit_corpus.py --directory ml/data/processed/corpus_v5   # leakage/duplicate audit
```

Result on disk (`ml/data/processed/corpus_v5/statistics.json`): **4,306 records**, 2,554 duplicates
dropped, quota 700 per cell, seed 42. Splits live in `corpus_v5/classification/{train,validation,test}.jsonl`
(3,444 / 430 / 432) and `corpus_v5/repair/`.
`corpus_v2` — the split all committed metrics were measured on — is 2,252 / 281 / **283**.

### 2. Train (the low-memory path is the default here)

```bash
python ml/training/train_codebert_lowmem.py \
    --data-dir ml/data/processed/corpus_v5/classification \
    --output-dir ml/checkpoints/colab/codebert-v5 \
    --epochs 3 [--max-train-records 2000] [--max-length 192] [--lora-r 8] [--grad-accum 1]

python ml/training/train_codet5_lowmem.py \
    --data-dir ml/data/processed/corpus_v5/repair \
    --output-dir ml/checkpoints/colab/codet5-v5 \
    --epochs 3 [--max-train-records 1500] [--max-input-length 192]
```

`train_codebert_lowmem.py` exists because the generic `finetune_lora.py` is OOM-killed on a 2 GB host
(measured: total-vm 1.9 GB, killed at anon-rss 936 MB). It uses gradient checkpointing, one example
per step with accumulation, lazy jsonl reads, `torch.set_num_threads(1)`, and writes a checkpoint
**after every epoch** so a kill loses at most one epoch and the partial history stays honest.
On a GPU, the same script works unchanged (Colab notebook: `ml/notebooks/DebugMind_Colab_Training.ipynb`).

### 3. Evaluate on the held-out split

```bash
python ml/evaluation/evaluate_classifier.py \
    --data-dir ml/data/processed/corpus_v2/classification \
    --adapter ml/checkpoints/codebert-v2-balanced/adapter \
    --output-dir reports/evaluation/colab --split test      # -> metrics.json

python ml/evaluation/evaluate_v2.py --output-dir reports/evaluation/colab-v2
    # three-way static / AI-only / hybrid comparison, which is what comparison.json records

python ml/evaluation/evaluate_repair.py \
    --data-dir ml/data/processed/corpus_v5/repair \
    --adapter ml/checkpoints/codet5-v3/adapter \
    --output-dir reports/evaluation/colab-repair
```

Committed results: CodeBERT **accuracy 0.5689 / macro-F1 0.4422** on 283 held-out records;
static **0.1558**, hybrid **0.4689** macro-F1; CodeT5 repair **exact match 0.0**, identity output 0.90.
Weak numbers, reported as they are — the deterministic engine, not the model, is the repair path.

### 4. Serve a checkpoint

```bash
DEBUG_AI_ENABLED=true \
DEBUG_CODEBERT_CHECKPOINT=ml/checkpoints/colab/codebert-v5/adapter \
DEBUG_CODET5_CHECKPOINT=ml/checkpoints/colab/codet5-v5/adapter \
PYTHONPATH=..:.. uvicorn app.main:app --port 8000
```

`GET /api/models` then reports the checkpoint kind and whether the weights actually loaded. If a
checkpoint fails to load, the API says so and stays on the static path — it never silently labels a
fallback as model output.

### 5. Feedback export (no automatic retraining)

```bash
python ml/preprocessing/export_feedback.py --output-dir ml/data/processed/reviewed-feedback
```

Only feedback that was both **accepted by the user and approved in the review queue** becomes
export-eligible. Training is a separate, manual step.
