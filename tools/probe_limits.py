"""Adversarial probe: cases a static analyzer is expected to MISS.

These are deliberately outside rule-based reach (wrong formulas, bugs behind an input the
runtime never receives, deep semantic mistakes). The purpose is to publish the real boundary
of the system instead of claiming "it finds every bug".

Run against a live API:
    python tools/probe_limits.py --delay 0.6
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request

SAMPLES = [
    ("limit-wrong-formula", "python", "logic",
     "def area(w, h):\n    return w + h\n",  # should be w * h
     "Semantic intent is unknowable: the code is valid Python and runs fine."),
    ("limit-off-by-one-while", "python", "runtime",
     "def take(seq, n):\n    i = 0\n    out = []\n    while i <= n:\n        out.append(seq[i])\n        i += 1\n    return out\n\nprint(take([1, 2, 3], 2))\n",
     "Off-by-one here does not raise: index 2 is the last valid element."),
    ("limit-uncalled-bug", "python", "runtime",
     "def broken():\n    return 1 / 0\n\ndef main():\n    return 0\n\nmain()\n",
     "The division by zero lives in a function that never runs."),
    ("limit-input-dependent", "python", "runtime",
     "def half(x):\n    return x / 0 if x < 0 else x\n\nprint(half(4))\n",
     "Bug only triggers for negative input, which this program never supplies."),
    ("java-wrong-comparison", "java", "logic",
     "public class A {\n    public static void main(String[] a) {\n        int age = 20;\n        if (age = 18) { System.out.println(\"adult\"); }\n    }\n}\n",
     "Assignment in condition is a rule we have; included to check it still fires."),
    ("java-semantic-swap", "java", "logic",
     "public class B {\n    static int max(int a, int b) { return a < b ? a : b; }\n    public static void main(String[] x) { System.out.println(max(1, 2)); }\n}\n",
     "Returns the minimum while named max: correct syntax, correct run."),
    ("cpp-sign-compare", "cpp", "logic",
     "#include <iostream>\nint main() {\n    int n = -1;\n    unsigned u = 2;\n    if (n < u) { std::cout << \"less\"; } else { std::cout << \"greater\"; }\n    return 0;\n}\n",
     "Signed/unsigned comparison flips the result; -Wall warns, plain compile does not."),
    ("cpp-vec-vs-raw-loop", "cpp", "runtime",
     "#include <vector>\n#include <iostream>\nint main() {\n    std::vector<int> v{1, 2, 3};\n    int sum = 0;\n    for (int i = 0; i <= 3; i++) { sum += v[i]; }\n    std::cout << sum;\n    return 0;\n}\n",
     "Loop reads one past the end: out-of-bounds read, no assertion on a plain operator[] "
     "if --enable-assertions is off, but _GLIBCXX_ASSERTIONS should catch it."),
]


def analyze(base: str, code: str, language: str, execute: bool = False) -> dict:
    payload = json.dumps({"code": code, "language": language, "include_ai": True,
                          "execute_evidence": execute}).encode()
    request = urllib.request.Request(f"{base}/api/analyze", data=payload,
                                     headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--delay", type=float, default=0.6)
    parser.add_argument("--json", default="reports/evaluation/capability_limits.json")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()

    rows = []
    for index, (sid, language, category, code, note) in enumerate(SAMPLES):
        if index:
            time.sleep(args.delay)
        try:
            result = analyze(args.base, code, language, args.execute)
            findings = result.get("findings", [])
        except Exception as exc:  # noqa: BLE001
            rows.append({"id": sid, "error": str(exc)})
            continue
        rows.append({
            "id": sid, "language": language, "expected_category": category,
            "detected_categories": sorted({f["category"] for f in findings}),
            "lines": sorted({f["line"] for f in findings}),
            "caught": category in {f["category"] for f in findings},
            "sample_finding": findings[0]["description"][:120] if findings else None,
            "why_hard": note,
        })

    for row in rows:
        if "error" in row:
            print(f"{row['id']:24} ERROR {row['error'][:60]}")
            continue
        flag = "CAUGHT" if row["caught"] else "missed"
        print(f"{row['id']:24} {flag:6} {row['detected_categories']} {row['sample_finding'] or ''}")

    caught = sum(r.get("caught", False) for r in rows)
    print(f"\nadversarial detection: {caught}/{len(rows)}")
    with open(args.json, "w", encoding="utf-8") as handle:
        json.dump({"rows": rows, "caught": caught, "total": len(rows)}, handle, indent=2)
    print(f"written: {args.json}")


if __name__ == "__main__":
    main()
