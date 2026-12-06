# System Architecture

![Architecture diagram](architecture.svg)

## Runtime flow

```mermaid
flowchart LR
    A[React + Monaco] -->|JSON / multipart UTF-8| B[FastAPI validation]
    B --> C[Language detection]
    C --> D{Analyzer adapter}
    D --> P[Python AST\nFlake8 / Pylint]
    D --> J[Java source rules\nJavaParser / PMD]
    D --> X[C++ rules\nCompiler / Cppcheck / Clang-Tidy]
    P --> H[Finding merge + deduplication]
    J --> H
    X --> H
    H --> I{AI enabled + configured?}
    I -->|No| F[Labeled static/fallback report]
    I -->|Yes| CB[CodeBERT classifier]
    CB --> T5[CodeT5 repair when no safe deterministic patch]
    T5 --> SC[StarCoder2 explanation on demand]
    SC --> R[Ranked structured report]
    F --> R
    R --> DB[(SQLite / PostgreSQL)]
    R --> A
    A -->|Accept / reject| FB[Developer feedback]
    FB --> RV[Separate human review]
    RV -->|Approved only| EXP[Feedback training export]
```

## Component responsibilities

| Layer | Responsibility | Important integrity constraint |
|---|---|---|
| React client | Editing, upload, dashboards, comparisons, review | Uses relative API URLs; no localhost calls from browser code |
| Monaco | Syntax modes, line numbers, markers, formatting action, before/after | Bundled locally with an editor worker |
| FastAPI | Validation, upload limits, analysis, persistence, jobs | Never imports/executes submitted programs |
| Analyzer adapters | Parse and identify potential defects | Tool availability and failures are returned explicitly |
| AI runtime | Lazy CodeBERT/CodeT5/StarCoder2 loading | Requires explicit opt-in/configuration; records load errors |
| Hybrid engine | Merge, deduplicate, severity-rank, fix-source attribution | Distinct same-line defects are preserved; model-inferred lines are labeled |
| Database | Analyses, findings, fixes, models, datasets, jobs, feedback | Accepted feedback is not immediately training-eligible |
| Job manager | Actual training/preprocessing subprocesses | Streams logs and writes metrics only when emitted |
| Evaluation | Held-out metrics, plots, system comparison | No report file means `not_evaluated` in the UI |

## Language extension contract

New C/JavaScript/C#/Go/PHP/Kotlin/Rust support can be added without changing the report schema:

1. Implement `analyze(source) -> AnalyzerResult` with `Finding` objects.
2. Register the analyzer in `HybridDetectionEngine.analyzers` and extension/language aliases.
3. Add safe upload extensions and Monaco language mapping.
4. Add parser/tool availability to `tools`.
5. Keep `category`, `severity`, `line`, `code`, `reason`, `suggestion`, and `source` semantics unchanged.
6. Add tests for exact lines, false positives, safe subprocess behavior, and deduplication.

## Database entities

`User` (reserved; authentication disabled), `Analysis`, `DetectedError`, `SuggestedFix`, `ModelInformation`, `TrainingRecord`, `DatasetInformation`, and `DeveloperFeedback`. SQLAlchemy uses SQLite by default and supports a PostgreSQL URL. Relationships cascade analysis findings/fixes appropriately; feedback preserves the original and accepted/rejected code for controlled review.
