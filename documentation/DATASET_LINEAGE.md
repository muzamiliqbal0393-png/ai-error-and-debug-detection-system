# Datasets — kis dataset se model train hua

**Aakhri verification: 2026-11-07 · repo HEAD `f4e68c9`**

Yeh document sirf `ml/data/processed/*/statistics.json` aur har checkpoint ke
`adapter/training_config.json` se banaya gaya hai. Koi number guess nahi kiya gaya.

---

## 1. Seedha jawab (3 line mein)

1. **Raw datasets disk par:** BugsInPy, Defects4J, Juliet, QuixBugs, Devign, CodeXGLUE-refinement —
   84 MB, `ml/data/raw/` mein.
2. **In se 5 processed corpora bane:** `corpus_v2`, `corpus_v3plus`, `corpus_v4`, `corpus_v5`,
   `repair_v5`.
3. **Jo adapters ship hue hain wo `corpus_v2`, `corpus_v3plus`, `corpus_v4` aur `repair_v5` par train
   hue.** `corpus_v5` kisi shipped adapter ne use **nahi** kiya (verification: `grep corpus_v5
   ml/checkpoints/*/adapter/training_config.json` → koi match nahi).

---

## 2. Har checkpoint kis dataset par (verified)

| checkpoint | data_dir (training_config.json) | epochs | records cap | asal mein kitna dekha |
|---|---|---|---|---|
| `codebert-v2-balanced` | `corpus_v2/classification` | 1 | 0 (sab) | 2,920 records |
| `codebert-v3plus` | `corpus_v3plus/classification` | 1 | 2,000 | 2,000 / 102,779 |
| `codebert-v4` | `corpus_v4/classification` | 1 | 2,400 | 2,400 / 122,779 |
| `codebert-v2` | *(config nahi)* | — | — | derived label_map |
| `codet5-v2` | `corpus_v2/repair` | 1 | 100 | 100 / 2,290 |
| `codet5-v3` | `corpus_v2/repair` | 3 | 400 | 400 / 2,290 |
| `codet5-v5` | `repair_v5` | 2 | 900 | 900 / 1,883 |

**Yeh sabse zaroori line hai:** `codebert-v3plus` ka corpus 102,779 records ka hai, magar adapter ne
sirf **2,000 records × 1 epoch** dekhe (2% ). `codebert-v4`: 2,400 × 1 epoch (2%). Yani bara corpus
hai, magar compute ki kami ki wajah se model ne uska 2% hi dekha. Isi liye F1 0.44 hai.

---

## 3. Kaun sa dataset kis class mein gaya

### `corpus_v2` (2,920 records — sabse zyada use hua, 3 adapters)

| records | dataset | kya hai |
|---|---|---|
| 1,600 | **Devign** | C/C++ functions, vulnerable vs patched (`dataset_target`) |
| 810 | DebugMind-runtime-probe | Python snippets jinhe **chala kar** asli exception pakra gaya |
| 320 | DebugMind-cpp-syntax | C++ jinhe **compiler** ne reject kiya |
| 100 | DebugMind-syntax | Python jinhe **parser** ne reject kiya |
| 90 | **QuixBugs** | asli buggy↔fixed pairs |

Class breakdown: `security/cpp 800`, `no_error/cpp 800`, `runtime/python 810`, `syntax/cpp 320`,
`syntax/python 100`, `logic/python 50`, `logic/java 40`.

**Gap (khud stats file mein likha hai):** *"security/no_error only (Devign); no C++ syntax/logic
pairs"* — yani C++ ka sirf security aur clean data tha.

### `corpus_v3plus` (102,779) aur `corpus_v4` (122,779)

| | v3plus | v4 |
|---|---|---|
| security | 13,951 | 13,951 |
| logic | 68,575 | 68,575 |
| no_error | 16,353 | 36,353 |
| runtime | 2,300 | 2,300 |
| syntax | 1,600 | 1,600 |
| **synthesised** | **7,500 (7.3%)** | **27,500 (22.4%)** |

v4 mein 20,000 extra `no_error/java` records `fixed_side_of_verified_pair` se aaye (ManySStuBs4J ke
verified pairs ka fix side).

### `repair_v5` (2,375 pairs — CodeT5 ke liye)

| source | asal | kya nikla |
|---|---|---|
| **ManySStuBs4J** | 10,231 records | 9,930 candidate pairs → **4,935 dono side parse hue** |
| **CodeXGLUE code-refinement** | 58,350 rows | **sirf 303 asli** (58,047 placeholder the!) → 35 dono parse |
| **QuixBugs** | 40 Python + Java | 32 java + 40 python, 9 reject |

Total 2,375 pairs, **2,354 trainable** (21 "rewrite" pairs training se nikaal diye — stats file ki
wajah: *"a pair whose fixed side is a different program teaches copying, not repair"*).
Language split: **Java 2,335 · Python 40**.

---

## 4. `corpus_v5` — bana magar use nahi hua

4,306 records (3444/430/432), quotas 700 per (class × language) cell. **Magar:**

* Kisi bhi shipped adapter ne ise train nahi kiya.
* Audit verdict: **`problem`** — *"logic 94.6% Java"*, *"security 100% C++"*.
* 700-per-cell poora karne ke liye cells **generate** karne pade, kyunki asli material nahi tha:

```
syntax/python     available 8    wanted 700
logic/cpp         available 0    wanted 700
security/python   available 0    wanted 700
security/java     available 0    wanted 700
```

Label sources: `curated_vulnerable_pattern 700` (C++ templates), `curated_clean_twin 700`,
`executed_exception:*` ~1,400. Verified dataset pairs sirf **740 + 740**.

---

## 5. Jo download hua magar kaam nahi aaya — saaf saaf

| dataset | haal | wajah |
|---|---|---|
| **Defects4J** (19 MB) | **1 record** | zip mein framework hai, checked-out bug worktrees nahi (`defects4j checkout` + per-project network chahiye) |
| **Devign** (22 MB) | duplicate | 27,318 records CodeXGLUE ke defect corpus ke saath **exact duplicate** nikle, drop kar diye. v2 mein phir bhi 1,600 records isi se aaye (alag mirror) |
| **Big-Vul** | **nahi hai** | license-clear copy nahi mili, zero contribution |
| **Juliet** (22 MB) | 715 duplicates nikle | corpus mein hissa, magar chhota |
| **BugsInPy** (12 MB) | 14 duplicates | chhota hissa |
| **CodeXGLUE refinement** | 58,047 / 58,350 rows **placeholder** | asli sirf 303 rows |

---

## 6. Dobara banane ke command

```bash
python3 ml/datasets/download_all.py --accept-license          # raw data
python3 ml/preprocessing/prepare_dataset.py                    # corpus_v2
python3 ml/training/train_codebert_lowmem.py \
    --data-dir ml/data/processed/corpus_v3plus/classification \
    --output-dir ml/checkpoints/codebert-vX
python3 ml/training/train_codet5_lowmem.py \
    --data-dir ml/data/processed/repair_v5 \
    --output-dir ml/checkpoints/codet5-vX
```

Counts dobara nikalne ke liye:

```bash
python3 -c "import json;print(json.load(open('ml/data/processed/corpus_v2/statistics.json'))['classification']['datasets'])"
```

---

## 7. Honest nateeja

Model **asli datasets par train hua hai** (Devign, CodeXGLUE, QuixBugs, ManySStuBs4J, plus locally
executed/compiled/parsed probes). Koi record fabricate nahi kiya gaya — `corpus_v5` ke generated
cells alag se `synthesised` flag ke saath count hain, aur woh corpus kisi shipped model ne use nahi kiya.

Magar do baatein submission mein saaf likhni chahiye:

1. **Compute ki kami ne data ki kami se zyada nuqsan kiya.** 122,779 records ka corpus tha, model ne
   2,400 dekhe (2%). Adapter achha nahi hai isi wajah se, sirf data ki wajah se nahi.
2. **Class labels ka language se overlap.** `logic` = 94.6% Java, `security` = 100% C++. Yani model
   kuch hadh tak "yeh Java hai ya C++" seekh raha hai, "yeh bug kaisa hai" nahi. Isi liye
   held-out macro-F1 **0.4422** hai magar language-balanced 8 probes par sirf **3–4/8** sahi.

---

## 8. Correction (2026-11-07, baad mein verify kiya)

Is document ke §3 ke numbers — `corpus_v3plus` 102,779 aur `corpus_v4` 122,779 — **un corpora ke
JSONL files mojood nahi hain**. Sirf `statistics.json` bacha hai. Unme se 67,025 `logic/java`
records **ManySStuBs4J** (`sstubs` + `sstubsLarge`) se aaye the, aur woh raw parquets bhi ab disk par
nahi hain (`ml/data/raw/manysstubs4j/` exist nahi karta).

`build_corpus_v3.py` ka `load_manysstubs4j()` missing file par `continue` karta tha — chup-chaap 0
rows return, koi warning nahi. Isliye ek rebuild ne 67,025 records ka `logic/java` 0 kar diya bina
kuch kahe. Woh silent skip ab warning deta hai.

Aaj jo data **verifiably** ban sakta hai woh `ml/data/processed/corpus_v3_verified/` (28,254
classification) aur `corpus_v3plus_verified/` (35,754) mein hai.

Poori detail: **`documentation/DATASET_TOTALS.md`** (§3 mein galti ki correction bhi shamil hai).
