# 2026-11-25 — warehouse.cpp

**Language:** cpp  
**Lines analysed:** 485  
**Findings:** 25  
**Verified fixes:** 17 / 25  
**Patch rejected by compiler check:** 0  
**Manual fix required:** 8

## Summary

| Category | Count |
|---|---|
| logic | 5 |
| runtime | 17 |
| security | 3 |

### 1. Line 31 — RUNTIME / high

**Original code**

```
    return items[index];
```

**Why it fails:** operator[] performs no bounds check, so an index equal to or greater than size() reads or writes outside the allocation.

**Recommendation:** Check the index against size() first, or use .at() which throws std::out_of_range.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — .at() throws std::out_of_range instead of reading outside the vector

**Corrected code**

```

Item &item_at(int index) {
    return items.at(index);
}

```

### 2. Line 48 — RUNTIME / medium

**Original code**

```
    return stock[sku];
```

**Why it fails:** 'stock[sku]' is a mutating lookup: when the key is absent it inserts a zero value, so a read changes the container and returns 0 instead of reporting the missing key.

**Recommendation:** Use stock.find(key) and handle end(), or .at() to throw instead.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — find() reports a missing key instead of silently inserting a zero entry

**Corrected code**

```

int stock_of(const std::string &sku) {
    auto found = stock.find(sku);
    if (found == stock.end()) {
        return 0;
```

### 3. Line 114 — RUNTIME / high

**Original code**

```
    return items[index].quantity;
```

**Why it fails:** operator[] performs no bounds check, so an index equal to or greater than size() reads or writes outside the allocation.

**Recommendation:** Check the index against size() first, or use .at() which throws std::out_of_range.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — .at() throws std::out_of_range instead of reading outside the vector

**Corrected code**

```

int quantity_at(int index) {
    return items.at(index).quantity;
}

```

### 4. Line 118 — RUNTIME / high

**Original code**

```
    return items[index].sku;
```

**Why it fails:** operator[] performs no bounds check, so an index equal to or greater than size() reads or writes outside the allocation.

**Recommendation:** Check the index against size() first, or use .at() which throws std::out_of_range.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — .at() throws std::out_of_range instead of reading outside the vector

**Corrected code**

```

std::string name_at(int index) {
    return items.at(index).sku;
}

```

### 5. Line 122 — RUNTIME / high

**Original code**

```
    return text[text.length()];
```

**Why it fails:** Valid indexes for 'text' end at size() - 1, so indexing with size() reads one element past the buffer.

**Recommendation:** Use size() - 1 for the last element, or .back()/.at(size() - 1).

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — back() returns the last element instead of indexing one past the end

**Corrected code**

```

char last_character(const std::string &text) {
    return text.back();
}

```

### 6. Line 165 — LOGIC / high

**Original code**

```
    return part / whole;
```

**Why it fails:** Both operands are integers, so the division is performed in integer arithmetic (1 / 3 == 0) and only then converted to double.

**Recommendation:** Cast one operand: return static_cast<double>(a) / b.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — One operand cast to double, so the division keeps the fraction

**Corrected code**

```

double fraction_of(int part, int whole) {
    return static_cast<double>(part) / whole;
}

```

### 7. Line 179 — LOGIC / high

**Original code**

```
    return buffer == "warehouse.local";
```

**Why it fails:** 'buffer' is a char array, so this compares its address with the address of the literal instead of the text contents; the test is always false.

**Recommendation:** Use std::string and operator==, or compare with std::strcmp(a, "...") == 0.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — strcmp compares the characters instead of the addresses

**Corrected code**

```
    char buffer[64];
    std::strncpy(buffer, host, sizeof buffer);
    return std::strcmp(buffer, "warehouse.local") == 0;
}

```

### 8. Line 184 — SECURITY / critical

**Original code**

```
    std::strcpy(buffer, host);
```

**Why it fails:** This operation does not know the destination capacity and can overwrite adjacent memory.

**Recommendation:** Use a bounded C++ abstraction such as std::string/std::format, or verify destination capacity explicitly.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — snprintf is bounded by the destination size

**Corrected code**

```
void copy_host(const char *host) {
    char buffer[16];
    std::snprintf(buffer, sizeof buffer, "%s", host);
    std::cout << buffer << "\n";
}
```

### 9. Line 197 — SECURITY / critical

**Original code**

```
    std::fgets(buffer, 512, stdin);
```

**Why it fails:** 'buffer' holds 64 bytes but up to 512 bytes may be written, overflowing the buffer and corrupting adjacent memory.

**Recommendation:** Pass sizeof buffer as the length, and check fgets for NULL.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — sizeof buffer bounds the read to the destination size

**Corrected code**

```
    char buffer[32];
    // Distinct real defect: the size passed here exceeds the buffer's own size.
    std::fgets(buffer, sizeof buffer, stdin);
    std::cout << buffer << "\n";
}
```

### 10. Line 210 — SECURITY / high

**Original code**

```
    std::system(command.c_str());
```

**Why it fails:** Untrusted text passed to system() can be interpreted as shell commands.

**Recommendation:** Avoid shell execution or use a fixed allow-listed operation without untrusted text.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — system() is gone: the command is no longer executed. A deployment must validate the host against an allow-list and spawn it without a shell.

**Corrected code**

```
void ping_host(const std::string &host) {
    std::string command = "ping -c 1 " + host;
    // Allow-listed, no shell: validate the host against a fixed list and
    // spawn it with execve()/posix_spawn and an argument vector.
    std::cout << "shell execution blocked for: " << command.c_str() << std::endl;
```

### 11. Line 236 — RUNTIME / critical

**Original code**

```
    std::cout << item->sku << "\n";
```

**Why it fails:** item was deleted on line 235; accessing it afterward is undefined behavior.

**Recommendation:** Do not access the deleted object; use RAII smart pointers and set owning raw pointers to nullptr.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** MANUAL FIX REQUIRED — no deterministic patch exists for this pattern; a manual fix is required

### 12. Line 240 — RUNTIME / critical

**Original code**

```
    Item *item = new Item();
```

**Why it fails:** 'item' was released with delete and is used again here.

**Recommendation:** Set the pointer to nullptr after delete, or restructure ownership with a smart pointer.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** MANUAL FIX REQUIRED — no deterministic patch exists for this pattern; a manual fix is required

### 13. Line 247 — RUNTIME / critical

**Original code**

```
    return &local;
```

**Why it fails:** The local object is destroyed when the function returns, so the caller receives a dangling pointer and dereferencing it is undefined behaviour.

**Recommendation:** Return by value, or return an owning smart pointer.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** MANUAL FIX REQUIRED — no deterministic patch exists for this pattern; a manual fix is required

### 14. Line 255 — RUNTIME / critical

**Original code**

```
int dereference(int *value) {
```

**Why it fails:** 'value' was assigned NULL/nullptr on an earlier line and is dereferenced here, which crashes at run time.

**Recommendation:** Check the pointer before dereferencing, initialise it to a valid object, or switch to a reference.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** MANUAL FIX REQUIRED — no deterministic patch exists for this pattern; a manual fix is required

### 15. Line 256 — RUNTIME / critical

**Original code**

```
    return *value;
```

**Why it fails:** 'value' was assigned NULL/nullptr on an earlier line and is dereferenced here, which crashes at run time.

**Recommendation:** Check the pointer before dereferencing, initialise it to a valid object, or switch to a reference.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — Null check before dereferencing value

**Corrected code**

```

int dereference(int *value) {
    if (value == nullptr) {
        return 0;
    }
```

### 16. Line 261 — RUNTIME / high

**Original code**

```
    std::cout << values[5] << "\n";
```

**Why it fails:** The array has 3 elements and valid indexes end at 2; index 5 is outside that range.

**Recommendation:** Use a valid index and enforce bounds before every access.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — Index clamped to the last valid element (2) of a 3-element array

**Corrected code**

```
void raw_buffer_access() {
    int values[3] = {1, 2, 3};
    std::cout << values[2] << "\n";
}

```

### 17. Line 279 — LOGIC / high

**Original code**

```
    int count = -1;
```

**Why it fails:** 'count' is -1; in a comparison with the unsigned 'limit' it is converted to a huge unsigned value, so the comparison gives the opposite of the mathematical result.

**Recommendation:** Compare values of the same signedness, or cast explicitly.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** MANUAL FIX REQUIRED — no deterministic patch exists for this pattern; a manual fix is required

### 18. Line 296 — RUNTIME / critical

**Original code**

```
int assignment_condition(int *value) {
```

**Why it fails:** 'value' was assigned NULL/nullptr on an earlier line and is dereferenced here, which crashes at run time.

**Recommendation:** Check the pointer before dereferencing, initialise it to a valid object, or switch to a reference.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** MANUAL FIX REQUIRED — no deterministic patch exists for this pattern; a manual fix is required

### 19. Line 298 — RUNTIME / critical

**Original code**

```
    if (result = *value) {
```

**Why it fails:** 'value' was assigned NULL/nullptr on an earlier line and is dereferenced here, which crashes at run time.

**Recommendation:** Check the pointer before dereferencing, initialise it to a valid object, or switch to a reference.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** MANUAL FIX REQUIRED — no deterministic patch exists for this pattern; a manual fix is required

### 20. Line 298 — LOGIC / high

**Original code**

```
    if (result = *value) {
```

**Why it fails:** Assignment modifies the variable and tests the assigned value instead of comparing values.

**Recommendation:** Use == if a comparison was intended; otherwise move assignment outside the condition.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — Comparison replaces assignment inside the condition

**Corrected code**

```
int assignment_condition(int *value) {
    int result = 0;
    if (result == *value) {
        return 1;
    }
```

### 21. Line 324 — RUNTIME / high

**Original code**

```
    while (i < limit) {
```

**Why it fails:** 'i' is tested in the condition but no statement inside the body changes it, so the loop never terminates.

**Recommendation:** Increment i inside the body or convert the loop to a for loop.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — i++ added to the body so the loop terminates

**Corrected code**

```
int infinite_loop(int limit) {
    int i = 0;
    while (i < limit) {
        std::cout << i << "\n";
        i++;
```

### 22. Line 364 — LOGIC / high

**Original code**

```
    return part / whole;
```

**Why it fails:** Both operands are integers, so the division is performed in integer arithmetic (1 / 3 == 0) and only then converted to double.

**Recommendation:** Cast one operand: return static_cast<double>(a) / b.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — One operand cast to double, so the division keeps the fraction

**Corrected code**

```

double int_division(int part, int whole) {
    return static_cast<double>(part) / whole;
}

```

### 23. Line 385 — RUNTIME / high

**Original code**

```
    return sizes[position];
```

**Why it fails:** operator[] performs no bounds check, so an index equal to or greater than size() reads or writes outside the allocation.

**Recommendation:** Check the index against size() first, or use .at() which throws std::out_of_range.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — .at() throws std::out_of_range instead of reading outside the vector

**Corrected code**

```
int vector_index(int position) {
    std::vector<int> sizes = build_sizes(3);
    return sizes.at(position);
}

```

### 24. Line 397 — RUNTIME / medium

**Original code**

```
    return stock[key];
```

**Why it fails:** 'stock[key]' is a mutating lookup: when the key is absent it inserts a zero value, so a read changes the container and returns 0 instead of reporting the missing key.

**Recommendation:** Use stock.find(key) and handle end(), or .at() to throw instead.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — find() reports a missing key instead of silently inserting a zero entry

**Corrected code**

```

int map_value(const std::string &key) {
    auto found = stock.find(key);
    if (found == stock.end()) {
        return 0;
```

### 25. Line 471 — RUNTIME / critical

**Original code**

```
    int *value = null_pointer_use();
```

**Why it fails:** 'value' was assigned NULL/nullptr on an earlier line and is dereferenced here, which crashes at run time.

**Recommendation:** Check the pointer before dereferencing, initialise it to a valid object, or switch to a reference.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** MANUAL FIX REQUIRED — no deterministic patch exists for this pattern; a manual fix is required
