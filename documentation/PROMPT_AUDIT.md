# Prompt-vs-repository audit — "FINAL MEGA PROMPT"

**Date:** 2026-11-07 · **Git HEAD:** `f3f1af5` · **Suite:** 396 passed, 14 skipped

This document maps every part of the FINAL MEGA PROMPT onto the **actual** repository, so nothing is
claimed that the code does not do. Read the "path mismatch" table first: a large part of the prompt
describes a *different snapshot* of this project than the one in front of us, and answering the prompt
literally would mean rebuilding working software.

---

## 0. The prompt describes a different snapshot

The prompt asserts the ZIP contains these paths. Several do not exist here, and the ones that do have
different shapes. Nothing was rebuilt to match the prompt: the existing, working, tested code is the
source of truth.

| Prompt says | Reality in this repo | Consequence |
|---|---|---|
| `backend/app/engine.py` | does not exist — the pipeline is `backend/app/services/hybrid_engine.py` | Merging/normalisation logic lives there; it is the file that was reviewed, not replaced |
| `backend/app/fixes.py` | does not exist — `backend/app/services/deterministic_fixes.py` (58 registered rules) | Fix validation lives in `verify_patch()` in that module |
| `backend/app/store.py` | does not exist — persistence is SQLAlchemy in `backend/app/database/models.py` (11 models) | No `store.py` was invented |
| `frontend-react/` | does not exist — the app is `frontend/` (React 18 + Vite, 13 pages) | Nothing was duplicated under a new name |
| `data/` | does not exist — datasets live in `ml/data/{raw,processed}` | Documented below |
| `Dockerfile` at root | does not exist — `backend/Dockerfile` and `frontend/Dockerfile`, wired by `docker-compose.yml` | Verified below (Docker is not installed in this sandbox) |
| `tests/` reporting "90 passed, 5 skipped" | the suite runs **396 passed, 14 skipped** | The prompt's baseline predates ~300 tests; the current suite is the real one |
| "QuixBugs evaluation report with 13,166 / 12,697 / 469" | those exact numbers are **not** in this repo; the closest is 4306 corpus records (3444/430/432) and 469 Python records in the *raw* pool (`documentation/DATASETS.md`) | The discrepancy to investigate is the one that exists here: see §3 |

---

## 1. Hardware reality (Part 3)

Measured in this sandbox, not assumed:

```
CPU      2 vCPU          nproc = 2
RAM      2.0 GB total, ~1.0 GB available   (MemTotal: 2030416 kB)
GPU      none            nvidia-smi: not present
Disk     19 GB free
PyTorch  not installed (requirements-ml.txt is a separate file, by design)
Java     javac + java present
C++      cppcheck, clang-tidy NOT installed
Java QA  PMD, SpotBugs NOT installed
Node     node 20.20.2, npm present
Docker   not installed
```

**Consequence, stated plainly:** this machine cannot fine-tune CodeBERT (110 M params) or CodeT5. The
prompt's instruction "actually execute training in the available environment where possible" resolves
to: *not possible here* — 2 GB RAM against a 550 MB fp32 encoder plus activations. What the repo
already contains is the honest evidence of the training that was done **elsewhere**, and §2 verifies it
rather than repeating it.

---

## 2. Machine learning (Part 2, 4) — what is real

### Pretrained/fine-tuned artifacts present

| Artifact | Location | Size | Evidence it is real |
|---|---|---|---|
| CodeBERT classifier (LoRA) | `ml/checkpoints/codebert-v2-balanced/adapter/adapter_model.safetensors` | 6.9 MB | `training_history.json`: real loss curves (1.3019 → 1.0740 over epoch 1, 102.6 s), real per-epoch accuracy; `checkpoint_smoke.json`: loads and runs, 2/5 probes correct |
| CodeT5 repair (LoRA) | `ml/checkpoints/codet5-v3/adapter` | 5.3 MB | `codet5_metrics.json` on 20 held-out pairs: exact match 0.0, identity-output 0.90 — the file states the model is *not* a usable repair engine |
| Full CodeBERT vocab | `.../adapter/tokenizer.json` | 32 k entries | a real CodeBERT vocab, not a placeholder |
| Label map | `.../label_map.json` | 5 classes | syntax / runtime / logic / security / no_error |

`reports/evaluation/checkpoint_smoke.json` is the load test: six checkpoints, three load and run,
`codebert-v2` is recorded as `checkpoint_invalid` rather than quietly counted as working. That is the
standard this project holds itself to, and it is why the metrics below are reproducible.

### Datasets actually on disk (`ml/data/raw`, 84 MB)

BugsInPy 12 MB · Defects4J 19 MB · QuixBugs 2.7 MB · Juliet 22 MB · Devign 22 MB ·
CodeXGLUE refinement 5.7 MB — with adapters in `ml/datasets/adapters/` for all seven plus
ManySStuBs4J and Big-Vul (Big-Vul is *not* downloaded: no licence-clear copy obtained).

### Processed corpora

| Corpus | Classification (train/val/test) | Repair (train/val/test) |
|---|---|---|
| v2 | 2252 / 281 / 283 | 1832 / 229 / 229 |
| **v5 (current)** | **3444 / 430 / 432** | **1171 / 146 / 147** |

---

## 3. The labellisation problem — investigated, not hidden

`reports/evaluation/corpus_v5_audit.json` already flags it, verdict **`problem`**:

```
"class 'logic' is 94.6% java: the label is a proxy for the language"
"class 'security' is 100.0% cpp: the label is a proxy for the language"
```

The build report (`corpus_v5_build.json`) shows why: the corpus fills a class×language grid to a quota
of 700 per cell, but most cells had almost no real material —

```
syntax/python  available 8   wanted 700      security/python available 0
logic/cpp      available 0   wanted 700      security/java   available 0
```

so 700-per-cell was reached by *generating* the missing cells: `curated_vulnerable_pattern` 700 (C++),
`curated_clean_twin` 700, and `executed_exception:*` labels for the runtime cells. Only
`fixed_side_of_verified_pair` / `dataset_pair` (740 + 740) come straight from verified dataset pairs.

**Therefore:** the CodeBERT macro-F1 of 0.4422 is a real number **about this corpus**, and because
"logic" ≈ "Java" and "security" ≈ "C++", much of it is language identification, not bug classification.
The existing evaluation report says exactly this. Re-labelling or re-slicing to raise the score without
fixing the corpus would be fabrication, so the score stands as-is and is labelled.

---

## 4. Requirement status (the durable truth)

`documentation/REQUIREMENTS_MATRIX.md`, generated by `scripts/verify_requirements.py`, currently reads:

**61 requirements · 59 COMPLETED · 1 PARTIALLY (FR-48) · 1 BLOCKED (FR-32) · 0 contradictions**

Acceptance criteria from Part 16 map onto it: 1–7, 11–17, 19–20 verify COMPLETED; **8 and 9** are
"training done elsewhere and documented"; **10** verifies for CodeBERT and CodeT5 via
`checkpoint_smoke.json` (with `codebert-v2` honestly recorded as invalid); **18** stands at
396 passed / 14 skipped / 0 failed.

---

## 5. What this audit concludes

* The prompt's Part 1 (inspect) is done. Parts 2, 4, 5, 6, 7, 9, 10, 11, 12 are largely **already
  built and tested** in this repository, to a higher standard than the prompt assumes (a requirement
  verifier, a truth test that fails on contradictions, an accessibility audit gated in CI).
* Part 3 (training) is **blocked by hardware**, not by missing code: the scripts
  (`ml/training/train_codebert_lowmem.py`, `train_codet5_lowmem.py`, `finetune_lora.py`), the Colab
  notebook and the checkpoint loaders all exist and the artifacts they produced are present.
* Part 13 (Docker) cannot be *executed* here (no Docker binary) — configuration is verified by
  inspection only, and that is stated rather than implied.
* Part 14/17 (docs + ZIP) are deliverable and were produced; see `DELIVERY_MANIFEST.json`.

The genuine gaps that remain are external, and they are: a Vercel token (live deploy returns 404),
SMTP credentials (real password-reset email), a machine with a GPU (retraining), and a fourth-language
parser (FR-31, deliberately out of scope).
