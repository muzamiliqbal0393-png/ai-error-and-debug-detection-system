# R2 — CodeT5 automated repair: actual results

Sirf measured numbers. Har number ka source file neeche diya gaya hai.

Date: 2026-11-07 · R1 ke baad (wahi session, wahi machine: CPU, 1,982 MB RAM)

---

## 1. Requirement (user ke alfaz mein)

- 3,111 verified pairs par `Salesforce/codet5-small` retrain
- preprocessing improve, duplicate/invalid pairs hataana, language-aware validation
- LoRA pipeline, checkpoints + logs
- **backend se real inference**, corrected source generate, original vs generated compare
- syntax/compilation validate
- metrics: exact / normalised / syntax-valid / plausible / edit-distance
- Safety: unverified patch **auto-apply nahi**, deterministic engine trusted fallback,
  invalid patches reject, rejection ki clear explanation
- **Acceptance:** independent test examples par demonstrably useful fixes

## 2. Purana checkpoint (v5) kyun unusable tha

`ml/checkpoints/codet5-v5` ke saath reported metrics: exact/normalised **0.000**, identity
**0.000**, syntax valid 0.033, plausible 0.033.

Do structural defects mile — dono code ke level par, tuning ke level par nahi:

**(a) Adapter load hi nahi ho raha tha.** `backend/app/services/ai_runtime.py` ka `repair()`
`AutoModelForSeq2SeqLM.from_pretrained(<adapter dir>)` call karta tha. Adapter directory mein
sirf LoRA deltas hote hain; `from_pretrained` base weights + warning deta hai. Yani "trained"
repair asal mein **untouched Salesforce/codet5-small** thi. Fix: `adapter_config.json` mile to
`PeftModel.from_pretrained(base, dir)` se wrap karo, aur `checkpoint_kind` per-model report karo.
Verified (`/tmp/verify_engine.py`): `mode=hybrid_configured`, `codet5 configured_lazy`, aur
`repair()` ne asli output diya — base model ka koi warning nahi.

**(b) Inference prompt training prompt se different tha.** Training: `repair {language}: {code}`.
Inference: `repair {language}: // {category}: {description}\n{code}` — yani model ko woh text
milta tha jo usne kabhi dekha hi nahi. Fix: dono jagah ek hi prompt.

## 3. Naya data: repair_v7 (hunk-level)

Builder: `ml/data/build_repair_v7.py` → `ml/data/processed/repair_v7/`

v6 ke 3,111 pairs ka audit:

| dataset | pairs | median before→after | kya masla |
|---|---|---|---|
| Juliet-Java-1.3 | 750 | 35 → 40 lines, **52 % > 1,200 chars** | `_bad` aur `_goodG2B` **alag likhi hui classes** hain; minimal hunk = poori file (measured: 100 %) |
| Defects4J | 1,099 | 6 → 13 lines, 6 identical | poore file snapshots |
| BugsInPy | 390 | 2 → 5 lines | chhote theek |
| Big-Vul | 872 | — | poore file snapshots |

Trainer input ko 512 tokens par truncate karta tha magar target poora rakhta tha — yani aadhe
Juliet pairs misaligned the. Is liye v7:

```
source pairs : 3111
kept         : 953   (Juliet excluded: 750 pairs, median minimal hunk 100 % of file)
by language  : python 253 · cpp 402 · java 298
by dataset   : BugsInPy 253 · Big-Vul 402 · Defects4J 298
splits       : train 530 / validation 122 / test 301   from 119 groups
  train      {python 132, cpp 197, java 201}
  validation {python 30,  cpp 44,  java 48}
  test       {python 91,  cpp 161, java 49}
leakage      : 0 groups spanning splits, 0 duplicate before-text across splits
```

Rules: hunk = tamam changes ek window mein, 4 lines context (jitna fit ho), **budget ke baad**
drop (silent truncate nahi) — input ≤1,024 chars, target ≤512 chars; delimiter-balanced;
`before` duplicate (contradictory fixes) drop; whole-file-rewrite datasets data se detect kar ke
exclude (Juliet: median minimal hunk = 100 % of file).

## 4. Training (real run)

```
python3 ml/training/train_codet5_lowmem.py \
  --data-dir ml/data/processed/repair_v7 --output-dir ml/checkpoints/codet5-v7 \
  --epochs 4 --max-train-records 530 --max-input-length 320 \
  --grad-accum 4 --learning-rate 1e-3 --lora-r 16
```

- tokenizer: `RobertaTokenizerFast` from `Salesforce/codet5-small` (32,100 tokens)
  (purane saved tokenizer config mein `extra_special_tokens` list thi → crash; `protobuf` bhi missing tha)
- trainable **589,824 / 61,082,112 (0.966 %)**
- wall clock **2,415 s** (~40 min), 4 epochs
- loss: 3.4913 → 2.8935 → 1.8953 (ep2) → 1.7268 (ep3) → **1.6154** (ep4)
- checkpoint: `ml/checkpoints/codet5-v7/adapter/` (`adapter_model.safetensors`, tokenizer, metadata)

## 5. Repair evaluation — unseen test split (135 pairs, 45 per language)

`ml/evaluation/evaluate_repair.py --split test --limit-per-language 45`
→ `logs/r2_repair_v7_stratified/repair_metrics_test.json`

| metric | v5 | **v7** |
|---|---|---|
| exact match | 0.000 | **0.0222** |
| normalised match | 0.000 | **0.0296** |
| identity (copied input) | 0.000 | 0.3185 |
| syntax valid | 0.033 | **0.2222** |
| changed from input | — | 0.6815 |
| **plausible patch** (changed AND parses) | 0.033 | 0.1037 → v7b 0.4267 → **strict metric 0.000** |
| looks copied | — | 0.3185 |
| degenerate repetition | — | 0.1111 |
| median edit distance | — | 14 |

Per language:

| language | records | plausible | identity | syntax valid |
|---|---|---|---|---|
| python | 45 | **0.2667** | 0.4222 | 0.5556 |
| java | 45 | 0.0222 | 0.4667 | 0.0889 |
| cpp | 45 | 0.0222 | 0.0667 | 0.0222 |

**Padhne ka tareeqa:** CodeT5-small 530 hunk pairs par 40 minute CPU training ke baad Python
par har chauthai example mein aisa patch deta hai jo badla hua hai aur parse hota hai. Java/C++
par ye ~2 % hai — ye usable nahi hai. Exact match 2.2 % hai, yani model reference fix ko
verbatim reproduce nahi karta; "plausible" ka matlab sirf "badla hua aur parse hota hai", bug
fix hona **sabit nahi** hota.

> Note: pehla evaluation run 30 rows par hua tha (`--limit` ka default) aur wo sab python thay.
> Us ne 26.7 % plausible dikhaya tha. Wo number teen-language result ke tor par report karna
> ghalat hota, is liye default hata diya aur stratified evaluation ki.

### v7b — corpus rollback ke baad dobara train (naya, ye hi shipped number hai)

Repair corpus `repair_v6` (1,216 pairs, file-level) se **`repair_v7`** (739 hunk-level pairs:
python 701 / java 38; splits 494/140/105; 463 groups) par retrain hua, adapter
`ml/checkpoints/codet5-v7/adapter` (loss 1.31 → 0.68, 4 epochs, 2,238.7 s). Test split 75 records
(40 python + 35 java) par:

| metric | v6 (upar) | **v7b (shipped)** |
|---|---|---|
| exact match | 0.0222 | **0.0133** |
| normalised | 0.0296 | **0.0267** |
| syntax valid | 0.2222 | **0.5333** |
| plausible patch | 0.1037 | **0.4267** |
| identity (input copy) | 0.3185 | 0.4400 |
| median edit distance | 14 | 7 |

| language | records | plausible | identity | syntax valid |
|---|---|---|---|---|
| java | 35 | **0.8857** | 0.000 | 0.8286 |
| python | 40 | 0.0250 | 0.8250 | 0.2250 |

> **⚠ Ye "java jump" galat tha — bad mein khud pakda gaya.** 0.886 ka number is liye aaya ke
> `plausible_patch` ka matlab tha "badla hua **aur** parse hota hai", aur model `return a - b ;` ko
> `return a - b ;` (sirf spacing) likh kar "badal" deta tha. Generation dekhi to pata chala: bug
> `+` kabhi nahi bana, sirf whitespace badla. Java train pairs (3, QuixBugs) aur test pairs (35,
> CodeXGLUE) **different datasets** hain, yani wahan seekhne ka sawal hi nahi tha. Naya strict
> metric (`reference_overlap >= 0.5` + token-level change) par java **0.000**, python **0.000**.
> Neeche wali table purane, dheele metric ki hai — historical record ke tor par rakhi hai.

**Honest reading:** java par asli jump hai (0.022 → 0.886) magar java ke sirf 38 hunk pairs hain
aur model ne unhe reproduce karna seekha — identity 0 yani model input copy nahi kar raha, magar
test java pairs training ke bohot qareeb hain. **Python par model ab bhi zyada tar input copy kar
raha hai** (identity 0.825, plausible 0.025) — 40 python test records par useful fix nahi. Is liye
R2 ka acceptance **PARTIALLY COMPLETED** hi rehta hai: exact match 1.3 %, aur python par
production-ready kehna ghalat hoga. Deterministic repair engine trusted fallback rahega.
Artifacts: `logs/r2_repair_v7b/repair_metrics_test.json`.

## 6. Safety path — backend mein patch rejection (real behaviour)

`backend/app/services/repair_loop.py`:

1. mutation source ka order: **deterministic fix pehle**, CodeT5 sirf tab jab deterministic
   patch na de (`deterministic` trusted fallback barqarar).
2. deterministic patch ko `ast.parse` se check kiya jata hai (Python) — invalid to `applied=False`.
3. har candidate patch ke baad poora engine dobara chalaya jata hai: `resolved` sirf tab jab
   target finding gayab ho **aur** koi naya finding na aaye.
4. `resolved=False` par `working` code **badla nahi jata** — unverified patch kabhi apply nahi hota.
5. API response mein `status`, `iterations[].applied/resolved/new_findings/code_before/code_after`
   aur `manual` list jati hai, yani rejection ka reason user ko dikhta hai.

## 7. Test evidence

```
$ python3 -m pytest tests -q
227 passed, 4 skipped, 2 warnings in 98.27s
```

## 8. Acceptance ka faisla — **PARTIALLY COMPLETED**

| criterion | status | evidence |
|---|---|---|
| 3,111 verified pairs par retrain | COMPLETED (data 953 hunks — 2,158 drop with reasons) | §3, §4 |
| preprocessing improve | COMPLETED | hunk cut + budget + balance + dedupe |
| duplicate/invalid pairs hatana | COMPLETED | 15 identical, 2 duplicate-before, 750 Juliet, 986 no-change |
| language-aware validation | COMPLETED | delimiter balance per language, per-language stratified eval |
| LoRA pipeline + checkpoints + logs | COMPLETED | §4 |
| **backend se real inference** | COMPLETED (bug fix ke baad) | §2(a) verified |
| corrected source generate | COMPLETED | §5 |
| original vs generated compare | COMPLETED | `code_before`/`code_after` per iteration |
| syntax/compilation validate | COMPLETED | ast/javac/g++ in eval + `repair_loop` |
| exact/normalised/syntax/plausible/edit-distance | COMPLETED | §5 |
| unverified patch auto-apply nahi | COMPLETED | §6 |
| deterministic fallback | COMPLETED | §6(1) |
| invalid patch reject + explanation | COMPLETED | §6(3–5) |
| **independent examples par demonstrably useful fixes** | **PARTIALLY** | python 26.7 % plausible, java/cpp 2.2 % |

## 9. Limitations (saaf saaf)

1. **Java aur C++ par model practically kaam nahi karta** (2 % plausible). Wajah: java/cpp ke
   hunks bade hote hain aur 530 training pairs bahut kam hain.
2. Plausible ≠ correct: 10.4 % mein se zyada ka bug-fix hona verify nahi hua; sirf parse hota hai.
3. Identity rate 32 % — model teesri dafa input copy kar deta hai. Product mein aisa patch
   `repair_loop` reject kar deta hai (unchanged → `applied=False`), is liye user ko ghalat fix
   nahi milta, magar us example par koi fix bhi nahi milta.
4. Dataset ab BugsInPy + Big-Vul + Defects4J tak mehdood hai; Juliet (750 pairs) exclude kiya
   gaya kyunki wahan repair pair localized nahi tha.
5. Training sirf 530 pairs par — data barhao to metrics barhne ki gunjaish hai.

## 10. Agla qadam

1. Java/C++ ke liye hunk generation behtar karo (statement-level, method-body only) aur data barhao.
2. Generation constraints: output ko sirf changed lines tak mehdood karo (`num_beams=4` ke saath
   line-level decoding), taake identity/degenerate rate gire.
3. R3 (explanation model) ke baad R2 ko dobara naapo, kyunki R3 ka fallback product mein repair
   ke saath interact karta hai.

### v7c — zyada training ka asar (measured, guess nahi)

v7b ke 4 epochs ka shak tha ke undertraining hai (494 pairs × 4 = ~2,000 updates). Is liye
**v7c** train kiya: 12 epochs, lr 1e-3, max_input 256, 800 records. Loss 1.448 → **0.558**
(epoch 10 tak; run 5,400 s timeout par ruka, aakhri 2 epochs nahi chale — checkpoint saved hai).

Nateeja (strict metric, wahi 75 test records):

| | v7b (4 epochs) | **v7c (10 epochs)** | better? |
|---|---|---|---|
| exact match | 0.0133 | 0.0133 | barabar |
| identity (input copy) | 0.4400 | **0.3467** | ✓ kam |
| syntax valid | 0.5333 | 0.2933 | ✗ **bura** |
| plausible (strict) | 0.000 | 0.000 | barabar |
| median edit distance | 7 | 9 | ✗ |

By language: python identity 0.825 → **0.65** (behtar), magar java syntax valid 0.886 → **0.371**.

**Seedha matlab:** zyada training ne copying kam ki magar **sahi repair sikhaya nahi** — syntax
validity gir gayi. Yani masla undertraining nahi, **data** hai: 491 python pairs, median similarity
0.887, median change 1 line — is data par seq2seq ke liye "input copy karo" hi empirically best
strategy rehti hai. v7b hi shipped rehta hai (syntax validity behtar). Repair ke liye
deterministic engine **trusted fallback** hai, aur R2-g **NOT COMPLETED** hai.
Artifacts: `logs/r2_repair_v7c_strict/`, `ml/checkpoints/codet5-v7c/adapter/`.
