# DebugMind AI 2.0 — Training, Evaluation and Honest Results

Every number in this document was produced by executing the scripts in this repository on the
machine described below. Nothing is estimated, extrapolated, or copied from a paper.

## 1. Reference hardware (measured)

| Item | Value |
|---|---|
| CPU | Intel Xeon @ 2.60 GHz, **2 vCPU** |
| RAM | 1,983 MB total (~0.8–1.0 GB usable for training) |
| GPU | none |
| PyTorch | 2.15.0+cpu |
| OS | Linux (container, no Docker daemon) |

This budget is the reason the method is LoRA adapter fine-tuning rather than full fine-tuning,
and the reason the corpus is deliberately capped. Both choices are stated in every result table.

## 2. Corpus (`ml/data/build_corpus.py`)

| Source | Records used | Language | Labels | How the label was obtained |
|---|---|---|---|---|
| QuixBugs | 90 | Python 50 / Java 40 | `logic` | real bug/fix pair shipped by the dataset |
| CodeXGLUE code-refinement | 2,200 pairs | Java | repair only | real buggy→fixed pair; **no category invented** |
| Devign | 800 functions (400 vulnerable / 400 clean) | C/C++ | `security`, `no_error` | real dataset `target` label |
| DebugMind syntax derivation | 100 (Python) + 320 (C/C++) | Python, C/C++ | `syntax` | original **rejected by `ast.parse` / `g++ -fsyntax-only`**, original accepted |
| DebugMind runtime probe | 810 | Python | `runtime` | snippet **was executed** and raised the recorded exception |

**Classification corpus: 2,920 records → 2,252 train / 281 validation / 283 test.**
**Repair corpus: 2,062 pairs → 1,832 train / 229 validation / 229 test.**

Leakage control: splits are stratified by (class, language) and grouped by a normalised-code
hash, so an identical snippet never appears in two splits. Verified: `train ∩ test = 0`,
`train ∩ validation = 0`.

### Known data gaps (not hidden)
* **No C++ syntax/logic pairs** — Devign only supplies vulnerable/clean functions.
* **Logic class is small** (90 records, all QuixBugs).
* Only three of the eight requested datasets are importable here. BugsInPy, Defects4J, Juliet,
  Big-Vul and ManySStuBs4J could not be fetched: the GitHub API was rate-limited and the NIST
  SARD/Juliet mirrors returned 404. Their adapters exist and are unverified against real data.

## 3. CodeBERT — 5-class error classification

| Setting | Value |
|---|---|
| Base model | `microsoft/codebert-base` (124.6 M params) |
| Method | LoRA adapter, r=8, alpha=16, targets `query`/`value` |
| Trainable parameters | 889,349 (0.708 %) |
| Training records | 360 (class-balanced: 72 per class) |
| Validation records | 120 |
| Epochs / batch / seq | 1 / 1 × grad-accum 8 / 64 |
| Wall clock | 103.0 s |

Two runs were needed and both are reported:

1. **Imbalanced run** (1,200 records): validation accuracy 0.773 but weighted precision 1.000 —
   the model had collapsed onto the majority class. That is a real failure mode, recorded here.
2. **Balanced run** (360 records, 72 per class): the collapse disappeared and every class began
   to be predicted. This is the checkpoint that is shipped.

### Held-out results (283 untouched test records)

| System | Accuracy | Precision (macro) | Recall (macro) | F1 (macro) |
|---|---|---|---|---|
| Static rules only | 0.219 | 0.242 | 0.256 | 0.156 |
| **AI models only (CodeBERT)** | **0.569** | 0.374 | 0.600 | 0.442 |
| **Hybrid (static + AI)** | 0.435 | 0.442 | 0.600 | **0.469** |

Per-class (AI only):

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| syntax | 0.000 | 0.000 | **0.000** | 42 |
| runtime | 1.000 | 1.000 | **1.000** | 72 |
| logic | 0.450 | 1.000 | 0.621 | 9 |
| security | 0.419 | 1.000 | 0.590 | 80 |
| no_error | 0.000 | 0.000 | **0.000** | 80 |

### Interpretation — the failures are real
* **`runtime` is solved** (72/72). The runtime class is generated from executed snippets with a
  distinctive shape, so the model learned a genuine, transferable signature.
* **`syntax` is never predicted** although it was balanced in training. The 42 held-out syntax
  records are C/C++ fragments produced by brace/semicolon deletion, which the classifier
  confuses with `security` — both are long C-like functions.
* **`no_error` is never predicted.** All 80 clean Devign functions were labelled `security`.
  Devign's vulnerable and fixed functions are near-identical in surface form, so the model learned
  the *dataset style* rather than the vulnerability. **The security/no_error split of this
  classifier must not be used to claim vulnerability detection.**
* The hybrid system has the best macro-F1 because static rules supply categories the classifier
  misses, but it has lower accuracy than AI alone.

## 4. CodeT5 — automatic repair

Two adapters were trained. v3 is the improved run and is reported here; v2 is kept for the record.

| Setting | v2 (superseded) | **v3 (current)** |
|---|---|---|
| Base model | `Salesforce/codet5-small` (60.8 M) | `Salesforce/codet5-small` (61.08 M total) |
| Method | LoRA r=8, alpha=16, `q`/`v` | **LoRA r=16, alpha=32, `q`/`v`** |
| Trainable params | 294,912 (0.485 %) | **589,824 (0.966 %)** |
| Training records / epochs | 100 / 1 | **400 / 3** |
| Wall clock | 31.6 s | **1,102 s** |
| Final losses | train 2.617 / val 0.739 | **train 0.2927 / val 0.2321** (best epoch 3) |

Training loss fell from 2.62 (v2) to **0.29** (v3), i.e. the model learned the training
distribution far better. The question that matters for the project is whether that also improved
repair on unseen code — it did not.

### Held-out repair results (20 held-out records, `max_new_tokens=96`)

| Metric | v2 | **v3** |
|---|---|---|
| Exact match | 0.000 | **0.000** |
| Normalised match | 0.000 | **0.000** |
| Java compile success | 0.000 | **0.000** |
| Changed output rate | — | **0.100** |
| Identity (copy-input) rate | — | **0.900** |
| Improvement rate (similarity to reference) | — | **0.000** |

v3 does not repeat placeholders any more; it does something worse for a repair tool — it returns
the **input unchanged in 90 % of cases**. A repair engine that copies the buggy code scores
0.000 exact match by construction and is indistinguishable from "no repair" to a user, unless
that is stated. Example from the run (`reports/evaluation/codet5_samples.json`):

```
input    : public void METHOD_1 ( TYPE_1 VAR_1 ) { VAR_1 . set ( STRING_1 , file . METHOD_2 ( ) ) ; }
reference: public void METHOD_1 ( TYPE_1 VAR_1 ) { VAR_1 . set ( STRING_1 , ( ( file ) != null ? file . METHOD_2 ( ) : null ) ) ; }
generated: public void METHOD_1 ( TYPE_1 VAR_1 ) { VAR_1 . set ( STRING_1 , file . METHOD_2 ( ) ) ; }
```

**Conclusion: the CodeT5 adapter is genuinely trained and reloadable, but it is not a usable repair
engine.** The application therefore does **not** present it as one. Repairs shown in the UI come
from the deterministic, compiler/AST-backed patch engine, and every patch is labelled with its real
source. Wiring CodeT5 into `ai_runtime.repair` was explicitly rejected on this evidence.

The metric code now also records `changed_rate`, `identity_output_rate` and `improvement_rate`, so a
copy-input model can never again look like a merely "modest" repair model in the report.

## 5. What is wired into the application

| Capability | State |
|---|---|
| CodeBERT adapter loaded by `/api/health` and `/api/analyze` | ✅ verified (`checkpoint_kind: lora adapter on microsoft/codebert-base`) |
| Live prediction returns real softmax over the 5 classes | ✅ verified, confidence ≈ 0.98 |
| Bounded repair loop with re-analysis verification | ✅ implemented and tested |
| ZIP project analysis with security guards | ✅ 11 tests |
| Execution sandbox / automated test running | ❌ **not implemented** — no Docker in this environment |
| CodeT5 repair quality | ❌ measured at 0.000; disabled from the UI's default path |

## 6. Reproduction

```bash
python ml/data/build_corpus.py --output ml/data/processed/corpus_v2
python ml/training/finetune_lora.py --model-type codebert \
  --data-dir ml/data/processed/corpus_v2/classification \
  --output-dir ml/checkpoints/codebert-v2-balanced \
  --epochs 1 --max-length 64 --batch-size 1 --grad-accum 8 --balance-classes
.venv/bin/python ml/evaluation/evaluate_v2.py --limit 0
.venv/bin/python ml/evaluation/evaluate_repair.py --limit 20
```

Charts: `reports/evaluation/confusion_matrix.png`, `reports/evaluation/system_comparison.png`.
Raw artifacts: `reports/evaluation/comparison.json`, `codebert_metrics.json`, `codet5_metrics.json`,
`predictions.json`, `codet5_samples.json`.
