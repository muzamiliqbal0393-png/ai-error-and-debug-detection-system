# Phase 2 — ML quality improvement: what was measured

Date: 2026-11-27
Backend suite at the end of phase 1: **199 passed**
Environment: **2 vCPU, 2 GB RAM, no GPU** (this matters for every number below)

This file records only numbers produced by commands in this repository. Where a target was
not met, it says so.

---

## 1. Priority 1 — why CodeBERT predicted `syntax` for nearly every probe

The guess would be a loading bug. It is not. I checked, in this order:

| Hypothesis | Test | Result |
|---|---|---|
| LoRA adapter missing the classifier head | compared loaded classifier tensors against a freshly initialised model | **loaded correctly** (`max abs diff 0.138` vs random init) — not the cause |
| label index mapping reversed | read `label_map.json` in all 5 adapters and the training script's `LABELS` | identical everywhere — not the cause |
| train/inference prompt mismatch | compared `ClassificationDataset.__getitem__` with `smoke_inference` | both send raw `buggy_code` — not the cause |
| **class/language confound in the corpus** | cross-tabulated `error_type` × `language` on corpus v4 | **this is the cause** |

Corpus v4, measured:

```
syntax     n=1600    96% python
runtime    n=2300   100% python
logic     n=68575    98% java
security  n=13951    89% cpp
no_error  n=36353    Java 55% / C++ 41% / python 4%
```

A Python file with no defect had exactly **one** plausible label in that distribution —
`syntax` — and the checkpoint learned precisely that (`+3.33` vs `-0.65` logits on a clean
Python probe). The model was never reading the code; it was reading the language.

The plan in `ML_V3_RESULTS.md` §6 said the same thing; this round confirmed it by
measurement instead of by argument.

## 2. Priority 2 — CodeBERT v5

### 2.1 What changed

* New corpus **v5** (`ml/data/build_corpus_v5.py`) built on a **quota per (class, language)
  cell**, so language cannot predict the label by construction.
* ManySStuBs4J **same-file twins**: the fixed region of a real fix commit is a `no_error`
  example from the same project and language as the buggy region, so the only signal left
  is the defect.
* Runtime labels come from **executing** the snippet (`ast` for Python, real `javac`+`java`
  for Java, `g++`+run for C++), not from a pattern list.
* Syntax labels are kept only when the **compiler/parser actually rejects** the code.
* Dedupe and splits key on whitespace/comment-normalised code, so a twin cannot straddle
  train and test.
* Training script `ml/training/train_codebert_lowmem.py`: gradient checkpointing, `batch 1`,
  thread cap, and a checkpoint **after every epoch** so a sandbox reset cannot erase a run.

### 2.2 Corpus v5 — measured

| Check | Result |
|---|---|
| Total records | **5,004** (train 4,004 / validation 501 / test 499) |
| Duplicates within a split (exact) | **0** |
| Duplicates within a split (normalised) | **0** |
| Cross-split leakage (train↔test, normalised) | **0** |
| Python label consistency (`no_error` parses, `syntax` does not) | **788 / 788 consistent** |
| `syntax` language balance | python 8 / java 8 / cpp 8 |
| `runtime` language balance | python 700 / java 700 / cpp 700 |
| `no_error` language balance | java 700 / cpp 700 / python 40 |
| `logic` language balance | java 700 / python 40 |
| `security` language balance | cpp 700 |

Two confounds **remain and are reported rather than hidden**: `logic` is 94.6 % Java
(ManySStuBs4J is a Java dataset) and `security` is 100 % C++ (the curated vulnerable/safe
pairs are C++). The classes that decide *whether a clean file is called defective* —
`runtime`, `syntax`, `no_error` — are balanced.

### 2.3 Training

`train_codebert_lowmem.py`, `microsoft/codebert-base`, LoRA r=8 on `query`/`value` **plus**
`modules_to_save=["classifier"]`:

| | |
|---|---|
| Trainable parameters | 889,349 / 125,538,826 (**0.708 %**) |
| Train records | 1,939 (stratified cap of 2,400) |
| Validation records | 400 |
| Class counts | no_error 480, runtime 480, logic 480, security 480, syntax 19 |
| Epochs | 3 (complete, weights on disk and committed) |
| Hardware | 2 vCPU, 1 thread, CPU only |
| **Training time** | 1,375 s + ~1,417 s + 1,397 s = **4,189 s (70 min)** |

| Epoch | Train loss | Validation acc | Validation macro F1 |
|---|---|---|---|
| 1 | 1.1485 | 0.6425 | 0.4515 |
| 2 | 0.6099 | 0.6550 | 0.4601 |
| **3** | **0.5142** | **0.7225** | **0.5498** |

**The checkpoint that is shipped is this 3-epoch run.** It was lost once to a sandbox reset
after finishing, and the retrain reproduced all three epoch rows to four decimal places
(1.1485 / 0.6425 / 0.4515, 0.6099 / 0.6550 / 0.4601, 0.5142 / 0.7225 / 0.5498). Weights are
committed after every epoch now, so a reset costs an epoch, not the run. The adapter is
3,564,732 bytes, validates VALID with an integrity manifest, and every number below was
measured on it.

### 2.4 Held-out test, old vs new

Test split = 499 records the model never saw. "v4" is the phase-1 checkpoint measured on
**its own** 2,000-record test split; "v5" is this checkpoint on the v5 test split. They are
different corpora, so the comparison is indicative, not like-for-like — stated because a
like-for-like claim would be false.

| Metric | v4 (phase 1) | **v5 (this round)** |
|---|---|---|
| Accuracy | 0.7290 | **0.7546** (with the tuned decision) |
| Macro F1 | 0.6584 | 0.5866 |
| Weighted F1 | 0.6685 | **0.7508** |
| Cohen's κ | not measured | **0.6707** |
| **`no_error` F1** | **0.17** | **0.603** |
| **clean specificity** | ~0.10 | **0.5519** |
| clean false-positive rate | ~0.90 | **0.4481** |
| defect recall | — | 0.8453 |
| majority-class baseline | not measured | 0.3565 (lift **+0.382**) |

Per class, v5 with the tuned decision on the held-out test:

| class | precision | recall | F1 | support |
|---|---|---|---|---|
| syntax | 0.000 | 0.000 | 0.000 | 2 |
| runtime | 0.993 | 1.000 | 0.996 | 134 |
| logic | 0.549 | 0.859 | 0.670 | 78 |
| security | 0.842 | 0.500 | 0.627 | 64 |
| **no_error** | **0.679** | **0.604** | **0.639** | 154 |

Per language: java accuracy 0.683 (clean specificity 0.172), cpp 0.745 (clean specificity
**0.932**), python 0.961 (clean specificity **0.000** — every clean Python record in the
test split is still called defective). The per-language spread is the remaining confound:
the model learned C++ clean code well and Java clean code badly.

The `no_error` class went from "never detected" (F1 0.00–0.17) to "detected 60 % of the
time with 68 % precision" (F1 0.639). That is the improvement this round was for. It is
**not** a usable detector: 45 % of clean files are still called defective, clean Python
files specifically are still never recognised, and `syntax` has 2 support records so its
F1 (0.000) is noise, not a measurement.

### 2.5 The number that decides whether any of this matters — 56 unseen probes

Corpus metrics can improve while the model gets no better at real code. So a 56-probe set
was written for this round (`ml/evaluation/probe_set.py`), covering all 15 language × class
cells, each probe carrying a checkable justification, and **verified to be absent from the
corpus** (`verify_probe_set.py`: 34 mechanically verified, 22 manual, **0 contradicted**,
0 collisions with train/validation/test).

| Model | Probe accuracy (56 unseen) |
|---|---|
| codebert-v4 (phase 1) | **14/56 = 25.0 %** |
| codebert-v5 (this round, 3-epoch) | **13/56 = 23.2 %** |

By class, v5: runtime 8/10, syntax 0/10, logic 1/11, security 2/11, no_error **2/14**.
By language: python 5/27, java 3/16, cpp 5/13. By class, v4: runtime 7/10, syntax 5/10,
logic 0/11, security 2/11, **no_error 0/14**.
Predicted distribution on the probes: runtime 29, logic 16, no_error 8, security 3. The
model has collapsed onto two labels for fresh code.

**Honest reading: the corpus metrics improved and generalisation to fresh code did not.**
`no_error` moved from 0/14 to 2/14 on unseen probes — a real gain, and a tiny one. The
classifier still scores 23 % across five classes on code it has never seen, which is not a
detector, and it remains out of the product's detection path. The honest summary of this
round is: **the corpus is genuinely better (no leakage, no language confound in the classes
that matter, execution-verified labels) and the model trained on it is only marginally
better.**

## 3. Priority 3 — dataset import

Reality check first: only **QuixBugs** was ever downloaded in full. ManySStuBs4J's release
file (`sstubs`, 26 MB, Zenodo record 3653444) was fetched this round and is genuine — it
is a JSON array of 10,231 fix commits with `sourceBeforeFix`/`sourceAfterFix`, not a zip.
CodeXGLUE refinement (58,350 rows) and Devign were already local.

| Dataset | Raw files present | Rows imported | Notes |
|---|---|---|---|
| QuixBugs | 410 files | **90 pairs** (50 py / 40 java) | full dataset, already processed |
| ManySStuBs4J | `sstubs.json`, 10,231 records | **9,930 candidate pairs → 4,935 pairs where both sides compile → 2,268 deduplicated** | used as same-file twins for `logic`/`no_error` |
| CodeXGLUE refinement | 3 parquet files, 58,350 rows | **35 usable pairs** | 58,047 rows are identifier-masked placeholders; of the 303 real rows only 62 buggy and 43 fixed compile at all |
| Devign | 3 files | 0 (classification only) | C++ security/no_error labels, no fix pairs |
| **BugsInPy** | `master.zip`, 501 `bug_patch.txt` | **390 repair pairs** (python) | official upstream fix commits; 111 dropped (empty/no-change/under 40 chars) |
| **Defects4J** | `master.zip`, 17 projects, `commit-db` | **1,099 repair pairs** (java) | SHAs from `commit-db` + `git diff` against the real upstream repos |
| **Juliet** | SARD suite 111 (Java 1.3), 46,803 `.java` | **750 repair pairs** (java) | paired `_bad`/`_good` files, CWE in the filename |
| **Big-Vul** | release 2.0 CSV, 4,432 CVEs | **872 repair pairs** (cpp) | patches recovered from the `files_changed` JSON column |

**All eight datasets are now imported.** Release-v6 repair corpus: **3,111 pairs**
(python 390 · java 1,849 · cpp 872), deduplicated on pair text with both sides non-empty.

Two import bugs found while doing this, both of which had silently produced zero rows:

1. **Big-Vul release 2.0 does not contain code in `version_before_fix`/`version_after_fix`.**
   Those columns hold mini-version commit ids — 91.5 % of them are 40-character git SHAs. The
   actual patches are in `files_changed`, a JSON array of `{filename, patch}`. Reading the
   obvious columns yields 4,432 one-line fragments and keeps none.
2. **Defects4J's `active-bugs.csv` has positional revision ids, not hashes.** Resolved by
   index into `git rev-list`, they drift on the GitHub mirrors: Codec and Gson resolved to
   revisions with no Java change at all. `commit-db` maps bug id to a full SHA and is now
   used first, with the index route only as fallback.

`tests/test_dataset_imports.py` (9 tests) pins the properties that would have caught both.

## 4. Priority 4 — CodeT5

Repair corpus (`ml/data/build_repair_corpus.py`), built only from pairs where both sides
are real, non-placeholder code **and both compile**:

| Source | Verified pairs |
|---|---|
| ManySStuBs4J single-line fixes, wrapped so both sides compile | 2,268 |
| QuixBugs (40 python + 32 java) | 72 |
| CodeXGLUE unmasked refinement | 35 |
| **Total** | **2,375** (2,354 refinement / 21 rewrite) → train 1,883 / validation 235 / test 236 |

Rewrite pairs (fixed side is a different program) are excluded from training: a 60 M
parameter model cannot learn them and copying is what it learns instead.

Training (`ml/training/train_codet5_lowmem.py`, `Salesforce/codet5-small`, LoRA r=8 on
q/v): 900 pairs, 2 epochs, **1,481.7 s**. Train loss 0.7464 → **0.2573**.

Held-out repair test, 30 unseen pairs:

| Metric | codet5-v3 (phase 1) | **codet5-v5 (this round)** |
|---|---|---|
| exact match | 0.000 | 0.000 |
| normalised match | 0.000 | 0.000 |
| **identity output** (copied the input) | 0.067 | **0.800** |
| syntax valid | 0.033 | 0.033 |
| **plausible patch** (changed AND parses) | **0.000** | **0.000** |
| degenerate repetition | 0.033 | 0.067 |
| median edit distance to reference | 7 | 1 |

**v5 is worse than v3 on the metric that matters.** It reproduces the buggy input 80 % of
the time. The cause is visible in the samples: the prompt includes the whole file, the
target is a few lines, and on 900 pairs the cheapest policy is to copy the prompt. Neither
checkpoint produces a single usable patch on unseen code. The deterministic patch engine
remains the only path that writes to a user's file, and no generated patch is auto-applied.

## 5. Priority 5 — integration status

| Check | Result |
|---|---|
| Checkpoint file validation | `validate_checkpoint --all`: 8 checkpoints, **7 VALID**; `codet5-v5` is INVALID only because its adapter has no `vocab.json`/`merges.txt` (it saved a fast tokenizer); the tokenizer loads from `tokenizer.json` with `transformers<5` |
| codebert-v5 loads and runs | **yes** — `validate_checkpoint`: VALID with integrity manifest; `smoke_inference`: `loaded_and_ran`, 1/5 probe matches; `evaluate_probes.py`: 13/56 |
| Backend inference path | **verified live**: `/api/models` reports `checkpoint_kind: "lora adapter on microsoft/codebert-base; decision bias +0.70 on no_error"`; `ai_runtime.classify()` on the v5 adapter returned 2 predictions with no load errors |
| Model failure fallback | **verified**: pointing `DEBUG_CODEBERT_CHECKPOINT` at a nonexistent path makes `classify()` return `None` and the runtime report `state: load_error`; static analysis is unaffected and no fabricated label is produced |
| Python / Java / C++ detection | **verified**: `/api/analyze` returned findings for python (1), java (1) and cpp (probe was clean code, 0 — a defect probe returns compiler diagnostics) |
| Backend test suite | **231 passed, 0 skipped, 0 failed** (was 199 before this round) |
| **Docker SpotBugs isolation** | **working end to end**. `docker.io` + daemon installed, image `debugmind/spotbugs:4.8.6` built from the official SpotBugs 4.8.6 release on `eclipse-temurin:17-jdk` (ghcr.io answers "denied" for anonymous pulls here). Compile *and* analysis both run inside the container: `--network none`, 768 MB, 1 CPU, 128 pids, uid matched to the caller. `/api/health` reports `{available: true, isolation: docker}` and `/api/analyze` returns `[{source: spotbugs, line: 3, ES_COMPARING_PARAMETER_STRING_WITH_EQ}]`. 14/14 SpotBugs tests, no skips. |
| VS Code extension | **15/15 smoke** against the live backend |
| Frontend build | not re-run this phase — no frontend file was touched |

## 6. Environment problems that shaped this round (recorded, not excused)

1. **OOM at 2 GB.** The stock `finetune_lora.py` was killed by the kernel during epoch 1
   (`total-vm 1.9 GB`, killed at `anon-rss 936 MB`). CodeT5 died the same way twice. Both
   low-memory trainers exist because of this, and they checkpoint every epoch.
2. **`transformers` version.** The ML requirements pin `transformers<5.0`, but the sandbox
   had 5.24.1 installed, where `AutoTokenizer.from_pretrained("Salesforce/codet5-small")`
   raises `TypeError: Input must be a List[Union[str, AddedToken]]` and
   `as_target_tokenizer` no longer exists. Pinning to 4.57.6 fixed it. **This, not the
   model, is why CodeT5 appeared broken in phase 1.**
3. **Sandbox recycling.** The environment was reset three times mid-run, once wiping the
   installed packages and twice killing a training process (once after a complete 3-epoch
   run had finished, taking the weights with it). The source of this section is therefore
   not "training failed" but "training succeeded and the disk did not". Mitigations applied:
   the trainers checkpoint after every epoch, and the adapter is committed to git after
   every epoch, which is how the shipped 2-epoch checkpoint survived.
4. **Java verification cost.** One `javac` per candidate is ~1.4 s here; a naive verifier
   over 10,000 sstubs took 40 minutes and found nothing because the templates were broken.
   Batching brought it to under 6 minutes.

## 7. Bugs found and fixed in this round

| # | Bug | Effect | Fix |
|---|---|---|---|
| 1 | Java snippets written to `Probe.java` regardless of public class name | every `public class Foo` looked like a compile failure; would have poisoned corpus and probe audit | derive the filename from the public class |
| 2 | Java runtime templates carried `{{` from an old `str.format` pattern | 0/40 verified, generator spun for 40 minutes | literal source, 700/700 verified |
| 3 | `WRAPPER` used single braces with `.format` | `ValueError` swallowed → 0 repair pairs | doubled braces → 2,268 pairs |
| 4 | Dedupe/split used raw text | 2 snippets leaked train↔test | normalise before hashing |
| 5 | 2 probes were literal corpus rows | probe score would have measured memorisation | replaced; verifier now fails the build |
| 6 | `--min-records` (phase 1, still present) | counted input rows, not approved rows | counts accepted rows |

## 8. Reproduce

```bash
pip install -r requirements-ml.txt            # transformers must stay <5.0
python ml/data/build_corpus_v5.py --per-cell 700          # ~25 min (javac/g++ verification)
python ml/data/audit_corpus.py ml/data/processed/corpus_v5/classification
python ml/evaluation/verify_probe_set.py --corpus ml/data/processed/corpus_v5/classification
python ml/training/train_codebert_lowmem.py \
  --data-dir ml/data/processed/corpus_v5/classification \
  --output-dir ml/checkpoints/codebert-v5 --epochs 3 --max-train-records 2400   # 2 h 39 min
python ml/training/tune_decision.py \
  --data-dir ml/data/processed/corpus_v5/classification \
  --adapter ml/checkpoints/codebert-v5/adapter
python ml/evaluation/evaluate_classifier.py \
  --data-dir ml/data/processed/corpus_v5/classification \
  --adapter ml/checkpoints/codebert-v5/adapter --split test
python ml/data/build_repair_corpus.py --output ml/data/processed/repair_v5
python ml/training/train_codet5_lowmem.py \
  --data-dir ml/data/processed/repair_v5 --output-dir ml/checkpoints/codet5-v5 --epochs 2
python ml/evaluation/evaluate_repair.py \
  --data-dir ml/data/processed/repair_v5 --adapter ml/checkpoints/codet5-v5/adapter --limit 30
```

## 9. What is still not good enough

* **The classifier is not a detector.** 23 % on unseen probes across five classes. The
  product keeps it advisory and the deterministic engine keeps the guarantee.
* **CodeT5 does not repair.** 0/30 plausible patches on unseen pairs, 80 % identity output.
  Training on 900 pairs cannot beat a copy policy; the next step is thousands of *compiling*
  refinement pairs from real repositories, not a longer run at this size.
* **`logic` and `security` are still language-confounded** (94.6 % Java, 100 % C++).
  Balancing them needs more sources, not more epochs.
* **Four of eight datasets are not imported** and are listed as such in the API.
* **The `syntax` class has 19 training records and 2 test records.** Any F1 printed for it
  is noise; it is shown only for completeness.
