# Expected defects in the three 500-line benchmark files

Line numbers below are the current line numbers of the files in this folder (they were re-derived
from the files after the last edit, not from memory). The runner
(`tools/run_multi_error_check.py`) parses this table, so the score it prints is measured.

`[negative control]` rows are functions that are **correct**; a finding on those lines counts as a
false positive and is excluded from the planted total.

## InventoryService.java (531 lines, compiles clean)

| id | line | category | what is wrong |
|---|---|---|---|
| J1 | 40 | runtime | `int current = stock.get(sku);` — unknown SKU unboxes null → NPE |
| J2 | 47 | runtime | same unboxing in `removeStock` |
| J3 | 76 | runtime | `total / count` where `count` may be 0 |
| J4 | 76 | logic | integer division thrown away as a fraction |
| J5 | 152 | logic | `sku == "SKU-"` compares references |
| J6 | 178 | security | `Runtime.getRuntime().exec("ping -c 1 " + host)` |
| J7 | 183 | security | `givenPassword.equals(...)` — non-constant-time secret compare |
| J8 | 213 | security | MD5 used as a security hash |
| J9 | 238 | logic | `for (int i = 0; i <= quantities.length; i++)` |
| J10 | 265 | runtime | `budget / departments` with no zero guard |
| J11 | 265 | logic | integer division returned as a fraction |
| J12 | 270 | runtime | `stock.get(sku)` unboxed in `daysOfStock` |
| J13 | 271 | runtime | `available / dailyUse`, divisor may be 0 |
| J14 | 271 | logic | integer division returned as a fraction |
| J15 | 276 | runtime | `stock.get(sku)` unboxed in `reportLine` |
| J16 | 374 | logic | `for (int i = 0; i <= skus.length; i++)` |
| J17 | 375 | runtime | `stock.get(skus[i])` unboxed |
| J18 | 430 | logic | `Integer == Integer` compares references |
| J19 | 462 | logic | `percent < 0 && percent > 100` can never be true |
| J20 | 62 | syntax | **only in `InventoryServiceSyntaxError.java`**: missing `;` |
| — | 324 | logic | `[negative control]` `if (sku == null)` — correct, must not be reported |
| — | 448 | runtime | `[negative control]` `percent < 0 \|\| percent > 100` — correct |

## billing_service.py (618 lines, parses clean)

| id | line | category | what is wrong |
|---|---|---|---|
| P1 | 14 | security | hard-coded DB password |
| P2 | 64 | runtime | `prices[plan]` with an unchecked plan code |
| P3 | 70 | runtime | `discounts[plan]` with an unchecked plan code |
| P4 | 91 | runtime | `total / len(INVOICES)` on an empty list |
| P5 | 144 | runtime | `INVOICES[0]` when the list can be empty |
| P6 | 242 | logic | `value == None` |
| P7 | 257 | logic | local `sum` shadows the builtin |
| P8 | 259 | logic | `sum = sum + value` under a shadowed builtin |
| P9 | 265 | logic | local `list` shadows the builtin |
| P10 | 281 | logic | `name is "guest"` |
| P11 | 297 | security | SQL built by f-string |
| P12 | 303 | security | `eval(expression)` |
| P13 | 308 | security | `os.system("ls " + command)` |
| P14 | 313 | security | `subprocess.run(..., shell=True)` |
| P15 | 318 | security | `pickle.loads(blob)` |
| P16 | 403 | runtime | `total / len(CUSTOMERS)` — file level, no empty guard |
| P17 | 409 | runtime | `active / len(CUSTOMERS)` |
| P18 | 455 | runtime | `config[key]` with an unvalidated key |
| P19 | 481 | runtime | `text[len(text)]` is one past the end |
| P20 | 534 | runtime | `words[1]` from `split()` |
| P21 | 552 | runtime | `int(pair[1])` after `split(":")`, no length check |
| P22 | 562 | runtime | same pattern in `safe_order_total` |
| — | 337 | runtime | `[negative control]` `values[0]` inside a guarded loop |
| — | 561 | runtime | `[negative control]` `if len(pair) == 2` guard |

## warehouse.cpp (485 lines, compiles clean)

| id | line | category | what is wrong |
|---|---|---|---|
| C1 | 31 | runtime | `items[index]` with an unvalidated index |
| C2 | 48 | runtime | `stock[sku]` on a read path inserts a default |
| C3 | 114 | runtime | unvalidated `items[index]` |
| C4 | 118 | runtime | unvalidated `items[index]` |
| C5 | 122 | runtime | `text[text.length()]` one past the end |
| C6 | 165 | logic | integer division returned as `double` |
| C7 | 179 | logic | `buffer == "warehouse.local"` compares addresses |
| C8 | 184 | security | `std::strcpy` into `char[16]` |
| C9 | 197 | security | `fgets(buffer, 512, ...)` into a 32-byte buffer |
| C10 | 210 | security | `std::system(...)` |
| C11 | 236 | runtime | `new Item()` never released |
| C12 | 240 | runtime | `delete item;` then use — use after free |
| C13 | 247 | runtime | `return &local;` |
| C14 | 255 | runtime | null pointer returned and dereferenced at 256 |
| C15 | 256 | runtime | dereference of a pointer that came back null |
| C16 | 261 | runtime | `values[5]` on a 3-element array |
| C17 | 279 | logic | `int count = -1` compared with `unsigned` |
| C18 | 298 | logic | `if (result = *value)` assignment in a condition |
| C19 | 324 | runtime | `while (i < limit)` with no increment |
| C20 | 364 | logic | integer division returned as `double` |
| C21 | 385 | runtime | unvalidated `sizes[position]` |
| C22 | 397 | runtime | `return stock[key]` mutates the map |
| C23 | 471 | runtime | null pointer from `null_pointer_use()` dereferenced |
| — | 393 | runtime | `[negative control]` `vector_index_guarded` — correct |
| — | 256 | runtime | `[negative control]` `dereference` is correct *if* callers pass non-null |
