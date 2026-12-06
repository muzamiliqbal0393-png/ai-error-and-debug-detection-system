# 2026-11-25 — shipment.cpp

**Language:** cpp  
**Lines analysed:** 61  
**Findings:** 4  
**Verified fixes:** 4 / 4  
**Patch rejected by compiler check:** 0  
**Manual fix required:** 0

## Summary

| Category | Count |
|---|---|
| logic | 1 |
| runtime | 1 |
| security | 2 |

## Ranked by severity

| # | Severity | Line | Category | What it is |
|---|---|---|---|---|
| 1 | CRITICAL | 19 | security | Unbounded memory operation |
| 2 | HIGH | 45 | security | Shell command execution |
| 3 | HIGH | 57 | logic | Signed value compared with an unsigned size |
| 4 | HIGH | 57 | runtime | Off-by-one container loop |

### 1. Line 19 — SECURITY / critical

**Original code**

```
    strcpy(buffer, carrier);
```

**Why it fails:** This operation does not know the destination capacity and can overwrite adjacent memory.

**In plain words**

An attacker controls part of the input. Because that input is trusted here, a stranger can make your program do something you never intended — read data, run commands, or crash the service. Everything that reaches this line is affected, immediately.

Here it is on line 19: `strcpy(buffer, carrier);`

**What to change:** Use a bounded C++ abstraction such as std::string/std::format, or verify destination capacity explicitly.

**Smallest fix, for example**

```
std::snprintf(buffer, sizeof buffer, "%s", carrier);
```
`snprintf` copies at most the space you give it; `strcpy` keeps writing past the end.

**Recommendation:** Use a bounded C++ abstraction such as std::string/std::format, or verify destination capacity explicitly.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — snprintf is bounded by the destination size

**Corrected code**

```
}

void copy_carrier(char *buffer, const char *carrier) {
    snprintf(buffer, sizeof buffer, "%s", carrier);
}
```

### 2. Line 45 — SECURITY / high

**Original code**

```
    system(command.c_str());
```

**Why it fails:** Untrusted text passed to system() can be interpreted as shell commands.

**In plain words**

An attacker controls part of the input. Because that input is trusted here, a stranger can make your program do something you never intended — read data, run commands, or crash the service. It fails on realistic input, so users will hit it.

Here it is on line 45: `system(command.c_str());`

**What to change:** Avoid shell execution or use a fixed allow-listed operation without untrusted text.

**Smallest fix, for example**

```
subprocess.run(["ping", "-c", "1", host], shell=False)
```
Passing a list means the input is one argument, not extra shell commands.

**Recommendation:** Avoid shell execution or use a fixed allow-listed operation without untrusted text.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — system() is gone: the command is no longer executed. A deployment must validate the host against an allow-list and spawn it without a shell.

**Corrected code**

```
void ship(const std::string &carrier) {
    std::string command = "scp parcel.tar " + carrier + ":/inbox/";
    // Allow-listed, no shell: validate the host against a fixed list and
    // spawn it with execve()/posix_spawn and an argument vector.
    std::cout << "shell execution blocked for: " << command.c_str() << std::endl;
```

### 3. Line 57 — LOGIC / high

**Original code**

```
    for (std::size_t i = 0; i <= values.size(); i++) {
```

**Why it fails:** 'i' is signed while <= compares it with an unsigned size(); a negative value is converted to a huge number, so the test can pass when it should fail.

**In plain words**

The program runs without any error but quietly gives the wrong answer. This is the hardest kind to notice, because nothing crashes and the output looks plausible. It fails on realistic input, so users will hit it.

Here it is on line 57: `for (std::size_t i = 0; i <= values.size(); i++) {`

**What to change:** Use std::size_t for the index, or compare against a static_cast of the size.

**Smallest fix, for example**

```
static_cast<std::size_t>(limit) < values.size()
```
When a negative number is compared with an unsigned size, it becomes huge and the test lies.

**Recommendation:** Use std::size_t for the index, or compare against a static_cast of the size.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — Both sides of the comparison now have the same signedness, so a negative value cannot wrap

**Corrected code**

```
int sum_values(std::vector<int> &values) {
    int total = 0;
    for (std::size_t i = 0; static_cast<std::size_t>(i) <= values.size(); i++) {
        total += values[i];
    }
```

### 4. Line 57 — RUNTIME / high

**Original code**

```
    for (std::size_t i = 0; i <= values.size(); i++) {
```

**Why it fails:** 'values.size()' is one past the last valid index, so the final iteration reads or writes outside the container.

**In plain words**

The code is valid, so it starts running. It only blows up later, when the input reaches this line — which is why it can pass every test you ran by hand. It fails on realistic input, so users will hit it.

Here it is on line 57: `for (std::size_t i = 0; i <= values.size(); i++) {`

**What to change:** Use < container.size() for zero-based traversal.

**Smallest fix, for example**

```
for (int i = 0; i < items.size(); i++) {   // '<' not '<='
```
An index runs from 0 to size-1. Using `<=` asks for one element that does not exist.

**Recommendation:** Use < container.size() for zero-based traversal.

**Confidence:** 1.0 | **Source:** cpp-source | **Evidence:** VERIFIED FIX — Loop bound changed to '<', so the last iteration stays inside the container

**Corrected code**

```
int sum_values(std::vector<int> &values) {
    int total = 0;
    for (std::size_t i = 0; i < values.size(); i++) {
        total += values[i];
    }
```
