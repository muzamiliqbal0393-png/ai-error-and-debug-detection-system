# Testing and verification

Every row below was run in this workspace on 2026-11-07 at git `b4660b4`. The command is given so
the result can be reproduced; nothing here is a projection.

## 1. The suites

| Suite | Command | Result |
|---|---|---|
| Backend (everything) | `python -m pytest tests` | **352 passed, 14 skipped, 0 failed** (~113 s) |
| End-to-end acceptance | `PYTHONPATH=$PWD:$PWD/backend python3 scripts/qa_end_to_end.py` | **24 passed, 0 failed**, exit 0 |
| Analyzer false-positive regression | `pytest tests/test_real_world_false_positives.py tests/test_dogfood_false_positives.py` | **15 + 23 = 38 passed** |
| PDF report | `pytest tests/test_pdf_report.py -o addopts=""` | **8 passed** |
| Accounts / JWT | `pytest tests/test_auth_accounts.py -o addopts=""` | **20 passed** |
| Projects / analytics | `pytest tests/test_projects_analytics.py -o addopts=""` | **8 passed** |
| REST surface (DELETE, issues, reports) | `pytest tests/test_rest_surface.py -o addopts=""` | **9 passed** |
| Single-URL frontend serving | `pytest tests/test_frontend_serving.py -o addopts=""` | **9 passed** |
| Fix engine fuzz (ad hoc) | 11 buggy Py/Java/C++ files, every finding patched then re-parsed/compiled | 0 broken, 0 no-op, 0 crash |
| VS Code extension | `cd vscode-extension && npm ci && npm run compile && node smoke.js` (live server on :8000) | **15 passed, 0 failed** |
| Frontend production build | `cd frontend && npm ci && npm run build` | builds in ~5 s, entry 206 kB |
| Python compilation | `python -m compileall -q backend ml scripts tests` | passes |

### Why 14 tests are skipped
They are platform-gated, not failing: the native `javac`/`g++` lanes when the binary is absent, the
optional Tree-sitter grammars, and checks that need `pypdf`. Each skip prints its reason; the API
reports the same absence in `model_status.tools` rather than pretending a lane ran.

## 2. What the suite covers

**Analyzers** — Python 52 rules (syntax, runtime, logic, security: CWE-89/95/78/798, XXE, YAML,
pickle), Java 36 rules (NPE on nullable parameters, array bounds, loop boundary, `==` on strings,
unboxing, division by collection size, checked cast), C++ 36 rules (uninitialised read, out-of-bounds,
`strcpy`, divide-by-zero, null deref, use-after-delete, signedness). Both the defect **and** the clean
control are asserted: `CleanControl.java` and `clean_control.cpp` must produce **zero** findings.

**Repair** — 58 deterministic rules; every patch is re-parsed (Python) or re-compiled (Java/C++) and
a patch that would not parse is refused instead of returned. Ownership/backup semantics for
`POST /api/fixes/apply` (opt-in, sha256 staleness check, path containment) are covered.

**API** — analysis, upload, format, fix, explain, repair-loop, project upload, history (search,
filters, CSV, Markdown, PDF), delete with ownership, issues, reports, analytics windows, accounts
(register/login/me/logout/status, identical 401 wording, `alg:none` and forged-token rejection,
throttling), models/metrics/benchmarks transparency, feedback review workflow, dataset registry.

**Security behaviours asserted by tests** — submitted code is never imported or executed
(`test_no_untrusted_python_execution` writes a marker file and asserts it does not exist); ZIP intake
rejects traversal, symlinks, bombs and >400 entries; unparseable patches are refused; no server path
leaks into any JSON response; cross-account deletion is 403.

## 3. Honest gaps in test coverage

- **No browser automation run here.** `frontend/e2e` (Playwright) needs a browser download that this
  sandbox does not have. The build, the serving contract and every API the pages call are tested.
- **Docker images are not built here** (no Docker binary). `docker-compose.yml` is valid YAML with
  services `backend / frontend / backend-ml`; the build runs in CI or on any Docker host.
- **Load testing** beyond 12 concurrent analyses on one CPU host was not performed.
- **Model accuracy** is only what the evaluation artifacts say; there is no "accuracy" test that
  asserts a threshold, because asserting a low number as "passing" would be dishonest.

## 4. Reproducing the two headline numbers

```bash
# 1. the suite
python -m pytest tests -q | tail -1
#   -> 352 passed, 14 skipped

# 2. our own code, through our own analyzer (the false-positive measure)
PYTHONPATH=$PWD:$PWD/backend python3 - <<'PY'
import pathlib, collections
from app.analyzers.python_analyzer import PythonAnalyzer
files = [f for r in ("backend","ml/evaluation","ml/training","scripts","tests")
         for f in pathlib.Path(r).rglob("*.py") if "__pycache__" not in str(f)]
total = sum(len(PythonAnalyzer().analyze(f.read_text()).findings) for f in files)
print(len(files), "files ->", total, "findings")     # 107 files -> 41 findings, 0 crashes
PY
```
