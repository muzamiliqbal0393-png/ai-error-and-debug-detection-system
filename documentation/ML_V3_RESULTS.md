# Corpus v3 / v3+ and the v3+ classifier — measured, not claimed

This file records what was built, what the numbers were, and **what went wrong**. The
negative result is kept because it is the honest result.

## 1. Data: v2 → v3 → v3+

| Version | Records | Notes |
|---|---|---|
| corpus v2 | 2,920 | caps in the builder (`--max-devign 4000`, per-class caps) threw away most raw data |
| corpus v3 | **95,279** | full raw data used |
| corpus v3+ | **102,779** | v3 + 7,500 synthesised, parser/execution-verified records, class-balanced |

### Where v3's data comes from

| Source | Raw rows available | Used in v3 | Why the rest is dropped |
|---|---|---|---|
| ManySStuBs4J `sstubs` + `sstubsLarge` | 74,154 | **67,025** | remainder fails the javac *parse* check |
| Devign (C, vulnerable/safe) | 27,304 | 27,304 | all used (real dataset labels) |
| CodeXGLUE code-refinement | 58,311 | **0** | 98.9 % of rows are identifier-masked placeholders (`METHOD_1`, `TYPE_1`); only 656 are real code, and of those a full `javac` compile accepts 3/64 — they are test scaffolding, not bug/fix pairs |
| QuixBugs | 90 | 90 | all used |
| C++ syntax pairs | — | 69 | curated donors, each verified twice (original compiles, mutation does not) |
| Python syntax pairs | — | 31 | same double verification with `ast.parse` |
| Python runtime labels | — | 800 | snippet executed; label = the exception actually raised |

**Key correction made during this work.** An earlier build claimed "compiler-verified C++
syntax errors" by mutating Devign functions. That claim was false: Devign functions reference
ffmpeg/QEMU project headers and **none of them compile standalone** (0/25 measured), so a
mutation that "does not compile" proves nothing. The generator was replaced with self-contained
donor programs where the original is compiled first.

### Class balance after v3+

```
syntax   1600     runtime   2300     logic   68575
security 13951    no_error  16353
```

v3 alone was 70 % Java logic and only 85 syntax rows, which forced class weights of
`security x182, logic x24.8, syntax x1.3` in training. v3+ brings every class to a workable range.

## 2. Training (CodeBERT + LoRA, CPU, 2 vCPU)

| Run | Data | Train records | Validation acc | F1 macro |
|---|---|---|---|---|
| v2-balanced (previous) | corpus v2 | 360 | 0.333 | 0.389 |
| **v3+ (this run)** | corpus v3+ | 2,000 (400/class) | **0.795** | **0.631** |

Training time 1,516 s. Config: `batch 1 × grad-accum 8`, `lr 3e-5`, `max_length 96`, LoRA r=4,
741,893 trainable parameters (0.59 % of the model).

## 3. Held-out test: the number that matters

`ml/evaluation/evaluate_v2.py` on the untouched test split, 1,500 records:

```
accuracy          0.8113
F1 macro          0.5984
precision macro   0.5079
recall macro      0.7941
```

Per class:

| class | precision | recall | F1 | support |
|---|---|---|---|---|
| logic | 0.996 | 0.981 | 0.988 | 997 |
| runtime | 0.711 | 1.000 | 0.831 | 32 |
| security | 0.442 | 0.990 | 0.611 | 193 |
| syntax | 0.390 | 1.000 | 0.561 | 16 |
| **no_error** | **0.000** | **0.000** | **0.000** | **262** |

### What this actually means — the model is not usable as a detector

81 % accuracy looks like an improvement and is **not**. Breaking the same predictions down by
dataset exposes the shortcut:

| dataset | language | accuracy | n |
|---|---|---|---|
| ManySStuBs4J | java | 98.1 % | 997 |
| Devign | cpp | 44.5 % | 429 |
| DebugMind runtime probe | python | 100 % | 32 |
| DebugMind syntax synthesis | python | 100 % | 16 |
| **DebugMind clean** | **python** | **0.0 %** | **26** |

The confusion matrix makes it unambiguous: **all 262 clean files were predicted as defective**
(24 → syntax, 5 → runtime, 3 → logic, 230 → security). The model learned
"Java snippet ⇒ logic" and "C function ⇒ security or not", i.e. the corpus's label distribution,
not the defect. A detector with 0 % specificity is worse than no detector, because it flags
everything.

## 4. Second attempt: corpus v4 (clean Java twins) — partial recovery

v3+ had **no clean Java examples at all**, so "Java ⇒ logic" was the cheapest thing to learn.
v4 adds 20,000 clean examples built from the *fixed side* of the verified Java pairs: same
project, same language, same style, defect removed. Corpus grows to **122,779 records**
(`no_error` 36,353).

| Run | clean-class F1 | clean recall | overall acc | macro F1 |
|---|---|---|---|---|
| v3+ | 0.00 | 0.00 | 0.811 (hollow) | 0.598 |
| **v4** | **0.17** | **0.10** | 0.729 (honest) | **0.658** |

v4 confusion matrix (rows = actual, cols = predicted):

```
syntax    [ 28   1   0   2   0]
runtime   [  0  31   0   0   0]
logic     [  0   1 1179   4  48]
security  [  0   0   0 165   8]
no_error  [ 26   0 254 198  55]
```

The clean class now gets *some* mass (55 correct out of 533) but 452 clean files are still called
defective — precision 0.50, recall 0.10. By dataset: Java buggy pairs 95.8 %, Java fixed twins
9.2 %, synthetic clean 7.1 %, Devign C 48.5 %. Overall accuracy *fell* from 0.811 to 0.729, and
that fall is the honest direction: the model can no longer win by declaring everything defective.

## 5. Decision

* The classifier is **not** wired into the product as a detection path. `ai_classification`
  stays advisory and the UI keeps saying so.
* The product's detection and fix guarantees rest on the deterministic path, which is measured
  separately: 84 findings on the multi-error suite, 0 false positives on 600 clean control
  lines, and 56/66 findings with a **compiler-verified** patch
  (`documentation/PATCH_ENGINE_2.0.md`).
* The ML components are reported at their real, degraded numbers in
  `reports/evaluation/v3plus/codebert_metrics.json`.

## 6. What would fix the classifier (next, not done)

1. **Label by defect, not by dataset.** Take ManySStuBs4J pairs *and* their unchanged twin as
   the `logic` vs `no_error` contrast, so the only signal is the edit.
2. **Balanced, cross-language classes.** Devign only supplies cpp security/no_error; add C++ and
   Java defect sources so language cannot predict the label.
3. **Threshold for "no defect".** Train with an explicit clean class at 40 %+ of the data and
   tune the decision threshold on specificity, not accuracy.
4. **Evaluate by per-class F1 and false-positive rate**, never by accuracy alone — the 81 % here
   is exactly the trap that metric sets.

## Reproduce

```bash
python ml/data/build_corpus_v3.py --runtime 800          # ~12 min, writes corpus_v3
python ml/data/synthesise_v3plus.py --per-class 1500     # writes corpus_v3plus
OMP_NUM_THREADS=1 python ml/training/finetune_lora.py --model-type codebert \
  --data-dir ml/data/processed/corpus_v3plus/classification \
  --output-dir ml/checkpoints/codebert-v3plus --epochs 1 --batch-size 1 --grad-accum 8 \
  --learning-rate 3e-5 --max-length 96 --lora-r 4 \
  --max-train-records 2000 --max-eval-records 200 --balance-classes   # ~25 min on 2 vCPU
OMP_NUM_THREADS=1 python ml/evaluation/evaluate_v2.py \
  --data-dir ml/data/processed/corpus_v3plus/classification \
  --adapter ml/checkpoints/codebert-v3plus/adapter \
  --output-dir reports/evaluation/v3plus --limit 1500
```
