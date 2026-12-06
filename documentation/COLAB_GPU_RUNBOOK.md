# Colab GPU runbook — how to close the last measured gap

**Why this file exists.** Two requirements are not met to the standard the project set for itself:

* **CodeBERT (five-class classifier)** is better than the baseline but weak in absolute terms
  (0.5250 accuracy / 0.6291 macro-F1 on 800 held-out rows; 16/56 on hand-written probes; security 0/11).
* **CodeT5 (repair)** does not repair. Measured three ways, all negative (exact match 0.000,
  identity rate up to 0.463, syntax-valid 0.000–0.091).

Both failures share one cause: **data size and hardware**, not the code. The training scripts and the
evaluators already exist in this repository; they were simply run inside 2 vCPU / 1,982 MB with a few
thousand rows. This runbook is the honest path to a real number, and the same runbook is used whichever
number comes out — a better one, or another negative.

---

## 1. What to run

Open `ml/notebooks/DebugMind_Colab_GPU_v6.ipynb` in Colab (Runtime → Change runtime type → **T4 GPU**).

The notebook does not contain any training logic of its own. It calls:

| script | role |
|---|---|
| `ml/training/train_codebert_lowmem.py` | CodeBERT LoRA classifier (memory-safe path, full data on GPU) |
| `ml/evaluation/evaluate_classifier.py` | per-class P/R/F1, macro + weighted, specificity, `no_error` FP rate, kappa, confusion matrix, majority baseline |
| `ml/training/train_codet5_lowmem.py` | CodeT5 repair adapter |
| `ml/evaluation/evaluate_repair.py` | exact match, syntax-valid, plausible patch, repair success |

`tests/test_colab_notebook.py` keeps the notebook honest: it parses, every flag it passes exists in the
script's argparse, every script it advertises is actually invoked, and it must declare which labels are
imputed.

## 2. Where the data comes from — and why not HuggingFace

The HuggingFace route was the first choice and it was **tested for real** on 2026-11-07, not assumed.
It failed twice:

| problem | evidence |
|---|---|
| no bug-type column | `google/code_x_glue_cc_code_refinement` exposes exactly `['id', 'buggy', 'fixed']` — 52,364 real buggy→fixed pairs, but nothing that maps to the five classes. Any 5-class label would have been invented. |
| the code is anonymised | rows read `public static TYPE_1 init ( java.lang.String name , … ) ; VAR_1 . METH_1 ( … )`. A model trained on `TYPE_1`/`VAR_1` learns nothing that transfers to a student's real source. |

So the notebook now trains on the **verified corpora that already ship inside the delivery zip**:

| corpus | rows | what it is |
|---|---|---|
| `ml/data/processed/corpus_v3plus_verified/classification` | 28,772 train · 3,491 validation · 3,491 test | five classes, real identifiers, five datasets |
| `ml/data/processed/repair_v5` | 1,883 train · 235 validation · 236 test | genuine ManySStuBs4J + QuixBugs + CodeXGLUE buggy→fixed pairs |

This is strictly better for comparison: **the same data, the same script, the same evaluator** that
produced the current numbers (0.6291 macro-F1) — only the hardware and the row count change. Nothing is
imputed, and nothing is downloaded at run time.

### Preflight (notebook cell 3, runs in under a second)

It refuses to proceed unless: all three split files exist, zero rows would be rejected by the trainer,
and all five classes are present. Measured on this corpus: 0 rejected, all five classes
(`no_error` 16,353 · `security` 13,951 · `runtime` 2,300 · `syntax` 1,600 · `logic` 1,550).

### Both scripts were smoke-tested end to end before this runbook was written

On CPU, with the real corpora and the real scripts:

| run | result |
|---|---|
| `train_codebert_lowmem.py`, 40 rows, 1 epoch | loss 1.6717 → val acc 0.5200, macro F1 0.4911 in 95 s; wrote `adapter/` with `label_map.json`, `adapter_model.safetensors`, `training_metadata.json` |
| `train_codet5_lowmem.py`, 30 pairs, 1 epoch | loss 6.2510 in 23 s; wrote `adapter/` + `training_history.json` |
| `evaluate_classifier.py` on that adapter | wrote `metrics_test.json` with the full report; 60 rows, accuracy 0.3833, macro F1 0.1891, kappa −0.1028 (a 40-row adapter is not a model — the point was that the plumbing works) |

That run also caught a real bug: the notebook printed `d.get("macro_f1")` while the evaluator writes
`f1_macro`, so every line would have been `None` on a finished GPU run. Fixed, and
`tests/test_colab_notebook.py` now pins the printed keys against the evaluator source.

## 3. What comes back

Cell 8 writes `debugmind_colab_results_<UTC>.zip` with a `MANIFEST.json` (GPU name, file sizes,
timestamp) and prints its SHA-256. Send that zip back. Then, in this order:

1. `reports/evaluation/` gets the real `metrics_test.json` / `repair_metrics_test.json` from the bundle.
2. `documentation/MODEL_COMPARISON.md`, `REQUIREMENTS_MATRIX.md` and `FINAL_DEVELOPMENT_REPORT.md` are
   regenerated from those files — not retyped.
3. The completion percentage is recomputed from the measured table.
4. A new delivery ZIP is built and verified from a clean extract.

## 4. What a good result would look like, and what would not

| outcome | what gets written |
|---|---|
| macro-F1 clearly above the TF-IDF baseline (0.8559 is corpus macro-F1, **not** a defect detector) | the new number, with per-class F1 and the `no_error` FP rate beside it |
| macro-F1 barely moves | that it barely moved; the row stays "partially" |
| CodeT5 exact match still ~0 | the negative result stands, with the sample size this time |
| a class never predicted (e.g. security) | reported as 0, not omitted |

No number in this project is written before it is measured. That rule does not change with a bigger GPU.
