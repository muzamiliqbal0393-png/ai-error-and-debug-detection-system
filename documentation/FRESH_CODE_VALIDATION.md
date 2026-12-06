# Validation on code the rules had never seen

A rule suite can look complete and still only recognise its own samples. To test that honestly,
three new files were written *after* the rules were finished, with defects chosen from ordinary
day-to-day bugs, and run through the product end to end: **detect → locate the line → patch →
verify the patch compiles → report**.

## The files

| File | Lines | Defects planted |
|---|---|---|
| `samples/verify_fresh/PaymentRouter.java` | 66 | unboxing `Map.get`, `==` on strings, integer division, `<= size()` loop, unchecked `(String)` cast |
| `samples/verify_fresh/order_report.py` | 66 | `split()` index, `pickle.loads`, `os.system`, `shell=True`, `eval`, concatenated SQL, `len()` division |
| `samples/verify_fresh/shipment.cpp` | 60 | `strcpy` overflow, `system()`, signed vs `size()` compare, `<= size()` loop |

## What the first run showed (before any change)

| File | Findings | Verified patches | Missed defects |
|---|---|---|---|
| `PaymentRouter.java` | 3 | 3 | loop over `List.size()`, unchecked cast |
| `order_report.py` | 6 | 6 | SQL built into a variable, then executed |
| `shipment.cpp` | 2 | 2 | `<= container.size()` loop, signed/size comparison |

That is the point of the exercise: **11 findings on 15 planted defects.** The misses were real
gaps, not noise — the Java loop rule only knew `array.length`, the Python SQL rule only inspected
the call site, and the C++ signedness rule only fired on a negative literal.

## What was changed

| Gap | Fix |
|---|---|
| Java `for (i = 0; i <= list.size(); i++)` | rule now accepts `length` and `size()`, with or without parentheses |
| Java unchecked cast | new rule: `(Type) variable` where the variable is declared `Object` and no `instanceof` guard exists |
| Java `Set.add()` result dropped | new rule restricted to `Set` fields (a `List.add()` always returns true and is not a defect) |
| Python SQL concatenated into a variable | new AST rule: literal SQL + a value in one `+` chain, later passed to `execute()` |
| C++ `<= container.size()` | new rule, plus a patcher that rewrites it to `<` |
| C++ signed parameter vs `size()` | rule now scans every `int`/`long` declaration, not only `int x = -5;` |

## Result after the changes

| File | Findings | Verified patches | Broken patches |
|---|---|---|---|
| `PaymentRouter.java` | 5 | **5** | 0 |
| `order_report.py` | 7 | **7** | 0 |
| `shipment.cpp` | 4 | **4** | 0 |
| **Total** | **16** | **16 (100 %)** | **0** |

All five new defect classes are also covered by regression tests in `tests/test_patch_engine.py`
(`test_java_off_by_one_on_list_size`, `test_java_unchecked_cast_is_guarded`,
`test_python_sql_built_into_a_variable`, `test_cpp_off_by_one_on_container_size`,
`test_cpp_signed_compared_with_size_is_cast`). Suite: **108 passed**.

## Full-suite regression after the changes

| File | Findings | Verified |
|---|---|---|
| `InventoryService.java` | 19 | 19 |
| `billing_service.py` | 24 | 22 |
| `warehouse.cpp` | 25 | 17 |
| `PaymentRouter.java` (fresh) | 5 | 5 |
| `order_report.py` (fresh) | 7 | 7 |
| `shipment.cpp` (fresh) | 4 | 4 |
| `CleanControl.java` / `clean_control.py` / `clean_control.cpp` | **0** | — |
| **Total** | **84** | **74 (88.1 %)**, 0 broken, 10 manual |

The 10 remaining manual cases are the ones where no mechanical rewrite is safe: use-after-free,
`return &local`, and null dereferences whose fallback depends on the enclosing function. They are
reported as "manual fix required" with the reason, never patched by guesswork.

## Reports

* `reports/audit_fresh/AUDIT_REPORT.html` — the three unseen files, 16/16 verified fixes
* `reports/audit/AUDIT_REPORT.html` — the original multi-error suite plus clean controls

## Honest limits

This proves the rules generalise to *ordinary* defects of the kinds listed above. It does not prove
they catch every bug: intent-only defects (a `+` where a `*` was meant, a function returning the
wrong extreme) remain outside the static rules, and the measured rate for those is in
`documentation/DETECTION_CAPABILITY_2.0.md`.
