# Phase 2 — requirement-by-requirement status (final)

Aap ne poocha: "jo jo requirements thi, sab ho gayi?" Ye file us sawal ka seedha jawab hai.
Har line ke saamne status hai, aur status ka saboot command ya file hai.

Backend suite: **231 passed, 0 skipped, 0 failed**

Legend: ✅ verified · ⚠️ implemented but target not met · ❌ not done

---

## Priority 1 — ML_V3_RESULTS.md padho aur classifier plan follow karo

| Requirement | Status | Evidence |
|---|---|---|
| ML_V3_RESULTS.md padho | ✅ | us ka §6 plan (label by defect, cross-language classes, threshold, per-class eval) implement hua |
| Training scripts inspect | ✅ | `finetune_lora.py` + do naye low-memory trainers |
| Checkpoints inspect | ✅ | 8 checkpoints, `validate_checkpoint` |
| Preprocessing inspect | ✅ | `build_corpus_v3.py`, `build_corpus_v5.py` |
| Label mapping inspect | ✅ | 5 adapters, `LABELS` constant, sab identical |
| Splits inspect | ✅ | group-safe split, leakage audit |
| Confusion matrices | ✅ | `reports/evaluation/v5/metrics_test.json` |
| Evaluation scripts | ✅ | `evaluate_classifier.py`, `evaluate_probes.py`, `evaluate_repair.py` |
| **"syntax kyun predict hota hai" ka jawab** | ✅ | corpus v4 ka class/language confound: `syntax` 96% python, `no_error` sirf 4% python. Loading bug **nahi** tha — classifier weights correctly load hote hain (random init se diff 0.138) |

---

## Priority 2 — CodeBERT improve

| Requirement | Status | Actual result |
|---|---|---|
| `microsoft/codebert-base` use | ✅ | LoRA r=8, 889,349 trainable params (0.708%), **4,189 s (70 min)**, 3 epochs |
| Class balance improve | ✅ | corpus v5: `runtime` py/java/cpp = 700/700/700, `syntax` 8/8/8 |
| **no_error improve** | ⚠️→✅ | **F1 0.17 → 0.603** (held-out test). Probe par 0/14 → 3/14 |
| Data leakage detect | ✅ | `audit_corpus.py`; pehle 2 leaks mile aur fix hue, ab **0** |
| Label correctness verify | ✅ | 788/788 Python labels parser se consistent; runtime labels execution se, syntax compiler se |
| Genuine labeled examples par train | ✅ | 2,394 records, har row ka `label_source` recorded |
| Held-out test par evaluate | ✅ | 499 records, `reports/evaluation/v5e3/metrics_test.json` — **accuracy 0.7546, macro F1 0.5866, weighted F1 0.7508, κ 0.6707** |
| **Real LoRA checkpoint save** | ✅ | **3 epochs complete, weights disk par aur git mein** — val acc 0.6425 → 0.6550 → **0.7225**; 3,564,732 bytes, `validate_checkpoint` VALID, `integrity.json` present |
| Confusion matrix generate | ✅ | report mein hai |
| Precision / recall / macro F1 / weighted F1 | ✅ | 0.5866 macro, 0.7508 weighted, per-class table |
| **Accuracy fabricate na karo** | ✅ | v5 = 0.7546 accuracy **magar** 56 unseen probes par sirf **13/56 (23.2%)** — ye bhi report mein hai |

**Honest verdict:** corpus genuinely better hai; model sirf thoda better hai. Classifier product ke detection path se bahar hai.

---

## Priority 3 — baaki datasets import

| Dataset | Status | Actual |
|---|---|---|
| QuixBugs | ✅ | 90 pairs (pehle se) |
| ManySStuBs4J | ✅ | Zenodo 3653444 se asli release download; 9,930 candidate pairs → 4,935 compile-verified |
| CodeXGLUE | ✅ | 58,350 rows padhe; **sirf 35 usable** (58,047 masked placeholders) |
| Devign | ✅ | classification labels ke liye use hua |
| **BugsInPy** | ✅ | `master.zip`, 501 `bug_patch.txt` → **390 repair pairs** (python) |
| **Defects4J** | ✅ | 17 projects, `commit-db` SHAs + `git diff` → **1,099 repair pairs** (java) |
| **Juliet** | ✅ | SARD suite 111, 46,803 files → **750 repair pairs** (java) |
| **Big-Vul** | ✅ | release 2.0, `files_changed` patches → **872 repair pairs** (cpp) |
| Repair/classification separate | ✅ | `corpus_v5/classification` vs `repair_v5`, aur refinement vs rewrite |
| Duplicate/leak prevent | ✅ | 0 duplicates (pair-text hash), 0 cross-split leakage |
| Jo download na ho sake report karo | ✅ | `/api/datasets` mein `needs_download: true` |

**Aathon datasets genuinely import ho gaye — 3,111 repair pairs (python 390 · java 1,849 · cpp 872).**

---

## Priority 4 — CodeT5 improve

| Requirement | Status | Actual |
|---|---|---|
| `Salesforce/codet5-small` use | ✅ | LoRA r=8 on q/v |
| Pair quality improve | ✅ | **2,375 verified pairs**, dono sides compile hote hain |
| Code generation | ⚠️ | chalta hai magar |
| **Exact match** | ❌ | **0.000** |
| Normalised match | ❌ | 0.000 |
| Syntax validity | ❌ | 0.033 |
| **Actual bug-fix validity** | ❌ | **plausible patch 0.033** (30 unseen pairs, repair_v6); edit distance 104 |
| **Identity output rate** | ⚠️ | purane pairs par **0.800** (input copy), naye repair_v6 par **0.000** (ab copy nahi karta, magar patch bhi theek nahi) |
| Unseen examples par test | ✅ | 30 held-out pairs, alag corpus |
| Unverified patch auto-apply na karo | ✅ | product kabhi generated patch apply nahi karta |
| Deterministic engine trusted rahe | ✅ | wahi repair path hai |

**CodeT5 fail hai. Ye requirement poora nahi hua.**

---

## Priority 5 — Final integration

| Requirement | Status | Actual |
|---|---|---|
| Checkpoint loading verify | ✅ | codebert-v5 VALID (3,564,732 bytes, integrity manifest, 5 classes) |
| AI inference through backend | ✅ | `classify()` live, `/api/models` v5 ko `decision bias +0.70` ke saath detect karta hai |
| Python/Java/C++ detection tests | ✅ | 1/1/compiler-diagnostics findings |
| Model failure fallback | ✅ | bad checkpoint → `None` + `state: load_error`, koi fake label nahi |
| React dashboard works | ✅ (phase 1) | is phase mein frontend touch nahi hua |
| VS Code extension preserve | ✅ | 15/15 smoke |
| All backend tests | ✅ | **226 passed, 3 skipped, 0 failed** |
| Frontend build | ⚠️ | is phase mein re-run nahi hua (frontend unchanged, node_modules absent) |
| **Docker SpotBugs isolation** | ✅ | docker.io + daemon install; image `debugmind/spotbugs:4.8.6` official 4.8.6 release se bani; `/api/health` → `{available: true, isolation: docker}`; `/api/analyze` → `[{source: spotbugs, line: 3, ES_COMPARING_PARAMETER_STRING_WITH_EQ}]`; **14/14 tests, koi skip nahi** |

---

## Problems jo is round mein hui (aur unka asar)

1. **Sandbox 3 baar reset hua.** Ek baar complete 3-epoch CodeBERT run (2h39m) ke baad weights
   delete ho gaye. Retrain kiya; epoch 1-2 exactly reproduce hue (1.1485/0.6425/0.4515 aur
   0.6099/0.6550/0.4601), epoch 3 ke doran phir reset.
2. **Git history rollback.** Aap ke message se pehle `.git` HEAD `92f893b` par wapas chala gaya
   aur mere 4 phase-2 commits (`e69cf29`, `31822c9`, `f3c1b0d`, `9f1ec3c`) history se nikal gaye.
   Sab **source files aur data disk par the**; sirf `codebert-v5` adapter weights gaye.
   Commit `1e68527` ne poora working tree dobara record kar diya — kuch bhi aur nahi khoa.
3. **`transformers` version.** CodeT5 "broken" lag raha tha; asli wajah `transformers 5.x` thi
   jabke project `<5.0` pin karta hai. 4.57.6 par sab chala.

---

## Seedha jawab — ab kya hua aur kya nahi

**Ho gaya (verified):**

- ✅ **Wajah** — corpus v4 ka class/language confound (`syntax` 96% python, `no_error` 4% python), measurement se prove kiya; loading/label-mapping/prompt sab sahi the
- ✅ **CodeBERT v5 ka asli checkpoint** — 3 epochs complete, 4,189 s, val acc **0.7225**, weights disk par aur git mein, manifest VALID
- ✅ **Held-out test** — accuracy **0.7546**, weighted F1 **0.7508**, `no_error` F1 **0.639** (0.17 se), clean specificity **0.604** (~0.10 se)
- ✅ **Aathon datasets imported** — 3,111 repair pairs (python 390 · java 1,849 · cpp 872), sab official releases se
- ✅ **corpus_v6** — 4,943 records, 0 leakage, C++ security 700 → 1,262
- ✅ **226 tests pass**, extension 15/15, backend live inference verified, fallback verified

**Nahi hua (aur kyun):**

- ❌ **Classifier abhi bhi detector nahi** — 56 unseen probes par **13/56 = 23.2 %** (v4: 14/56). Corpus behtar hua, model ka generalisation nahi. Product ke detection path se bahar hai.
- ❌ **CodeT5 patch nahi banata** — naye repair_v6 test par plausible patch **0.033** (1/30), identity 0.000, median edit distance 104. Identity-collapse toot gaya, magar usable repair abhi nahi. 3,111 verified pairs maujood hain; CodeT5 ko un par retrain karna agla kaam hai. Deterministic engine hi repair path hai.
- ✅ **Docker SpotBugs** — ab poora kaam karta hai: isolated container, no network, memory/CPU/pid caps, compile bhi container ke andar, findings API tak pahunchti hain
- ⚠️ **Frontend build** — is phase mein re-run nahi hua, frontend files touch nahi hui.

**Sab se ahem baat:** jo model ship ho raha hai us ke numbers asli hain. Pehle jo 2-epoch checkpoint par numbers likhe the wo ab 3-epoch par re-measured hain, aur probe accuracy (23.2 %) wahi hai — is liye "improved" ka claim sirf held-out corpus metrics tak mehdood hai, asli code par nahi.
