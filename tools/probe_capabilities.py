"""Honest capability probe for DebugMind AI.

Runs a battery of hand-written bug samples (Python / Java / C++) against the live
API and reports, per sample, whether the finding was detected and whether the
reported line matches the line where the bug actually is.

Usage:
    python tools/probe_capabilities.py --base http://127.0.0.1:8000
    python tools/probe_capabilities.py --base ... --json reports/evaluation/probe.json

Every sample has an explicit `expect` category and `line` (1-based) so the result
is a measurement, not an impression.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

# (id, language, expected_category, expected_line, code)
SAMPLES = [
    # ---------------- Python ----------------
    ("py-syntax-1", "python", "syntax", 1, "def f(:\n    return 1\n"),
    ("py-syntax-2", "python", "syntax", 3, "def f():\n    x = 1\nreturn x\n"),
    ("py-syntax-3", "python", "syntax", 1, "for i in range(3)\n    print(i)\n"),
    ("py-syntax-4", "python", "syntax", 2, "def g():\n    print('a'\n"),
    ("py-zerodiv", "python", "runtime", 4,
     "def avg(nums):\n    total = 0\n    for n in nums:\n        total += n / len(nums)\n    return total\n\nprint(avg([]))\n"),
    ("py-nameerror", "python", "runtime", 2, "def f():\n    return undefined_var + 1\n"),
    ("py-index", "python", "runtime", 3,
     "def get(lst):\n    print(lst)\n    return lst[10]\n\nprint(get([1, 2]))\n"),
    ("py-keyerror", "python", "runtime", 2, "d = {'a': 1}\nprint(d['b'])\n"),
    ("py-attr", "python", "runtime", 3, "x = 'hello'\ny = x\nprint(y.nonexistent_attr)\n"),
    ("py-typeerror", "python", "runtime", 2, "x = 'text'\nprint(x + 5)\n"),
    ("py-intconv", "python", "runtime", 2, "val = 'abc'\nnum = int(val)\n"),
    ("py-mutable-default", "python", "logic", 1, "def add(item, bag=[]):\n    bag.append(item)\n    return bag\n"),
    ("py-bare-except", "python", "logic", 3, "try:\n    x = 1\nexcept:\n    pass\n"),
    ("py-eq-vs-is", "python", "logic", 2, "a = None\nif a == None:\n    print('null')\n"),
    ("py-shadow", "python", "logic", 1, "sum = 0\nfor i in [1, 2]:\n    sum = sum + i\n"),
    ("py-unreachable", "python", "logic", 3, "def f():\n    return 1\n    print('never')\n"),
    ("py-sqli", "python", "security", 3,
     "import sqlite3\ncur = sqlite3.connect(':memory:')\ncur.execute(\"SELECT * FROM users WHERE name = '\" + name + \"'\")\n"),
    ("py-sqli-f", "python", "security", 2,
     "def q(cur, uid):\n    cur.execute(f\"SELECT * FROM t WHERE id = {uid}\")\n"),
    ("py-eval", "python", "security", 2, "def run(expr):\n    return eval(expr)\n"),
    ("py-secret", "python", "security", 1, "API_KEY = 'sk-live-9f8a7b6c5d4e3f2a1b0c'\n"),
    ("py-pickle", "python", "security", 3,
     "import pickle\ndef load(b):\n    return pickle.loads(b)\n"),
    ("py-shell", "python", "security", 3,
     "import os\ndef ls(path):\n    os.system('ls ' + path)\n"),
    ("py-no-error", "python", "no_error", 0,
     "def add(a, b):\n    \"\"\"Return the sum.\"\"\"\n    return a + b\n"),

    # ---------------- Java ----------------
    ("java-syntax-1", "java", "syntax", 3,
     "public class A {\n    public static void main(String[] args) {\n        int x = 1\n        System.out.println(x);\n    }\n}\n"),
    ("java-syntax-2", "java", "syntax", 3,
     "public class B {\n    void f() {\n        int y = ;\n    }\n}\n"),
    ("java-syntax-3", "java", "syntax", 1, "public class C { void f() { }\n"),
    ("java-bounds", "java", "runtime", 4,
     "public class D {\n    public static void main(String[] a) {\n        int[] arr = {1, 2};\n        System.out.println(arr[5]);\n    }\n}\n"),
    ("java-npe", "java", "runtime", 4,
     "public class E {\n    public static void main(String[] a) {\n        String s = null;\n        System.out.println(s.length());\n    }\n}\n"),
    ("java-divzero", "java", "runtime", 4,
     "public class F {\n    public static void main(String[] a) {\n        int d = 0;\n        System.out.println(10 / d);\n    }\n}\n"),
    ("java-cast", "java", "runtime", 4,
     "public class G {\n    public static void main(String[] a) {\n        Object o = \"str\";\n        Integer i = (Integer) o;\n    }\n}\n"),
    ("java-static-field-null", "java", "no_error", 0,
     "public class H {\n    static String p;\n    public static void main(String[] a) {\n        H h = null;\n        System.out.println(h.p);\n    }\n}\n"),
    ("java-no-error", "java", "no_error", 1,
     "public class I {\n    public static void main(String[] a) {\n        System.out.println(\"ok\");\n    }\n}\n"),

    # ---------------- C++ ----------------
    ("cpp-syntax-1", "cpp", "syntax", 4,
     "#include <iostream>\nint main() {\n    int x = 1\n    return 0;\n}\n"),
    ("cpp-syntax-2", "cpp", "syntax", 2,
     "#include <iostream>\nint main() { std::cout << \"hi\" }\n"),
    ("cpp-syntax-3", "cpp", "syntax", 1, "int main() { return 0; \n"),
    ("cpp-bounds", "cpp", "runtime", 5,
     "#include <vector>\n#include <iostream>\nint main() {\n    std::vector<int> v{1,2};\n    std::cout << v[7];\n    return 0;\n}\n"),
    ("cpp-null", "cpp", "runtime", 4,
     "#include <iostream>\nint main() {\n    int* p = nullptr;\n    std::cout << *p;\n    return 0;\n}\n"),
    ("cpp-divzero", "cpp", "runtime", 4,
     "#include <iostream>\nint main() {\n    int d = 0;\n    std::cout << 10 / d << \"\\n\";\n    return 0;\n}\n"),
    ("cpp-strcmp", "cpp", "logic", 4,
     "#include <iostream>\nint main() {\n    char a[] = \"x\";\n    if (a == \"x\") { std::cout << \"eq\"; }\n    return 0;\n}\n"),
    ("cpp-gets", "cpp", "security", 4,
     "#include <stdio.h>\nint main() {\n    char buf[10];\n    gets(buf);\n    return 0;\n}\n"),
    ("cpp-system", "cpp", "security", 3,
     "#include <cstdlib>\nint main(int argc, char** argv) {\n    system(argv[1]);\n    return 0;\n}\n"),
    ("cpp-no-error", "cpp", "no_error", 1,
     "#include <iostream>\nint main() {\n    std::cout << \"ok\\n\";\n    return 0;\n}\n"),
]


def analyze(base: str, code: str, language: str, execute: bool = False) -> dict:
    payload = json.dumps({"code": code, "language": language, "include_ai": True,
                          "execute_evidence": execute}).encode()
    req = urllib.request.Request(
        f"{base}/api/analyze", data=payload,
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument("--execute", action="store_true",
                        help="also run each snippet in the constrained execution worker")
    parser.add_argument("--delay", type=float, default=0.0,
                        help="seconds to sleep between samples (use when the API rate-limits you)")
    args = parser.parse_args()

    rows = []
    import time
    for index, (sid, lang, category, line, code) in enumerate(SAMPLES):
        if args.delay and index:
            time.sleep(args.delay)
        try:
            result = analyze(args.base, code, lang, args.execute)
        except (urllib.error.URLError, urllib.error.HTTPError) as exc:
            rows.append({"id": sid, "language": lang, "expected": category,
                         "error": str(exc), "detected": False, "line_ok": False})
            continue
        findings = result.get("findings", [])
        cats = {f.get("category") for f in findings}
        lines = {f.get("line") for f in findings}
        detected = category in cats if category != "no_error" else not findings
        line_ok = (line in lines) if category != "no_error" else (not findings)
        rows.append({
            "id": sid, "language": lang, "expected": category,
            "detected": bool(detected), "line_ok": bool(line_ok),
            "expected_line": line,
            "found_lines": sorted(x for x in lines if isinstance(x, int)),
            "found_categories": sorted(c for c in cats if c),
            "severity": sorted({f.get("severity") for f in findings if f.get("severity")}),
            "ai_label": (result.get("ai_classification") or {}).get("label"),
            "execution_confirmed": any(f.get("metadata", {}).get("execution_confirmed")
                                       for f in findings),
            "count": len(findings),
        })

    total = len(rows)
    det = sum(1 for r in rows if r["detected"])
    loc = sum(1 for r in rows if r["detected"] and r["line_ok"])
    per_cat = {}
    for r in rows:
        c = r["expected"]
        per_cat.setdefault(c, {"n": 0, "det": 0})
        per_cat[c]["n"] += 1
        per_cat[c]["det"] += int(r["detected"])

    print(f"\n{'sample':22} {'expect':10} {'det':4} {'loc':4} found")
    print("-" * 78)
    for r in rows:
        print(f"{r['id']:22} {r['expected']:10} {('YES' if r['detected'] else 'NO '):4} "
              f"{('OK' if r['line_ok'] else '--'):4} {r.get('found_categories')} "
              f"lines={r.get('found_lines')} sev={r.get('severity')}")

    print("\n=== SUMMARY ===")
    print(f"detection rate : {det}/{total} = {det/total:.1%}")
    print(f"line accuracy  : {loc}/{max(det,1)} = {loc/max(det,1):.1%} (of detected)")
    print("per category   :")
    for c, v in sorted(per_cat.items()):
        print(f"  {c:10} {v['det']}/{v['n']}")

    misses = [r["id"] for r in rows if not r["detected"]]
    bad_lines = [r["id"] for r in rows if r["detected"] and not r["line_ok"]]
    if misses:
        print("\nMISSED:", ", ".join(misses))
    if bad_lines:
        print("WRONG LINE:", ", ".join(bad_lines))

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps({
            "total": total, "detected": det, "located": loc,
            "detection_rate": round(det / total, 4),
            "line_accuracy": round(loc / max(det, 1), 4),
            "per_category": per_cat, "rows": rows,
        }, indent=2))
        print(f"\nwritten: {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
