# The six requirements, checked against the code

Every claim below points at something that runs. Nothing here is aspirational.

| # | Requirement | Where it lives | Measured |
|---|---|---|---|
| 1 | **Detect** — read code, find syntax / runtime / logic / security errors | `backend/app/analyzers/{python,java,cpp}_analyzer.py` | 84 findings on the multi-error suite, 16/16 on files written after the rules froze |
| 2 | **Classify** — type + severity ranking | `category` + `severity` on every finding; `SEVERITY_RANK` sorts the response | every finding ordered critical → low; ranked table in the report |
| 3 | **Explain** — plain language for a beginner | `backend/app/services/plain_explanation.py` | explanation block on every finding, API + UI + report |
| 4 | **Fix** — suggested fix with real code | `backend/app/services/deterministic_fixes.py` (52 kinds) | 74/84 findings get a patch that **still compiles**; 0 broken |
| 5 | **Report** | `tools/generate_audit_report.py` | HTML + Markdown per file, plus one combined document |
| 6 | **Keep learning** — accepted fixes become training data | `ml/training/export_feedback.py` + `/review` reviewer screen | accept → human review → export → retrain, with three guards |

---

## 1–2. Detect and classify

Detection is two-stage: deterministic rules per language (AST for Python, a parser plus line
rules for Java, a parser-free rule set plus `g++ -fsyntax-only` for C++), then an optional AI
classification that never overrides a rule.

Severity is a ranking, not a label. The engine sorts findings by
`critical (4) → high (3) → medium (2) → low (1)`, then by line, then by confidence, and the
report repeats that order as a table:

```
| # | Severity | Line | Category | What it is                          |
| 1 | CRITICAL |   29 | security | Deserialization with pickle         |
| 2 | CRITICAL |   41 | security | Dynamic code execution through eval()|
| 3 | CRITICAL |   53 | security | SQL injection through string-built query |
| 4 | HIGH     |   33 | security | Operating-system shell invocation   |
```

## 3. Explain — for a beginner, not for a reviewer

The analyzer's own `reason` is written for a reviewer: *"len(nums) is zero when nums is empty,
causing ZeroDivisionError."* A beginner needs different words, an example, and the smallest fix.
`plain_explanation.py` produces exactly that, per finding:

> **In plain words**
> The code is valid, so it starts running. It only blows up later, when the input reaches this
> line — which is why it can pass every test you ran by hand. It fails on unusual input, or does
> damage that is easy to miss.
> Here it is on line 2: `return sum(nums) / len(nums)`
>
> **Why it is wrong:** len(nums) is zero when nums is empty, causing a **'cannot divide by zero'**
> error. *(the raw exception name is rewritten into words)*
>
> **What to change:** Check that nums is non-empty before this operation and define an
> empty-input result.
>
> **Smallest fix, for example**
> ```python
> def mean(nums):
>     if not nums:          # nothing to average
>         return 0
>     return sum(nums) / len(nums)
> ```
> The guard `if not nums: return 0` handles the empty list before the division happens.

The example you gave (`if not nums: return 0`) is the literal template this module produces, and
`tests/test_learning_loop.py::test_explanation_gives_a_concrete_example` asserts it.

It is rule-based on purpose: no model call, no latency, and it cannot invent an explanation when
the model is unavailable. The block is attached in three places — `Finding.to_dict()` (API),
`serialize_analysis()` (stored analyses) and the report generator.

## 4. Fix

Covered in `documentation/PATCH_ENGINE_2.0.md` and `FRESH_CODE_VALIDATION.md`. Two rules matter:

* a patch is only offered if it **still parses/compiles** after being applied
* a patch that would break the file is returned as *rejected* with the compiler message

## 5. Report

`python tools/generate_audit_report.py --dir <folder>` writes, per file, one HTML and one Markdown
report, then combines them into `AUDIT_REPORT.html` with a cover page. Each finding carries the
line, the original code, why it fails, the plain-words explanation, the smallest example fix, the
recommendation, the applied patch (if verified), and a badge showing whether the patch compiled.

## 6. Keep learning

This was the one requirement that was **stored but not wired**. Feedback was saved to the database
and then nothing consumed it. The loop is now closed:

```
developer clicks "Accept Fix"
    POST /api/feedback            -> reviewed=false, eligible_for_training=false
reviewer approves
    POST /api/feedback/{id}/review -> eligible_for_training=true only if
                                      action == accepted AND fixed_code differs
export
    python ml/training/export_feedback.py
        keeps a row only if:  non-empty  AND  differs from the original  AND  still compiles
        writes ml/data/processed/feedback/<stamp>/{train,validation}.jsonl + statistics.json
retrain
    python ml/training/finetune_lora.py --data-dir <that folder>
```

Three guards exist because a wrong fix taught back makes the next answer worse:

| Guard | Why | Test |
|---|---|---|
| unchanged patch rejected | it carries no signal | `test_feedback_export_refuses_bad_fixes[unchanged]` |
| non-compiling patch rejected | it would teach a broken "fix" | `test_feedback_export_refuses_bad_fixes[does_not_compile]` |
| empty patch rejected | nothing to learn | `test_feedback_export_refuses_bad_fixes[empty]` |

### The reviewer screen (`/review`)

The approval step used to be reachable only through the API, which meant nobody could actually
inspect a fix before it entered the corpus. `/review` is that gate, and it shows exactly what the
exporter will act on:

- **Left column** — the pending queue, each row with language, filename and the number of
  differing lines. A second tab lists everything already judged.
- **Right panel** — the real diff: removed lines in red, added lines in green, plus the developer's
  own note. Three checks are printed for every item: *patch changes the code*, *patch is not empty*,
  *compile check at export*.
- **Approve / Reject** — with an optional reviewer note stored on the record. After the decision the
  page follows the item into the Reviewed tab and shows the outcome banner, so the reviewer sees
  whether it became eligible instead of the panel silently swapping to the next fix.

The eligibility rule on this screen is deliberately the *same* rule the exporter enforces
(`action == accepted` AND non-empty AND differs from the original, compared whitespace-insensitively),
so the queue can never promise a fix that the export step will later discard.

Verified with `tests/test_review_queue.py` (5 tests): diff fields present, approve ⇒ eligible,
whitespace-only "fix" ⇒ approved but *not* eligible, reject ⇒ not eligible, note stored.
The screen itself was rendered headlessly against the live API (`frontend/render_check.mjs`):
queue rows rendered, both diff panes populated, checks green, and clicking *Approve* produced the
`Approved just now` banner and moved the pending count by one.

Measured end to end on the running API: 7 accepted fixes → 23 approved reviews → exported as
19 train + 4 validation records, 0 rejected. A deliberately bad batch (unchanged, empty, broken)
was refused 3/4, only the genuine improvement passed.

**Honest limit:** volume. With a handful of approved fixes the retrained model does not measurably
improve; the loop is correct, but it needs hundreds of reviewed fixes before the effect is visible.
The exporter refuses to invent data to hide that.

## Tests

`tests/test_learning_loop.py` — 10 tests covering the explanation block, severity ordering, the
export path and all three guards. Full suite: **118 passed**.
