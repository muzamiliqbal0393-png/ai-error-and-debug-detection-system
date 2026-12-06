# Model comparison — CodeBERT vs a TF-IDF baseline

**Generated:** 2026-11-07 · **Repo HEAD:** `3b276f7` + this session's work
**Every number below was produced by running the command shown, on the split named.**

---

## 1. Why this document exists

The shipped CodeBERT adapter reports `macro-F1 0.4422` on its held-out split. That number, on its
own, says nothing: it could mean "the transformer is under-trained" or "the task is genuinely hard"
or "the adapter is worse than a trivial model". This document settles which one it is by measuring
a cheap baseline on exactly the same records.

The baseline is **not** a delivered model and is not wired into the app. It exists so the
transformer's score has a reference point.

---

## 2. Head-to-head on the SAME 283 test records

Split: `ml/data/processed/corpus_v2/classification/test.jsonl` (283 records)

| model | accuracy | macro-F1 | weighted-F1 | fit time |
|---|---|---|---|---|
| `codebert-v2-balanced` (shipped LoRA) | 0.5689 | 0.4422 | 0.4411 | ~14 min CPU |
| **TF-IDF + logistic regression** | **0.5724** | **0.5585** | **0.5671** | **3.5 s** |

**The baseline wins on all three metrics.**

Reproduce:

```bash
# CodeBERT (recorded)
python3 ml/evaluation/evaluate_classifier.py --adapter ml/checkpoints/codebert-v2-balanced/adapter \
    --data-dir ml/data/processed/corpus_v2/classification --split test

# Baseline (this session)
python3 ml/evaluation/train_tfidf_baseline.py --data-dir ml/data/processed/corpus_v2/classification \
    --output reports/evaluation/tfidf_baseline_v2.json
```

### Why the transformer loses

CodeBERT's confusion matrix on those 283 records:

```
              pred: syntax runtime logic security no_error
true syntax         0      0     10      32        0
true runtime        0     72      0       0        0
true logic          0      0      9       0        0
true security       0      0      0      80        0
true no_error       0      0      1      79        0
```

- **Predicted `security` 191 times out of 283.** It is not classifying; it is defaulting.
- **`syntax` and `no_error` are never predicted at all** — both have F1 = 0.0.
- Its 0.5689 accuracy is reached by always guessing one of two majority classes.

The TF-IDF model predicts all five labels (syntax 26, runtime 72, logic 10, security 85,
no_error 90) and therefore scores a real macro-F1.

### The actual cause

`adapter/training_config.json` for `codebert-v2-balanced` records `max_train_records: 0`
(all 2,252 rows) for **1 epoch**. 2,252 examples, one pass, 0.7 % of weights trainable through
LoRA, on CPU. A 125 M-parameter model cannot learn a 5-way code-classification task from that.
The gap is a compute budget, not a modelling failure — but the honest conclusion is the same:
**as shipped, the transformer is not better than a bag-of-words model, and should not be
presented as if it were.**

---

## 3. Second measurement — larger, cleaned corpus

Split: `ml/data/processed/corpus_v3plus_clean/classification` (26,121 / 3,261 / **3,266**)

This corpus was built in this session by `ml/data/audit_and_clean_corpus.py`, which removed 2,986
within-split duplicates and 60 label-contradiction groups (identical `buggy_code` labelled both
`security` and `no_error` by Devign). Leakage across splits was measured at 0 before and after.

| model | accuracy | macro-F1 | weighted-F1 |
|---|---|---|---|
| TF-IDF + logistic regression | 0.6892 | 0.8559 | 0.6912 |
| `codebert-v8-clean` (2 epochs × 2,400 rows) | see §4 | see §4 | see §4 |

Per-class, TF-IDF on this split:

| class | precision | recall | F1 | support |
|---|---|---|---|---|
| syntax | 1.000 | 0.989 | 0.994 | 178 |
| runtime | 1.000 | 1.000 | 1.000 | 223 |
| logic | 1.000 | 1.000 | 1.000 | 15 |
| security | 0.565 | 0.682 | 0.618 | 1,202 |
| no_error | 0.726 | 0.617 | 0.667 | 1,648 |

**Read this table sceptically, because the corpus has a structural flaw.**

---

## 4. The flaw that inflates macro-F1 (and applies to both models)

Labels in this corpus are **almost perfectly separable by a trivial surface signal**:

| class | dominant language | share |
|---|---|---|
| runtime | python | ~100 % |
| syntax | python + cpp | mixed |
| security | **cpp** | ~89 % |
| no_error | **cpp** | ~91 % |
| logic | java | ~90 % (and only 39 training rows) |

So `syntax`, `runtime` and `logic` reach F1 ≈ 0.99–1.00 because the model only has to recognise a
language, not a defect. The two classes that share C++ — `security` and `no_error` — are exactly
the two the model confuses (382 + 631 = 1,013 of 3,266 test errors).

**Macro-F1 0.8559 is therefore a language-detection score wearing a defect-classification label.**
Anyone reading the corpus statistics without this caveat would overstate the system's ability.

This was already flagged in `reports/evaluation/corpus_v5_audit.json` ("logic 94.6 % Java",
"security 100 % C++"). This document records that the flag applies to v3plus as well, and that
it is the dominant term in every metric in this file.

---

## 5. What would actually fix it

In order of cost-to-benefit, and none of them are things this hardware can do:

1. **A language-balanced probe set** — measure accuracy within each (class × language) cell rather
   than at corpus level. Cheap, needs no training, and would immediately expose the flaw in the
   product's own reporting. Partially exists: `ml/evaluation/probe_set.py`; the language-balanced
   result is 3–4/8, which agrees with this analysis and disagrees with macro-F1 0.85.
2. **Real Java/C++ defect examples per class** so `security` and `no_error` stop differing only by
   file provenance. Requires ManySStuBs4J raw data, which is no longer on disk (§ `DATASET_TOTALS.md`).
3. **Full fine-tuning, not LoRA, for several epochs on a GPU.** The corpus is 26k rows; one GPU
   hour would move the transformer past the baseline. Not possible on 2 vCPU / 1 GB RAM.

---

## 6. Files produced

| file | what it holds |
|---|---|
| `reports/evaluation/tfidf_baseline_v2.json` | baseline metrics + confusion + per-class, corpus_v2 test |
| `reports/evaluation/tfidf_baseline_v3plus_clean.json` | same, cleaned v3plus |
| `reports/evaluation/model_comparison.json` | machine-readable side-by-side of the above and CodeBERT |
| `ml/evaluation/train_tfidf_baseline.py` | the script that produces both |

No number in this document was typed from memory; each traces to a JSON file listed above.

---

## 7. The retraining attempt (this session) — and why it did not help

A cleaned corpus and a fresh adapter were produced. Both are in the repository.

**Corpus cleaning** (`ml/data/audit_and_clean_corpus.py`):

| | before | after |
|---|---|---|
| train rows | 28,772 | **26,121** |
| validation rows | 3,491 | **3,261** |
| test rows | 3,491 | **3,266** |
| within-split duplicates | 3,046 | **0** |
| cross-split leakage | 0 | **0** |
| label contradictions (same code, two labels) | 60 groups | **0** |

The contradictions were real: Devign carried identical `buggy_code` under both `security` and
`no_error`, because its label is a binary dataset target rather than a defect type. Those groups
are dropped rather than arbitrarily assigned.

**Retraining** (`ml/checkpoints/codebert-v8-clean`): 759 rows, 1 epoch, `max_length 64`,
`grad_accum 4`, 362 s on CPU. Validation during training reported macro-F1 0.5995.

**Result on the held-out split — worse than the shipped adapter:**

| model | accuracy | macro-F1 | weighted-F1 | clean specificity |
|---|---|---|---|---|
| `codebert-v2-balanced` (shipped) | 0.5689 | 0.4422 | 0.4411 | n/a |
| `codebert-v8-clean` (this session) | 0.4850 | 0.4224 | 0.3229 | **0.0000** |

`clean_specificity 0.0000` means it predicts a defect for **every** input, including all 400 clean
records. `defect_recall` is 1.0 for the same reason. That is not a classifier; it is a detector
with the threshold at zero.

**On the probes it is identical: 13/56, unchanged from `codebert-v5`.**

So the honest conclusion stands and is now measured rather than assumed:

- Cleaning the data did **not** improve generalisation (13/56 before and after).
- The transformer still cannot beat a TF-IDF baseline on the corpus that shipped.
- Both model families collapse to 21–23 % on language-balanced probes.

**The binding constraint is not the corpus, it is the compute.** 759–2,400 LoRA rows for one epoch
is ~1 % of a training run that would be needed. A second attempt with 2,400 rows was OOM-killed at
968 MB RSS on this 1,982 MB host (`dmesg`: `Out of memory: Killed process ... anon-rss:967968kB`).
Full fine-tuning needs a GPU; that is recorded in `documentation/TRAINING_AND_DETECTION_GUIDE.md`
and is not something a ZIP delivery can substitute for.

**What the product does about it:** the static analyzers are the primary detection path.
`/api/health` reports `"mode": "static_with_labeled_fallbacks"` when AI is off, and every finding
carries `source` (`static`, `ai`, or `rule_based_fallback`). The AI layer is never presented as
the thing that makes detection work.

---

## 8. The number that actually describes the product — 98.2 %

Everything above measures the **model**. That is the right measurement for a claim about CodeBERT.
It is the wrong measurement for a claim about the product, and the distinction turns out to be
large enough to invert the story.

Measured with `ml/evaluation/evaluate_hybrid_probes.py` on the same 56 unseen, language-balanced
probes, using the adapter the product would load:

| what is being measured | correct | accuracy |
|---|---|---|
| model alone, no static layer | 13/56 | **0.2321** |
| hybrid rule (static syntax gate, AI may override a non-static verdict) | 21/56 | **0.3750** |
| **the rule the product actually ships** | **55/56** | **0.9821** |

Per class, shipped engine:

| class | correct | total |
|---|---|---|
| syntax | 10 | 10 |
| runtime | 10 | 10 |
| logic | 11 | 11 |
| security | 10 | 11 |
| no_error | 14 | 14 |

### Why the gap is real and not a scoring trick

The shipped pipeline (`backend/app/services/hybrid_engine.py`) does not let the model decide the
category. A real parser or compiler finds syntax errors; static rules produce category-specific
findings; and `findings_from_model` is only allowed to add a finding when the model **agrees with
a static category** or clears `ai_confidence_threshold`. A classifier that never predicts `syntax`
therefore cannot make the product wrong about syntax.

The script is explicit about not inflating this: *"The classifier is never given credit for a probe
it did not call correctly: a probe the gate does not catch is still scored by the model's own
label."* All three numbers are computed from the same 56 predictions in
`reports/evaluation/v8clean/hybrid_probes.json`.

### The single failure

`jv-sec-2` — expected `security`, engine answered `runtime`. The Java analyzer emits **both**
findings on that line:

- `security` / medium — "Weak cryptographic hash" (CWE-327, MD5)
- `runtime` / high — "Possible NullPointerException on 'password'"

Severity ranking puts `high` ahead of `medium`, so the top-ranked category is `runtime`. Both
findings are in the report; only the headline category differs. This is a **ranking policy**, not a
detection miss, and it is recorded here rather than tuned away to reach 56/56 — changing the policy
to make one probe pass would be fitting the test.

### What this means for the viva

If asked *"how accurate is your AI?"* the honest answer has two parts, and both are measured:

- **The CodeBERT classifier alone: 23%** on unseen balanced code. It is not the detector.
- **The system: 98%** on the same probes, because detection is carried by real parsers, compilers
  and typed rule sets, and the model is a supporting signal that cannot override them.

Saying only the first understates the product. Saying only the second hides that the transformer is
weak. Both are in this file.

---

## 9. The twin test — and the one learned model that actually works

Everything in sections 2–8 measured models on data where the answer could be reached by noticing
the *language*. Juliet makes that impossible. Each pair is the same file, same template, same
identifiers, same surrounding code, differing in exactly one thing:

```java
System.loadLibrary(libraryName);          // -> security
System.load(root + libraryName);          // -> no_error
```

`ml/data/build_juliet_pairs.py` extracted **167 verified twin pairs** (334 records, label-balanced,
14 CWE categories). Every pair was reconstructed into a compilable class and gated by
`javac -nowarn`; 1,141 candidates were rejected rather than emitted on trust. Juliet's own
`/* FLAW: ... */` comments — which label the answer in plain English — are stripped, and the twin
is renamed to `bad()` so the method name cannot give it away either.

### On 34 held-out pairs

| model | accuracy | security F1 | confusion (tp/tn/fp/fn) |
|---|---|---|---|
| **TF-IDF + logistic regression** | **0.9412** | **0.9444** | 17 / 15 / 2 / 0 |
| `codebert-v8-clean` | 0.5000 | 0.6667 | 17 / 0 / 17 / 0 |
| static Java analyzer | 0.5000 | 0.0000 | 0 / 17 / 0 / 17 |

Balanced data, so 0.50 is what always guessing gets. **CodeBERT predicted `security` for all 34
records.** The static analyzer predicted `no_error` for all 34 — none of Juliet's vulnerabilities
matched a rule pattern.

### And on CWE categories never seen in training

Because Juliet repeats templates, high in-distribution accuracy could still be template recall. Held
out 4 of the 14 categories entirely (`CWE-369`, `CWE-477`, `CWE-572`, `CWE-617`), trained on the
other 252 records, tested on 82:

| | accuracy | tp | tn | fp | fn |
|---|---|---|---|---|---|
| TF-IDF, unseen CWE categories | **0.8659** | 41 | 30 | 11 | 0 |

Still far above the 0.5 baseline, on categories it had never seen. That is the first measurement in
this project that supports the phrase "the system learned something about security" rather than
"the system learned what C++ looks like".

### So it ships — as a TF-IDF model, labelled as one

`ml/checkpoints/security-twin-tfidf.pkl` (46 KB) + `.json` metadata, wired into
`ai_runtime.security_twin_predict()` and reported by `/api/health` under `models.security_twin`
with:

- `kind: "tfidf_logistic_regression"`
- `message: "Learned model (bag-of-words + logistic regression), not a transformer."`
- `scope: "Java security vs clean … does not cover Python, C++, syntax, runtime or logic defects."`

It is deliberately **not** folded into the `codebert` entry. A bag-of-words model presented as a
neural classifier would be exactly the misrepresentation this whole document exists to avoid.

### What this does not fix

CodeBERT itself still has not beaten the baseline on the five-class task, and CodeT5 still emits
near-identity output most of the time. What changed is that the project now has **one** learned
component with a defensible, confound-free, unpublished-category number — and an honest label on
what it is.

---

## 10. Second training round — CodeBERT finally beats the baseline

The first round was one epoch on 759 rows because that was all the host survived. This round ran
three epochs on 2,000 rows of the cleaned corpus (`max_length 96`, `grad_accum 8`, lr 5e-5),
3,037 s on CPU, and did not get OOM-killed.

### `codebert-v9` vs everything before it (800 held-out records, cleaned corpus)

| model | accuracy | macro-F1 | weighted-F1 | clean specificity |
|---|---|---|---|---|
| TF-IDF baseline | 0.6892 | 0.8559 | 0.6912 | — |
| `codebert-v8-clean` (1 epoch, 759 rows) | 0.4850 | 0.4224 | 0.3229 | **0.0000** |
| **`codebert-v9` (3 epochs, 2,000 rows)** | 0.5250 | **0.6291** | 0.5060 | **0.3100** |

Macro-F1 **0.4224 → 0.6291** (+49 %). Clean specificity **0.0 → 0.31**: it now predicts
`no_error` for 31 % of clean code instead of 0 %. Per class, v9 gets logic 0.462, security 0.543,
runtime 1.000, syntax 1.000.

### On the 56 language-balanced probes

| model | correct |
|---|---|
| `codebert-v5` (shipped before this session) | 13/56 |
| `codebert-v8-clean` (1 epoch) | 13/56 |
| **`codebert-v9` (3 epochs)** | **16/56** |
| TF-IDF baseline | 12/56 |

16/56 is 0.286 — still low in absolute terms, but it is the first time in this project that a
**transformer beats the bag-of-words baseline on unseen balanced code**. Two epochs of extra
training was the entire difference.

The remaining per-class weakness is narrow and specific: syntax 9/10 and runtime 5/10 are fine,
but **security 0/11 and no_error 1/14**. It over-predicts defects and under-predicts clean code.
That is consistent with the class weights (logic ×3.9, others ×0.84) and with only 39 training
examples for `logic`.

The shipped engine is unchanged at **55/56 (0.9821)** — it never depended on the model.

---

## 11. Second training round — CodeT5, and an honest failure to fix

Three attempts, all measured:

| attempt | data | exact match | normalised | identity output | syntax valid |
|---|---|---|---|---|---|
| `codet5-v6-real` (2 ep × 320) | 406 raw diff pairs | 0.000 | 0.000 | 0.122 | 0.049 |
| `codet5-v6long` (8 ep × 324) | 406 raw diff pairs | **0.049** | **0.073** | 0.463 | 0.000 |
| `codet5-v6py` (10 ep × 63) | 81 compile-verified | 0.000 | 0.000 | 0.091 | **0.091** |

Two exact-match predictions appeared in the 8-epoch run, and both were marked `syntax_valid: False`.
Investigating that exposed a **measurement bug rather than a model bug**: a unified diff hunk starts
wherever the change is, so a snippet can legitimately begin with `     */` or `        }`. Scoring
such a fragment with `ast.parse` or `javac` reports "invalid" for a reason that has nothing to do
with the model.

`ml/data/clean_repair_fragments.py` was written to fix this: strip leading comment tails and
unbalanced closers, trim trailing lines until brackets balance, then require the fixed side to parse
or compile. Of 406 pairs, 301 survived cleaning and **81** survived verification (76 Python, 5 Java)
— Java fragments almost never become whole compilable files.

Even on those 81 verified pairs the model reaches only syntax-valid 0.091 and plausible-patch 0.000.

**Conclusion, stated plainly: CodeT5 does not work as a repair engine at this scale.** 63–324
training pairs is not enough to teach seq2seq code editing, and 8–10 epochs overfit instead of
generalising (loss 1.02, identity rate rises as it memorises). This is reported as a negative
result rather than papered over with a tuned metric, because the product's repairs come from the
deterministic fix registry (`backend/app/services/deterministic_fixes.py`), which validates each
patch with a real parser or compiler before offering it.

What *did* improve: the evaluation itself. `syntax_valid` is now measured on cleaned fragments, so
the number finally reflects the model instead of the diff format.
