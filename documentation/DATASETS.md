# Datasets — what was downloaded, what was processed, what is inside

> ## ⚠ STATUS — read this before trusting sections 1–4
>
> Verified on 2026-11-07 against the files that are actually on disk. Sections 1–4 below describe an
> **earlier, larger pipeline run** whose intermediate directories a workspace rollback removed:
> `processed/dedup/`, `processed/labels/`, `processed/dataset/` and `processed/dataset_cpu/` **do not
> exist in this repository**, so the 149,971 / 114,045 / 79,778 / 5,158 counts below **cannot be
> re-derived from what shipped**. They are historical measurements, not current artifacts.
>
> What *is* on disk and re-derivable — and what the trained checkpoints were actually trained on:
>
> | corpus | classification train/val/test | repair train/val/test | statistics file |
> |---|---|---|---|
> | corpus_v2 | 2252 / 281 / 283 | 1832 / 229 / 229 | `processed/corpus_v2/statistics.json` |
> | corpus_v5 (**current**) | **3444 / 430 / 432** | **1171 / 146 / 147** | `processed/corpus_v5/statistics.json` |
> | quixbugs | 72 / 9 / 9 (90 total) | — | `processed/quixbugs/statistics.json` |
> | repair_v5 | — | 1883 / 235 / 236 | `processed/repair_v5/statistics.json` |
>
> Raw sources present (84 MB, not 1.9 GB): BugsInPy, Defects4J, Juliet, QuixBugs, Devign,
> CodeXGLUE-refinement. **Big-Vul and ManySStuBs4J are not in `ml/data/raw`** — ManySStuBs4J was
> consumed during corpus building (`raw_records: 10231` in `corpus_v5/statistics.json`) and Big-Vul
> contributed nothing, so the download-adapter row for it below is aspirational.
>
> `reports/evaluation/corpus_v5_audit.json` records the corpus verdict as **`problem`**:
> `class 'logic' is 94.6% java` and `class 'security' is 100.0% cpp`. See
> `documentation/PROMPT_AUDIT.md` §3 for why the reported F1 is really a language signal, and why the
> number is left as-is rather than re-sliced to look better.
>
> Re-derive the current numbers with:
> `python3 -c "import json;print(json.load(open('ml/data/processed/corpus_v5/statistics.json'))['records'])"`


Status as of 2026-12-01. Every count below comes from a `statistics.json` or manifest in this repository;
the file is named next to it. Nothing was synthesised to fill a gap: where a source yields no usable
records (Defects4J below) that is stated, not hidden.

## 1. Download status — all eight sources are on disk

`ml/data/raw/` (1.9 GB) holds the releases pulled by `ml/datasets/download_*.py`; the run record is
`ml/data/raw/dataset_manifest.json` (per-script status, exit code, duration, exact command).

| dataset | script | source used | local raw location |
|---------|--------|-------------|--------------------|
| BugsInPy | `download_bugsinpy.py` | github.com/soarsmu/BugsInPy (zip) | `raw/BugsInPy/` |
| Defects4J | `download_defects4j.py` | github.com/rjust/defects4j (zip) | `raw/Defects4J/` |
| QuixBugs | `download_quixbugs.py` | github.com/jkoppel/QuixBugs (zip) | `raw/QuixBugs/` |
| Juliet | `download_juliet.py` | NIST SARD 1.3 C/C++ and Java test suites | `raw/Juliet/` |
| CodeXGLUE | `download_codexglue.py` | defect-detection corpus + `code-refinement/data/medium` | `raw/codexglue/`, `raw/codexglue_refinement/` |
| Devign | `download_devign.py` | `google/code_x_glue_cc_defect_detection` parquet mirror | `raw/devign/` |
| Big-Vul | `download_bigvul.py` | MSR_20_Code_vulnerability_CSV_Dataset `all_c_cpp_release2.0.csv` | `raw/BigVul/` |
| ManySStuBs4J | `download_manystubs4j.py` | Zenodo record 3653444 (`sstubs`, `sstubsLarge`) | `raw/ManySStuBs4J/` |

`python ml/datasets/download_all.py --accept-license` re-runs the whole set and rewrites the manifest.

## 2. Processing pipeline (real counts)

```
raw  ──clean_data.py──►  processed/clean/  (in place per dataset)
     ──remove_duplicates.py──►  processed/dedup/   149,971 in → 114,045 kept (35,926 exact duplicates)
     ──label_data.py──►  processed/labels/        114,045 labelled records
     ──prepare_dataset.py──►  processed/dataset/     79,778 / 17,093 / 17,140 (train/val/test, leakage clean)
                         └─►  processed/dataset_cpu/ 3,609 / 769 / 780  (balanced, CPU training)
```

Source: `processed/dedup/statistics.json`, `processed/labels/statistics.json`,
`processed/dataset_cpu/statistics.json`.

Duplicates removed per source (exact-content hash, `remove_duplicates.py`): CodeXGLUE 360, Juliet 715,
BigVul 1,358, BugsInPy 14, **Devign 27,318 of 27,318**. The Devign mirror is a duplicate of records already
present from CodeXGLUE's defect corpus (same functions, same labels), so nothing unique was lost by dropping
it — but it does mean the `download_devign.py` path contributes **no** distinct training records in the
current corpus. That is a property of the overlap, not a download failure.

Careful reading of the per-source counts also shows **Defects4J contributes 1 record**: its zip contains the
framework, not the checked-out bug/fix worktrees (`defects4j checkout` needs a per-project setup and network
access to the project repositories). `documentation/DATASETS.md` previously claimed Defects4J needed a
`pairs.jsonl` export; that is still true, and it has not been produced here.

## 3. Label distribution after labelling

`processed/labels/statistics.json`:

| error_type | records |
|------------|--------:|
| logic | 74,542 |
| security | 16,253 |
| no_error | 14,687 |
| syntax | 5,692 |
| runtime | 2,871 |

By language (from `by_error_type_language`): Java 89,057, C/C++ 40,650, Python 469. The corpus is
overwhelmingly Java/C++; Python is scarce (469 records) and that is why the Python-only evaluation slices in
`reports/evaluation/MEASURED_RESULTS.md` are small.

Severity (`by_severity`): medium 79,728, high 18,712, low 15,065, critical 540 — all deterministic
heuristics, tagged `severity_source=deterministic_heuristic` in each record. No dataset supplies a trustworthy
per-bug severity, and none was invented.

Labels are derived from each source's own metadata wherever it exists (CWE ids, Juliet `bad/good` paths, bug
type strings, Devign/CodeXGLUE targets); the `label_source` field on every record says which rule fired, and
`label_data.py` logs the rule counts (`default_pair_fix`, `cwe_id`, …).

## 4. The CPU training slice (`dataset_cpu`)

`ml/data/processed/dataset_cpu/` — balanced caps per (class, language) cell, 600 records maximum, so the
5,158-record slice is not swamped by logic/Java:

| split | records | no_error | syntax | runtime | logic | security |
|-------|---------|----------|--------|---------|-------|----------|
| train | 3,609 | 420 | 427 | 776 | 1,144 | 842 |
| validation | 769 | 90 | 91 | 165 | 244 | 179 |
| test | 780 | 90 | 92 | 168 | 247 | 183 |

34 records were dropped for an empty `buggy_code`. Split by normalised-code group hash, `--seed 42`, with a
leakage check that exits non-zero if any group appears in two splits; it reported `clean`.

Rebuild:

```bash
python ml/preprocessing/prepare_dataset.py --max-per-class-language 600 \
       --out ml/data/processed/dataset_cpu
```

## 5. Record contract

One JSON object per line in every `*.jsonl`:

```json
{"language": "Python|Java|C++", "buggy_code": "...", "fixed_code": "..."|null,
 "error_type": "no_error|syntax|runtime|logic|security", "severity": "low|medium|high|critical",
 "explanation": "...", "source_dataset": "BugsInPy", "source_id": "...",
 "dataset": "BugsInPy", "source_id": "...", "split": "train",
 "label_source": "dataset_target|cwe_id|...", "error_type_source": "dataset|heuristic",
 "severity_source": "heuristic_error_type|...", "cwe": "CWE-476"|null}
```

`fixed_code` is `null` for classification-only sources (CodeXGLUE defect corpus, Devign): no repaired code is
invented for them. `tokenize_data.py` writes CodeBERT (`microsoft/codebert-base`, 50,265 vocab, 256 tokens)
and repair tokenisations; the repair side falls back to `fallback-regex` when the CodeT5 tokenizer is not
installed, and records which tokeniser it used (`processed/tokenized/statistics.json`).

## 6. Licences

Each source keeps its own terms. BugsInPy, Defects4J, QuixBugs, CodeXGLUE, Devign, Big-Vul and ManySStuBs4J are
research artefacts distributed on GitHub/Zenodo; read their LICENSE before redistributing. The Juliet test
suite is published by NIST for testing purposes and must not be redistributed as a product. Nothing from
these datasets is shipped in the application; only derived records used for local training remain in
`ml/data/`.
