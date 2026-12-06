# Security and Reliability

## Untrusted source policy

The API treats every submitted program as untrusted text. It does **not** call Python `exec`, `eval`, `__import__`, a submitted script, a produced executable, or a Java annotation processor. Tests verify that source containing a file-write operation does not create the requested file during analysis.

C++ uses `-fsyntax-only`, which parses/type-checks without linking or running a binary. Pylint, Flake8, PMD, JavaParser, Cppcheck, and Clang-Tidy run as analyzers, not as submitted applications.

## Controls implemented

- Pydantic source length, blank/NUL checks, language allowlist, and typed numeric training parameters.
- Upload basename normalization, extension allowlist, byte limit, NUL rejection, UTF-8 decoding.
- Analyzer subprocess argument arrays with `shell=False`, sanitized environment, temporary directories, timeouts.
- POSIX CPU, output-file-size, and file-descriptor limits around analyzer processes.
- No target binary output or host execution; optional sandbox contract disabled by default.
- Training dataset path confined to `ml/data/processed`; subprocess arguments are not shell-interpolated.
- Model loading is opt-in and lazy. CodeBERT requires a local fine-tuned checkpoint and explicit label mapping.
- CORS origin allowlist, no credentialed CORS, limited HTTP methods/headers.
- SQLAlchemy bound parameters; no SQL string concatenation for search/filter values.
- Secrets are not written by the application. `.env` and credential files are excluded from source snapshots.

## External tool output contracts

- **JavaParser:** configure `DEBUG_JAVAPARSER_COMMAND` to a trusted wrapper that accepts a source path and emits either a JSON list or `{"problems":[...]}`. Problem fields: `line`, `column`, `message`, optional `category`, `severity`, `suggestion`.
- **PMD:** configure `DEBUG_PMD_COMMAND` to a trusted PMD invocation ending in its input argument option and requesting JSON, e.g. a wrapper around `pmd check -f json -d`. The API appends the temporary source path and imports `files[].violations[]`.
- **SpotBugs:** requires bytecode. The host does not compile untrusted Java, so the default status is `requires_sandboxed_bytecode`; configuring a command string alone does not bypass this policy.
- **Cppcheck/Clang-Tidy:** detected on `PATH`, run with temporary source and resource limits, and only parsed diagnostics are merged.

## Optional isolated execution worker

`IsolatedExecutionService` is intentionally disabled and unimplemented until deployment controls exist. A legitimate runtime-testing worker should be separate from the API and provide:

1. Ephemeral unprivileged container/VM, read-only root filesystem, small tmpfs working directory.
2. No network, no host mounts, no Docker socket, no secrets or cloud metadata access.
3. Dropped capabilities, no-new-privileges, seccomp/AppArmor, non-root UID.
4. CPU/wall-clock, memory, process, file-size, and output limits.
5. Fresh toolchain without annotation processors/plugins; stdout/stderr caps and forced cleanup.
6. Separate queue and authentication/authorization policy.

Do not set `DEBUG_SANDBOX_EXECUTION_ENABLED=true` on the main API and assume this creates isolation; it does not.

## Production deployment notes

Use HTTPS, reverse-proxy request limits/rate limits, authentication for training/review endpoints, secret management, PostgreSQL migrations/backups, dependency scanning, model checksum/provenance review, dataset license review, and centralized logs without sensitive source retention. Disable development reload and bind private interfaces unless public exposure is intended.
