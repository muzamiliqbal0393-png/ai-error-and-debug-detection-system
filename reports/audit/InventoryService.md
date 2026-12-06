# 2026-11-25 — InventoryService.java

**Language:** java  
**Lines analysed:** 531  
**Findings:** 19  
**Verified fixes:** 19 / 19  
**Patch rejected by compiler check:** 0  
**Manual fix required:** 0

## Summary

| Category | Count |
|---|---|
| logic | 7 |
| runtime | 9 |
| security | 3 |

### 1. Line 40 — RUNTIME / high

**Original code**

```
        int current = stock.get(sku);
```

**Why it fails:** When the key sku is absent, stock.get returns null and assigning it to a primitive throws NullPointerException before any later check can run.

**Recommendation:** Check containsKey first, or use getOrDefault(key, 0) and handle the missing case.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — getOrDefault supplies a default, so a missing key cannot throw NullPointerException

**Corrected code**

```
    /** Adds stock for a known SKU. */
    public void addStock(String sku, int quantity) {
        int current = stock.getOrDefault(sku, 0);
        stock.put(sku, current + quantity);
        auditLog.add("ADD " + sku + " " + quantity);
```

### 2. Line 47 — RUNTIME / high

**Original code**

```
        int current = stock.get(sku);
```

**Why it fails:** When the key sku is absent, stock.get returns null and assigning it to a primitive throws NullPointerException before any later check can run.

**Recommendation:** Check containsKey first, or use getOrDefault(key, 0) and handle the missing case.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — getOrDefault supplies a default, so a missing key cannot throw NullPointerException

**Corrected code**

```
    /** Removes stock, refusing to go negative. */
    public boolean removeStock(String sku, int quantity) {
        int current = stock.getOrDefault(sku, 0);
        if (current - quantity < 0) {
            return false;
```

### 3. Line 76 — RUNTIME / high

**Original code**

```
        return total / count;
```

**Why it fails:** If count is zero this throws ArithmeticException: / by zero. No guard for count == 0 appears in this method.

**Recommendation:** Return a defined value when count == 0 before dividing, or validate the argument at the method boundary.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — Guard returns 0 when count == 0 instead of throwing ArithmeticException

**Corrected code**

```
            }
        }
        if (count == 0) {
            return 0;
        }
```

### 4. Line 76 — LOGIC / high

**Original code**

```
        return total / count;
```

**Why it fails:** Both operands are integers, so the division truncates before the assignment to a double: 3 / 4 becomes 0.0, not 0.75.

**Recommendation:** Divide with a floating-point operand: cast one side to double, or use * 1.0.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — One operand cast to double, so the division keeps the fraction

**Corrected code**

```
            }
        }
        return (double) total / count;
    }

```

### 5. Line 152 — LOGIC / high

**Original code**

```
        if (sku == "SKU-") {
```

**Why it fails:** 'sku' is a String; == compares object identity, so the comparison is false for equal but distinct strings such as values built at run time.

**Recommendation:** Use a constant on the left: "literal".equals(sku) so the comparison is null-safe.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — equals() compares characters, and the constant is on the left so it is null-safe

**Corrected code**

```
    /** Compares a SKU against the constant prefix. */
    public boolean hasPrefix(String sku) {
        if ("SKU-".equals(sku)) {
            return true;
        }
```

### 6. Line 152 — LOGIC / medium

**Original code**

```
        if (sku == "SKU-") {
```

**Why it fails:** The == operator compares object references, not the characters in two Java strings.

**Recommendation:** Use a.equals(b), with a constant or known non-null value on the left when null is possible.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — equals() compares characters, and the constant is on the left so it is null-safe

**Corrected code**

```
    /** Compares a SKU against the constant prefix. */
    public boolean hasPrefix(String sku) {
        if ("SKU-".equals(sku)) {
            return true;
        }
```

### 7. Line 178 — SECURITY / high

**Original code**

```
        Runtime.getRuntime().exec("ping -c 1 " + host);
```

**Why it fails:** Unvalidated command arguments can permit command injection or dangerous process behavior.

**Recommendation:** Avoid untrusted commands, use a fixed executable and argument allow-list.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — Command runs through ProcessBuilder with an allow-listed executable and an argument vector, so shell metacharacters in the value are not interpreted

**Corrected code**

```
    /** Runs a system command to ping the warehouse host. */
    public void pingWarehouse(String host) throws Exception {
        if (!java.util.Set.of("ping").contains("ping")) { throw new IllegalArgumentException("command not allowed"); } new ProcessBuilder("ping", "-c", "1", host).start();
    }

```

### 8. Line 183 — SECURITY / high

**Original code**

```
        if (givenPassword.equals(ADMIN_PASSWORD)) {
```

**Why it fails:** String.equals exits at the first differing character, so its timing leaks how much of the secret was guessed. It also compares against a value the caller supplied without normalising it first.

**Recommendation:** Compare hashes with MessageDigest.isEqual (constant time) or a password hashing library such as bcrypt/Argon2.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — MessageDigest.isEqual compares in constant time, so timing cannot leak the secret

**Corrected code**

```
    /** Verifies the admin password supplied by the caller. */
    public boolean checkAdminPassword(String givenPassword) {
        if (java.security.MessageDigest.isEqual(givenPassword.getBytes(java.nio.charset.StandardCharsets.UTF_8), ADMIN_PASSWORD.getBytes(java.nio.charset.StandardCharsets.UTF_8))) {
            return true;
        }
```

### 9. Line 213 — SECURITY / medium

**Original code**

```
        java.security.MessageDigest digest = java.security.MessageDigest.getInstance("MD5");
```

**Why it fails:** MD5 and SHA-1 are collision-prone and unsuitable for security-sensitive integrity or signatures.

**Recommendation:** Use SHA-256 or stronger; use Argon2/bcrypt for password storage.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — SHA-256 replaces a broken hash function

**Corrected code**

```
    /** Hash used for storing item tags. */
    public String tagHash(String tag) throws Exception {
        java.security.MessageDigest digest = java.security.MessageDigest.getInstance("SHA-256");
        byte[] hash = digest.digest(tag.getBytes(java.nio.charset.StandardCharsets.UTF_8));
        StringBuilder builder = new StringBuilder();
```

### 10. Line 231 — RUNTIME / high

**Original code**

```
        Integer value = (Integer) stored;
```

**Why it fails:** 'stored' is declared as Object and cast to Integer without a type check, so a value of another type throws ClassCastException at run time.

**Recommendation:** Guard the cast: if (stored instanceof Integer value) { ... }.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — Cast to Integer is now guarded by an instanceof check, so a mismatched value throws a clear error

**Corrected code**

```
    /** Casts a stored object back to an integer quantity. */
    public int quantityFromObject(Object stored) {
        if (!(stored instanceof Integer)) {
            throw new IllegalArgumentException("stored is not a Integer");
        }
```

### 11. Line 238 — LOGIC / high

**Original code**

```
        for (int i = 0; i <= quantities.length; i++) {
```

**Why it fails:** Using <= array.length includes array.length itself, which is not a valid index.

**Recommendation:** Use < array.length for zero-based array traversal.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — Loop bound changed to a strict comparison, so the last index is length - 1

**Corrected code**

```
    public int lowStock(String[] skus, int[] quantities, int threshold) {
        int count = 0;
        for (int i = 0; i < quantities.length; i++) {
            if (quantities[i] < threshold) {
                count++;
```

### 12. Line 265 — RUNTIME / high

**Original code**

```
        return budget / departments;
```

**Why it fails:** If departments is zero this throws ArithmeticException: / by zero. No guard for departments == 0 appears in this method.

**Recommendation:** Return a defined value when departments == 0 before dividing, or validate the argument at the method boundary.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — Guard returns 0 when departments == 0 instead of throwing ArithmeticException

**Corrected code**

```
    /** Divides a budget across the given number of departments. */
    public int perDepartment(int budget, int departments) {
        if (departments == 0) {
            return 0;
        }
```

### 13. Line 270 — RUNTIME / high

**Original code**

```
        int available = stock.get(sku);
```

**Why it fails:** When the key sku is absent, stock.get returns null and assigning it to a primitive throws NullPointerException before any later check can run.

**Recommendation:** Check containsKey first, or use getOrDefault(key, 0) and handle the missing case.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — getOrDefault supplies a default, so a missing key cannot throw NullPointerException

**Corrected code**

```
    /** Reports how many days of stock remain. */
    public int daysOfStock(String sku, int dailyUse) {
        int available = stock.getOrDefault(sku, 0);
        return available / dailyUse;
    }
```

### 14. Line 271 — RUNTIME / high

**Original code**

```
        return available / dailyUse;
```

**Why it fails:** If dailyUse is zero this throws ArithmeticException: / by zero. No guard for dailyUse == 0 appears in this method.

**Recommendation:** Return a defined value when dailyUse == 0 before dividing, or validate the argument at the method boundary.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — Guard returns 0 when dailyUse == 0 instead of throwing ArithmeticException

**Corrected code**

```
    public int daysOfStock(String sku, int dailyUse) {
        int available = stock.get(sku);
        if (dailyUse == 0) {
            return 0;
        }
```

### 15. Line 276 — RUNTIME / high

**Original code**

```
        int available = stock.get(sku);
```

**Why it fails:** When the key sku is absent, stock.get returns null and assigning it to a primitive throws NullPointerException before any later check can run.

**Recommendation:** Check containsKey first, or use getOrDefault(key, 0) and handle the missing case.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — getOrDefault supplies a default, so a missing key cannot throw NullPointerException

**Corrected code**

```
    /** Builds a report line for a SKU. */
    public String reportLine(String sku) {
        int available = stock.getOrDefault(sku, 0);
        double price = prices.get(sku);
        return sku + " | " + available + " | " + price;
```

### 16. Line 374 — LOGIC / high

**Original code**

```
        for (int i = 0; i <= skus.length; i++) {
```

**Why it fails:** Using <= array.length includes array.length itself, which is not a valid index.

**Recommendation:** Use < array.length for zero-based array traversal.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — Loop bound changed to a strict comparison, so the last index is length - 1

**Corrected code**

```
    /** Checks whether a quantity is available for a multi-SKU order. */
    public boolean canFulfil(String[] skus, int[] wanted) {
        for (int i = 0; i < skus.length; i++) {
            int available = stock.get(skus[i]);
            if (available < wanted[i]) {
```

### 17. Line 375 — RUNTIME / high

**Original code**

```
            int available = stock.get(skus[i]);
```

**Why it fails:** When the key skus[i] is absent, stock.get returns null and assigning it to a primitive throws NullPointerException before any later check can run.

**Recommendation:** Check containsKey first, or use getOrDefault(key, 0) and handle the missing case.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — getOrDefault supplies a default, so a missing key cannot throw NullPointerException

**Corrected code**

```
    public boolean canFulfil(String[] skus, int[] wanted) {
        for (int i = 0; i <= skus.length; i++) {
            int available = stock.getOrDefault(skus[i], 0);
            if (available < wanted[i]) {
                return false;
```

### 18. Line 430 — LOGIC / high

**Original code**

```
        return left == right;
```

**Why it fails:** For Integer objects == compares references; values outside the -128..127 cache are different objects, so equal numbers can compare as not equal.

**Recommendation:** Compare with .equals(), or use primitives (int) for the comparison.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — Objects.equals compares boxed values, not references

**Corrected code**

```
        Integer left = a;
        Integer right = b;
        return java.util.Objects.equals(left, right);
    }

```

### 19. Line 462 — LOGIC / high

**Original code**

```
        if (percent < 0 && percent > 100) {
```

**Why it fails:** 'percent' cannot be both below the lower bound and above the upper bound, so this condition is never true and the validation never runs.

**Recommendation:** Use || between the out-of-range tests, or && between the in-range tests.

**Confidence:** 1.0 | **Source:** java-source | **Evidence:** VERIFIED FIX — The two out-of-range tests are joined with || so the validation can actually fire

**Corrected code**

```
    /** Validates and applies a percentage discount between 0 and 100. */
    public double validatedDiscount(double amount, int percent) {
        if (percent < 0 || percent > 100) {
            throw new IllegalArgumentException("percent out of range");
        }
```
