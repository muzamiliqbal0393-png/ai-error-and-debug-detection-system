# Verified Fix Engine (2.0)

The tool does not only point at a defect — it produces a patch and then **proves the patch is usable**.
This document records what that means, how it is measured, and exactly where the limits are.

## How a fix is produced

```
analyzer finding (line, category, fix_kind)
        │
        ▼
deterministic_fixes.REGISTRY[fix_kind]     45 patchers: python 19, java 12, cpp 14
        │
        ▼
patched source + one-line explanation
        │
        ▼
verify_patch(patched, language)
        ├── python  → ast.parse            (real parser, no execution)
        ├── java    → javac -J-Xint        (real compiler front-end)
        └── cpp     → g++ -std=c++17 -fsyntax-only
        │
        ├── compiles  → code returned, verified = true
        └── fails     → code = None, rejected = true, compiler message kept
```

A patch that would break the file is **never** offered as a fix. That is the whole point of the
second stage: an unverified "fix" is worse than no fix, because it looks authoritative.

## Measured result (multi-error suite, `samples/multi_error/`)

| File | Findings | Verified patches | Rejected | Manual fix required |
|---|---|---|---|---|
| `InventoryService.java` | 18 | 18 | 0 | 0 |
| `billing_service.py` | 23 | 21 | 0 | 2 |
| `warehouse.cpp` | 25 | 17 | 0 | 8 |
| **Total** | **66** | **56 (84.8 %)** | **0** | **10** |

`InventoryServiceSyntaxError.java` is deliberately different: the file does not compile, so the
compiler stops before any other patch can be validated. Every patch is therefore returned as rejected
with the compiler's message, and the report says so in a banner instead of pretending the other fixes
are impossible.

The 10 findings without a patch are the ones where a mechanical rewrite cannot be guaranteed safe:
`return &local`, use-after-free, signed/unsigned comparison, and null dereferences whose fallback value
depends on the enclosing function. For those the report states "manual fix required" plus the reason —
no invented patch.

## Where the patches show up

* **API** — `POST /api/analyze` with `verify_fixes: true` (default). Each finding may carry
  `corrected_code`, `metadata.patch_explanation`, `metadata.patch_verified`,
  `metadata.patch_verification`, or `metadata.patch_rejected` with the compiler message.
* **UI** — `Results.jsx` shows a "Compiled after patch" or "Patch rejected: would not compile" badge
  next to the before/after editors, and prints the one-line explanation under the diff.
* **Report** — `python tools/generate_audit_report.py --dir samples/multi_error` writes one HTML +
  one Markdown report per file plus `AUDIT_REPORT.html`, a single document with a cover page, a
  per-file table and a badge on every finding.

## Test coverage

`tests/test_patch_engine.py` (16 tests) asserts, per language, that a representative patch both
applies and still compiles, and that the verifier really rejects broken input:

* Python — `None` equality, shadowed builtin, `split()` index, `pickle` → `json`, unreachable code
* Java — `Map.get` unboxing, loop bound, string `==`
* C++ — `vector[index]` → `.at()`, `char[]` comparison, assignment in condition
* Contract — a patch that would not compile returns `code=None`, never a broken file

Full suite: **103 passed**.
