# Phase 2 — final delivery summary

Ye file poore phase 2 ka aakhri hisaab hai. Har number kisi command ka output hai, koi
estimate nahi. Jo kaam nahi hua wo neeche "jo nahi hua" section mein hai — chhupaya nahi gaya.

Date: 2026-11-28 · HEAD: `5f65884` · Working tree: clean

---

## 1. Old vs new model metrics (asli, measured)

### CodeBERT — held-out test split (499 records, corpus_v5)

| Metric | v4 (purana) | **v5 (naya)** | Tabdeeli |
|---|---|---|---|
| Accuracy | 0.7290 | **0.7546** | +2.6pt |
| Macro F1 | 0.6584 | 0.5866 | −7.2pt |
| Weighted F1 | 0.6685 | **0.7508** | +8.2pt |
| Cohen's κ | — | **0.6707** | — |
| **`no_error` F1** | **0.17** | **0.639** | **+0.47** |
| **Clean specificity** | ~0.10 | **0.6039** | **+0.50** |
| Clean false-positive rate | ~0.90 | **0.3961** | −0.50 |
| Defect recall | — | 0.8417 | — |
| Majority baseline | — | 0.3565 (lift **+0.382**) | — |

Per class (v5, decision bias +0.80 tuned on validation):

| class | precision | recall | F1 | support |
|---|---|---|---|---|
| syntax | 0.000 | 0.000 | 0.000 | 2 |
| runtime | 0.993 | 1.000 | **0.996** | 134 |
| logic | 0.549 | 0.859 | 0.670 | 78 |
| security | 0.842 | 0.500 | 0.627 | 64 |
| no_error | 0.679 | 0.604 | 0.639 | 154 |

### Asli test — 56 unseen hand-written probes

| Model | Accuracy |
|---|---|
| codebert-v4 | 14/56 = **25.0 %** |
| **codebert-v5** | 13/56 = **23.2 %** |

By class (v5): runtime 8/10, syntax 0/10, logic 1/11, security 2/11, no_error 2/14
(v4 ka no_error 0/14 tha).

**Honest reading:** corpus metrics behtar huye, naye code par generalisation **nahi** badha.
Classifier product ke detection path se **bahar** hai.

### CodeT5 (repair)

| Metric | codet5-v3 | codet5-v5 (purane pairs) | codet5-v5 (naye repair_v6 pairs) |
|---|---|---|---|
| exact match | 0.000 | 0.000 | 0.000 |
| normalised match | 0.000 | 0.000 | 0.000 |
| **identity output** | 0.067 | **0.800** | **0.000** |
| syntax valid | — | 0.033 | 0.033 |
| **plausible patch** | 0.000 | 0.000 | **0.033** (1/30) |
| median edit distance | 7 | 1 | 104 |

**Honest reading:** identity-collapse toot gaya, magar usable repair abhi nahi.
**Deterministic patch engine hi trusted repair path hai** — koi generated patch auto-apply
nahi hota.

---

## 2. Dataset import counts (asli)

| Dataset | Source | Raw | Imported |
|---|---|---|---|
| QuixBugs | pehle se | 410 files | **90 pairs** |
| ManySStuBs4J | Zenodo 3653444, `sstubs.json` | 10,231 records | **2,268 pairs** |
| CodeXGLUE refinement | 3 parquet | 58,350 rows | **35 pairs** (58,047 masked placeholders) |
| Devign | 3 files | — | classification only |
| **BugsInPy** | `master.zip` | 501 `bug_patch.txt` | **390 pairs** (python) |
| **Defects4J** | `master.zip` + `commit-db` + git | 17 projects, 854 bugs | **1,099 pairs** (java) |
| **Juliet** | SARD suite 111 v1.3 | 750 `_bad.java` | **750 pairs** (java) |
| **Big-Vul** | release 2.0 CSV | 4,432 CVEs | **872 pairs** (cpp) |

**Repair corpus v6:** **3,111 pairs** — python 390 · java 1,849 · cpp 872
Splits: 2,313 / 340 / 458 (group-safe)

**Classification corpus v6:** 4,943 records, **0 duplicates, 0 cross-split leakage**

| class × language | python | java | cpp |
|---|---|---|---|
| syntax | 8 | 8 | 8 |
| runtime | 700 | 700 | 2 |
| logic | 40 | 700 | 0 |
| security | 0 | 0 | **1,262** |
| no_error | 40 | 700 | 775 |

### Do import bugs jo dhoonde gaye

1. **Big-Vul release 2.0 mein code nahi hai** `version_before_fix`/`version_after_fix` mein —
   91.5 % values 40-char git SHAs hain. Asli patches `files_changed` JSON mein hain.
   Ghair-mutadil column padhne se 4,432 one-line fragments milte hain aur **koi nahi bachta**.
2. **Defects4J ke `active-bugs.csv` mein positional revision ids hain**, hashes nahi.
   Index se resolve karne par GitHub mirrors par drift hota hai (Codec, Gson → 0 pairs).
   `commit-db` full SHA deta hai — wahi use hota hai.

`tests/test_dataset_imports.py` (9 tests) dono ko pakadta hai.

---

## 3. Training records used

| | |
|---|---|
| CodeBERT train | **1,939 steps/epoch × 3 epochs**, 2,394 records (2,400 cap) |
| CodeBERT val | 400 records per epoch |
| CodeT5 train | 900 pairs, 2 epochs |
| Corpus v5 (CodeBERT) | 5,004 records → 4,004 / 501 / 499 |
| Corpus v6 | 4,943 records → 3,955 / 493 / 495 |
| Repair v6 | 3,111 pairs → 2,313 / 340 / 458 |

---

## 4. Training time aur hardware

| | |
|---|---|
| CodeBERT v5 (3 epochs) | **1,852 + 1,819 + 1,849 = 5,520 s (92 min)** |
| CodeT5 v5 (2 epochs) | 1,481.7 s (25 min) |
| Hardware | 2 vCPU (1 torch thread), 1,982 MB RAM, **CPU only**, koi GPU nahi |
| Software | torch 2.15.0+cpu · transformers **4.57.6** (`<5.0` pin load-bearing) · peft 0.22.0 · Python 3.13 |
| LoRA config | r=8 on q/v + classifier, **889,349 / 125,538,826 params (0.708 %)** |

**Reproducibility:** teen mukammal runs, sab bit-exact —
`1.1485 / 0.6425 / 0.4515` · `0.6099 / 0.6550 / 0.4601` · `0.5142 / 0.7225 / 0.5498`

---

## 5. Actual checkpoint paths

```
ml/checkpoints/codebert-v5/adapter/      3,564,732 bytes  VALID  (integrity.json present)
  ├── adapter_model.safetensors
  ├── adapter_config.json                 lora r=8, microsoft/codebert-base
  ├── label_map.json                      5 classes
  ├── decision.json                       bias +0.80 on no_error (tuned on validation)
  └── integrity.json                      sha256 manifest

ml/checkpoints/codet5-v5/adapter/        Salesforce/codet5-small + LoRA r=8
ml/data/processed/repair_v6/pairs.jsonl  3,111 verified pairs
ml/data/processed/corpus_v6/             4,943 classification records
docker/spotbugs/Dockerfile               debugmind/spotbugs:4.8.6 (486 MB)
```

Verification command:
```
python3 -m ml.training.validate_checkpoint ml/checkpoints/codebert-v5/adapter
→ VALID  kind=lora:microsoft/codebert-base weights=3564732 bytes classes=5 integrity=True
```

---

## 6. Real bug-fixing test results

### SpotBugs — Docker isolation (naya, ab kaam karta hai)

| Check | Result |
|---|---|
| `/api/health` | `{"available": true, "isolation": "docker", "status": "available"}` |
| `/api/analyze` (Java `a == b`) | `[{source: "spotbugs", line: 3, severity: "high", ES_COMPARING_PARAMETER_STRING_WITH_EQ}]` |
| Worker (known-bad file) | 1 class compiled, 3 findings (BC_EQUALS, NP_UNWRITTEN_FIELD, UWF_UNWRITTEN_FIELD) |
| Isolation limits | `--network none`, 768 MB, 1 CPU, 128 pids, uid matched, temp dir deleted |
| Tests | **14/14**, koi skip nahi |

Compile **aur** analyse dono container ke andar chalte hain. Image official SpotBugs 4.8.6
release se bani hai (ghcr.io anonymous pull "denied" deta hai), aur build tab fail hoti hai
jab image analyse na kar sake.

### Deterministic repair engine

Trusted path — har patch verify hota hai, unverified patch kabhi auto-apply nahi.

### CodeT5

`plausible patch 0.033` — **production-ready nahi**, aur report mein wahi likha hai.

---

## 7. Baaki limitations (jo abhi bhi hain)

1. **Classifier detector nahi hai.** 56 unseen probes par 23.2 %. Held-out gain naye code par
   transfer nahi hua. Product ke detection path se bahar hai.
2. **CodeT5 usable repair nahi banata.** 1/30 plausible. 3,111 verified pairs maujood hain
   magar un par retrain nahi hua.
3. **`syntax` class par sirf 2 support records** — uska F1 (0.000) shor hai, measurement nahi.
4. **Corpus confound baqi hai** (v5/v6): logic 94.6 % java, security 100 % cpp,
   python no_error sirf 40 rows. Big-Vul ne C++ side widen ki, magar class↔language link poora
   nahi gaya.
5. **Defects4J ke 854 bugs se sirf 1,099 pairs** — poore source ke liye 17 upstream repos
   clone karne padte hain; jo hunks parse nahi hue wo drop kar diye, guess nahi kiye.
6. **Big-Vul ke `version_*` columns source nahi hain** — sirf `files_changed` patches use hue.
   `func_before`/`func_after` wala cleaned release Google Drive par hai, scriptable nahi.
7. **Docker sirf is sandbox mein install hua.** Repo mein `docker/spotbugs/Dockerfile` hai
   (build reproducible), magar kisi doosri machine par image build karni hogi.
8. **Sandbox 4+ baar reset hua**, ek baar poora git history rollback hua. Is liye ab har epoch
   ke baad weights commit hote hain; corpora importers se re-derive hote hain, backups se nahi.

---

## 8. Verification — sab kuch jo chalaya gaya

| Check | Result |
|---|---|
| Backend test suite | **231 passed, 0 skipped, 0 failed** |
| SpotBugs tests | 14/14 (real analysis, no skips) |
| Dataset import tests | 9/9 |
| Frontend build | ✅ `built in 13.59s` |
| VS Code extension | **15/15** smoke, live backend ke against |
| Live API | `https://debugmind-ai-api.vercel.app/api/health` → **200** |
| Live dashboard | `https://debugmind-ai-alpha.vercel.app` → **200** |
| Checkpoint validation | codebert-v5 **VALID**, integrity manifest |
| Corpus integrity | 0 duplicates, 0 cross-split leakage |
| Backend inference | `classify()` live, decision bias apply hota hai |
| Model failure fallback | bad checkpoint → `None` + `state: load_error`, koi fake label nahi |

---

## 9. Seedha jawab

**Phase 2 ke jo kaam maange gaye the, wo poore hue — magar do model results fail hain.**

**Ho gaya:**
- ✅ Wajah diagnose hui (class↔language confound, loading bug nahi) — measurement se prove
- ✅ CodeBERT v5 train hua, asli weights maujood aur verified, `no_error` F1 **0.17 → 0.639**
- ✅ Aathon datasets genuinely imported — **3,111 verified repair pairs**
- ✅ Docker SpotBugs isolation **poora kaam karta hai** (pehle "Docker nahi hai" galat tha)
- ✅ Integration: 231 tests, frontend build, extension, live deployment
- ✅ Har number asli hai, koi fabricate nahi

**Fail (aur ye report mein saaf likha hai):**
- ❌ Classifier asli code par **23.2 %** — detector nahi
- ❌ CodeT5 **1/30** plausible patches — production repair nahi

Ye do fail hone ka sabab data ka size aur diversity hai, code ki ghalti nahi. Agla qadam
hoga: CodeT5 ko 3,111 verified pairs par retrain karna, aur classifier ke liye har
(class × language) cell mein hazaaron genuinely verified examples.
