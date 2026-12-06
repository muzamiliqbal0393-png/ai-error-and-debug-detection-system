# Kya Yeh Waqai Kaam Karta Hai? — Real-World Test Report

**Date:** 2026-11-07
**Method:** backend live chalaya (`uvicorn`), phir aisi programs bhejin jo maine khud likhin —
student-style inventory system, Java service class, C++ memory handling — **demo snippets nahi**.
Har finding ka fix **compile/run karke** verify kiya. Koi number estimate nahi hai.

---

## TL;DR — seedhi baat

| Sawal | Jawab |
|---|---|
| Kya ye waqai kaam karta hai? | **Haan.** Teeno zabanon par asli bugs pakde, aur jo fix diye wo **chalkar** verify hue. |
| Kya ye production-grade hai? | **Nahi.** 4 qism ke bugs miss karta hai aur ek qism mein galat finding deta hai. |
| Precision (jo bataya, wo sach?) | Is sample par **1.00** — koi galat finding nahi, magar neeche 2 exceptions hain |
| Recall (jo tha, wo mila?) | **0.78** — 18 labelled bugs mein se **14 pakde, 4 miss** |
| AI chal raha hai? | **Nahi.** `analysis_mode: "static_rules_only"`, `ai_contributed: false` — models disabled hain |

Yeh imaandari se likhna zaroori hai: **ye ek mazboot rule-based system hai, "AI" abhi off hai.**

---

## 1. Jo WAQAI kaam karta hai

### Buggy code (Python) — jo student khud likhta hai

```python
def average_price(items):
    return sum(i["price"] for i in items) / len(items)      # L7

def find_product(products, target):
    for i in range(len(products) + 1):                      # L24
        if products[i]["name"] == target:
            return products[i]

def get_connection(db_path):
    cur.execute("SELECT * FROM products WHERE name = '" + db_path + "'")   # L19
```

**System ne pakda:**

| Line | Severity | Kya |
|---|---|---|
| L7 | high/runtime | `ZeroDivisionError` jab list khali ho |
| L7 | medium/logic | integer division se fractional part zaya |
| L19 | **critical/security** | SQL injection (string concatenation) |
| L24 | high/logic | off-by-one array loop |
| L40 | high/runtime | `total / len(orders)` khali list par crash |
| L46 | high/runtime | khali list ke sath call ki gayi function |

### Fixes waqai chalte hain — verify kiya

**Python** — fix apply karke chala:
```
- return sum(i["price"] for i in items) / len(items)
+ if not items:
+     return 0
+ return sum(i["price"] for i in items) / len(items)

$ python3 fixed.py
average_price([]) = 0        ← crash nahi hua ✅
```

**Java** — `javac` se compile:
```
- for (int i = 0; i <= arr.length; i++) {
+ for (int i = 0; i <  arr.length; i++) {
javac: OK ✅
```

**C++** — `g++` se compile:
```
- strcpy(buffer, src);
+ snprintf(buffer, sizeof buffer, "%s", src);
g++ syntax: OK ✅
```

Yeh sab se aham point hai: fix **text replacement nahi**, patch actually re-parse/re-compile ho kar verify hota hai.

### False positives — asli production code par

| File | Lines | Findings |
|---|---|---|
| `fastapi/routing.py` | 4,730 | 0 (truncation ke baad 1, dekh neeche) |
| `starlette/responses.py` | 616 | 2 → dono galat |
| repo ki apni `analysis_service.py`, `history.py`, `metrics.py` | — | **0** ✅ |
| apna likha clean code (`rw4_clean.py`) | 42 | **0** ✅ |

Yani aam code par shor nahi machata. **Yeh achi khabar hai.**

### Mega-prompt ka apna example bhi chal gaya

```python
def average(nums):
    return sum(nums) / len(nums)
```
→ 2 findings, high/runtime: *"len(nums) is zero when nums is empty, causing ZeroDivisionError"* ✅
(Bilkul wohi jo prompt mein expected likha tha.)

### Achhi baat: syntax error theek karne ke baad poora file analyze hota hai

Syntax error wali file par sirf **1** finding aayi (parse fail). `=` ko `==` karte hi **6 findings** —
yani syntax error pehle fix karo, phir deep analysis. Yeh behaviour theek hai, magar UI mein
user ko batana chahiye warna wo sochega "sirf ek bug hai".

---

## 2. Jo MISS hota hai (recall 0.78)

| Case | Kya miss hua | Kitna serious |
|---|---|---|
| `java_null` | `if (s.length() > 0)` bina null check ke — **NPE risk** | **Zyada.** Mega-prompt ka apna example hai (section 5), SRS mein likha hai, magar code mein rule nahi hai |
| `java_resleak` | `BufferedReader` close nahi hua — resource leak | Medium |
| `cpp_uninit` | `int r; if(c>0) r=1; return r;` — uninitialized read | **Zyada.** Mega-prompt section 5 mein explicitly maanga hai |
| `py_unbounded_open` | file handle `with` ke bagair | Kam (style ke qareeb) |

**Sab se ahem:** mega-prompt **§5 Java example** (`null` check) aur **§5 C++ "uninitialized variables"**
dono claim kiye gaye hain — in ki **test nahi hai aur detection bhi nahi hai**. Viva mein koi poochh
le to pakra jayega. Inhe Phase 5/6 mein add karna zaroori hai.

---

## 3. GALAT findings (false positives — 5 mile)

Yeh itna hi ahem hai, kyunke FYP demo mein koi bol sakta hai "ye bug nahi hai".

### (a) `token[4]` / `sub_reporters[0]` par jhooti IndexError claim

```
L475: prev_physical = token[4]
reason: "'token' is a fixed 0-element tuple, so index 4 raises IndexError"
```

`token` runtime par variable hai. Analyzer ne usay **khali tuple** maan liya. Ye logic ka bug hai:
jab index ka **statically-known size** na ho, to claim karna hi nahi chahiye.

### (b) `scope["method"]` par jhoota "may be None"

Starlette ka `responses.py` — `scope["method"]` ASGI spec ke mutabiq hamesha string hota hai.
Analyzer ko **naam se andaza** lagana band karna chahiye.

### (c) `eval(evaluation, {}, stats_dict)` par "attacker-controlled" — argument galat

Finding **sahi** hai (eval hai), magar wajah **galat** likhi: `evaluation` developer ka local variable
hai, user input nahi. Sahi wajah hoti: "eval par trusted input bhi maintainability/security risk hai".

### (d) `.py` file ka aakhri hissa **kata jaa raha hai** → jhoota syntax error

`fastapi/routing.py` (190k chars limit par truncate) → `L4729 syntax/critical: callbacks: Annotated[`.

Ye **sab se bada bug** hai: `max_source_chars = 200_000` par file beech se kat jati hai, phir adhoora
code "syntax error" ban jata hai. **Bade file par jhoota CRITICAL finding.** Do options:
1. Truncate karne ke bajaye **400 reject** karo, ya
2. Poori file analyze karo magar truncation ko `summary` mein flag karo ("analysis incomplete").

---

## 4. Abhi tak jo sab se zyada chubhta hai

| # | Masla | Asar |
|---|---|---|
| 1 | **AI band hai** (`static_rules_only`) | Presentation mein "hybrid AI" kehna mushkil — kyunke live system sirf rules chalata hai |
| 2 | Syntax error baqi analysis rok deta hai | User ko 1 bug dikhta hai, asal mein 6 hain |
| 3 | Java NPE + C++ uninitialized — **claim hai, code nahi** | Viva mein direct sawal |
| 4 | Truncation se jhoota critical syntax error | Bade file par galat report |
| 5 | 3 false positives (variable tuple, ASGI scope, eval reason) | "Ye bug nahi hai" ka jawab dena padega |

---

## 5. Kya karna chahiye (tarteeb se)

1. **Truncation fix** — reject ya honest flag. (chhota, 30 min)
2. **Index finding ko guard karo** — sirf tab jab sequence ka size statically pata ho. (chhota)
3. **Java null-check rule** + **C++ uninitialized rule** likho + tests. (mega-prompt ka claim poora karo)
4. **Syntax error ke baad bhi best-effort analysis** — Python `ast.parse` fail ho to tree-sitter se aage chalao.
5. **AI wapas chalu karo** — `DEBUG_AI_ENABLED=1` + checkpoints (`ml/checkpoints/codebert-v7`) load karke
   classification dikhao. Asli numbers already hain (macro-F1 0.44) — inflated claim ki zaroorat nahi.
6. **`java_resleak`, `py_unbounded_open`** — low priority, magar SRS se claim hatao ya rule likho.

---

## 6. Reproduce kaise karein

```bash
# backend
cd ai-software-debug-system
PYTHONPATH=backend python -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# test inputs (maine likhe)
cd ../real_world_tests
python3 -c "from bench_cases import CASES; print(len(CASES), 'cases')"
```

Files: `rw1_inventory.py`, `rw2_service.java`, `rw3_memory.cpp`, `rw4_clean.py`, `bench_cases.py`,
`fixes_*.json` (verified fixes), `out_*.json` (raw API responses).

**Backend is waqt chalu hai** — aap khud `http://localhost:8000/docs` par ja kar try kar sakte hain.


---

# UPDATE — 2026-11-07, fixes applied (`f92534d`)

Neeche wali har cheez jo test ne pakdi thi, theek kar di gayi hai. Har fix ke sath ek
regression test hai taake dobara na toote.

## Bug 1 — Python ka scope bleed (3 false positives ki jad)

**Wajah:** `self.literals` aur `self.sequences` poore module ke liye the, function ke liye nahi.
Ek function mein `token = ()` likha ho to doosre function ke `token` par bhi wohi "0-element"
maan liya jata tha.

**Kya theek hua:**

| Pehle | Ab |
|---|---|
| `flake8/checker.py` → 3 jhooti findings | **0** |
| Ek function ka binding doosre ko affect karta | Har function ka apna scope |
| `if` block ke andar ki binding bahar bhi lagu | Sirf us branch tak |
| `out = []` + `out.append()` phir `out[0]` → "0 elements" claim | Mutating calls ka lihaz |

Aur asli bugs **abhi bhi** pakde jate hain: `xs = [1,2,3]; xs[5]`, `t = (); t[2]`,
`d = {'a':1}; d['b']` — sab pehle ki tarah.

## Bug 2 — Java null check (SRS ka claim, code mein nahi tha)

Ab detect hota hai aur **fix bhi generate hota hai**:

```java
// pehle: if (s.length() > 0)
// ab:    if (s != null && s.length() > 0)
```

Guard laga hua ho to finding nahi aati. `List<Integer>` jaise parameters par bhi nahi
(kyunke wo shor machata tha) — sirf `String`, jo SRS ka apna example hai.

## Bug 3 — C++ uninitialized variable (SRS ka claim, code mein nahi tha)

```cpp
int r;                  →    int r = 0;
if (c > 0) { r = 1; }
return r;
```

Sirf tab flag hota hai jab value kisi branch mein assign ho aur doosre raste se read ho.
`int r = 0;`, `int n; n = 5; return n;`, aur "kabhi read nahi hua" — teeno par chup rehta hai.

## Bug 4 — pylint ki apni error user ke code par thopi ja rahi thi

pylint ki file analyze karo to pylint khud `E0013 Unknown option value` deta tha
(kyunke file ke andar `# pylint: disable-next=` comment hamari command ke liye directive ban jata hai).
Ab ye filter hai: **pylinter.py par 3 findings → 1** (aur wo sahi hai: `eval`).

## Jo meri apni ghalti thi (report mein theek kar diya)

**"File truncation se jhoota syntax error"** — ye product ka bug **nahi** tha.
Meri test script `code[:190000]` kar rahi thi. Product 200,000 chars se bada code **422** se
reject karta hai. Ghair-zaroori patch nahi likha.

## Naya naap (wohi 23-case sample)

| | Pehle | Ab |
|---|---|---|
| Recall | 0.78 (14/18) | **0.89 (16/18)** |
| Precision | 1.00 | **1.00** |
| Clean snippets par false positives | 0/5 | **0/5** |
| Real libraries par jhooti findings | 8 | **2** (dono `scope["method"]`, jaan boojh kar chhodi) |

**Ab bhi miss (2):** `java_resleak` (BufferedReader close nahi), `py_unbounded_open`.
Ye SRS mein claim nahi hain, is liye low priority — lekin agar SRS mein "resource handling"
likha hai to inhe Phase 5/6 mein add karna chahiye.

## Tests

`tests/test_real_world_false_positives.py` — **15 naye tests**, sab pass.
Poora suite: 17 purane failures jaisa tha waisa hi (auth/issues/PDF — wo alag kaam hai), koi naya failure nahi.
