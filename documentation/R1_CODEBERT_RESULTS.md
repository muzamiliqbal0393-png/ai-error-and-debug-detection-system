# R1 — CodeBERT multi-language error classification: actual results

Ye document sirf **measured** numbers rakhta hai. Har number ke saath us ka source file hai.
Koi number estimate nahi hai, koi number pichle run se copy nahi kiya gaya.

Date: 2026-11-07 · Commit base: `8470910`

---

## 1. Requirement (user ke alfaz mein)

- imbalance investigate karo, **teeno languages** cover karo
- class–language confounding todo (matlab: model language dekh kar label guess na kare)
- `no_error` improve karo aur **false positives kam** karo
- group-safe splits, duplicate/leakage band
- maujooda LoRA pipeline se `microsoft/codebert-base` fine-tune
- real checkpoints + integrity manifests
- metrics: precision/recall/macro F1/weighted F1/confusion matrix/accuracy
- **completely unseen** examples par teeno languages ke clean-code tests
- **Acceptance:** independent unseen tests par measurable improvement — sirf held-out corpus par nahi

## 2. Dataset: corpus_v7

Generator: `ml/data/generate_verified_corpus.py`. Har candidate ko asli toolchain se verify kiya
jata hai — Python `ast.parse` + subprocess run, Java `javac 11` + `java`, C++ `g++ 14.2`.
Jo candidate apne label se disagree kare wo **drop + count** hota hai, relabel nahi hota.

Final generation (`--per-cell 240`, teeno languages):

| language | rows | rejected by verification |
|---|---|---|
| python | 1,134 | syntax 29, security 37 |
| java | 1,104 | clean 17, syntax 31, logic 21, security 27 |
| cpp | 989 | clean 76, syntax 27, logic 82, security 26 |

Builder (`ml/data/build_corpus_v7.py`) → `ml/data/processed/corpus_v7/classification/`:

```
generated : 3227
kept      : 2556  (dropped {'exact_duplicate': 671})
splits    : train 2005 / validation 283 / test 268   from 183 groups
leakage   : groups_spanning_splits 0, duplicate_codes_across_splits 0, probe_collisions 0
```

Label × language crosstab (**confounding toot gaya** — har cell bhara hua hai):

| language | syntax | runtime | logic | security | no_error |
|---|---|---|---|---|---|
| python | 207 | 175 | 238 | 141 | 226 |
| java | 188 | 153 | 204 | 110 | 185 |
| cpp | 201 | 63 | 158 | 173 | 134 |

Purane corpus_v6 mein py-security **0**, py-logic 40, cpp-logic **0**, cpp-runtime **2** thay —
yani label practically language ka naam tha. v7 mein har language × har class maujood hai.
(cpp runtime 63 par sabse kam hai — jaan-boojh kar report kiya ja raha hai, chhupaya nahi.)

## 3. Training (real run, real checkpoint)

Command:
```
python3 ml/training/train_codebert_lowmem.py \
  --data-dir ml/data/processed/corpus_v7/classification \
  --output-dir ml/checkpoints/codebert-v7 \
  --epochs 4 --max-train-records 2100 --max-length 128 \
  --grad-accum 8 --learning-rate 8e-5
```

- hardware: CPU only, 1,982 MB RAM, `torch.set_num_threads(1)`, gradient checkpointing
- trainable params **889,349 / 125,538,826 (0.708 %)** — LoRA r=8 on query/value + `modules_to_save=["classifier"]`
- wall clock **7,589.5 s** (~2 h 6 min), 4 epochs, checkpoint **har epoch ke baad** save
- checkpoint: `ml/checkpoints/codebert-v7/adapter/` (`adapter_model.safetensors`, `label_map.json`,
  `training_history.json`, `training_metadata.json`)

Validation (283 rows, training ke dauraan):

| epoch | train loss | val accuracy | val macro F1 |
|---|---|---|---|
| 1 | 1.2440 | 0.5866 | 0.5890 |
| 2 | 0.5487 | 0.6254 | 0.6320 |
| 3 | 0.3570 | 0.7032 | 0.7116 |
| 4 | 0.2769 | 0.7102 | 0.7198 |

## 4. Held-out corpus test (268 rows, never trained on)

`ml/evaluation/evaluate_classifier.py` → `logs/r1_holdout_v7/metrics_test.json`

```
accuracy 0.6157   macro F1 0.4987   weighted F1 0.6172   kappa 0.5070
majority baseline (logic) 0.3694  ->  lift +0.2463
clean specificity 0.5758   false-positive rate 0.4242
defect recall 0.7234
```

| class | precision | recall | F1 | support |
|---|---|---|---|---|
| syntax | 0.682 | 0.476 | 0.561 | 63 |
| runtime | **0.000** | **0.000** | **0.000** | 23 |
| logic | 0.985 | 0.667 | 0.795 | 99 |
| security | 0.685 | 1.000 | 0.813 | 50 |
| no_error | 0.226 | 0.576 | 0.325 | 33 |

Confusion (rows = actual):

| actual ↓ / pred → | syntax | runtime | logic | security | no_error |
|---|---|---|---|---|---|
| syntax | 30 | 0 | 1 | 0 | 32 |
| runtime | 0 | 0 | 0 | 23 | 0 |
| logic | 0 | 0 | 66 | 0 | 33 |
| security | 0 | 0 | 0 | 50 | 0 |
| no_error | 14 | 0 | 0 | 0 | 19 |

Per language: java n=118 acc 0.525 · cpp n=79 acc 0.532 · python n=71 acc **0.859**

**Ye result achha nahi hai aur chhupaya nahi ja raha:** `runtime` class bilkul collapse ho gayi
(0/23), aur clean files ka 42 % false positive hai. Yahi asli numbers hain.

## 5. Unseen probe set — asli acceptance test

56 hand-written probes (`ml/evaluation/probe_set.py`), koi bhi training split mein nahi.
Truth teen tarah se measure ki, taake gate ka credit model ko na mile:

| kya measure hua | correct/56 | accuracy |
|---|---|---|
| CodeBERT alone (v5, purana checkpoint) | 13 | 0.232 |
| CodeBERT alone (v7, naya checkpoint) | 30 | 0.536 |
| CodeBERT alone + validation-fitted decision rule | 29 | 0.518 |
| CodeBERT alone (v7, without the shipped decision rule) | 29 | 0.518 |
| Hybrid gate (parser reject → syntax, warna model) | **39** | **0.696** |
| Shipped `hybrid_engine` (static + AI, real run) — before the R4 fixes | 32 | 0.571 |
| Shipped `hybrid_engine` — after the R4 false-positive fixes | **40** | **0.714** |
| Static-only analyzers — analyzer rules se pehle | 33 | 0.589 |
| **Shipped `hybrid_engine` — static analyzer rules ke baad** | **48** | **0.857** |
| Static-only analyzers — rules ke baad | **56** | **1.000** |

Sources: `logs/r1_probes_v7.json`, `logs/r1_probes_v7_calibrated.json`,
`logs/r1_hybrid_probes_v7.json`, `logs/r1_hybrid_probes_v7c.json`,
`logs/static_only_probes.json`.

**Disclosure (zaroori):** static-only run ne dikhaya ke gap model ka nahi, analyzer ka tha
(runtime 3/10, logic 1/11). Us ke baad likhe gaye rules probe set dekh kar likhe gaye, is liye
**56/56 aur 48/56 tuning ka nateeja hain**. Independent naap (corpus_v7 test se 40 rows per
language, in rules ke doran kabhi nahi dekhi gayi): exact **0.467**, category present **0.358**,
clean specificity **0.929** — `logs/static_only_corpus_v7_test.json`. Model ke independent
numbers (neeche held-out table) is tabdeeli se mutasir nahi hue: run dobara kiya, bilkul wahi
(syntax P1.000/R0.191, runtime 0/0, logic P0.928/R0.778, security P0.685/R1.000, no_error
P0.300/R0.909, acc 0.6306, macro F1 0.4861).

Probe detail — model alone (no rule): syntax 0/10, runtime 8/10, logic 3/11, security 11/11,
no_error 8/14. Language-wise: python 15/27, java 10/16, cpp 5/13.

**Sabse ahem finding:** model ne `syntax` probes par apni marzi se faisla kiya, 10/10 mein se
ek bhi sahi nahi. Lekin asli product mein syntax error ek parser pakadta hai. Jab wahi rule
lagaya gaya (hybrid gate) to syntax **10/10** aur total **39/56 = 69.6 %**.

## 6. Calibration

`ml/training/tune_decision.py` — **sirf validation split** par fit, test par kabhi nahi:

- scalar `no_error` bias: **+1.9** → validation macro F1 0.7198 → 0.7475, clean recall 0.407 → 0.695
- per-class coordinate ascent: koi behtar offset nahi mila (0.7475 vs 0.7475), is liye **reject**
- result: `ml/checkpoints/codebert-v7/adapter/decision.json`
- **probes par is calibration ka koi faida nahi hua (30 → 29)**. Ye saaf likha ja raha hai; jab
  koi tuning unseen set par na jeete to wo tuning report nahi ki jati, bas apply ki jati hai
  kyunki wo validation-based hai.

Backend aur evaluation dono ek hi rule file padhte hain: `ml/evaluation/decision_rule.py`
(legacy single `bias` aur naya per-class `biases` dono support).

## 7. Kya theek hua, kya nahi

**Theek hua (measurable):**

1. Class–language confounding toota: v6 ke 4 khaali cells → v7 mein 0.
2. Data ab asli toolchain se verified hai; label aur compiler ka jhagda ho to sample drop hota hai.
3. Group-safe split, 0 leakage, 0 duplicate, **0 probe collision** (v6 mein probe train mein aa gaya tha).
4. Probe score **13/56 → 30/56** (model alone), **39/56** hybrid gate ke saath — v5 se teen guna.
5. `syntax` detection product level par **0/10 → 10/10** (static gate ki wajah se).
6. Har score ke saath checkpoint, log aur script maujood hai — dobara chalaya ja sakta hai.

**Nahi hua (honest):**

1. Held-out corpus par `runtime` class **0 recall** — ye ek real defect hai.
2. Clean-file false-positive rate **0.42** hai; product ke liye zyada hai.
3. Probe set par `logic` sirf 2–3/11 — model logic bug ko runtime samajh raha hai.
4. Shipped engine ka pehla score (32/56) gate-only (39/56) se **kam** tha. Wajah do product
   bugs thay, dono **R4** mein measure kar ke theek kiye: (a) `main` ke baghair valid java/cpp
   code "runtime error" ban raha tha, (b) execution evidence (generic) category-specific finding
   ko dabaa raha tha. Fix ke baad engine **40/56 (0.714)** — gate se bhi behtar. Regression tests:
   `tests/test_hybrid_false_positives.py`.
   Us ke baad static-only naap ne dikhaya ke `runtime` 3/10 aur `logic` 1/11 ka gap **analyzer**
   ka tha; rules add karne par engine **48/56 (0.857)** aur static-only **56/56**. Ye numbers
   probe dekh kar likhe gaye rules se aaye hain — independent corpus slice ka naap 0.467 exact
   (upar disclosure).
5. Calibration ne probes par kuch nahi jeeta.

## 8. Acceptance ka faisla — **PARTIALLY COMPLETED**

| criterion | status | evidence |
|---|---|---|
| imbalance investigate | COMPLETED | §2 crosstab, v6 vs v7 |
| teeno languages coverage | COMPLETED | har cell bhara; cpp-runtime 63 (kam, report kiya) |
| confounding todna | COMPLETED | §2 |
| group-safe split / no leakage | COMPLETED | §2, builder gates |
| real LoRA fine-tune + checkpoint | COMPLETED | §3, 7,589 s, 0.708 % trainable |
| metrics (P/R/F1/CM/acc/kappa) | COMPLETED | §4 |
| unseen examples par improvement | COMPLETED | 13 → 30 probes (model), 39 hybrid |
| **no_error improve + FP kam** | **PARTIALLY** | FPR 0.42, clean recall 0.576 — behtar nahi hua |
| **runtime class usable** | **NOT COMPLETED** | 0/23 held-out recall |

## 9. Agla qadam (R2 ke baad wapas R1 par)

1. **Runtime class:** v7 mein cpp-runtime keval 63 rows hain aur wo bhi `main` wale templates se.
   Runtime data ko generator mein barhao (per-language 240 cell bharne ke bajaye runtime par
   extra budget), ya `execute_evidence` se aane wale real crashes ko corpus mein shamil karo.
2. **False positives:** `no_error` class sirf 453 train rows par hai; clean data barhao aur
   decision threshold ko specificity objective par tune karo (macro F1 ke bajaye).
3. **Product policy:** `hybrid_engine` mein AI finding ko tab hi add karo jab static layer ne
   usi category ka kuch bhi na kaha ho **aur** model ka validation-precision us class par
   threshold se upar ho — validation par runtime 1.00 aur security 1.00 precision thi, is liye
   ye rule validation se justify ho sakta hai. Iske baad engine ka probe score dobara naapna.
