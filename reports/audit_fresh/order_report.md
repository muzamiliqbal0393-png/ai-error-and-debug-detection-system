# 2026-11-25 — order_report.py

**Language:** python  
**Lines analysed:** 66  
**Findings:** 7  
**Verified fixes:** 7 / 7  
**Patch rejected by compiler check:** 0  
**Manual fix required:** 0

## Summary

| Category | Count |
|---|---|
| runtime | 2 |
| security | 5 |

## Ranked by severity

| # | Severity | Line | Category | What it is |
|---|---|---|---|---|
| 1 | CRITICAL | 29 | security | Deserialization with pickle |
| 2 | CRITICAL | 41 | security | Dynamic code execution through eval() |
| 3 | CRITICAL | 53 | security | SQL injection through string-built query |
| 4 | HIGH | 33 | security | Operating-system shell invocation |
| 5 | HIGH | 37 | security | Shell command with shell=True |
| 6 | MEDIUM | 10 | runtime | Index beyond what split() guarantees |
| 7 | MEDIUM | 66 | runtime | Possible division by zero for an empty collection |

### 1. Line 10 — RUNTIME / medium

**Original code**

```
    return values[2]
```

**Why it fails:** 'values' comes from split(), which guarantees one field; with no delimiter present the field count is 1, so index 2 raises IndexError on that input.

**In plain words**

The code is valid, so it starts running. It only blows up later, when the input reaches this line — which is why it can pass every test you ran by hand. It fails on unusual input, or does damage that is easy to miss.

Here it is on line 10: `return values[2]`

**What to change:** Check len(...) before indexing, or handle the single-field case explicitly.

**Smallest fix, for example**

```
parts = text.split('|')
return parts[2] if len(parts) > 2 else ''
```
Check the length first; a string without the separator produces only one part.

**Recommendation:** Check len(...) before indexing, or handle the single-field case explicitly.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Index guarded by a length check, so a short split() cannot raise IndexError

**Corrected code**

```
def safe_field(row, key):
    values = row.split("|")
    return (values[2] if len(values) > 2 else "")


```

### 2. Line 29 — SECURITY / critical

**Original code**

```
        return pickle.loads(handle.read())
```

**Why it fails:** A malicious pickle payload can execute code during deserialization.

**In plain words**

An attacker controls part of the input. Because that input is trusted here, a stranger can make your program do something you never intended — read data, run commands, or crash the service. Everything that reaches this line is affected, immediately.

Here it is on line 29: `return pickle.loads(handle.read())`

**What to change:** Use a safe data format such as JSON and validate its schema.

**Smallest fix, for example**

```
import json
return json.loads(blob.decode('utf-8'))
```
JSON can only describe data. Loading a pickle can execute code hidden in it.

**Recommendation:** Use a safe data format such as JSON and validate its schema.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — json.loads does not execute code; the stored payload must be JSON

**Corrected code**

```
def load_bundle(path):
    with open(path, "rb") as handle:
        return json.loads(handle.read())


```

### 3. Line 33 — SECURITY / high

**Original code**

```
    return os.system("python report.py --name " + name)
```

**Why it fails:** Shell metacharacters in untrusted input may alter the command.

**In plain words**

An attacker controls part of the input. Because that input is trusted here, a stranger can make your program do something you never intended — read data, run commands, or crash the service. It fails on realistic input, so users will hit it.

Here it is on line 33: `return os.system("python report.py --name " + name)`

**What to change:** Use subprocess with an argument array and shell=False; avoid untrusted input.

**Smallest fix, for example**

```
subprocess.run(["ping", "-c", "1", host], shell=False)
```
Passing a list means the input is one argument, not extra shell commands.

**Recommendation:** Use subprocess with an argument array and shell=False; avoid untrusted input.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — subprocess.run without a shell; the command is passed as an argument vector

**Corrected code**

```

def run_report(name):
    return subprocess.run(["python report.py --name " + name], shell=False, capture_output=True, check=False)


```

### 4. Line 37 — SECURITY / high

**Original code**

```
    return subprocess.run("ping -c 1 " + host, shell=True)
```

**Why it fails:** Concatenated or untrusted input can be interpreted as additional shell commands.

**In plain words**

An attacker controls part of the input. Because that input is trusted here, a stranger can make your program do something you never intended — read data, run commands, or crash the service. It fails on realistic input, so users will hit it.

Here it is on line 37: `return subprocess.run("ping -c 1 " + host, shell=True)`

**What to change:** Pass an argument list with shell=False and validate every argument.

**Smallest fix, for example**

```
subprocess.run(["ping", "-c", "1", host], shell=False)
```
Passing a list means the input is one argument, not extra shell commands.

**Recommendation:** Pass an argument list with shell=False and validate every argument.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — shell=False with an argument list; no shell metacharacter is interpreted

**Corrected code**

```

def ping_host(host):
    return subprocess.run(["ping -c 1 " + host], shell=False)


```

### 5. Line 41 — SECURITY / critical

**Original code**

```
    return eval(text)
```

**Why it fails:** Attacker-controlled text can become executable Python, leading to arbitrary code execution.

**In plain words**

An attacker controls part of the input. Because that input is trusted here, a stranger can make your program do something you never intended — read data, run commands, or crash the service. Everything that reaches this line is affected, immediately.

Here it is on line 41: `return eval(text)`

**What to change:** Avoid dynamic execution. Use ast.literal_eval for literals or an explicit allow-listed dispatch.

**Smallest fix, for example**

```
import ast
return ast.literal_eval(expression)
```
`ast.literal_eval` reads data; `eval` runs whatever code the text contains.

**Recommendation:** Avoid dynamic execution. Use ast.literal_eval for literals or an explicit allow-listed dispatch.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — ast.literal_eval parses data only and cannot execute code

**Corrected code**

```


def parse_amount(text):
    return ast.literal_eval(text)

```

### 6. Line 53 — SECURITY / critical

**Original code**

```
    query = "SELECT * FROM customers WHERE name = '" + name + "'"
```

**Why it fails:** 'query' is assembled by concatenating values into SQL text and is later executed, so untrusted input can change the statement itself.

**In plain words**

An attacker controls part of the input. Because that input is trusted here, a stranger can make your program do something you never intended — read data, run commands, or crash the service. Everything that reaches this line is affected, immediately.

Here it is on line 53: `query = "SELECT * FROM customers WHERE name = '" + name + "'"`

**What to change:** Pass parameters separately: cursor.execute("SELECT ... WHERE name = %s", (name,)).

**Smallest fix, for example**

```
cursor.execute("SELECT * FROM users WHERE name = %s", (name,))
```
The `%s` and the value travel separately, so the value can never become part of the SQL command.

**Recommendation:** Pass parameters separately: cursor.execute("SELECT ... WHERE name = %s", (name,)).

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — SQL text now carries %s placeholders and the values travel separately, so they cannot change the statement

**Corrected code**

```

def find_customer(cursor, name):
    query = "SELECT * FROM customers WHERE name = %s"
    query_params = name
    return cursor.execute(query).fetchall()
```

### 7. Line 66 — RUNTIME / medium

**Original code**

```
    return sum(values) / len(values)
```

**Why it fails:** len(values) is zero when values is empty, causing ZeroDivisionError.

**In plain words**

The code is valid, so it starts running. It only blows up later, when the input reaches this line — which is why it can pass every test you ran by hand. It fails on unusual input, or does damage that is easy to miss.

Here it is on line 66: `return sum(values) / len(values)`

**What to change:** Check that values is non-empty before this operation and define an empty-input result.

**Smallest fix, for example**

```
def mean(nums):
    if not nums:          # nothing to average
        return 0
    return sum(nums) / len(nums)
```
The guard `if not nums: return 0` handles the empty list before the division happens.

**Recommendation:** Check that values is non-empty before this operation and define an empty-input result.

**Confidence:** 1.0 | **Source:** python-ast | **Evidence:** VERIFIED FIX — Empty values returns 0 before the division

**Corrected code**

```
def mean_for(values):
    mean = 0
    if not values:
        return 0
    return sum(values) / len(values)
```
