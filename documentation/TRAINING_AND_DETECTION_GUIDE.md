# DebugMind AI — Training aur Detection Guide

Ye document do sawalon ka jawab deta hai:

1. **Models kaise train kiye** — kaun sa model, kaun sa code, kaun se command, aur asli numbers
2. **Ye project kaun se errors detect karta hai** — har language, har rule, severity ke saath

Har number is repo ke asli output se hai (`reports/evaluation/*.json`, `ml/checkpoints/*/metrics.json`).
Jo cheez nahi hui, wo "nahi hui" likha hai.

---

# Part 1 — Models kaise train kiye

## 1.1 Do alag models, do alag kaam

| Model | Base | Kaam | Product mein use? |
|---|---|---|---|
| **CodeBERT + LoRA** | `microsoft/codebert-base` | 5-class classification (syntax / runtime / logic / security / no_error) | ❌ **Nahi** — advisory only |
| **CodeT5 + LoRA** | `Salesforce/codet5-small` | Buggy code → fixed code (seq2seq repair) | ❌ **Nahi** — quality bahut kam |

**Ye sabse zaroori baat hai:** detection **deterministic rules** se hoti hai, models se nahi.
Models train hue, measure hue, aur honest negative result ki tarah report hue. Product ka detection
path in par depend nahi karta — wajah neeche section 1.6 mein.

## 1.2 Training pipeline ka code

| Step | File | Kya karta hai |
|---|---|---|
| 1. Corpus build | `ml/data/build_corpus_v3.py` | Raw datasets → unified records, labels, dedup, split |
| 2. Synthetic augment | `ml/data/synthesise_v3plus.py` | Class-balance ke liye verified synthetic records |
| 3. Preprocess | `ml/preprocessing/preprocess.py` | Tokenize, AST, hashing, group split |
| 4. Train | `ml/training/finetune_lora.py` | LoRA fine-tuning (classification + repair dono) |
| 5. Evaluate | `ml/evaluation/evaluate_v2.py` | Held-out test: accuracy, F1, confusion matrix |
| 6. Repair eval | `ml/evaluation/evaluate_repair.py` | Exact match, syntax validity |
| 7. Merge adapter | `ml/training/merge_adapter.py` | LoRA weights base model mein merge (optional) |
| 8. Feedback loop | `ml/training/export_feedback.py` | Reviewer-approved fixes → naya training data |

### Data leakage controls (jo actually implement hain)

`documentation/TRAINING_PIPELINE.md` ke mutabiq:

- Exact normalized duplicates remove
- **Group split**: ek hi function ke variants train aur test mein nahi jaate
- Split label ke hisab se stratified aur `--seed` par deterministic
- Empty test data par evaluation **fail** hoti hai, zero-metrics nahi deti

Ye aakhri point important hai — kai projects chup-chaap 0.0 F1 dikha dete hain.

## 1.3 Corpus v2 → v3 → v3+ → v4

| Version | Records | Note |
|---|---|---|
| corpus v2 | 2,920 | Builder ke caps (`--max-devign 4000`) ne zyada data phenk diya |
| corpus v3 | **95,279** | Poora raw data |
| corpus v3+ | **102,779** | v3 + 7,500 synthesised verified records |
| corpus v4 | **122,779** | v3+ + 20,000 clean Java twins |

### Data kahan se aaya (v3)

| Source | Raw rows | v3 mein use | Baqi kyun chhoda |
|---|---|---|---|
| ManySStuBs4J (`sstubs` + `sstubsLarge`) | 74,154 | **67,025** | Baqi javac parse check fail |
| Devign (C vulnerable/safe) | 27,304 | 27,304 | Poora — real dataset labels |
| CodeXGLUE code-refinement | 58,311 | **0** | 98.9% rows identifier-masked (`METHOD_1`, `TYPE_1`); 656 real code mein se sirf 3/64 javac compile hue |
| QuixBugs | 90 | 90 | Poora |
| C++ syntax pairs | — | 69 | Har pair do baar verified (original compiles, mutation nahi) |
| Python syntax pairs | — | 31 | `ast.parse` se same double-check |
| Python runtime labels | — | 800 | Snippet **execute** kiya, label = actual exception |

**Ek galti jo sudhari gayi (documented):** pehle claim tha "compiler-verified C++ syntax errors"
Devign functions ko mutate kar ke. Wo **galat** tha — Devign functions ffmpeg/QEMU headers
reference karte hain aur standalone compile hi nahi hote (**0/25 measured**). Mutate kar ke
"compile nahi hota" prove karna bekaar hai. Generator self-contained donor programs par
badal diya jahan original pehle compile hota hai.

### Class balance (v3+)

```
syntax   1600 | runtime 2300 | logic 68575 | security 13951 | no_error 16353
```

v3 akela 70% Java logic tha, syntax sirf 85 rows — is liye training weights
`security x182, logic x24.8, syntax x1.3` lagane pade.

## 1.4 Actual training command (CodeBERT)

```bash
# 1. corpus banao (~12 min)
python ml/data/build_corpus_v3.py --runtime 800

# 2. class balance ke liye synthesize
python ml/data/synthesise_v3plus.py --per-class 1500

# 3. LoRA fine-tune (~25 min on 2 vCPU, no GPU)
OMP_NUM_THREADS=1 python ml/training/finetune_lora.py --model-type codebert \
  --data-dir ml/data/processed/corpus_v3plus/classification \
  --output-dir ml/checkpoints/codebert-v3plus \
  --epochs 1 --batch-size 1 --grad-accum 8 \
  --learning-rate 3e-5 --max-length 96 --lora-r 4 \
  --max-train-records 2000 --max-eval-records 200 \
  --balance-classes

# 4. held-out evaluation
OMP_NUM_THREADS=1 python ml/evaluation/evaluate_v2.py \
  --data-dir ml/data/processed/corpus_v3plus/classification \
  --adapter ml/checkpoints/codebert-v3plus/adapter \
  --output-dir reports/evaluation/v3plus --limit 1500
```

**Config:** batch 1 × grad-accum 8, lr 3e-5, max_length 96, LoRA r=4,
**741,893 trainable parameters = model ka 0.59%**. Training time **1,516 s**.
Machine: 2 vCPU, ~2 GB RAM, **no GPU** — is liye LoRA, base model nahi.

### CodeT5 (repair model)

`Salesforce/codet5-small`, LoRA r=8 attention projections par, prompt = buggy code,
target = fixed code. Decode: `num_beams=2`, `max_new_tokens=96`.

## 1.5 Results — asli numbers, achhe aur bure

### CodeBERT v3+ (held-out test, 1,500 records)

```
accuracy          0.8113
F1 macro          0.5984
precision macro   0.5079
recall macro      0.7941
```

| class | precision | recall | F1 | support |
|---|---|---|---|---|
| logic | 0.996 | 0.981 | 0.988 | 997 |
| runtime | 0.711 | 1.000 | 0.831 | 32 |
| security | 0.442 | 0.990 | 0.611 | 193 |
| syntax | 0.390 | 1.000 | 0.561 | 16 |
| **no_error** | **0.000** | **0.000** | **0.000** | **262** |

### Ye 81% dhoka hai — aur yahi sabse zaroori sabaq hai

Dataset ke hisab se todo to shortcut saaf dikhta hai:

| dataset | language | accuracy | n |
|---|---|---|---|
| ManySStuBs4J | java | **98.1%** | 997 |
| Devign | cpp | 44.5% | 429 |
| DebugMind runtime probe | python | 100% | 32 |
| DebugMind syntax synthesis | python | 100% | 16 |
| **DebugMind clean** | **python** | **0.0%** | **26** |

Confusion matrix: **saare 262 clean files ko "defective" bola gaya**. Model ne
"Java snippet ⇒ logic" aur "C function ⇒ security" seekha — defect nahi, corpus ki label
distribution. **0% specificity wala detector kisi kaam ka nahi**, kyunki wo har cheez flag karta hai.

### v4 — doosri koshish, thodi recovery

v3+ mein clean Java examples **bilkul nahi** the. v4 ne fixed pairs se 20,000 clean Java
examples banaye.

| Run | clean F1 | clean recall | overall acc | macro F1 |
|---|---|---|---|---|
| v3+ | 0.00 | 0.00 | 0.811 (hollow) | 0.598 |
| **v4** | **0.17** | **0.10** | 0.729 (honest) | **0.658** |

Accuracy **giri** 0.811 → 0.729, aur **ye giri hui accuracy honest direction hai** — model ab
"sab kuch defective hai" bol kar nahi jeet sakta.

### CodeT5 v3 (repair, 20 records)

```json
{"exact_match": 0.0, "normalised_match": 0.0, "changed_rate": 0.1,
 "improvement_rate": 0.0, "identity_output_rate": 0.9}
```

Yaani 90% dafa model input jaisa hi output deta hai. **Repair engine ke taur par use nahi hota.**

## 1.6 Decision — models detection path se bahar kyun hain

`documentation/ML_V3_RESULTS.md` section 5 se:

> The classifier is **not** wired into the product as a detection path. `ai_classification` stays
> advisory and the UI keeps saying so.

Code mein bhi yahi hai — `/api/health` khud bolta hai:

```json
{"models": {"enabled": false, "mode": "static_with_labeled_fallbacks"}}
```

`hybrid_engine.py` mein AI tabhi chalta hai jab `DEBUG_AI_ENABLED=true` ho, aur wo kabhi
rule ko **override** nahi karta — sirf confidence average karta hai ya naya finding add karta hai
threshold ke saath.

**Iska matlab:** aap ke project ke findings **rules se** hain, model se nahi. Ye claim kamzor
lagta hai lekin sach hai — aur 0% specificity wale model ko "AI detection" bolna jhoot hota.

## 1.7 Kya model theek karega (next, kiya nahi)

ML_V3_RESULTS.md section 6:

1. **Label defect se do, dataset se nahi** — ManySStuBs4J pairs + unka unchanged twin, taake
   signal sirf edit ho
2. **Balanced cross-language classes** — Devign sirf cpp security deta hai; Java/C++ defect
   sources add karein taake language label predict na kare
3. **Clean class 40%+ data** aur decision threshold **specificity** par tune ho, accuracy par nahi
4. **Per-class F1 aur false-positive rate** se evaluate karein, accuracy alone se kabhi nahi

## 1.8 Continuous learning loop (jo actually chalta hai)

Requirement 6: accepted fixes training data bante hain.

```
analyze → finding → /review screen → human approve → export → retrain
```

| Guard | Kya rokti hai |
|---|---|
| Human approval | Bina reviewer ke koi fix data nahi banta |
| Dedup + hash | Same code do baar data mein nahi jaata |
| Group split | Approved record train aur test dono mein nahi ja sakta |

Code: `ml/training/export_feedback.py`, screen: `frontend/src/pages/ReviewQueue.jsx`,
API: `/api/feedback`.

---

# Part 2 — Ye project kaun se errors detect karta hai

## 2.1 Languages aur engines

| Language | Primary engine | Optional (agar installed) |
|---|---|---|
| **Python** | AST visitor (`python_analyzer.py`) | Flake8, Pylint |
| **Java** | Parser + line rules (`java_analyzer.py`) | `javac`, PMD, SpotBugs |
| **C++** | Parser-free rule set (`cpp_analyzer.py`) | `g++ -fsyntax-only`, cppcheck, clang-tidy, tree-sitter |

**54 deterministic fixers** total: Python 20, Java 15, C++ 19 (`deterministic_fixes.REGISTRY`).

## 2.2 Python — 31 rules

| Category | Severity | Rule |
|---|---|---|
| security | critical | SQL injection through string-built query (`%`, `.format()`, f-string) → CWE-89 |
| security | critical | Dynamic code execution through `eval()` / `exec()` → CWE-95 |
| security | critical | Deserialization with `pickle` → CWE-502 |
| security | critical | SQL injection (dusra variant) |
| security | high | Unsafe YAML deserialization (`yaml.load` without SafeLoader) → CWE-502 |
| security | high | Shell command with `shell=True` → CWE-78 |
| security | high | Operating-system shell invocation (`os.system`) → CWE-78 |
| security | high | Hard-coded credential |
| runtime | high | Division by zero |
| runtime | high | `int()` / `float()` on non-numeric text → ValueError |
| runtime | high | Attribute does not exist on `str` → AttributeError |
| runtime | medium | Attribute does not exist on a number |
| runtime | high | Incompatible operands for `+` |
| runtime | high | Index beyond what `split()` guarantees |
| runtime | medium | Index beyond what `split()` guarantees |
| runtime | high | Tuple index out of range |
| runtime | high | Dictionary key not validated |
| runtime | high | Dictionary key not present |
| runtime | high | Index equal to string length |
| runtime | high | String index out of range |
| runtime | high | Constant index outside the sequence |
| runtime | medium | Possible division by zero, empty collection |
| logic | high | Off-by-one loop boundary (`range(len(x) + 1)`) |
| logic | high | Return statement inside `finally` |
| logic | medium | Unreachable statement |
| logic | medium | Mutable default argument |
| logic | medium | Identity comparison with a literal |
| logic | low | Comparison to `None` with `==` instead of `is` |
| logic | low | Bare exception handler |
| logic | low | Assignment shadows a built-in |

**Bonus:** Python runtime labels **execute** kar ke bhi banti hain — `execute_evidence: true` ke
saath snippet isolated worker mein chalta hai aur crash **evidence** ban jata hai (inference nahi).

## 2.3 Java — 22 rules

| Category | Severity | Rule |
|---|---|---|
| security | critical | Credential compared against a literal |
| security | critical | Unbounded copy into fixed-size buffer |
| security | critical | Possible SQL injection through string concatenation |
| security | high | Secret compared with non-constant-time `equals` |
| security | high | Operating-system command execution |
| security | medium | Weak cryptographic hash (MD5/SHA-1) |
| runtime | high | Possible NullPointerException |
| runtime | high | Array index outside allocated bounds |
| runtime | high | Unboxing a missing map entry (`map.get()` → NPE) |
| runtime | high | Division by `size()` with no empty-collection guard |
| runtime | high | Integer division by parameter with no zero check |
| runtime | high | Array index outside initialised length |
| runtime | high | Unchecked cast of a general value |
| runtime | medium | Array length check missing |
| logic | high | Impossible range check (do conditions sath sach nahi ho sakte) |
| logic | high | Boxed `Integer` values compared with `==` |
| logic | high | Integer division assigned where a fraction expected |
| logic | high | Off-by-one array loop |
| logic | high | Assignment used as a boolean condition |
| logic | high | `String` compared with `==` instead of `equals` |
| logic | medium | `String` reference comparison |
| logic | medium | Return value of `add()` ignored |
| — | — | **Real compiler diagnostics from `javac`** (agar JDK installed) |

## 2.4 C++ — 25 rules

| Category | Severity | Rule |
|---|---|---|
| security | critical | Unbounded input with `gets()` |
| security | critical | Unbounded memory operation (`strcpy`, `sprintf`) → CWE-120 |
| security | critical | Read length exceeds destination buffer |
| security | high | Shell command execution (`system()`) |
| runtime | critical | Dereference of a null pointer |
| runtime | critical | Member access through a null pointer |
| runtime | critical | Use after free |
| runtime | critical | Address of a local variable returned |
| runtime | critical | Possible use after free / dangling pointer |
| runtime | high | Out-of-bounds array access |
| runtime | high | Division by zero |
| runtime | high | Division by parameter with no zero guard |
| runtime | high | Index equal to `size()` is one past the end |
| runtime | high | Loop counter is never advanced |
| runtime | medium | `map[key]` on a missing key inserts silently |
| runtime | high | Off-by-one container loop |
| runtime | high | Loop bound walks past the end |
| runtime | medium | Possible memory leak |
| logic | high | Integer division truncated before assignment to `double` |
| logic | high | Character array compared with a string literal |
| logic | high | Signed value compared with unsigned |
| logic | high | Signed value compared with `size()` |
| logic | high | Assignment in conditional expression |

**Vaada:** C++ rules parser-free hain, is liye `g++` na ho to bhi chalti hain. `g++` ho to
syntax diagnostics bhi aate hain.

## 2.5 Detection performance — measured

`documentation/DETECTION_CAPABILITY_2.0.md`, 42-case suite par:

| Mode | Detection rate | Line accuracy | Runtime cases |
|---|---|---|---|
| **A. Static only** (default) | **36/42 = 85.7%** | 100% | 9/14 |
| **B. + execution evidence** | **42/42 = 100%** | 100% | 14/14 |

Category-wise (A → B):

| Category | A | B |
|---|---|---|
| syntax | 9/10 | 10/10 |
| runtime | 9/14 | 14/14 |
| logic | 6/6 | 6/6 |
| security | 8/8 | 8/8 |
| clean code (silent rehna chahiye) | 4/4 | 4/4 |

Reproduce:
```bash
python tools/probe_capabilities.py --delay 0.6            # mode A
python tools/probe_capabilities.py --execute --delay 0.6  # mode B
```

## 2.6 Production par verified — 9 findings

Live deployment par ek 3-file project (Python + Java + C++) upload kiya:

```
HTTP 201 | files 3 | findings 9 | skipped 0
severity {critical: 3, high: 5, medium: 1}
category {security: 3, runtime: 5, logic: 1}
```

| file | line | sev | finding |
|---|---|---|---|
| src/buffer_ops.cpp | 6 | critical | Unbounded memory operation (CWE-120) |
| src/inventory.py | 7 | critical | Deserialization with pickle |
| src/inventory.py | 22 | critical | SQL injection, string-built query |
| src/Billing.java | 14 | high | Unchecked cast |
| src/Billing.java | 22 | high | Division by `values.size()`, no guard |
| src/buffer_ops.cpp | 14 | high | Division by `count`, no zero guard |
| src/buffer_ops.cpp | 18 | high | `printf("%s", std::string)` |
| src/inventory.py | 15 | high | Off-by-one loop boundary |
| src/inventory.py | 11 | medium | Division by zero, empty collection |

---

# Part 3 — Jo ye project NAHI karta (honest limits)

| Cheez | Sach |
|---|---|
| **Har error pakadna** | ❌ Nahi. 85.7% static, 100% execution mode ke saath (42-case suite par). Open-ended rule coverage — naya bug = naya rule. |
| **ML model se detection** | ❌ Nahi. Classifier clean-class F1 **0.17**, is liye path se bahar. |
| **Repair model (CodeT5)** | ❌ Nahi. 90% dafa input jaisa hi output. |
| **Serverless par compile-verified patches** | ⚠️ Partial. Vercel par `g++`/`javac` nahi — 9 mein se 4 patches verified, 5 `patch_rejected: "g++ is not installed"`. Local par 9/9. |
| **CWE coverage** | ⚠️ Sirf jo rules likhe: CWE-89, 95, 502, 78, 120. Poora CWE Top 25 nahi. |
| **Training / background jobs on Vercel** | ❌ 503 by design. Durable host chahiye. |
| **Java/C++ execution sandbox** | ⚠️ Python ke liye network guard hai; C/C++/Java socket khol sakte hain. Real isolation ke liye container chahiye. |

## Rules extend karne ka tareeqa

1. `backend/app/analyzers/<lang>_analyzer.py` mein rule add karein (`category`, `severity`,
   `description`, `reason`, `suggestion`, `fix_kind`)
2. `backend/app/services/deterministic_fixes.py` mein usi `fix_kind` ka fixer likhein
   **aur sahi dict mein register karein** (`REGISTRY["cpp"]`, `REGISTRY["java"]`, `REGISTRY["python"]`)
3. `tests/test_detection_breadth.py` mein test add karein — ek buggy case, ek **guarded clean case**
4. `PYTHONPATH=backend pytest tests -p no:cacheprovider` (128 tests)

> **Trap jo humein mila:** fixer `CPP_FIXES` ki jagah `JAVA_FIXES` mein register ho gaya tha.
> Result: patch `code: None` aata tha, bina koi error. Rule add karne ke baad
> `REGISTRY["<lang>"][kind]` zaroor check karein.

---

# Reference — files aur commands

```
ml/data/build_corpus_v3.py        corpus builder
ml/data/synthesise_v3plus.py      class-balance synthesis
ml/preprocessing/preprocess.py    tokenize + AST + group split
ml/training/finetune_lora.py      LoRA training (CodeBERT + CodeT5)
ml/training/merge_adapter.py      adapter merge
ml/training/export_feedback.py    approved fixes -> training data
ml/evaluation/evaluate_v2.py      classification metrics
ml/evaluation/evaluate_repair.py  repair metrics

backend/app/analyzers/python_analyzer.py   31 rules, AST
backend/app/analyzers/java_analyzer.py     22 rules
backend/app/analyzers/cpp_analyzer.py      25 rules
backend/app/services/deterministic_fixes.py  54 fixers
backend/app/services/hybrid_engine.py      static + optional AI
backend/app/services/repair_loop.py        patch + verify loop
```

```bash
# tests
PYTHONPATH=backend pytest tests -p no:cacheprovider          # 128 passed

# detection capability probe
python tools/probe_capabilities.py --delay 0.6

# report generate
python tools/project_report.py result.json reports/out --sources=<project dir>
```

**Aage parhne ke liye:** `ML_V3_RESULTS.md` (poora negative result),
`DETECTION_CAPABILITY_2.0.md` (boundary), `SIX_REQUIREMENTS.md` (requirement → code map),
`DEPLOY_LOG.md` (kya live hai).
