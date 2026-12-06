# API Reference

Interactive documentation: `/docs`; OpenAPI JSON: `/openapi.json`. Requests/responses are JSON unless upload is specified. All analysis endpoints treat source as untrusted text and never execute it.

## Account endpoints (`/api/auth`)

| Method | Path | Purpose | Success | Notes |
|---|---|---|---|---|
| POST | `/api/auth/register` | Create an account and return a JWT | 201 | 409 on duplicate email, 422 on bad email/short password |
| POST | `/api/auth/login` | Sign in | 200 | 401 with a deliberately identical message for wrong password and unknown email |
| POST | `/api/auth/logout` | Revoke the presented token in the database and answer `revocation: "persisted"` | 200 | writes a `revoked_tokens` row, so the logout survives a restart and holds across instances; expired rows are pruned on read |
| GET | `/api/auth/me` | Resolve the bearer token to the account | 200 | 401 for missing/expired/foreign/revoked tokens |
| GET | `/api/auth/status` | Report the mechanism: algorithm, hashing, TTL, throttling, limits, password-reset state | 200 | no secrets returned |
| POST | `/api/auth/forgot-password` | Start a password reset; always 200 with the same message whether or not the address exists | 200 | `delivery` is `emailed`, `not_configured` (link written to the log) or `failed:<Exception>` — never a false claim that mail was sent |
| POST | `/api/auth/reset-password` | Redeem a single-use reset token and set the new password | 200 | 400 for unknown/used/expired token; the token is stored only as a SHA-256 hash |

Tokens are `Authorization: Bearer <jwt>`; the same header also accepts the optional deployment API
token when `DEBUG_AUTH_ENABLED=true`. A signed-in token takes precedence over a pasted API token.
Signing comes from `DEBUG_JWT_SECRET`; revocation is a database row in `revoked_tokens`, so logging out
on one instance invalidates the token on every instance and across restarts. If the secret is not
configured the process generates one, so sessions do not survive a restart and `/api/health` reports
`accounts.secret = "ephemeral"`.

Rate limiting counts in the `rate_limit_buckets` table, so the window is shared by every process in
front of the same database; if the database is unavailable the limiter falls back to an in-process
window rather than failing the request.

## Required endpoints

| Method | Path | Purpose | Success |
|---|---|---|---|
| POST | `/api/analyze` | Validate and analyze source, persist a report | 201 |
| POST | `/api/upload` | Validate UTF-8 source upload and return text | 200 |
| POST | `/api/fix` | Deterministic or configured CodeT5 full-source patch | 200 |
| POST | `/api/explain` | StarCoder2 or explicitly labeled fallback explanation | 200 |
| GET | `/api/history` | Search/filter persisted reports by text, language, category, and severity | 200 |
| DELETE | `/api/history/{analysis_id}` | Delete an analysis and its findings (403 if it belongs to another account) | 200 |
| GET | `/api/history/{analysis_id}/report.pdf` | PDF report rendered from the same persisted record | 200 |
| GET | `/api/issues` | Flat list of every finding across analyses (`category`, `severity`, `language`, `source`, `limit`, `offset`) | 200 |
| GET | `/api/issues/{issue_id}` | One finding with its suggested fixes | 200 |
| GET | `/api/reports` | Analyses that have a report, with working md/pdf/json/csv URLs | 200 |
| GET | `/api/history/{analysis_id}/report.md` | Generate a Markdown report from persisted findings | 200 |
| GET | `/api/history/export.csv` | Export up to 5,000 filtered report summaries | 200 |
| GET | `/api/models` | Model runtime state and discovered checkpoints | 200 |
| GET | `/api/datasets` | Eight registry entries and actual local status | 200 |
| GET | `/api/metrics` | Actual evaluation artifacts or `not_evaluated` | 200 |
| POST | `/api/train` | Queue real CodeBERT/CodeT5 training | 202 |
| GET | `/api/train/status` | Latest jobs or one `training_id` | 200 |
| GET | `/api/health` | Database/model/execution status | 200 |

## Analyze

```http
POST /api/analyze
Content-Type: application/json

{
  "code": "def average(nums):\n    return sum(nums) / len(nums)\n",
  "language": "python",
  "filename": "average.py",
  "include_ai": true
}
```

`language`: `auto`, `python`, `java`, `cpp` (aliases `py`, `c++`, `cc`, `cxx`). NUL/blank input and unsupported languages are rejected. The report includes `findings`, `summary`, `model_status`, `language`, `duration_ms`, and full source. Each finding includes category, severity, line/column, problematic code, reason, suggestion, producing source, confidence, metadata, and any actual patch/fix source.

`include_ai=true` is a request, not a promise: if AI is disabled/unconfigured, the response says so and uses static findings/fallbacks only.

## Upload

`multipart/form-data` fields `file` and optional `language`. Extensions: `.py`, `.java`, `.cpp`, `.cc`, `.cxx`, `.h`, `.hpp`. Default limit 1,000,000 bytes. Binary/NUL and non-UTF-8 files are rejected. Filenames are reduced to their basename.

## Source formatting

`POST /api/format` accepts `code` and `language`. Python uses Black through a safe parser subprocess; Java/C++ use clang-format when installed. The response identifies the actual formatter and returns `executed=false`. Missing clang-format returns 409; invalid source returns 422.

## Fix

```json
{"analysis_id":"<uuid>","error_id":"<uuid>","use_ai":true}
```

Returns `fixed_code`, `fix_source` (`deterministic` or `codet5`), `fix_id`, and `review_required`. If no safe patch/model is available, returns **409** rather than inventing code.

## History and dashboard

- `GET /api/history?q=average&category=runtime&language=python&severity=medium&limit=50&offset=0`
- `GET /api/history/{analysis_id}` — full report used by `/analysis/{analysis_id}` share links
- `GET /api/history/{analysis_id}/report.md` — UTF-8 Markdown attachment containing metadata, model/tool transparency, findings, source, and review caveats
- `GET /api/history/export.csv?q=average&category=runtime&language=python&severity=medium` — CSV attachment with severity totals and relative report paths; the same filters as history, capped at 5,000 records
- `GET /api/dashboard/summary` — actual SQL totals, categories, severities, recent reports

History text search is capped at 100 query characters; list pages accept `limit=1..200` and a nonnegative offset. CSV cells beginning with spreadsheet formula characters (`=`, `+`, `-`, `@`) are apostrophe-neutralized. Export filenames are reduced to safe download stems. Missing report IDs return **404**.

## Training

```json
{
  "model_type":"codebert",
  "dataset_path":"ml/data/processed/combined",
  "pretrained_model":"microsoft/codebert-base",
  "epochs":3,
  "batch_size":8,
  "learning_rate":0.00002,
  "max_length":256
}
```

Dataset paths must remain under `ml/data/processed` and contain `train.jsonl` and `validation.jsonl`. Missing `torch`, `transformers`, or `sklearn` returns **409** with installation guidance. When `DEBUG_SERVERLESS_MODE=true`, training and dataset-preparation job creation instead return **503** before creating a job, because background workers are not durable on Vercel Functions. The subprocess command uses an argument list without a shell. Logs stream into `TrainingRecord.logs`; metrics/checkpoint paths appear only after actual artifacts exist.

`GET /api/health` includes `runtime_mode` (`persistent` or `vercel_serverless`), `database_engine` (`SQLite` or `PostgreSQL`, reported from the live connection URL and rendered by the UI instead of a hardcoded label), and a `limitations` array so deployed constraints are visible rather than implied.

## Dataset preprocessing and samples

- `POST /api/datasets/{slug}/prepare` — queue the actual adapter when raw data is present
- `GET /api/datasets/{slug}/samples` — first five actual processed train records or **404**

## Feedback and controlled review

- `POST /api/feedback` — `accepted`/`rejected`, original/fixed code, analysis/finding IDs
- `GET /api/feedback?reviewed=false`
- `POST /api/feedback/{feedback_id}/review` — `{"decision":"approve"}` or `{"decision":"reject"}`

New feedback always starts `reviewed=false` and `eligible_for_training=false`. Only an approved, accepted, nonblank fix becomes export-eligible.

## Common status codes

`400` invalid path/content; `404` missing report/dataset/samples; `409` unavailable fix, dependency, data, or raw source; `413` upload/source too large; `415` unsupported file extension; `422` schema validation failure. FastAPI exception responses include a `detail` message consumed by the frontend error/toast states.
