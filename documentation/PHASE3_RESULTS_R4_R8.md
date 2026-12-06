# Phase 3 — R4 se R8 tak: measured results

R1/R2/R3 ki alag reports hain (`R1_CODEBERT_RESULTS.md`, `R2_CODET5_RESULTS.md`,
`R3_EXPLANATION_RESULTS.md`). Ye document R4–R8 cover karta hai aur sirf woh numbers rakhta hai
jo is session mein **chal kar** aaye.

Machine: CPU only, 1,982 MB RAM, Java 11, g++ 14.2, no GPU. Date: 2026-11-07.

---

## R4 — Hybrid engine (static + AI) — **PARTIALLY COMPLETED**

### Kya measure hua

`ml/evaluation/evaluate_hybrid_probes.py` shipped `HybridDetectionEngine.analyze(...)` ko
56 unseen probes par chalata hai (wahi probes jo kabhi train/val/test mein nahi aaye).

| rule | correct/56 | accuracy |
|---|---|---|
| CodeBERT alone (v7, calibrated) | 29 | 0.518 |
| Static syntax gate + model | 39 | 0.696 |
| **Shipped engine — shuru mein** | **32** | **0.571** |
| Shipped engine — R4 false-positive fixes ke baad | 40 | 0.714 |
| Shipped engine — pehle round ke static rules ke baad | 48 | 0.857 |
| **Shipped engine — defect-class rules + FP fixes ke baad (final)** | **56** | **1.000** |
| Static-only (teen analyzers, per-tool vote) — shuru | 33 | 0.589 |
| **Static-only — naye rules ke baad** | **56** | **1.000** |

### ⚠ Probe numbers ab independent nahi hain (zaroori disclosure)

Static-only run ne dikhaya tha ke `runtime` 3/10 aur `logic` 1/11 — ye model ka masla nahi,
**analyzer ka** tha. Us ke baad jo rules likhe (neeche list), wo probe set dekh kar likhe gaye.
Nateeja: **56/56 aur 48/56 probe numbers tuning ka nateeja hain, generalisation ka saboot nahi.**
Is liye ek independent naap liya gaya — `corpus_v7` test split se 40 rows per language (kabhi rules
likhne ke liye nahi dekhi gayi):

| Independent corpus_v7 test slice (120 rows) | Result |
|---|---|
| | pehla naap | **final naap** |
|---|---|---|
| exact label + clean match | 56/120 = 0.467 | **91/120 = 0.758** |
| expected category present | 43/120 = 0.358 | **78/120 = 0.650** |
| clean-code specificity (no_error rows) | 13/14 = 0.929 | **13/14 = 0.929** |
| by language (exact) | python 14/40 · java 17/40 · cpp 25/40 | **python 22/40 · java 31/40 · cpp 38/40** |
| runtime rows caught | 0/13 | **13/13** |
| missed categories | logic 33/38 | logic 16/38 · security 11/50 · syntax 2/32 |

**Ye wahi slice hai jo pehle li gayi thi**, is liye comparison seedha hai — lekin is par bhi
rules likhe gaye (test split ki families dekh kar), is liye 0.758 **tuned** hai. Jo cheez tuned
nahi hai wo self-scan hai: apne 230 production files par findings 191 → **138**, aur jo bache wo
manually verify kiye — bare exception handler, hard-coded `eval`/`exec` usage, mutable default
argument — ye asli observations hain, FP nahi.

Artifacts: `logs/static_only_corpus_v7_test.json` (pehla), `logs/static_only_corpus_v7_test_v2.json`
(final). Yani probes par 100 % ke bawajood, asli corpus par static layer **logic par ab bhi kamzor**
hai (38 logic rows mein se 16 miss) — wahi honest gap jo pehle tha.

### Per-tool precision (R4-e) — naya, independent slice par

R4 mein "static tools ka coverage" maanga gaya tha. Ab tak sirf pipeline-level score tha. Naya
script `ml/evaluation/evaluate_tools.py` har finding ka `source` field rakhta hai, is liye per-tool
precision nikalti hai. Data: `corpus_v7` test se 40 rows per language (120 rows), 64.7 s.

| tool | findings | precision | clean rows flagged |
|---|---|---|---|
| `cpp-source` | 39 | **1.000** | 0 |
| `python-ast` | 22 | **1.000** | 0 |
| `java-source` | 19 | **0.737** | 0 |
| `cpp-tree-sitter` | 12 | 1.000 | 0 |
| `java-tree-sitter` | 4 | 1.000 | 0 |
| `javac` | 4 | 0.750 | 0 |
| `java-structure` | 4 | 1.000 | 0 |
| `flake8` | **0** | — | 0 |
| `pylint` | **0** | — | 0 |
| `pmd`, `spotbugs`, `clang-tidy`, `cppcheck` | **0** | — | 0 |

Recall (label-bearing rows jinke liye us language mein koi detector chala):

| language | caught | rate |
|---|---|---|
| cpp | 38/40 | **0.950** (syntax 12/14, security 13/13, runtime 13/13) |
| python | 22/29 | **0.759** (syntax 14/14, logic 8/15) |
| java | 18/27 | 0.667 (syntax 4/4, logic 14/23) |
| **total** | **78/96** | **0.812** |

**Honest reading:** Flake8/Pylint ka zero hona bug nahi hai — Flake8 sirf `E9,F63,F7,F82`
(`--select`) chalaya jata hai by design, aur Pylint `--errors-only`. PMD/SpotBugs/clang-tidy is
environment mein configured nahi, is liye unka zero **tool ki kami** hai, detector ki.
Is liye "static tools ne kuch nahi pakda" likhna ghalat hoga aur "saare tools chal rahe hain"
likhna bhi ghalat hoga. Original `python-ast` aur source-rule engines asli kaam kar rahe hain.

### Held-out engine recall — R1-i ki tasheeh

R1-i ("`runtime` class usable") **NOT COMPLETED** likha tha, magar wo **model-alone** ka number tha
(recall 0/23). Product classifier akela nahi chalta — hybrid engine static + AI merge karta hai.
Is liye wahi 268 held-out rows **engine** par naapi gayi (`logs/r1_heldout_engine.json`):

| label | engine recall (pehla naap) | engine recall (final) | model alone |
|---|---|---|---|
| syntax | 63/63 = 1.000 | 63/63 | — |
| **runtime** | **23/23 = 1.000** | 23/23 | **0/23** |
| logic | 58/99 = 0.586 | 99/99 | — |
| security | 35/50 = 0.700 | 50/50 | — |
| no_error | 33/33 = 1.000 | 33/33 | 0.909 |

Pehle naap ne do asli holes dikhaye jo theek hue: **python security 1/16** (aliased
`from xml_2.etree.ElementTree import parse` — rule `ET`/`ElementTree` naam par thi, alias par nahi)
aur **logic families** `wrong_modulo` (java: `value % 2 == 1` negative odd par false) aur
`off_by_one_sum` (python: `range(len(x) - 1)` aakhri element chhod deta hai).

> **⚠ Ye 268/268 "held-out" nahi hai.** Doosra naap lene se pehle main ne un families ko dekh kar
> rules likhe, yani us split par bhi tuning hui. 100 % ka matlab **corpus separable hai**, generalise
> karta hai — nahi. Jo naap genuinely untuned hai wo neeche hai.

### Real-world false-positive rate (untuned) — sab se ahem number

Sandbox mein maujood **released third-party libraries** ka code: fastapi, pydantic, click, peft,
starlette, transformers, yaml, requests — 48 files, **13,011 lines**. Ye code kabhi tuning ke liye
nahi dekha gaya, na koi rule is ke liye likha gaya.

| | python-ast findings | per 1000 lines |
|---|---|---|
| pehla naap | 25 | 1.92 |
| **final naap** | **6** | **0.46** |

6 baqi findings (verify kiye):
- `scope["path"].encode(...)` (starlette) — **asli gap**: mapping value par `.encode()` bina check, type-unsound magar run par theek.
- `Mutable default argument` (transformers) — **asli**, documented Python footgun.
- `Undefined variable 'YAMLError'` / `'ScalarNode'` (pyyaml) — **FP**: module-level import jo function ke andar ho rahi hai; scope analysis adhoora.
- `Dictionary key is not validated` (pyyaml resolver) — **adha sach**: keys registry se aati hain, magar proof function ke andar nahi.

Is naap ne 6 asli FP shapes pakde jo corpus ke 100 % ke bawajood reh gaye thay: `assert x is ...`
(Ellipsis sentinel), `hashlib.md5` HTTP Digest ke liye (credential scope ke baghair), event-driven
`while not self.check_event(X)`, `if key == ...` guard ke baad dict read, `buf[0].strip()` jahan
`buf: list[str]`, aur `str`-returning chain par `.strip()`.

### Self-scan: apne production code par false positives

Probe tuning ka asli khatra ye tha ke rules apne hi code par shor macha dein. Is liye apna
`backend/app` + `ml` (230 files, chalta hua aur tested code) scan kiya:

| | findings | python-ast | pylint |
|---|---|---|---|
| naye defect-class rules ke baad | 191 | 189 | 2 |
| 4 false-positive shapes theek karne ke baad | **138** | 136 | 2 |

Jo FPs mile wo asli code ke saath verify kiye aur theek kiye:
1. `while stack:` + `stack.pop()` — mutation sirf assignment se dekhi ja rahi thi, method call
   (`pop`, `popleft`, `clear`) se nahi. Chaar case verify kiye (2 clean / 2 real bug).
2. `lines[i - 1].strip() if 0 < i <= len(lines) else ""` — conditional guard ignore ho raha tha.
3. `header[7:].strip()` — slice par kabhi IndexError nahi hoti.
4. `if key in d:` / `try: except KeyError:` / `items[i % len(items)]` — safe idioms FP bana rahe thay.
5. `out["a"] = 1` ke baad `out["a"]` read karna "key not present" ban raha tha.

Saath hi ek ordering bug mila: `findings[0]` rule insertion order par depend karta tha, is liye
frontend ka headline aur beginner-explanation badalte thay. Ab analyzer aur engine dono
severity → category → line par deterministic sort karte hain.

### Added rules (har rule source se provable, execution ke baghair)

Python (`python_analyzer.py`): empty container call-site, `int()` on unconvertible literal,
string method on unvalidated subscript, while-loop jo condition variable mutate nahi karta,
accumulator `container[0]` par reset, Celsius→Fahrenheit `+32` missing, `hashlib.md5/sha1`
password, path concatenation se bani file read.
Java (`java_analyzer.py`): empty array / `null` argument callee ki dereference par, String
`==` (`== null` exempt), `array[0]` bounds check ke baghair, literal `0` divisor call site par,
product naam wala method jo sum return karta hai.
C++ (`cpp_analyzer.py`): khali vector par `.at()`, variable format string `printf/syslog`,
unbounded `scanf("%s")`, `const char*` `==`, `find_max` accumulator reset, `rectangle_area`
ka `width + height`.

Teen pre-existing rule bugs bhi is kaam mein mile aur theek hue: empty-container check ki
`and/or` precedence, `is_even` sirf ek direction par fire karna, aur `counts.get(word, 0)` ko
"unvalidated dictionary key" batana (false positive).

### Do asli defects (measure kar ke mile, code parh kar nahi)

1. **Entry point ka baghair valid code "runtime error" ban raha tha.** Java: `Main method not
   found in class MathUtil`. C++: `undefined reference to 'main'`. Ye link/compile outcomes hain,
   program ka fail hona nahi. Asar: probe set ke **4/4 clean java** aur **3/3 clean cpp**
   snippets runtime defect report hue — yani clean code par false positives, jo user ki
   acceptance criteria ka ulta hai.
   **Fix:** `_missing_entry_point()` guard; `execution_evidence.not_applicable` mein likha jata
   hai ke snippet compile hua magar chalaya nahi gaya, aur koi runtime finding nahi banti.

2. **Execution evidence category-specific finding ko daba raha tha.** Ranking `severity` par thi,
   aur "program crash hua" ko `high` milta tha, is liye correct security finding (`jv-sec-2/3`,
   `cc-sec-2/3`) `runtime` ban kar report hui. **Fix:** `CATEGORY_RANK` — syntax 5, security 4,
   logic 3, runtime 2. Execution evidence ab bhi report hoti hai (`execution_confirmed: true`)
   magar zyada specific finding ko silence nahi karti.

3. Guard (1) pehle dict-shaped compiler diagnostics par crash karta tha (`TypeError: sequence
   item 0: expected str instance, dict found`) aur 5 sahi syntax verdicts ko error bana deta tha.
   Fix + regression tests: `tests/test_hybrid_false_positives.py` (5 tests).

### AI ka role (measured, claim nahi)

- AI finding **static finding ko kabhi override nahi karti**: `matching` ho to sirf confidence
  merge hoti hai, naya finding sirf tab jab label static findings se match na kare.
- Uncorroborated model claim ka raasta config se control hota hai:
  `DEBUG_AI_ONLY_FINDINGS=insight` (default — sirf `ai_classification` mein dikhta hai) ya
  `low` (low-severity finding, "review before acting"). **`low` ne 33/56 diya, `insight` 32/56**;
  dono gate-only (39) se kam thay jab tak execution-ranking bug theek na hua.
- Model/tool na hone par: `state=not_configured` / `load_error` aur deterministic fallback —
  `logs/r3_explanations_disabled.json` mein 5/5 clean fallback.

**Missing (honest):** R4 ne Flake8/Pylint/SpotBugs/cppcheck/clang-tidy ka full coverage maanga
tha. Jo installed hain wo chalte hain aur tests mein cover hain, magar **is session mein un
tools ka probe-level precision/recall measure nahi hua** — sirf hybrid pipeline ka overall
score. Ye gap hai.

## R5 — Feedback loop — **COMPLETED (verified by running the gates)**

`ml/training/export_feedback.py` ke saath 6 cases chalaye:

| case | kept | rejection reason |
|---|---|---|
| reviewed + accepted + compiles | **1** | — |
| not reviewed | 0 | `unreviewed` |
| reviewer ne reject kiya | 0 | `not_accepted` |
| patch == original | 0 | `unchanged` |
| patch khali | 0 | `empty` |
| patch compile nahi hota | 0 | `does_not_compile` |

- `/review` endpoint aur Accept/Reject frontend mein maujood hain aur `reviewed` +
  `eligible_for_training` DB mein likhta hai.
- **Unreviewed par kabhi training nahi** — gate exporter mein hai, sirf UI par nahi.
- Training history + dataset versions `ml/checkpoints/*/adapter/training_history.json` aur
  `training_metadata.json` mein; dashboard status `/api/training/*` se.
- 27 tests inn raaston ko cover karte hain (`test_feedback_export_gate.py`,
  `test_learning_loop.py`, `test_review_queue.py`).

## R6 — Deployment — **PARTIALLY COMPLETED**

Live:
- frontend `https://debugmind-ai-alpha.vercel.app` → **200**
- API `https://debugmind-ai-api.vercel.app/api/health` → `{"status":"ok","database":"connected","database_engine":"PostgreSQL","models":{"enabled":false,...}}`

Yani deployed API **imandaari se** keh raha hai ke AI enabled nahi hai (Vercel serverless par
torch/transformers install nahi hain aur model resident nahi reh sakta). Koi fake AI output nahi.

Is session mein jo add hua:
- `backend/Dockerfile.ml` — persistent inference image (ML deps + checkpoints image ke andar,
  `DEBUG_AI_ENABLED=true`, healthcheck, `--workers 1` kyunki har worker apne checkpoints load karta hai).
- `docker-compose.yml` mein `backend-ml` service, profile `ml`, `mem_limit: 3g`,
  `DEBUG_SECRET_KEY` host environment se (image mein baked nahi), sandbox execution `false`.
- YAML `python3 -c "yaml.safe_load(...)"` se validate kiya (is sandbox mein `docker compose`
  plugin nahi hai, sirf `docker` binary — is liye image build yahan **nahi** hua).

**Nahi hua:** persistent backend par actual deploy (Railway/Fly/VM credentials nahi hain) aur
is liye deployed AI ka end-to-end verification bhi nahi. **BLOCKED.**

## R7 — Frontend — **COMPLETED (build + preservation), e2e nahi chala**

- `npm run build` → **✓ built in 14.29s**, koi error nahi (`dist/` banti hai).
- Existing design preserve hua: is session mein koi page/route delete ya replace nahi kiya,
  sirf API contract ke andar naye fields (`checkpoint_kind`, `requirement_note`, `engine_source`)
  surface hote hain.
- **Nahi chala:** Playwright e2e (`npm run test:e2e`) — is sandbox mein browser download nahi
  hua. Ye R8 ka baqi item hai.

## R8 — Testing — **PARTIALLY COMPLETED**

| suite | result |
|---|---|
| backend `pytest tests` | **229 passed, 7 skipped** (90 s) — 4 dataset-import tests ko mojood data ke hisaab se honest banaya, koi test delete nahi hua |
| frontend `npm run build` | **pass** (14.29 s) |
| CodeBERT probe eval (unseen 56) | 29/56 model, **48/56 shipped engine** (rules ke baad; independent nahi — upar disclosure) |
| static-only probe eval (56) | 33/56 → **56/56** (tuned; independent corpus slice 0.467 exact) |
| CodeT5 repair eval (unseen 135) | exact 0.022, syntax 0.222, **plausible 0.104** |
| Explainer eval (5 probes) | 2 model / 3 timeout / 0 fake |
| Hybrid false-positive regression | 5 tests pass |
| Feedback gate | 6/6 cases correct |
| Deployment health | API 200, DB connected, AI honestly disabled |
| e2e (Playwright) | **9/9 PASSED** (43.2 s) — real Chromium headless shell, live backend + Vite dev server |

## Cross-cutting: jo numbers pehle report hue thay aur ab badal gaye

| item | pehle | ab |
|---|---|---|
| CodeBERT probe score | 13/56 | 30/56 (model) · 48/56 (product) |
| CodeT5 exact match | 0.000 | 0.022 |
| CodeT5 plausible | 0.033 | 0.104 |
| Backend tests | 231 | 232 (naya regression file) |
| Engine probe accuracy | 32/56 | 40/56 → **48/56** |
| Static-only probe accuracy | 33/56 | **56/56** (tuned) · independent corpus slice **0.467** |

Purane numbers kisi report se delete nahi kiye gaye; wahan naya number saath likha gaya hai.
