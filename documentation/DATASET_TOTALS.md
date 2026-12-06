# Total dataset kitna hai

**Verified: 2026-11-07 · repo HEAD `9408087` + aaj ka corpus audit**

Teen alag sawal hain, teen alag jawab. Galti inhe milane se hoti hai.

---

## 1. Disk par data

| | size | files |
|---|---|---|
| `ml/data/raw/` (downloaded) | **82 MB** | 9,766 |
| `ml/data/processed/` (built) | **≈141 MB** | 30 |
| **Total `ml/data/`** | **≈223 MB** | ~9,800 |

### Raw breakdown

| dataset | size | files | corpus mein aaya? |
|---|---|---|---|
| Juliet | 22 MB | 3,273 | 715 duplicate → drop |
| devign | 22 MB | 3 | **haan** — 27,304 records (sabse bara contributor) |
| Defects4J | 19 MB | 3,568 | **1 record** (framework zip, bug worktrees nahi) |
| BugsInPy | 12 MB | 2,365 | 14 duplicate → drop |
| codexglue_refinement | 5.7 MB | 3 | **nahi** — 58,311 rows mein 656 asli, unme se javac 3/64 pass |
| QuixBugs | 2.7 MB | 554 | **haan** — 90 pairs |
| **manysstubs4j** | **0 MB** | **0** | **haan tha — magar ab disk par nahi** ⚠️ |

---

## 2. Har corpus: statistics vs file

| corpus | size | actual jsonl | statistics kehta hai | status |
|---|---|---|---|---|
| `corpus_v2` | 5.4 MB | **5,106** | 2,920 / 2,290 | ⚠️ 104 ka farq |
| `corpus_v3` | 8 KB | **0** | 95,279 | ❌ **files nahi** |
| `corpus_v3plus` | 8 KB | **0** | 102,779 | ❌ **files nahi** |
| `corpus_v4` | 8 KB | **0** | 122,779 | ❌ **files nahi** |
| `corpus_v5` | 3.1 MB | **5,770** | 4,306 / 1,464 | ✅ match |
| `repair_v5` | 1.6 MB | **2,354** | 2,375 | ⚠️ 21 drop |
| `quixbugs` | 1.2 MB | **180** (90 unique) | 90 | ✅ match |
| `feedback` | 48 KB | **23** | — | ✅ |
| `corpus_v3_verified` *(naya)* | 63 MB | **28,404** | 28,254 | ✅ match |
| `corpus_v3plus_verified` *(naya)* | 65 MB | **35,754** | 35,754 | ✅ match |

**Files ki shakal mein jo data asal mein mojood hai: ≈77,600 jsonl lines (≈62,000 unique records).**

---

## 3. Aaj kya pata chala — aur ek galti jo maine ki

### 3a. `corpus_v3` / `v3plus` / `v4` ki files gayab hain

Teeno directories mein **sirf `statistics.json`** hai — 8 KB. JSONL splits kahin nahi: ZIP mein bhi
nahi, git mein bhi nahi (`ml/data/processed/*` gitignored hai). Yani jin do checkpoints ko
"1 lakh records par train" kaha gaya, unka data reproduce nahi ho sakta.

Rebuild ki pehli koshish crash hui:

```
compiling 58351 whole-file java pairs ...
OSError: [Errno 28] No space left on device
```

`javac` batch compile 58,351 temp `.java` files likhta hai, aur `/tmp` yahan **992 MB ka tmpfs** hai.
`TMPDIR=/var/tmp/dmbuild` (17 GB free) set karke build poora hua.

### 3b. Rebuild ne 67,025 records reject kar diye — aur pehle maine iski wajah galat batayi

Rebuilt corpus mein `logic/java` **67,025 se 0** ho gaya, aur `javac` ne `kept 0 / 58351` kaha.

**Maine pehle kaha tha ke woh CodeXGLUE placeholders hain. Yeh galat tha.** Aapke apne
`documentation/ML_V3_RESULTS.md` mein saaf likha hai:

| Source | Raw rows | Used in v3 | Why rest dropped |
|---|---|---|---|
| **ManySStuBs4J** `sstubs` + `sstubsLarge` | 74,154 | **67,025** | remainder fails javac *parse* check |
| CodeXGLUE code-refinement | 58,311 | **0** | 98.9% identifier-masked (`METHOD_1`), 656 real, javac 3/64 |

To 67,025 **ManySStuBs4J** se aaye the, CodeXGLUE se nahi. Maine galti se CodeXGLUE ki wajah
ManySStuBs4J par lagā di. Correction yeh hai:

**Asli wajah:** ManySStuBs4J ka raw data (74,154 rows) **ab disk par nahi hai** —
`ml/data/raw/manysstubs4j/` exist nahi karta. `build_corpus_v3.py` `load_manysstubs4j()` mein
`if not path.exists(): continue` likhta hai, yani **missing data par silently zero return** karta hai
bina warning ke. Isliye rebuild ne 0 rows liye aur `logic/java` 0 ho gaya.

Yeh silent-skip ek asli bug hai builder mein.

### 3c. Isliye maine rebuild alag rakha, purana overwrite nahi kiya

- `corpus_v3/`, `corpus_v3plus/`, `corpus_v4/` — **original, statistics-only** (jaisa tha)
- `corpus_v3_verified/`, `corpus_v3plus_verified/` — **naya, files ke saath**, sirf woh data jo aaj
  verifiably bana (Devign 27,304 + runtime 800 + C++ syntax 69 + Python syntax 31 + QuixBugs 50 +
  7,500 synthesised)

Purane numbers ko maine delete nahi kiya, kyunki unhe delete karna unhe jhootha sabit karna nahi
hota — sirf chhupana hota.

---

## 4. Fine-tuning mein asal mein kitna use hua

| checkpoint | corpus | records | cap | % |
|---|---|---|---|---|
| `codebert-v2-balanced` | corpus_v2 | 2,252 | sab | 100% |
| `codebert-v3plus` | corpus_v3plus | 2,000 | 2,000 | 2% of 102,779 |
| `codebert-v4` | corpus_v4 | 2,400 | 2,400 | 2% of 122,779 |
| `codet5-v2` | corpus_v2/repair | 100 | 100 | 4.4% |
| `codet5-v3` | corpus_v2/repair | 400 | 400 | 17.5% |
| `codet5-v5` | repair_v5 | 900 | 900 | 38% |

**Total fine-tuning records ≈ 8,052 · har checkpoint 1 epoch (codet5-v5: 2).**

---

## 5. Chhota sa table jo viva mein kaam aayega

| sawal | jawab |
|---|---|
| Total downloaded raw | **82 MB**, 6 datasets |
| Total processed | **≈141 MB** |
| Total `ml/data` | **≈223 MB** |
| Kitne records asli files mein | **≈62,000** |
| Kitne records fine-tuning mein | **8,052** |
| Kitne datasets ne contribute kiya | **4** (Devign, QuixBugs, ManySStuBs4J, + local probes) |
| Kitne download hue magar 0 contribute | **3** (Defects4J, BugsInPy, Juliet ≈ 53 MB) |
| Kitna data ab recoverable nahi | **ManySStuBs4J ka 74,154 raw rows** ⚠️ |

---

## 6. Ek line ka jawab

**Raw 82 MB · processed 141 MB · total 223 MB.**
**Asli records ≈62,000. Fine-tuning mein 8,052.**

Aur ek honest baat jo submission se pehle fix karni chahiye: **ManySStuBs4J raw 74,154 rows disk par
nahi hain**, magar `statistics.json` unke 67,025 records claim karta hai. Woh data ek waqt par tha —
abhi nahi. Ise ya dobara download karein, ya `statistics.json` mein `data_available: false` mark
karein.

---

## 7. Update (2026-11-07, later): BugsInPy now contributes — 76 Python repair pairs

Earlier in this document BugsInPy was listed as contributing nothing, on the grounds that it ships
patches and not source trees. That reasoning was right about **classification** and wrong about
**repair**: a unified diff already contains the before and after of every changed line plus three
lines of context, which is exactly the `(buggy_code, fixed_code)` shape a repair model trains on.

`ml/data/build_bugsinpy_repair.py` reconstructs those pairs:

| | count |
|---|---|
| bug directories with `bug_patch.txt` | 501 |
| patches with a real diff | 500 |
| usable pairs after validation | **76** |
| train / validation / test | 68 / 4 / 4 |
| projects represented | 13 |

Where the other 424 went, and why they were dropped:

| reason | count |
|---|---|
| fixed side does not parse even as a fragment | 424 |
| multi-hunk or multi-file patch (not merged by guesswork) | (subset of the above) |

### A mistake I made and corrected in the same session

The first run reported **270 pairs, 248 of them labelled `syntax_repair`**. That label was an
artifact of the parser, not a property of the data: a diff hunk is usually *indented function body*,
so a bare `ast.parse` rejects it whether or not a bug is present. Labelling every such hunk
"syntax repair" would have put 248 fabricated examples into a training corpus.

Fixed by parsing each side under three wrappers (as-is, dedented, wrapped in a function) before
deciding. The corrected corpus contains **76 `logic_change` pairs and 0 `syntax_repair`**, because
once fragments parse correctly, none of these hunks is actually a syntax error — BugsInPy bugs are
mostly semantic.

`tests/test_bugsinpy_repair_corpus.py` now pins this: every fixed side must parse, no pair may be a
no-op, and a record labelled `syntax_repair` must have an unparseable buggy side.

### What this changes in the tables above

| | before | after |
|---|---|---|
| datasets contributing to any corpus | 4 | **5** |
| datasets downloaded and contributing nothing | 3 (Defects4J, BugsInPy, Juliet) | **2 (Defects4J, Juliet)** |

**Honest limit:** these are changed-lines-plus-context snippets, not whole files. Whole-file Python
repair pairs still need `bugsinpy-checkout` and network access, which this host does not have.
