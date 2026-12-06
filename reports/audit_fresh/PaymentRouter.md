# 2026-11-25 — PaymentRouter.java

**Language:** java  
**Lines analysed:** 63  
**Findings:** 5  
**Verified fixes:** 5 / 5  
**Patch rejected by compiler check:** 0  
**Manual fix required:** 0

## Summary

| Category | Count |
|---|---|
| logic | 2 |
| runtime | 3 |

## Ranked by severity

| # | Severity | Line | Category | What it is |
|---|---|---|---|---|
| 1 | HIGH | 17 | runtime | Unboxing a missing map entry: current = limits.get(merchant) |
| 2 | HIGH | 27 | logic | String compared with == instead of equals |
| 3 | HIGH | 34 | runtime | Integer division by 'count' with no zero check |
| 4 | HIGH | 39 | logic | Off-by-one array loop |
| 5 | HIGH | 46 | runtime | Unchecked cast of a general value |

### 1. Line 17 — RUNTIME / high

**Original code**

```
        int current = limits.get(merchant);
```

**Why it fails:** When the key merchant is absent, limits.get returns null and assigning it to a primitive throws NullPointerException before any later check can run.

**In plain words**

The code is valid, so it starts running. It only blows up later, when the input reaches this line — which is why it can pass every test you ran by hand. It fails on realistic input, so users will hit it.

Here it is on line 17: `int current = limits.get(merchant);`

**What to change:** Check containsKey first, or use getOrDefault(key, 0) and handle the missing case.

**Smallest fix, for example**

```
int current = limits.getOrDefault(merchant, 0);
```
`getOrDefault` returns 0 when the key is missing, so the unboxing can never see null.

**Recommendation:** Check containsKey first, or use getOrDefault(key, 0) and handle the missing case.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — getOrDefault supplies a default, so a missing key cannot throw NullPointerException

**Corrected code**

```

    public int limitFor(String merchant) {
        int current = limits.getOrDefault(merchant, 0);
        return current;
    }
```

### 2. Line 27 — LOGIC / high

**Original code**

```
        if (currency == "USD") {
```

**Why it fails:** 'currency' is a String; == compares object identity, so the comparison is false for equal but distinct strings such as values built at run time.

**In plain words**

The program runs without any error but quietly gives the wrong answer. This is the hardest kind to notice, because nothing crashes and the output looks plausible. It fails on realistic input, so users will hit it.

Here it is on line 27: `if (currency == "USD") {`

**What to change:** Use a constant on the left: "literal".equals(currency) so the comparison is null-safe.

**Smallest fix, for example**

```
if ("USD".equals(currency)) {          // constant on the left, so null is safe
```
`==` asks 'is this the same object', `.equals` asks 'is this the same text'.

**Recommendation:** Use a constant on the left: "literal".equals(currency) so the comparison is null-safe.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — equals() compares characters, and the constant is on the left so it is null-safe

**Corrected code**

```

    public String currencyCheck(String currency) {
        if ("USD".equals(currency)) {
            return "domestic";
        }
```

### 3. Line 34 — RUNTIME / high

**Original code**

```
        return total / count;
```

**Why it fails:** If count is zero this throws ArithmeticException: / by zero. No guard for count == 0 appears in this method.

**In plain words**

The code is valid, so it starts running. It only blows up later, when the input reaches this line — which is why it can pass every test you ran by hand. It fails on realistic input, so users will hit it.

Here it is on line 34: `return total / count;`

**What to change:** Return a defined value when count == 0 before dividing, or validate the argument at the method boundary.

**Smallest fix, for example**

```
double average = (double) total / count;
```
Casting one side to double makes Java/Python produce a fraction instead of dropping the remainder.

**Recommendation:** Return a defined value when count == 0 before dividing, or validate the argument at the method boundary.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — Guard returns 0 when count == 0 instead of throwing ArithmeticException

**Corrected code**

```

    public int averageAmount(int total, int count) {
        if (count == 0) {
            return 0;
        }
```

### 4. Line 39 — LOGIC / high

**Original code**

```
        for (int i = 0; i <= amounts.size(); i++) {
```

**Why it fails:** Using <= array.length includes array.length itself, which is not a valid index.

**In plain words**

The program runs without any error but quietly gives the wrong answer. This is the hardest kind to notice, because nothing crashes and the output looks plausible. It fails on realistic input, so users will hit it.

Here it is on line 39: `for (int i = 0; i <= amounts.size(); i++) {`

**What to change:** Use < array.length for zero-based array traversal.

**Smallest fix, for example**

```
for (int i = 0; i < items.size(); i++) {   // '<' not '<='
```
An index runs from 0 to size-1. Using `<=` asks for one element that does not exist.

**Recommendation:** Use < array.length for zero-based array traversal.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — Loop bound changed to a strict comparison, so the last index is length - 1

**Corrected code**

```
    public int totalAmount(List<Integer> amounts) {
        int sum = 0;
        for (int i = 0; i < amounts.size(); i++) {
            sum = sum + amounts.get(i);
        }
```

### 5. Line 46 — RUNTIME / high

**Original code**

```
        String text = (String) payload;
```

**Why it fails:** 'payload' is declared as Object and cast to String without a type check, so a value of another type throws ClassCastException at run time.

**In plain words**

The code is valid, so it starts running. It only blows up later, when the input reaches this line — which is why it can pass every test you ran by hand. It fails on realistic input, so users will hit it.

Here it is on line 46: `String text = (String) payload;`

**What to change:** Guard the cast: if (payload instanceof String value) { ... }.

**Smallest fix, for example**

```
if (payload instanceof String text) { return text.trim(); }
```
Check the type first, otherwise a different type throws ClassCastException.

**Recommendation:** Guard the cast: if (payload instanceof String value) { ... }.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — Cast to String is now guarded by an instanceof check, so a mismatched value throws a clear error

**Corrected code**

```

    public String describe(Object payload) {
        if (!(payload instanceof String)) {
            throw new IllegalArgumentException("payload is not a String");
        }
```
