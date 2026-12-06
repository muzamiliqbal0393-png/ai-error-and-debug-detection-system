# DebugMind AI — kaun se error pakarta hai aur kaise

**Live:** https://debugmind-ai-alpha.vercel.app
Ye document claim nahi karta — jo neeche hai wo **live deployment par chala kar** naapa gaya.

---

## 1. Kaise kaam karta hai (ek line mein)

Code **kabhi chalaya nahi jata**. Project code ko parhta hai (Python AST, Java/C++ tree-sitter),
phir rules lagata hai, phir **deterministic fix** banata hai. Isi liye host par kuch execute nahi hota —
`untrusted_code_execution: false` har response mein likha hota hai.

```
code  →  parser (AST / tree-sitter)  →  rule engine  →  findings + fix
                                          ↓
                                   (optional) AI layer — is host par OFF
```

## 2. Teen zabanen, 4 category

| category | matlab | misaal |
|---|---|---|
| **syntax** | code parse hi nahi hota | indentation, missing bracket |
| **runtime** | chalta hai, phir crash karta hai | `items[0]` khali list par, divide by zero |
| **logic** | chalta hai, magar jawab ghalat | off-by-one loop, `is_even` ghalat formula |
| **security** | attacker input ko control karta hai | SQL injection, `eval`, `shell=True` |

Har finding ke saath: **line number, severity (critical/high/medium/low), reason, suggested fix,
aur aksar ek ready patch.**

## 3. Python — kya pakarta hai

**Runtime (17 checks)** — khali container par index, `split()` se aage index, string index out of
range, tuple index, dictionary key maujood nahi, division by zero khali collection par, string
method jo exist nahi karti, number par string attribute, `int()` ghalat string par.

**Logic (18 checks)** — off-by-one loop, mutable default argument, `finally` mein `return`, bare
`except`, `is` se comparison, `is_even` ghalat formula, galat swap, integer division, unreachable
statement, builtin ko shadow karna.

**Security (13 checks)** — SQL injection string concatenation se, `eval`/`exec`, `pickle.loads`,
`yaml.load` bina safe loader, `subprocess(shell=True)`, `os.system`, XXE (`ET.parse` /
`ET.fromstring`), hard-coded credential, path traversal.

## 4. Java — kya pakarta hai

NullPointerException (null assign + dereference), array index out of bounds, off-by-one array loop,
integer division (zero se aur truncation), `==` se String comparison, boxed Integer `==`, unchecked
cast, `Map.get()` se unboxing NPE, impossible range check, unbounded copy (`System.arraycopy`),
SQL injection, `add()` ka return ignore karna, assignment condition mein.

## 5. C++ — kya pakarta hai

Null pointer dereference, out-of-bounds array, `gets()`, `strcpy`/unbounded memory ops, buffer
overflow, use-after-free / dangling pointer, local ka address return karna, division by zero,
`size()` par index (one past end), integer division double mein, loop counter jo barhta nahi,
`char[]` ko string literal se compare, shell command execution.

---

## 6. Live proof — 20 defects, 20 pakre gaye

Ye asli output hai (`POST /api/analyze` par live deployment):

| # | case | nateeja |
|---|---|---|
| 1 | python — empty container index | `runtime / high` line 3 |
| 2 | python — off-by-one loop | `logic / high` line 3 |
| 3 | python — mutable default arg | `logic / medium` line 1 |
| 4 | python — SQL injection | `security / **critical**` line 2 |
| 5 | python — `eval` | `security / **critical**` line 2 |
| 6 | python — `pickle.loads` | `security / **critical**` line 3 |
| 7 | python — `yaml.load` | `security / high` line 3 |
| 8 | python — `shell=True` | `security / high` line 3 |
| 9 | python — bare `except` | `logic / low` line 4 |
| 10 | python — `return` in `finally` | `logic / high` line 5 |
| 11 | python — XXE `ET.fromstring` | `security / high` line 3 |
| 12 | python — `is_even` ghalat formula | `logic / high` line 2 |
| 13 | java — NullPointerException | `runtime / high` line 4 |
| 14 | java — divide by zero | `runtime / high` line 1 |
| 15 | java — `==` se String | `security / high` line 1 |
| 16 | java — array bounds | `logic / high` line 1 |
| 17 | cpp — null deref | `runtime / **critical**` line 3 |
| 18 | cpp — `strcpy` overflow | `security / **critical**` line 3 |
| 19 | cpp — array out of bounds | `runtime / high` line 3 |
| 20 | cpp — `gets()` | `security / **critical**` line 3 |

**20/20** — aur isi sweep ne teen asli bugs pakre jo pehle gayab thay (neeche §8).

---

## 7. Ye kya **nahi** kar sakta (imaandari se)

| nahi karta | wajah |
|---|---|
| **poora program chala kar** bug dhoondna | sandbox by design band hai — koi execution nahi |
| **data-flow / taint analysis** | rules pattern-based hain, poora interprocedural analysis nahi |
| **aap ke project ka architecture samajhna** | per-file analysis; multi-file flow track nahi hota |
| **AI se naye bugs dhoondna** | Vercel par model resident nahi reh sakta → `static_rules_only` |
| **race conditions, deadlocks, memory leaks ka poora set** | samajhdaari wala analysis nahi hai |
| **har cheez pakarna** | jo rule nahi likha, wo nahi pakra jayega — ye ek rule engine hai, magic nahi |

Matlab: **jo bugs rule mein likhe hain wo bharose se pakre jate hain; jo rule mein nahi hain, un par
koi claim nahi.** `/api/health` bhi yehi batata hai.

---

## 8. Isi test ne jo bugs pakre aur main ne theek kiye

Live deployment par 20-case sweep chalane se pata chala:

1. **"Return inside finally" rule kabhi chalta hi nahi tha** — walker `visit_Finally` tha, magar
   Python mein `ast.Finally` node exist nahi karta (finally block `ast.Try` par hota hai). Ab
   `visit_Try` mein hai, aur block ke andar nested `return` bhi pakarta hai.
2. **`ET.fromstring()` flag hi nahi hota tha** — `ET.parse()` hota tha, magar XXE ka khatra dono mein
   ek jaisa hai. Ab `parse / fromstring / XML / iterparse` chaaron.
3. **`import defusedxml.ElementTree as ET` par false positive** — safe parser ko unsafe bataya ja raha
   tha. Ab dono import forms samajhta hai.

Do aur "miss" sirf mere keyword ki ghalti thi — Java ka `==` aur array-bounds case sahi report ho
rahe thay.

---

## 9. Code mein kitne rules hain

| zaban | finding sites | source |
|---|---|---|
| Python | 53 | `backend/app/analyzers/python_analyzer.py` |
| Java | 44 | `backend/app/analyzers/java_analyzer.py` |
| C++ | 34 | `backend/app/analyzers/cpp_analyzer.py` |
| **total** | **131** | + tree-sitter structural checks |

## 10. Khud try karein

```bash
curl -s -X POST https://debugmind-ai-alpha.vercel.app/api/analyze \
  -H 'Content-Type: application/json' \
  -d '{"code":"def f(xs):\n    return xs[0]\nprint(f([]))\n","language":"python"}'
```

Ya UI kholen: https://debugmind-ai-alpha.vercel.app/analyzer — code paste karein, **Analyze Code**.

**Tests:** 238 passing, 14 skipped (`pytest tests`).
