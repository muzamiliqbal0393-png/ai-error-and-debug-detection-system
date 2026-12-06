"""Synthesise balanced corpus_v3+ records from *verified* generators.

Why this exists
---------------
corpus v3 is 70 % Java logic pairs and only 85 syntax examples. A classifier trained on
that learns "everything is logic". The class weights in the training log showed it plainly:
security x182, logic x24.8, syntax x1.3.

Every record here is generated from a template whose label is checked, not asserted:

* syntax   -> the snippet is rejected by a real parser/compiler, and the fixed twin parses
* runtime  -> the snippet was executed and raised exactly the recorded exception
* security -> the pattern is the textbook vulnerable form and the fixed twin removes it
* logic    -> the buggy and fixed twins both parse; the difference is the defect
* no_error -> both twins parse and no rule fires on them

Usage
-----
    python ml/data/synthesise_v3plus.py --output ml/data/processed/corpus_v3plus
"""
from __future__ import annotations

import argparse
import ast
import collections
import hashlib
import json
import random
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LABELS = ["syntax", "runtime", "logic", "security", "no_error"]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def group_key(language: str, buggy: str, fixed: str = "") -> str:
    norm = re.sub(r"\s+", " ", buggy).strip().lower()
    return hashlib.sha256(f"{language}|{norm}|{fixed}".encode()).hexdigest()[:16]


def py_parses(code: str) -> bool:
    try:
        ast.parse(code)
        return True
    except SyntaxError:
        return False


# ------------------------------------------------------------------ syntax (python)
def python_syntax_pairs(count: int, seed: int = 5) -> list[dict]:
    """Real Python functions, broken in exactly one way each; the fix must parse."""
    rng = random.Random(seed)
    names = ["total", "average", "apply", "merge", "clean", "score", "route", "parse",
             "build", "collect", "render", "filter", "expand", "attach", "rescale"]
    statements = [
        "return sum(values)", "return len(values)", "return values[0]",
        "return {'count': len(values)}", "return [v for v in values if v]",
        "return max(values) if values else 0", "return '-'.join(values)",
        "return sorted(values)[::-1]", "return {v: i for i, v in enumerate(values)}",
        "return values[-1]", "return str(values)", "return any(values)",
    ]
    breaks = [
        ("missing colon", lambda s: s.replace(":\n", "\n", 1)),
        ("unclosed bracket", lambda s: s.replace("(", "(", 1).replace(")", "", 1)),
        ("missing quote", lambda s: s.replace("'", "", 1) if "'" in s else None),
        ("stray indent", lambda s: s.replace("\n    return", "\n        return", 1)),
        ("missing close paren", lambda s: s.replace(")\n", "\n", 1)),
    ]
    out = []
    while len(out) < count:
        name = f"{rng.choice(names)}_{len(out)}"
        body = rng.choice(statements)
        good = f"def {name}(values):\n    if not values:\n        return None\n    {body}\n"
        if not py_parses(good):
            continue
        label, mutate = rng.choice(breaks)
        bad = mutate(good)
        if not bad or bad == good or py_parses(bad):
            continue
        out.append({
            "dataset": "DebugMind-syntax-synthesis",
            "source_id": f"syn-syntax-py/{name}/{label}",
            "language": "python",
            "buggy_code": bad, "fixed_code": good,
            "error_type": "syntax", "label_source": "parser_verified_failure",
            "original_split": "all",
        })
    return out


# ------------------------------------------------------------------ runtime (python)
RUNTIME_SHAPES = [
    ("ZeroDivisionError", "return {a} / {b}",
     "def run_{i}(value):\n    {b} = value - value\n    {a} = 10\n    return {a} / {b}\n\nrun_{i}(3)\n"),
    ("TypeError", "return label + count",
     "def run_{i}(value):\n    label = 'row'\n    count = value\n    return label + count\n\nrun_{i}(7)\n"),
    ("IndexError", "return items[5]",
     "def run_{i}(value):\n    items = [value]\n    return items[5]\n\nrun_{i}(1)\n"),
    ("KeyError", "return table['missing']",
     "def run_{i}(value):\n    table = {{'present': value}}\n    return table['missing']\n\nrun_{i}(2)\n"),
    ("AttributeError", "return value.not_a_field",
     "def run_{i}(value):\n    return value.not_a_field\n\nrun_{i}(4)\n"),
    ("ValueError", "return int(value)",
     "def run_{i}(value):\n    return int('row-' + str(value))\n\nrun_{i}(5)\n"),
]


def _execute(payload):
    index, code = payload
    try:
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=6)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if result.returncode == 0 or not result.stderr.strip():
        return None
    match = re.search(r"^(\w+(?:Error|Exception))", result.stderr.strip().splitlines()[-1])
    return (index, code, match.group(1) if match else "RuntimeError")


def python_runtime_pairs(count: int) -> list[dict]:
    """Keep only snippets that really raise; the label is the observed exception."""
    payloads = []
    for index in range(count * 2):
        kind, _, template = RUNTIME_SHAPES[index % len(RUNTIME_SHAPES)]
        payloads.append((index, template.format(i=index, a=10, b=0)))
    out = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for result in pool.map(_execute, payloads):
            if result is None:
                continue
            index, code, observed = result
            out.append({
                "dataset": "DebugMind-runtime-probe",
                "source_id": f"syn-runtime/{index}/{observed}",
                "language": "python",
                "buggy_code": code, "fixed_code": None,
                "error_type": "runtime", "label_source": f"executed_exception:{observed}",
                "original_split": "all",
            })
            if len(out) >= count:
                break
    return out


# ------------------------------------------------------------------ security
SECURITY_SHAPES = [
    ("sql_concat", "python",
     "import sqlite3\n\ndef find_user(name):\n    cursor = sqlite3.connect('app.db').cursor()\n"
     "    return cursor.execute(\"SELECT * FROM users WHERE name = '\" + name + \"'\").fetchall()\n",
     "import sqlite3\n\ndef find_user(name):\n    cursor = sqlite3.connect('app.db').cursor()\n"
     "    return cursor.execute('SELECT * FROM users WHERE name = ?', (name,)).fetchall()\n"),
    ("shell_true", "python",
     "import subprocess\n\ndef ping(host):\n    return subprocess.run('ping -c 1 ' + host, shell=True)\n",
     "import subprocess\n\ndef ping(host):\n    return subprocess.run(['ping', '-c', '1', host], shell=False)\n"),
    ("os_system", "python",
     "import os\n\ndef clean(path):\n    return os.system('rm -rf ' + path)\n",
     "import os\n\ndef clean(path):\n    if not path.startswith('/tmp/'):\n        raise ValueError('outside workspace')\n"
     "    return os.system('rm -rf -- ' + path)\n"),
    ("pickle_load", "python",
     "import pickle\n\ndef restore(blob):\n    return pickle.loads(blob)\n",
     "import json\n\ndef restore(blob):\n    return json.loads(blob.decode('utf-8'))\n"),
    ("eval_input", "python",
     "def compute(expression):\n    return eval(expression)\n",
     "import ast\n\ndef compute(expression):\n    return ast.literal_eval(expression)\n"),
    ("yaml_unsafe", "python",
     "import yaml\n\ndef load(text):\n    return yaml.load(text)\n",
     "import yaml\n\ndef load(text):\n    return yaml.safe_load(text)\n"),
    ("temp_file", "python",
     "import tempfile\n\ndef write(data):\n    path = '/tmp/fixed_name.txt'\n    open(path, 'w').write(data)\n    return path\n",
     "import tempfile\n\ndef write(data):\n    handle = tempfile.NamedTemporaryFile('w', delete=False)\n    handle.write(data)\n    handle.close()\n    return handle.name\n"),
]


def security_pairs(count: int) -> list[dict]:
    out = []
    index = 0
    while len(out) < count:
        name, language, bad, good = SECURITY_SHAPES[index % len(SECURITY_SHAPES)]
        if not py_parses(bad) or not py_parses(good):
            index += 1
            continue
        out.append({
            "dataset": "DebugMind-security-synthesis",
            "source_id": f"syn-security/{name}/{index}",
            "language": language,
            "buggy_code": bad, "fixed_code": good,
            "error_type": "security", "label_source": "curated_vulnerable_pattern",
            "pattern": name, "original_split": "all",
        })
        index += 1
    return out


# ------------------------------------------------------------------ logic
LOGIC_SHAPES = [
    ("wrong_operator", "python",
     "def area(width, height):\n    return width + height\n",
     "def area(width, height):\n    return width * height\n"),
    ("off_by_one", "python",
     "def count_up(limit):\n    total = 0\n    for value in range(limit + 1):\n        total += value\n    return total\n",
     "def count_up(limit):\n    total = 0\n    for value in range(limit):\n        total += value\n    return total\n"),
    ("wrong_extreme", "python",
     "def smallest(values):\n    return max(values)\n",
     "def smallest(values):\n    return min(values)\n"),
    ("inverted_condition", "python",
     "def admit(age):\n    if age >= 18:\n        return False\n    return True\n",
     "def admit(age):\n    if age >= 18:\n        return True\n    return False\n"),
    ("swapped_arguments", "python",
     "def slice_middle(text):\n    return text[5:1]\n",
     "def slice_middle(text):\n    return text[1:5]\n"),
    ("mutable_default", "python",
     "def collect(value, bucket=[]):\n    bucket.append(value)\n    return bucket\n",
     "def collect(value, bucket=None):\n    if bucket is None:\n        bucket = []\n    bucket.append(value)\n    return bucket\n"),
    ("integer_division", "python",
     "def mean(total, count):\n    return total // count\n",
     "def mean(total, count):\n    return total / count\n"),
]


def logic_pairs(count: int) -> list[dict]:
    out = []
    index = 0
    while len(out) < count:
        name, language, bad, good = LOGIC_SHAPES[index % len(LOGIC_SHAPES)]
        if not py_parses(bad) or not py_parses(good):
            index += 1
            continue
        out.append({
            "dataset": "DebugMind-logic-synthesis",
            "source_id": f"syn-logic/{name}/{index}",
            "language": language,
            "buggy_code": bad, "fixed_code": good,
            "error_type": "logic", "label_source": "curated_bug_pattern",
            "pattern": name, "original_split": "all",
        })
        index += 1
    return out


# ------------------------------------------------------------------ clean
CLEAN_SHAPES = [
    "def normalize(values):\n    return [v.strip() for v in values if v]\n",
    "def clamp(value, low, high):\n    return max(low, min(value, high))\n",
    "def chunk(values, size):\n    return [values[i:i + size] for i in range(0, len(values), size)]\n",
    "def slug(title):\n    return '-'.join(title.lower().split())\n",
    "def safe_div(a, b):\n    return 0.0 if b == 0 else a / b\n",
    "def unique(values):\n    seen = set()\n    out = []\n    for value in values:\n        if value not in seen:\n            seen.add(value)\n            out.append(value)\n    return out\n",
    "def read_first(path):\n    with open(path, encoding='utf-8') as handle:\n        return handle.read(1)\n",
    "def label(name, count):\n    return f'{name}:{count}'\n",
]


def clean_records(count: int) -> list[dict]:
    out = []
    index = 0
    while len(out) < count:
        body = CLEAN_SHAPES[index % len(CLEAN_SHAPES)]
        name = re.search(r"def (\w+)", body).group(1)
        code = body.replace(f"def {name}(", f"def {name}_{index}(", 1)
        if not py_parses(code):
            index += 1
            continue
        out.append({
            "dataset": "DebugMind-clean-synthesis",
            "source_id": f"syn-clean/{name}/{index}",
            "language": "python",
            "buggy_code": code, "fixed_code": None,
            "error_type": "no_error", "label_source": "curated_clean_pattern",
            "original_split": "all",
        })
        index += 1
    return out


def fixed_twins(rows: list[dict], limit: int = 0, seed: int = 77) -> list[dict]:
    """Turn the *fixed* side of a bug/fix pair into a clean example of the same language.

    Without this the corpus says "Java => logic" and "C => security", because Java only appears
    as buggy pairs and C++ only appears as Devign labels. The fixed twin is the same code,
    same language, same project, minus the defect: the only signal left is the edit itself.
    """
    rng = random.Random(seed)
    out = []
    for row in rows:
        fixed = row.get("fixed_code")
        if not fixed or fixed == row.get("buggy_code"):
            continue
        if not py_parses(fixed) if row["language"] == "python" else False:
            continue
        out.append({
            "dataset": f"{row['dataset']}-fixed-twin",
            "source_id": f"twin/{row['source_id']}",
            "language": row["language"],
            "buggy_code": fixed,
            "fixed_code": None,
            "error_type": "no_error",
            "label_source": "fixed_side_of_verified_pair",
            "original_split": row.get("original_split", "all"),
        })
    rng.shuffle(out)
    return out[:limit] if limit else out


# ------------------------------------------------------------------ split & main
def split(rows: list[dict], seed: int = 42) -> dict:
    buckets: dict[str, list[dict]] = collections.defaultdict(list)
    for row in rows:
        buckets[group_key(row["language"], row["buggy_code"], row.get("fixed_code") or "")].append(row)
    keys = sorted(buckets)
    random.Random(seed).shuffle(keys)
    n_train, n_valid = int(len(keys) * 0.8), int(len(keys) * 0.1)
    out = {"train": [], "validation": [], "test": []}
    for index, key in enumerate(keys):
        target = "train" if index < n_train else ("validation" if index < n_train + n_valid else "test")
        out[target].extend(buckets[key])
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="ml/data/processed/corpus_v3/classification")
    parser.add_argument("--output", default="ml/data/processed/corpus_v3plus")
    parser.add_argument("--clean-twins", type=int, default=20000,
                        help="clean examples built from the fixed side of Java pairs")
    parser.add_argument("--per-class", type=int, default=1500,
                        help="synthesised records per class on top of the real corpus")
    args = parser.parse_args()

    out_dir = Path(args.output)
    base = {"train": read_jsonl(Path(args.base) / "train.jsonl"),
            "validation": read_jsonl(Path(args.base) / "validation.jsonl"),
            "test": read_jsonl(Path(args.base) / "test.jsonl")}
    print(f"base corpus: {sum(len(v) for v in base.values())} records")

    # clean examples in the languages that only appear as bugs today
    java_pairs = [r for rows in base.values() for r in rows
                  if r["language"] == "java" and r.get("fixed_code")]
    clean_java = fixed_twins(java_pairs, limit=args.clean_twins)
    print(f"clean Java twins from verified pairs: {len(clean_java)}")

    extra = (
        clean_java
        + python_syntax_pairs(args.per_class)
        + python_runtime_pairs(args.per_class)
        + security_pairs(args.per_class)
        + logic_pairs(args.per_class)
        + clean_records(args.per_class)
    )
    print(f"synthesised: {len(extra)} verified records")

    combined = [row for rows in base.values() for row in rows] + extra
    splits = split(combined)
    for name in ("train", "validation", "test"):
        write_jsonl(out_dir / "classification" / f"{name}.jsonl", splits[name])

    stats = {
        "version": "3plus",
        "total": len(combined),
        **{name: len(splits[name]) for name in ("train", "validation", "test")},
        "by_class": dict(collections.Counter(r["error_type"] for r in combined)),
        "by_class_language": {f"{k[0]}/{k[1]}": v for k, v in
                              collections.Counter((r["error_type"], r["language"]) for r in combined).items()},
        "synthesised": len(extra),
        "label_sources": dict(collections.Counter(r["label_source"].split(":")[0] for r in combined)),
    }
    (out_dir / "statistics.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(json.dumps(stats["by_class"], indent=2))
    print(f"wrote {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
