# Detection Capability Report — measured, not claimed

This document answers one question: **"if you give the project any code, will it find the error?"**

The honest answer is **no, not every error**, and this report shows exactly where the boundary is.
Every number below was produced by a script in `tools/`, against the live API, on
2026-11-07. The raw JSON is in `reports/evaluation/capability_*.json`.

## 1. Headline numbers

Two operating modes exist. The difference is whether the snippet is *also executed* in the
constrained worker.

| Mode | Detection rate | Line accuracy | Runtime cases | How it works |
|---|---|---|---|---|
| **A. Static only** (`execute_evidence: false`, the default) | **36 / 42 = 85.7 %** | 36 / 36 = 100 % | 9 / 14 | AST rules, compiler front-ends, Flake8/Pylint, CodeBERT |
| **B. + execution evidence** (`execute_evidence: true`) | **42 / 42 = 100 %** | 42 / 42 = 100 % | 14 / 14 | Mode A, then the snippet runs in an isolated child and the crash becomes evidence |

Per-category, mode A → mode B:

| Category | Mode A | Mode B |
|---|---|---|
| syntax | 9 / 10 | 10 / 10 |
| runtime | 9 / 14 | 14 / 14 |
| logic | 6 / 6 | 6 / 6 |
| security | 8 / 8 | 8 / 8 |
| clean code (must stay silent) | 4 / 4 | 4 / 4 |

Reproduce:

```bash
python tools/probe_capabilities.py --delay 0.6            # mode A
python tools/probe_capabilities.py --execute --delay 0.6  # mode B
```

## 2. Why mode B finds more — and why it is opt-in

`python: return lst[10]` on a list whose length is only known at run time cannot be proven wrong
by a parser. Executing it produces `IndexError: list index out of range` at line 3. That is
*evidence*, not inference, so the finding is tagged `source: "execution"` and
`metadata.execution_confirmed: true`.

Execution is **opt-in per request** (`execute_evidence: true`) and gated by a deployment flag
(`DEBUG_EXECUTION_EVIDENCE_ENABLED`). It is **never** on by default, because the project rule is
that uploaded code must not run on the API host without isolation. What the worker actually
guarantees on this machine:

| Control | Implemented | Note |
|---|---|---|
| Non-root user | ✅ | drops to `nobody` when the API runs as root |
| CPU limit | ✅ | `RLIMIT_CPU`, reported as `CpuLimitExceeded` when it fires |
| Memory limit | ✅ | `RLIMIT_AS` (skipped for the JVM, which reserves a huge address space; `-Xmx256m` bounds it instead) |
| PID limit | ✅ | `RLIMIT_NPROC`, sized from the live process count |
| File size / core | ✅ | `RLIMIT_FSIZE` 2 MB, `RLIMIT_CORE` 0 |
| No network | ⚠️ **partial** | Python imports of `socket`, `ssl`, `http`, `urllib`, `requests`, `subprocess`, `ctypes` … are blocked by a preload guard. A C/C++/Java program can still open sockets: real blocking needs a network namespace, i.e. a container. |
| Fresh filesystem | ✅ | per-run temp dir, deleted afterwards, no host paths mounted |
| Wall clock | ✅ | subprocess timeout, whole process group killed |
| seccomp / cgroups | ❌ | needs Docker/container runtime — documented as a deployment step, not claimed |

So mode B is safe against accidental damage and runaway loops, but it is **not** a hard security
boundary for hostile code. Mode A is the one that is safe to expose publicly.

## 3. What static analysis (mode A) cannot see

These six samples are real misses in mode A, and the reasons are structural, not bugs to patch:

| Sample | Why it is missed statically |
|---|---|
| `py-syntax-2` (`return` outside function, reported as `logic`/`runtime`) | the category is right in spirit but not labelled `syntax`; mode B labels it correctly |
| `py-index` (`lst[10]` on an unknown-length list) | needs the run-time length |
| `py-attr` (`'hello'.nonexistent_attr`) | attribute existence on a value that is only known at run time |
| `java-divzero` (`10 / d` where `d = 0`) | javac lane needs the JVM; the pattern `int d = 0;` then `10 / d` is not in the rule set |
| `java-cast` (`(Integer) "str"`) | needs type-flow analysis; caught by execution as `ClassCastException` |
| `cpp-bounds` (`v[7]` on a 2-element vector) | static knowledge of `std::vector` size is not modelled; `_GLIBCXX_ASSERTIONS` + execution catches it |

## 4. What execution (mode B) still cannot see

Even with execution, a bug only appears if the program actually takes the failing path. Adversarial
probe (`tools/probe_limits.py`), **5 / 8 caught**:

| Sample | Caught? | Why |
|---|---|---|
| wrong formula (`w + h` where `w * h` was meant) | ❌ | intent is unknowable; the code is valid and runs |
| `while i <= n` off-by-one that stays in bounds | ❌ | no exception is raised, so there is no evidence |
| division by zero inside a function that is never called | ✅ | the static rule fires on the literal `1 / 0` |
| division by zero on a path the program never takes | ✅ | the static rule fires on `x / 0` |
| assignment in a Java condition (`age = 18`) | ✅ | javac type error + rule |
| `max()` that returns the minimum | ❌ | naming and semantics; nothing fails |
| signed/unsigned comparison in C++ | ✅ | new rule, high severity |
| `for (i = 0; i <= 3; i++)` over a 3-element vector | ✅ | new rule + `_GLIBCXX_ASSERTIONS` |

**The honest claim to put on a slide:** *"It finds syntax errors, provable runtime faults, security
patterns and a set of known logic patterns; with execution evidence enabled it reproduces real
crashes and reports them with the exact line. It cannot find a bug whose intent is unknowable, and
it does not execute arbitrary code unless you ask it to."*

## 5. Location accuracy

- Mode A: 36/36 detected findings were on the expected line (100 %).
- Mode B: 42/42 on the expected line (100 %), including `cpp-bounds`, where the container
  assertion names only a standard header — the line is recovered by **differential execution**
  (the program is re-run with each candidate line neutralised; the line whose neutralisation makes
  the program complete is the culprit).

Caveat: these are 42 hand-written samples, chosen to cover categories. That is a *capability
probe*, not a random-sample benchmark. The independent benchmark numbers (CodeBERT, hybrid vs
static on held-out data) live in `documentation/ML_RESULTS_2.0.md`.

## 6. Known gaps to state in the FYP report

1. No network namespace isolation for compiled languages (needs a container runtime).
2. No data-flow/taint analysis, so a bug that only triggers on unseen input is only caught when
   the input is present in the code.
3. Logic detection covers known patterns (mutable default, `== None`, unreachable code, shadowed
   built-ins, off-by-one loops, assignments in conditions, char-array vs literal, signed/unsigned)
   — not general semantic equivalence.
4. C++ container bounds are found by execution, not by static size tracking, unless the vector is
   initialised with a literal.
5. The five-language ambition stops at three implemented languages (Python, Java, C++) with an
   extractable analyzer interface.
