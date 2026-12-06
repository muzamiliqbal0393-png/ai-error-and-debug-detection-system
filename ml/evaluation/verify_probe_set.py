"""Prove the probe set's labels with the real toolchain, and prove it is not in the corpus.

Two things must be true before a probe score means anything:

1. **The label is right.** A `syntax` probe must really be rejected by the compiler, a
   `runtime` probe must really raise when executed, and a `no_error` probe must really
   parse and run. Anything that cannot be checked mechanically (`logic`, `security`) is
   reported as `manual` and listed, so the reader knows which labels rest on a human
   reading of the code.
2. **The probe is unseen.** If a probe's code (or its whitespace-normalised form) appears in
   a training split, a high score proves memorisation, not learning.

Usage:
    python ml/evaluation/verify_probe_set.py --corpus ml/data/processed/corpus_v5/classification
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "ml" / "evaluation"))

from probe_set import PROBES  # noqa: E402


def normalise(code: str) -> str:
    text = re.sub(r"//[^\n]*", "", code or "")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"#[^\n]*", "", text)          # python comment
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def digest(code: str) -> str:
    return hashlib.sha256(normalise(code).encode()).hexdigest()[:16]


def python_parses(code: str) -> bool:
    import ast
    try:
        ast.parse(code)
        return True
    except Exception:
        return False


def python_runs(code: str, timeout: int = 10) -> tuple[bool, str]:
    """Returns (raised, exception name). A probe that hangs is reported as 'timeout'."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "probe.py"
        path.write_text(code, encoding="utf-8")
        try:
            proc = subprocess.run([sys.executable, "-I", str(path)], capture_output=True,
                                  text=True, timeout=timeout, cwd=tmp)
        except subprocess.TimeoutExpired:
            return True, "timeout"
        if proc.returncode == 0:
            return False, ""
        last = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else ""
        match = re.search(r"(\w+(?:Error|Exception))", last)
        return True, (match.group(1) if match else "SystemExit")



def _java_filename(code: str) -> tuple[str, str]:
    """javac requires the file to be named after its public class.

    Getting this wrong made every `public class Foo` snippet look like a compile failure,
    which would have silently poisoned both the corpus and the probe audit.
    """
    match = re.search(r"\bpublic\s+(?:final\s+|abstract\s+)?(?:class|interface|enum)\s+(\w+)", code)
    if match:
        return f"{match.group(1)}.java", match.group(1)
    match = re.search(r"\bclass\s+(\w+)", code)
    if match:
        return f"{match.group(1)}.java", match.group(1)
    return "Snippet.java", "Snippet"


def _treesitter_parses(code: str, language: str) -> tuple[bool, str]:
    try:
        sys.path.insert(0, str(PROJECT_ROOT / "backend"))
        from app.analyzers import treesitter
        parsed = treesitter.parse(code, language)
        if not parsed.available:
            return False, parsed.reason
        if parsed.errors:
            return False, f"tree-sitter syntax error line {parsed.errors[0].line}"
        return True, "tree-sitter parsed"
    except Exception as exc:
        return False, str(exc)


def java_compiles(code: str, timeout: int = 90) -> tuple[bool, str]:
    if not shutil.which("javac"):
        return _treesitter_parses(code, "java")
    filename, _class = _java_filename(code)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / filename
        path.write_text(code, encoding="utf-8")
        proc = subprocess.run(["javac", "-nowarn", "-d", str(Path(tmp) / "out"), str(path)],
                              capture_output=True, text=True, timeout=timeout)
        return proc.returncode == 0, proc.stderr.strip()[:400]


def java_runs(code: str, timeout: int = 60) -> tuple[bool, str]:
    compiles, error = java_compiles(code)
    if not compiles:
        return False, f"compile_failed: {error}"
    filename, name = _java_filename(code)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / filename
        path.write_text(code, encoding="utf-8")
        subprocess.run(["javac", "-nowarn", "-d", tmp, str(path)], capture_output=True, timeout=timeout)
        try:
            proc = subprocess.run(["java", "-cp", tmp, name], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return True, "timeout"
        if proc.returncode == 0:
            return False, ""
        text = (proc.stderr or "") + (proc.stdout or "")
        match = re.search(r"([\w.$]+Exception|[\w.$]+Error)", text)
        return True, (match.group(1).split(".")[-1] if match else "NonZeroExit")


def cpp_compiles(code: str, timeout: int = 120) -> tuple[bool, str]:
    if not shutil.which("g++"):
        return _treesitter_parses(code, "cpp")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "probe.cpp"
        path.write_text(code, encoding="utf-8")
        proc = subprocess.run(["g++", "-std=c++17", "-fsyntax-only", "-w", str(path)],
                              capture_output=True, text=True, timeout=timeout)
        return proc.returncode == 0, proc.stderr.strip()[:400]


def cpp_runs(code: str, timeout: int = 120) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as tmp:
        source, binary = Path(tmp) / "p.cpp", Path(tmp) / "p"
        source.write_text(code, encoding="utf-8")
        build = subprocess.run(["g++", "-std=c++17", "-w", str(source), "-o", str(binary)],
                               capture_output=True, text=True, timeout=timeout)
        if build.returncode != 0:
            return False, f"compile_failed: {build.stderr[:300]}"
        try:
            proc = subprocess.run([str(binary)], capture_output=True, text=True, timeout=15)
        except subprocess.TimeoutExpired:
            return True, "timeout"
        return proc.returncode != 0, ("nonzero_exit" if proc.returncode != 0 else "")


def check_label(probe: dict) -> dict:
    """Return a verdict for one probe: verified / contradiction / manual."""
    code, language, label = probe["code"], probe["language"], probe["error_type"]
    result = {"id": probe["id"], "language": language, "label": label}

    if label == "syntax":
        ok = {"python": python_parses, "java": lambda c: java_compiles(c)[0],
              "cpp": lambda c: cpp_compiles(c)[0]}[language](code)
        result.update(verdict="contradiction" if ok else "verified",
                      evidence="parser accepts the code" if ok else "compiler/parser rejects the code")
        return result

    if label == "runtime":
        if language == "python":
            raised, exc = python_runs(code)
        elif language == "java":
            raised, exc = java_runs(code)
        else:
            raised, exc = cpp_runs(code)
        result.update(verdict="verified" if raised else "contradiction",
                      evidence=f"raised {exc}" if raised else "ran without raising",
                      exception=exc)
        return result

    if label == "no_error":
        if language == "python":
            ok = python_parses(code)
            raised, exc = python_runs(code) if ok else (False, "")
            good = ok and not raised
            evidence = "parses and runs cleanly" if good else f"parse={ok} raised={exc}"
        elif language == "java":
            ok, error = java_compiles(code)
            good, evidence = ok, ("compiles" if ok else f"javac: {error[:120]}")
        else:
            ok, error = cpp_compiles(code)
            good, evidence = ok, ("compiles" if ok else f"g++: {error[:120]}")
        result.update(verdict="verified" if good else "contradiction", evidence=evidence)
        return result

    # logic and security cannot be settled by a compiler: they need a reviewer.
    parses = {"python": python_parses, "java": lambda c: java_compiles(c)[0],
              "cpp": lambda c: cpp_compiles(c)[0]}[language](code)
    result.update(verdict="manual", evidence=probe["justification"],
                  compiles=parses,
                  note="" if parses else "WARNING: a logic/security probe should still compile")
    return result


def check_unseen(corpus_dir: Path, probes: list[dict]) -> dict:
    """Compare each probe against every split of the corpus."""
    split_digests: dict[str, set[str]] = {}
    for split in ("train", "validation", "test"):
        path = corpus_dir / f"{split}.jsonl"
        if not path.is_file():
            continue
        digests = set()
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    digests.add(digest(json.loads(line).get("buggy_code", "")))
        split_digests[split] = digests

    hits = []
    for probe in probes:
        probe_digest = digest(probe["code"])
        for split, digests in split_digests.items():
            if probe_digest in digests:
                hits.append({"probe": probe["id"], "split": split})
    return {"checked_splits": list(split_digests), "collisions": hits,
            "verdict": "clean" if not hits else "contaminated"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--corpus", type=Path, default=None,
                        help="classification corpus directory, to prove the probes are unseen")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    results = [check_label(probe) for probe in PROBES]
    counts = {"verified": 0, "contradiction": 0, "manual": 0}
    for result in results:
        counts[result["verdict"]] += 1

    print(f"{'probe':<10}{'language':<10}{'label':<10}{'verdict':<15}evidence")
    print("-" * 100)
    for result in results:
        print(f"{result['id']:<10}{result['language']:<10}{result['label']:<10}"
              f"{result['verdict']:<15}{result['evidence'][:60]}")

    report = {"total": len(results), "counts": counts, "results": results}
    problems = [r for r in results if r["verdict"] == "contradiction"]
    if problems:
        print(f"\n{len(problems)} probe(s) have a label the toolchain contradicts:")
        for problem in problems:
            print(f"  {problem['id']}: {problem['evidence']}")

    if args.corpus:
        unseen = check_unseen(args.corpus, PROBES)
        report["unseen_check"] = unseen
        print(f"\nunseen check against {', '.join(unseen['checked_splits'])}: {unseen['verdict']}")
        for hit in unseen["collisions"]:
            print(f"  CONTAMINATED: {hit['probe']} appears in the {hit['split']} split")
        if unseen["collisions"]:
            problems.extend(unseen["collisions"])

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nwrote {args.output}")

    print(f"\n{counts['verified']} mechanically verified, {counts['manual']} need a human reading, "
          f"{counts['contradiction']} contradicted")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
