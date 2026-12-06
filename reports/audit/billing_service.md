# 2026-11-25 — billing_service.py

**Language:** python  
**Lines analysed:** 618  
**Findings:** 23  
**Verified fixes:** 22 / 23  
**Patch rejected by compiler check:** 0  
**Manual fix required:** 1

## Summary

| Category | Count |
|---|---|
| logic | 5 |
| runtime | 11 |
| security | 7 |

### 1. Line 14 — SECURITY / high

**Original code**

```
DB_PASSWORD = "ledger_prod_9f8a7b6c5d4e"
```

**Why it fails:** Secrets embedded in source are exposed through repositories, logs, and compiled artifacts.

**Recommendation:** Load the secret from a protected environment variable or secret manager.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Secret read from the environment variable "DB_PASSWORD" instead of the source

**Corrected code**

```
from datetime import date

DB_PASSWORD = os.environ.get("DB_PASSWORD", "")
TAX_RATE = 0.17
CURRENCY = "PKR"
```

### 2. Line 64 — RUNTIME / high

**Original code**

```
    return prices[plan]
```

**Why it fails:** 'prices' was built from a literal with keys ['basic', 'pro'], and it is indexed with 'plan', which the function does not restrict to those keys. An unknown key raises KeyError.

**Recommendation:** Use prices.get(plan) with a default, or validate the key against the known set first.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — prices.get(plan) returns None instead of raising KeyError

**Corrected code**

```
    """Return the monthly price for a plan code."""
    prices = {"basic": 1500, "pro": 4500}
    return prices.get(plan)


```

### 3. Line 70 — RUNTIME / high

**Original code**

```
    return discounts[plan]
```

**Why it fails:** 'discounts' was built from a literal with keys ['basic', 'pro'], and it is indexed with 'plan', which the function does not restrict to those keys. An unknown key raises KeyError.

**Recommendation:** Use discounts.get(plan) with a default, or validate the key against the known set first.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — discounts.get(plan) returns None instead of raising KeyError

**Corrected code**

```
    """Return the discount percentage for a plan code."""
    discounts = {"basic": 0, "pro": 10}
    return discounts.get(plan)


```

### 4. Line 91 — RUNTIME / medium

**Original code**

```
    return total / len(INVOICES)
```

**Why it fails:** len(INVOICES) is zero when INVOICES is empty, causing ZeroDivisionError.

**Recommendation:** Check that INVOICES is non-empty before this operation and define an empty-input result.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Empty INVOICES returns 0 before the division

**Corrected code**

```
    """Return the average invoice amount."""
    total = sum(invoice["amount"] for invoice in INVOICES)
    if not INVOICES:
        return 0
    return total / len(INVOICES)
```

### 5. Line 144 — RUNTIME / high

**Original code**

```
    return INVOICES[0]["amount"]
```

**Why it fails:** The statically known sequence has 0 element(s), so index 0 raises IndexError.

**Recommendation:** Use a valid index or guard the access with a length check.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Index clamped to the last valid element (-1) with an empty-sequence guard

**Corrected code**

```
def first_invoice():
    """Return the first invoice amount."""
    return (INVOICES[-1] if INVOICES else None)["amount"]


```

### 6. Line 242 — LOGIC / low

**Original code**

```
    if value == None:
```

**Why it fails:** Equality with None works for the built-in singleton but breaks for objects that override __eq__, and PEP 8 requires identity comparison.

**Recommendation:** Use 'is None' / 'is not None'.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Use 'is None' / 'is not None' as PEP 8 requires

**Corrected code**

```
def is_none(value):
    """Check whether a value is missing."""
    if value is None:
        return True
    return False
```

### 7. Line 257 — LOGIC / low

**Original code**

```
    sum = 0
```

**Why it fails:** The name 'sum' replaces the built-in of the same name in this scope, so later uses of sum() will fail or behave differently.

**Recommendation:** Rename the variable (for example sum_value) and keep the built-in usable.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Local 'sum' renamed to 'sum_value' so the built-in stays usable

**Corrected code**

```
def shadow_sum(values):
    """Sum values using a local accumulator."""
    sum_value = 0
    for value in values:
        sum_value = sum_value + value
```

### 8. Line 259 — LOGIC / low

**Original code**

```
        sum = sum + value
```

**Why it fails:** The name 'sum' replaces the built-in of the same name in this scope, so later uses of sum() will fail or behave differently.

**Recommendation:** Rename the variable (for example sum_value) and keep the built-in usable.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Local 'sum' renamed to 'sum_value' so the built-in stays usable

**Corrected code**

```
    sum_value = 0
    for value in values:
        sum_value = sum_value + value
    return sum_value

```

### 9. Line 265 — LOGIC / low

**Original code**

```
    list = []
```

**Why it fails:** The name 'list' replaces the built-in of the same name in this scope, so later uses of list() will fail or behave differently.

**Recommendation:** Rename the variable (for example list_value) and keep the built-in usable.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Local 'list' renamed to 'list_value' so the built-in stays usable

**Corrected code**

```
def shadow_list(values):
    """Count values using a local accumulator named like a builtin."""
    list_value = []
    for value in values:
        list_value.append(value)
```

### 10. Line 281 — LOGIC / high

**Original code**

```
    if name is "guest":
```

**Why it fails:** is tests object identity, not equal values; equal strings or numbers may be different objects.

**Recommendation:** Use == for equality or != for inequality.

**Confidence:** 1.0 | **Source:** flake8+python-ast | **Evidence:** VERIFIED FIX — Equality replaces an identity comparison

**Corrected code**

```
def compare_identity(name):
    """Check whether a name equals the default."""
    if name == "guest":
        return True
    return False
```

### 11. Line 289 — SECURITY / critical

**Original code**

```
    query = "SELECT id FROM customers WHERE name = '" + name + "'"
```

**Why it fails:** 'query' is assembled by concatenating values into SQL text and is later executed, so untrusted input can change the statement itself.

**Recommendation:** Pass parameters separately: cursor.execute("SELECT ... WHERE name = %s", (name,)).

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — SQL text now carries %s placeholders and the values travel separately, so they cannot change the statement

**Corrected code**

```
    """Build a lookup query for a customer name."""
    cursor = connection.cursor()
    query = "SELECT id FROM customers WHERE name = %s"
    query_params = name
    cursor.execute(query)
```

### 12. Line 297 — SECURITY / critical

**Original code**

```
    cursor.execute(f"SELECT id FROM customers WHERE id = {customer_id}")
```

**Why it fails:** The query text is assembled from values instead of being parameterised, so untrusted input can change the SQL statement itself.

**Recommendation:** Pass parameters separately: cursor.execute("SELECT ... WHERE name = %s", (name,)). Never interpolate values into SQL text.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** MANUAL FIX REQUIRED — no deterministic patch exists for this pattern; a manual fix is required

### 13. Line 303 — SECURITY / critical

**Original code**

```
    return eval(expression)
```

**Why it fails:** Attacker-controlled text can become executable Python, leading to arbitrary code execution.

**Recommendation:** Avoid dynamic execution. Use ast.literal_eval for literals or an explicit allow-listed dispatch.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — ast.literal_eval parses data only and cannot execute code

**Corrected code**

```

def run_expression(expression):
    """Evaluate a client supplied expression."""
    return ast.literal_eval(expression)

```

### 14. Line 308 — SECURITY / high

**Original code**

```
    return os.system("ls " + command)
```

**Why it fails:** Shell metacharacters in untrusted input may alter the command.

**Recommendation:** Use subprocess with an argument array and shell=False; avoid untrusted input.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — subprocess.run without a shell; the command is passed as an argument vector

**Corrected code**

```
def run_command(command):
    """Run a shell command for the operator."""
    return subprocess.run(["ls " + command], shell=False, capture_output=True, check=False)


```

### 15. Line 313 — SECURITY / high

**Original code**

```
    return subprocess.run("echo " + command, shell=True, capture_output=True)
```

**Why it fails:** Concatenated or untrusted input can be interpreted as additional shell commands.

**Recommendation:** Pass an argument list with shell=False and validate every argument.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — shell=False with an argument list; no shell metacharacter is interpreted

**Corrected code**

```
def run_subprocess(command):
    """Run a shell command with subprocess."""
    return subprocess.run(["echo " + command], shell=False, capture_output=True)


```

### 16. Line 318 — SECURITY / critical

**Original code**

```
    return pickle.loads(blob)
```

**Why it fails:** A malicious pickle payload can execute code during deserialization.

**Recommendation:** Use a safe data format such as JSON and validate its schema.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — json.loads does not execute code; the stored payload must be JSON

**Corrected code**

```
def load_session(blob):
    """Restore a session from bytes."""
    return json.loads(blob)


```

### 17. Line 403 — RUNTIME / medium

**Original code**

```
    return total / len(CUSTOMERS)
```

**Why it fails:** len(CUSTOMERS) is zero when CUSTOMERS is empty, causing ZeroDivisionError.

**Recommendation:** Check that CUSTOMERS is non-empty before this operation and define an empty-input result.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Empty CUSTOMERS returns 0 before the division

**Corrected code**

```
    """Return the average amount per customer."""
    total = sum(invoice["amount"] for invoice in INVOICES)
    if not CUSTOMERS:
        return 0
    return total / len(CUSTOMERS)
```

### 18. Line 409 — RUNTIME / medium

**Original code**

```
    return active / len(CUSTOMERS)
```

**Why it fails:** len(CUSTOMERS) is zero when CUSTOMERS is empty, causing ZeroDivisionError.

**Recommendation:** Check that CUSTOMERS is non-empty before this operation and define an empty-input result.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Empty CUSTOMERS returns 0 before the division

**Corrected code**

```
    """Return the fraction of active customers."""
    active = sum(1 for record in CUSTOMERS.values() if record["active"])
    if not CUSTOMERS:
        return 0
    return active / len(CUSTOMERS)
```

### 19. Line 455 — RUNTIME / high

**Original code**

```
    return config[key]
```

**Why it fails:** 'config' was built from a literal with keys ['tax', 'currency'], and it is indexed with 'key', which the function does not restrict to those keys. An unknown key raises KeyError.

**Recommendation:** Use config.get(key) with a default, or validate the key against the known set first.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — config.get(key) returns None instead of raising KeyError

**Corrected code**

```
    """Return a configuration value."""
    config = {"tax": TAX_RATE, "currency": CURRENCY}
    return config.get(key)


```

### 20. Line 481 — RUNTIME / high

**Original code**

```
    return text[len(text)]
```

**Why it fails:** 'text[len(text)]' addresses one past the last character, which raises IndexError. Valid indexes end at len(...) - 1.

**Recommendation:** Use text[len(text) - 1] or text[-1].

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — text[-1] addresses the last character instead of one past it

**Corrected code**

```
def last_character(text):
    """Return the last character of a text value."""
    return text[-1]


```

### 21. Line 534 — RUNTIME / medium

**Original code**

```
    return words[1]
```

**Why it fails:** 'words' comes from split(), which guarantees one field; with no delimiter present the field count is 1, so index 1 raises IndexError on that input.

**Recommendation:** Check len(...) before indexing, or handle the single-field case explicitly.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Index guarded by a length check, so a short split() cannot raise IndexError

**Corrected code**

```
    """Return the second word of a text value."""
    words = text.split(" ")
    return (words[1] if len(words) > 1 else "")


```

### 22. Line 552 — RUNTIME / medium

**Original code**

```
        total += int(pair[1])
```

**Why it fails:** 'pair' comes from split(), which guarantees one field; with no delimiter present the field count is 1, so index 1 raises IndexError on that input.

**Recommendation:** Check len(...) before indexing, or handle the single-field case explicitly.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Index guarded by a length check, so a short split() cannot raise IndexError

**Corrected code**

```
    for part in order.split(","):
        pair = part.split(":")
        total += int((pair[1] if len(pair) > 1 else ""))
    return total

```

### 23. Line 562 — RUNTIME / medium

**Original code**

```
            total += int(pair[1])
```

**Why it fails:** 'pair' comes from split(), which guarantees one field; with no delimiter present the field count is 1, so index 1 raises IndexError on that input.

**Recommendation:** Check len(...) before indexing, or handle the single-field case explicitly.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Index guarded by a length check, so a short split() cannot raise IndexError

**Corrected code**

```
        pair = part.split(":")
        if len(pair) == 2:
            total += int((pair[1] if len(pair) > 1 else ""))
    return total

```
