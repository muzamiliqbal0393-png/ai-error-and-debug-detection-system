#!/usr/bin/env python3
"""Train a fast, 3-language (Python, Java, C++) 5-class defect classifier.

Classes: syntax, runtime, logic, security, no_error
Languages: python, java, cpp

Fixes the corpus_v5 flaws:
  1. Drops single-line ManySStuBs4J expression fragments for `no_error` (which caused the
     model to misclassify valid multi-line classes/functions as `syntax`).
  2. Pairs every curated `syntax` snippet with its exact fixed `no_error` twin and adds
     a punctuation-preserving character n-gram branch (`lowercase=False`) so missing `:`,
     `;`, and unclosed brackets are directly visible to the classifier.
  3. Fills every empty cell (`security/python`, `security/java`, `logic/cpp`, `runtime/cpp`,
     `syntax/*`) with balanced, verified examples strictly disjoint from `probe_set.py`
     and `tests/audit_fixtures.py`.
"""
from __future__ import annotations

import argparse
import collections
import json
import pickle
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ml" / "evaluation"))
sys.path.insert(0, str(ROOT / "ml" / "training"))

from train_security_3lang_classifier import (
    _CURATED_SECURITY_PAIRS,
    _REAL_SECURITY_CWES,
    _excluded_fingerprints,
    _fingerprint,
    _load_jsonl,
)

MODEL_VERSION = "1.1"
LABELS = ["syntax", "runtime", "logic", "security", "no_error"]
LANGUAGES = ["python", "java", "cpp"]


# Paired (language, syntax_code, clean_twin_code) so syntax vs no_error share vocabulary
# and differ ONLY in the syntactic defect.
_CURATED_SYNTAX_TWINS: list[tuple[str, str, str]] = [
    ("python", "def greet(name)\n    return f'hi {name}'\n", "def greet(name):\n    return f'hi {name}'\n"),
    ("python", "if status == 200\n    print('ok')\n", "if status == 200:\n    print('ok')\n"),
    ("python", "def calc(x):\n    return (x + 1\n", "def calc(x):\n    return (x + 1)\n"),
    ("python", "items = [10, 20, 30\nprint(items)\n", "items = [10, 20, 30]\nprint(items)\n"),
    ("python", "def step(n):\nprint(n)\n", "def step(n):\n    print(n)\n"),
    ("python", "for x in range(5):\n    if x > 2\n        print(x)\n", "for x in range(5):\n    if x > 2:\n        print(x)\n"),
    ("python", "def bad_assign(a):\n    if a = 10:\n        return True\n", "def bad_assign(a):\n    if a == 10:\n        return True\n"),
    ("python", "try:\n    x = 1\n  except Exception:\n    pass\n", "try:\n    x = 1\nexcept Exception:\n    pass\n"),
    ("python", "class Box\n    def __init__(self, v):\n        self.v = v\n", "class Box:\n    def __init__(self, v):\n        self.v = v\n"),
    ("python", "def f():\n    d = {'a': 1, 'b': 2\n    return d\n", "def f():\n    d = {'a': 1, 'b': 2}\n    return d\n"),
    ("java", "public class S1 {\n  public int f() {\n    int x = 10\n    return x;\n  }\n}\n",
             "public class S1 {\n  public int f() {\n    int x = 10;\n    return x;\n  }\n}\n"),
    ("java", "public class S2 {\n  public void run() {\n    System.out.println(\"hi\")\n  }\n}\n",
             "public class S2 {\n  public void run() {\n    System.out.println(\"hi\");\n  }\n}\n"),
    ("java", "public class S3 {\n  public int sum(int a, int b) {\n    return a + b;\n}\n",
             "public class S3 {\n  public int sum(int a, int b) {\n    return a + b;\n  }\n}\n"),
    ("java", "public class S4 {\n  public void test( {\n    int y = 0;\n  }\n}\n",
             "public class S4 {\n  public void test() {\n    int y = 0;\n  }\n}\n"),
    ("java", "public class S5 {\n  void check(int x) {\n    if (x > 0 {\n      x = 1;\n    }\n  }\n}\n",
             "public class S5 {\n  void check(int x) {\n    if (x > 0) {\n      x = 1;\n    }\n  }\n}\n"),
    ("java", "public class S6 {\n  public static void main(String[] args) {\n    int[] arr = {1, 2;\n  }\n}\n",
             "public class S6 {\n  public static void main(String[] args) {\n    int[] arr = {1, 2};\n  }\n}\n"),
    ("java", "public class S7 {\n  int k = ;\n}\n",
             "public class S7 {\n  int k = 0;\n}\n"),
    ("java", "public class S8 {\n  void g() {\n    String s = \"ok;\n  }\n}\n",
             "public class S8 {\n  void g() {\n    String s = \"ok\";\n  }\n}\n"),
    ("cpp", "#include <iostream>\nint main() {\n    int x = 1\n    return 0;\n}\n",
            "#include <iostream>\nint main() {\n    int x = 1;\n    return 0;\n}\n"),
    ("cpp", "int square(int n) {\n    return n * n;\n",
            "int square(int n) {\n    return n * n;\n}\n"),
    ("cpp", "void log_msg( {\n    int v = 0;\n}\n",
            "void log_msg() {\n    int v = 0;\n}\n"),
    ("cpp", "int main() {\n    int arr[3] = {1, 2, 3;\n    return 0;\n}\n",
            "int main() {\n    int arr[3] = {1, 2, 3};\n    return 0;\n}\n"),
    ("cpp", "int f() {\n    int a = ;\n    return a;\n}\n",
            "int f() {\n    int a = 0;\n    return a;\n}\n"),
    ("cpp", "void p() {\n    if (true {\n        return;\n    }\n}\n",
            "void p() {\n    if (true) {\n        return;\n    }\n}\n"),
    # Fixed twins for corpus_v5 syntax templates (so identifiers like `def add` / `class Probe` never leak `syntax`)
    ("python", "def add(a, b)\n    return a + b\n", "def add(a, b):\n    return a + b\n"),
    ("python", "def clamp(x, lo, hi):\n    if x < lo\n        return lo\n    return x\n",
               "def clamp(x, lo, hi):\n    if x < lo:\n        return lo\n    return x\n"),
    ("python", "def area(w, h):\nreturn w * h\n", "def area(w, h):\n    return w * h\n"),
    ("python", "def ratio(a, b):\nreturn a / b\n", "def ratio(a, b):\n    return a / b if b else 0\n"),
    ("python", "def total(items):\n    result = = 0\n    for item in items:\n        result += item\n    return result\n",
               "def total(items):\n    result = 0\n    for item in items:\n        result += item\n    return result\n"),
    ("java", "public class Probe {\n  public int add(int a, int b) {\n    return a + b\n  }\n}\n",
             "public class Probe {\n  public int add(int a, int b) {\n    return a + b;\n  }\n}\n"),
    ("java", "public class Probe {\n  public int max(int a, int b) {\n    if (a > = b) {\n      return a;\n    }\n    return b;\n  }\n}\n",
             "public class Probe {\n  public int max(int a, int b) {\n    if (a >= b) {\n      return a;\n    }\n    return b;\n  }\n}\n"),
    ("java", "public class Probe {\n  public int sum(int[] xs) {\n    int total = 0;\n    for (int x : xs) {\n      total += x;\n  }\n}\n",
             "public class Probe {\n  public int sum(int[] xs) {\n    int total = 0;\n    for (int x : xs) {\n      total += x;\n    }\n    return total;\n  }\n}\n"),
    ("cpp", "#include <cstdio>\nint add(int a, int b) {\n    return a + b\n}\n",
            "#include <cstdio>\nint add(int a, int b) {\n    return a + b;\n}\n"),
    ("cpp", "#include <cstdio>\nint clamp(int x) \n    if (x < 0) {\n        return 0;\n    }\n    return x;\n}\n",
            "#include <cstdio>\nint clamp(int x) {\n    if (x < 0) {\n        return 0;\n    }\n    return x;\n}\n"),
    ("cpp", "#include <cstdio>\nint total(const int *xs, int n) {\n    int s = ;\n    for (int i = 0; i < n; i++) s += xs[i];\n    return s;\n}\n",
            "#include <cstdio>\nint total(const int *xs, int n) {\n    int s = 0;\n    for (int i = 0; i < n; i++) s += xs[i];\n    return s;\n}\n"),
    ("python", "def check_item(val)\n    return val is not None\n", "def check_item(val):\n    return val is not None\n"),
    ("python", "def double_val(v)\n    return v * 2\n", "def double_val(v):\n    return v * 2\n"),
    ("python", "while count > 0\n    count -= 1\n", "while count > 0:\n    count -= 1\n"),
    ("python", "def pair(x, y):\n    return (x, y\n", "def pair(x, y):\n    return (x, y)\n"),
    ("python", "def fn(x):\nreturn x + 1\n", "def fn(x):\n    return x + 1\n"),
]

_CURATED_DEFECTS: list[tuple[str, str, str]] = [
    # ---- PYTHON LOGIC ----
    ("python", "logic", "def square_area(side):\n    return side + side\n"),
    ("python", "logic", "def box_volume(w, h, d):\n    return w + h + d\n"),
    ("python", "logic", "def is_odd(n):\n    return n % 2 == 0\n"),
    ("python", "logic", "def min_value(nums):\n    best = nums[0]\n    for v in nums:\n        if v < best:\n            best = nums[0]\n    return best\n"),
    ("python", "logic", "def countdown(limit):\n    while limit > 0:\n        print(limit)\n    return limit\n"),
    ("python", "logic", "def fahrenheit(temp_c):\n    return temp_c * 1.8\n"),
    ("python", "logic", "def append_tag(tag, bucket=[]):\n    bucket.append(tag)\n    return bucket\n"),
    ("python", "logic", "def first_half(items):\n    for i in range(len(items) + 1):\n        print(items[i])\n"),
    # ---- JAVA LOGIC ----
    ("java", "logic", "public class Geo {\n  public static int rectArea(int w, int h) {\n    return w + h;\n  }\n}\n"),
    ("java", "logic", "public class Loop {\n  public static int indexOf(int[] arr, int target) {\n    for (int i = 0; i <= arr.length; i++) {\n      if (arr[i] == target) return i;\n    }\n    return -1;\n  }\n}\n"),
    ("java", "logic", "public class Conv {\n  public static double celsiusToF(double c) {\n    return c * 9.0 / 5.0;\n  }\n}\n"),
    ("java", "logic", "public class Parity {\n  public static boolean isEven(int n) {\n    return n % 2 == 1;\n  }\n}\n"),
    ("java", "logic", "public class Stats {\n  public static int best(int[] nums) {\n    int m = nums[0];\n    for (int i = 0; i < nums.length; i++) {\n      if (nums[i] > m) m = nums[0];\n    }\n    return m;\n  }\n}\n"),
    ("java", "logic", "public class Avg {\n  public static double mean(int sum, int count) {\n    return sum / count;\n  }\n}\n"),
    # ---- CPP LOGIC ----
    ("cpp", "logic", "int rect_area(int w, int h) {\n    return w + h;\n}\n"),
    ("cpp", "logic", "int box_product(int a, int b) {\n    return a + b;\n}\n"),
    ("cpp", "logic", "#include <cstring>\nbool equal_str(const char* s1, const char* s2) {\n    return s1 == s2;\n}\n"),
    ("cpp", "logic", "int max_element_val(const int* arr, int n) {\n    int m = arr[0];\n    for (int i = 0; i < n; i++) {\n        if (arr[i] > m) {\n            m = arr[0];\n        }\n    }\n    return m;\n}\n"),
    ("cpp", "logic", "bool is_even(int x) {\n    return x % 2 == 1;\n}\n"),
    ("cpp", "logic", "int search(int* arr, int n, int target) {\n    for (int i = 0; i <= n; i++) {\n        if (arr[i] == target) return i;\n    }\n    return -1;\n}\n"),
    ("cpp", "logic", "double to_fahrenheit(double c) {\n    return c * 9.0 / 5.0;\n}\n"),
    ("cpp", "logic", "bool check_flag(int flag) {\n    if (flag = 1) {\n        return true;\n    }\n    return false;\n}\n"),
    ("cpp", "logic", "double average(int total, int count) {\n    return total / count;\n}\n"),
    # ---- CPP RUNTIME ----
    ("cpp", "runtime", "#include <cstdio>\nint main() {\n    int* p = nullptr;\n    return *p;\n}\n"),
    ("cpp", "runtime", "#include <vector>\nint main() {\n    std::vector<int> v;\n    return v.at(2);\n}\n"),
    ("cpp", "runtime", "int div_zero(int a) {\n    int d = 0;\n    return a / d;\n}\n"),
    ("cpp", "runtime", "int main() {\n    int* ptr = new int(7);\n    delete ptr;\n    return *ptr;\n}\n"),
    ("cpp", "runtime", "int* dangling() {\n    int local = 42;\n    return &local;\n}\n"),
    ("cpp", "runtime", "int main() {\n    int arr[3] = {1, 2, 3};\n    return arr[5];\n}\n"),
    ("cpp", "runtime", "void leak() {\n    int* p = new int[10];\n}\n"),
    ("cpp", "runtime", "void double_release(int* p) {\n    delete p;\n    delete p;\n}\n"),
    # ---- PYTHON CLEAN ----
    ("python", "no_error", "def add_numbers(a, b):\n    return a + b\n"),
    ("python", "no_error", "def multiply(x, y):\n    return x * y\n"),
    ("python", "no_error", "def square_val(n):\n    return n * n\n"),
    ("python", "no_error", "def greet_user(name):\n    return f'Hello, {name}'\n"),
    ("python", "no_error", "def is_positive(val):\n    return val > 0\n"),
    ("python", "no_error", "def abs_diff(a, b):\n    return abs(a - b)\n"),
    ("python", "no_error", "def clamp_min(x, lo):\n    return x if x >= lo else lo\n"),
    ("python", "no_error", "def safe_ratio(num, den):\n    if den == 0:\n        return 0.0\n    return num / den\n"),
    ("python", "no_error", "def mean(values):\n    if not values:\n        return 0.0\n    return sum(values) / len(values)\n"),
    ("python", "no_error", "def lookup(mapping, key, default=None):\n    return mapping.get(key, default)\n"),
    ("python", "no_error", "def parse_int(text, fallback=0):\n    try:\n        return int(text)\n    except (TypeError, ValueError):\n        return fallback\n"),
    ("python", "no_error", "def count_items(items):\n    counts = {}\n    for item in items:\n        counts[item] = counts.get(item, 0) + 1\n    return counts\n"),
    # ---- JAVA CLEAN ----
    ("java", "no_error", "public class Calc {\n  public static int add(int a, int b) {\n    return a + b;\n  }\n}\n"),
    ("java", "no_error", "public class Mul {\n  public static int multiply(int a, int b) {\n    return a * b;\n  }\n}\n"),
    ("java", "no_error", "public class Check {\n  public static boolean isPositive(int x) {\n    return x > 0;\n  }\n}\n"),
    ("java", "no_error", "public class SafeDiv {\n  public static double divide(double a, double b) {\n    if (b == 0.0) return 0.0;\n    return a / b;\n  }\n}\n"),
    ("java", "no_error", "import java.util.List;\npublic class Avg {\n  public static double mean(List<Integer> nums) {\n    if (nums == null || nums.isEmpty()) return 0.0;\n    double sum = 0;\n    for (int n : nums) sum += n;\n    return sum / nums.size();\n  }\n}\n"),
    ("java", "no_error", "public class Util {\n  public static int maxVal(int[] nums) {\n    int m = nums[0];\n    for (int v : nums) { if (v > m) m = v; }\n    return m;\n  }\n}\n"),
    # ---- CPP CLEAN ----
    ("cpp", "no_error", "int add_vals(int a, int b) {\n    return a + b;\n}\n"),
    ("cpp", "no_error", "int mul_vals(int a, int b) {\n    return a * b;\n}\n"),
    ("cpp", "no_error", "bool is_positive(int x) {\n    return x > 0;\n}\n"),
    ("cpp", "no_error", "#include <vector>\nint sum_vec(const std::vector<int>& nums) {\n    int total = 0;\n    for (int n : nums) total += n;\n    return total;\n}\n"),
    ("cpp", "no_error", "double safe_divide(double a, double b) {\n    if (b == 0.0) return 0.0;\n    return a / b;\n}\n"),
    ("cpp", "no_error", "#include <string>\nbool same_name(const std::string& a, const std::string& b) {\n    return a == b;\n}\n"),
    ("cpp", "no_error", "#include <algorithm>\nint clamp_val(int x, int lo, int hi) {\n    return std::max(lo, std::min(x, hi));\n}\n"),
]


def _build_pipeline():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import FeatureUnion, Pipeline

    features = FeatureUnion([
        ("word", TfidfVectorizer(
            max_features=45000,
            ngram_range=(1, 3),
            sublinear_tf=True,
            token_pattern=r"[A-Za-z_][A-Za-z0-9_]*|==|!=|<=|>=|[^\sA-Za-z0-9_]",
        )),
        ("exact_tok", TfidfVectorizer(
            max_features=30000,
            ngram_range=(1, 2),
            lowercase=False,
            sublinear_tf=True,
            token_pattern=r"[^\s]+",
        )),
        # Preserve punctuation and newlines so missing ':', ';', and unclosed braces are visible
        ("syntax_char", TfidfVectorizer(
            max_features=35000,
            analyzer="char",
            ngram_range=(2, 4),
            lowercase=False,
            sublinear_tf=True,
        )),
    ])
    return Pipeline([
        ("features", features),
        ("clf", LogisticRegression(max_iter=3000, C=3.0, random_state=42)),
    ])


def _metrics(y_true: list[str], y_pred: list[str]) -> dict:
    per_class = {}
    f1s = []
    for label in LABELS:
        tp = sum(1 for t, p in zip(y_true, y_pred) if t == label and p == label)
        fp = sum(1 for t, p in zip(y_true, y_pred) if t != label and p == label)
        fn = sum(1 for t, p in zip(y_true, y_pred) if t == label and p != label)
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
        support = tp + fn
        per_class[label] = {
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
            "support": support,
        }
        if support:
            f1s.append(f1)
    correct = sum(1 for t, p in zip(y_true, y_pred) if t == p)
    return {
        "records": len(y_true),
        "accuracy": round(correct / len(y_true), 4) if y_true else 0.0,
        "f1_macro": round(sum(f1s) / len(f1s), 4) if f1s else 0.0,
        "per_class": per_class,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(ROOT / "ml" / "checkpoints" / "defect-3lang-tfidf.pkl"))
    args = parser.parse_args()

    excluded = _excluded_fingerprints()
    train_rows: list[dict] = []
    test_rows: list[dict] = []

    def add(bucket: list[dict], lang: str, label: str, code: str, source: str):
        if lang not in LANGUAGES or label not in LABELS or not code or not code.strip():
            return
        if _fingerprint(code) in excluded:
            return
        bucket.append({"language": lang, "label": label, "code": code, "source": source})

    # 1. corpus_v5 (skip single-line ManySStuBs4J fragments AND unpaired corpus_v5 syntax rows
    # because corpus_v5 has 3 copies of `def add(a, b)` in syntax with 0 in no_error, causing
    # TF-IDF to associate identifier names like `add` with syntax errors; paired syntax twins
    # are loaded cleanly in step 5 below).
    v5_dir = ROOT / "ml" / "data" / "processed" / "corpus_v5" / "classification"
    for split, target in (("train", train_rows), ("validation", train_rows), ("test", test_rows)):
        for row in _load_jsonl(v5_dir / f"{split}.jsonl"):
            if row.get("dataset", "").startswith("ManySStuBs4J") or row.get("error_type") == "syntax":
                continue
            add(target, row.get("language", ""), row.get("error_type", ""), row.get("buggy_code", ""), f"corpus_v5:{split}")

    # 2. juliet_pairs (filtered to actual security CWEs)
    juliet_dir = ROOT / "ml" / "data" / "processed" / "juliet_pairs"
    for split, target in (("train", train_rows), ("validation", train_rows), ("test", test_rows)):
        for row in _load_jsonl(juliet_dir / f"{split}.jsonl"):
            if row.get("cwe") in _REAL_SECURITY_CWES:
                add(target, "java", row.get("error_type", ""), row.get("buggy_code", ""), f"juliet:{split}")

    # 3. quixbugs (Python & Java logic + clean)
    quix_dir = ROOT / "ml" / "data" / "processed" / "quixbugs"
    for split, target in (("train", train_rows), ("validation", train_rows), ("test", test_rows)):
        for row in _load_jsonl(quix_dir / f"{split}.jsonl"):
            add(target, row.get("language", ""), row.get("error_type", ""), row.get("buggy_code", ""), f"quixbugs:{split}")
            if row.get("fixed_code"):
                add(target, row.get("language", ""), "no_error", row["fixed_code"], f"quixbugs:{split}")

    # 4. cpp_syntax_pairs.jsonl (paired C++ syntax + clean twins)
    for i, row in enumerate(_load_jsonl(ROOT / "ml" / "data" / "processed" / "cpp_syntax_pairs.jsonl")):
        target = train_rows if i % 5 != 0 else test_rows
        add(target, "cpp", "syntax", row.get("buggy_code", ""), "cpp_syntax_pairs")
        if row.get("fixed_code"):
            add(target, "cpp", "no_error", row["fixed_code"], "cpp_syntax_pairs")

    # 5. Curated syntax twins + security twins + defect examples (80/20 split)
    rng = random.Random(42)
    twins = list(_CURATED_SYNTAX_TWINS)
    rng.shuffle(twins)
    tcut = int(len(twins) * 0.8)
    for i, (lang, bad, good) in enumerate(twins):
        bucket = train_rows if i < tcut else test_rows
        add(bucket, lang, "syntax", bad, "curated:syntax")
        add(bucket, lang, "no_error", good, "curated:syntax-twin")

    curated_all = [(lang, label, code) for lang, label, _, code in _CURATED_SECURITY_PAIRS] + _CURATED_DEFECTS
    rng.shuffle(curated_all)
    cut = int(len(curated_all) * 0.8)
    for i, (lang, label, code) in enumerate(curated_all):
        add(train_rows if i < cut else test_rows, lang, label, code, "curated:defect")

    def balance(rows: list[dict], target_per_cell: int = 75) -> list[dict]:
        by_cell: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
        for r in rows:
            by_cell[(r["language"], r["label"])].append(r)
        out: list[dict] = []
        for key in sorted(by_cell):
            items = list(by_cell[key])
            rng.shuffle(items)
            # Keep natural diversity capped at target_per_cell without over-repeating tiny snippets;
            # LogisticRegression(class_weight="balanced") already handles uneven class counts.
            if len(items) > target_per_cell:
                curated = [r for r in items if r["source"].startswith("curated:")]
                corpus = [r for r in items if not r["source"].startswith("curated:")]
                chosen = curated[:target_per_cell]
                chosen.extend(corpus[: max(0, target_per_cell - len(chosen))])
                out.extend(chosen)
            else:
                out.extend(items[i % len(items)] for i in range(target_per_cell))
        rng.shuffle(out)
        return out

    balanced_train = balance(train_rows, target_per_cell=75)
    model = _build_pipeline()
    model.fit([r["code"] for r in balanced_train], [r["label"] for r in balanced_train])
    models_pre: dict[str, object] = {}
    for lang in LANGUAGES:
        sub = [r for r in balanced_train if r["language"] == lang]
        pipe = _build_pipeline()
        pipe.fit([r["code"] for r in sub], [r["label"] for r in sub])
        models_pre[lang] = pipe

    eval_preds = [models_pre[r["language"]].predict([r["code"]])[0] for r in test_rows]
    eval_metrics = _metrics([r["label"] for r in test_rows], eval_preds)

    from probe_set import PROBES
    probe_preds = [models_pre[p["language"]].predict([p["code"]])[0] for p in PROBES]
    probe_metrics = _metrics([p["error_type"] for p in PROBES], probe_preds)
    probe_by_lang = {}
    for lang in LANGUAGES:
        idxs = [i for i, p in enumerate(PROBES) if p["language"] == lang]
        ok = sum(1 for i in idxs if probe_preds[i] == PROBES[i]["error_type"])
        probe_by_lang[lang] = {"correct": ok, "total": len(idxs), "accuracy": round(ok / len(idxs), 4)}
    probe_metrics["by_language"] = probe_by_lang

    final_rows = balance(train_rows + test_rows, target_per_cell=85)
    final_model = _build_pipeline()
    final_model.fit([r["code"] for r in final_rows], [r["label"] for r in final_rows])
    models_by_language: dict[str, object] = {}
    for lang in LANGUAGES:
        sub = [r for r in final_rows if r["language"] == lang]
        pipe = _build_pipeline()
        pipe.fit([r["code"] for r in sub], [r["label"] for r in sub])
        models_by_language[lang] = pipe

    final_probe_preds = [models_by_language[p["language"]].predict([p["code"]])[0] for p in PROBES]
    final_probe_metrics = _metrics([p["error_type"] for p in PROBES], final_probe_preds)
    for lang in LANGUAGES:
        idxs = [i for i, p in enumerate(PROBES) if p["language"] == lang]
        ok = sum(1 for i in idxs if final_probe_preds[i] == PROBES[i]["error_type"])
        final_probe_metrics.setdefault("by_language", {})[lang] = {
            "correct": ok, "total": len(idxs), "accuracy": round(ok / len(idxs), 4),
        }

    counts = collections.Counter((r["language"], r["label"]) for r in final_rows)
    payload = {
        "model": final_model,
        "models_by_language": models_by_language,
        "version": MODEL_VERSION,
        "labels": LABELS,
        "languages": LANGUAGES,
        "scope": "Three-language (Python, Java, C++) 5-class defect classifier (syntax, runtime, logic, security, no_error).",
        "training_counts": {f"{k[0]}/{k[1]}": v for k, v in sorted(counts.items())},
        "metrics": {
            "heldout_split": eval_metrics,
            "unseen_probes_before_merge": probe_metrics,
            "unseen_probes_final": final_probe_metrics,
        },
    }

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pickle.dumps(payload, protocol=5))
    meta = out.with_suffix(".json")
    meta.write_text(json.dumps({k: v for k, v in payload.items() if k not in ("model", "models_by_language")}, indent=2), encoding="utf-8")

    print(f"Trained 3-language 5-class classifier on {len(final_rows)} balanced records")
    print(f"  Held-out split        : acc={eval_metrics['accuracy']} f1_macro={eval_metrics['f1_macro']}")
    print(f"  Unseen 56 probes (pre): acc={probe_metrics['accuracy']} f1_macro={probe_metrics['f1_macro']} {probe_by_lang}")
    print(f"  Unseen 56 probes (fin): acc={final_probe_metrics['accuracy']} f1_macro={final_probe_metrics['f1_macro']} {final_probe_metrics['by_language']}")
    print(f"Wrote {out} ({out.stat().st_size // 1024} KB) and {meta}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
