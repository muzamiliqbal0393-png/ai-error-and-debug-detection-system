"""Judge a CodeT5 repair checkpoint by what it actually produces.

The previous report said "codet5-v3 generates changed code" and stopped there. That is not
a repair metric. This script measures what matters, on pairs the model never saw:

| metric | definition |
|---|---|
| `exact_match` | generated text equals the reference fix |
| `normalised_match` | equal after whitespace/comment normalisation |
| `identity_rate` | output equals the *buggy input* - the model copied instead of fixing |
| `syntax_valid` | output parses with the language's real parser (ast / javac / g++) |
| `different_from_input` | output is not byte-identical to the input |
| `plausible_patch` | changed **and** parses - the weak but honest bar for "usable output" |
| `median_edit_distance` | token-level distance from the reference fix |

Two extra guards:

* **Verbatim-copy detection.** `looks_copied` flags output that reproduces a long span of
  the input; that is memorisation of the prompt, not a repair.
* **Duplicate-line detection.** `codet5-v3`'s failure mode was emitting a line twice; it is
  counted explicitly as `degenerate_repetition` so it cannot hide inside "changed code".

No generated patch is ever applied to a user's file by this script or by the product: the
deterministic engine remains the only path that writes.

Usage:
    python ml/evaluation/evaluate_repair.py \
        --data-dir ml/data/processed/repair_v5 \
        --adapter ml/checkpoints/codet5-v5/adapter \
        --output-dir reports/evaluation/repair_v5 --limit 40
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import subprocess
import tempfile
from pathlib import Path


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def normalise(code: str) -> str:
    text = re.sub(r"//[^\n]*", "", code or "")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"#[^\n]*", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def python_parses(code: str) -> bool:
    import ast
    try:
        ast.parse(code)
        return True
    except Exception:
        return False


def java_parses(code: str, timeout: int = 90) -> bool:
    match = re.search(r"\bpublic\s+(?:final\s+)?class\s+(\w+)", code or "")
    filename = f"{match.group(1)}.java" if match else "Candidate.java"
    body = code if re.search(r"\bclass\s+\w+", code or "") else f"class Candidate {{\n{code}\n}}"
    if not re.search(r"\bpublic\s+class", body):
        filename = "Candidate.java"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / filename
        path.write_text(body, encoding="utf-8")
        proc = subprocess.run(["javac", "-nowarn", "-d", str(Path(tmp) / "out"), str(path)],
                              capture_output=True, text=True, timeout=timeout)
        return proc.returncode == 0


def cpp_parses(code: str, timeout: int = 90) -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "candidate.cpp"
        path.write_text(code, encoding="utf-8")
        proc = subprocess.run(["g++", "-std=c++17", "-fsyntax-only", "-w", str(path)],
                              capture_output=True, text=True, timeout=timeout)
        return proc.returncode == 0


def parses(code: str, language: str) -> bool:
    try:
        if language == "python":
            return python_parses(code)
        if language == "java":
            return java_parses(code)
        if language == "cpp":
            return cpp_parses(code)
    except Exception:
        return False
    return False


def meaningful_change(output: str, buggy: str) -> bool:
    """True when the output changes the input beyond whitespace and formatting.

    `different_from_input` was doing this job and it was too weak: CodeT5 reformats
    `return a - b ;` into `return a - b ;` with different spacing, which counted as a change and
    inflated the java number to 0.886. The model had not fixed anything -- it had re-indented the
    bug. Comparing *tokens* (the parser's view) instead of characters removes that artefact.
    """
    return output.split() != buggy.split()


def degenerate_repetition(output: str, reference: str) -> bool:
    """True when a line (or a two-line block) is emitted twice in a row.

    This is the signature failure of an undertrained seq2seq repair model, and calling it
    "changed code" would overstate what happened.
    """
    lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
    for first, second in zip(lines, lines[1:]):
        if first == second and first not in {line.strip() for line in (reference or "").splitlines()}:
            return True
    return False


def looks_copied(output: str, buggy: str) -> bool:
    """A long verbatim span from the input means the model echoed the prompt."""
    output_tokens, input_tokens = output.split(), buggy.split()
    if len(input_tokens) < 8:
        return output.strip() == buggy.strip()
    matcher = difflib.SequenceMatcher(None, input_tokens, output_tokens)
    longest = max((block.size for block in matcher.get_matching_blocks()), default=0)
    return longest / max(1, len(input_tokens)) > 0.8


def edit_distance(a: str, b: str) -> int:
    return sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2
               in difflib.SequenceMatcher(None, a.split(), b.split()).get_opcodes() if tag != "equal")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--split", default="test")
    parser.add_argument("--output-dir", default="reports/evaluation/repair")
    parser.add_argument("--limit", type=int, default=0,
                        help="0 = evaluate every row in the split (the default used to be 30, "
                             "which silently scored only the first 30 rows -- all python -- and "
                             "was reported as a three-language result)")
    parser.add_argument("--limit-per-language", type=int, default=0,
                        help="stratified cap: at most N rows per language, so a split ordered by "
                             "language cannot be judged on one language alone")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-input-length", type=int, default=256)
    parser.add_argument("--max-new-tokens", type=int, default=256)
    parser.add_argument("--beam-size", type=int, default=1)
    args = parser.parse_args()

    import torch
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
    from peft import PeftModel

    adapter_dir = Path(args.adapter)
    config = json.loads((adapter_dir / "adapter_config.json").read_text(encoding="utf-8"))
    base_name = config.get("base_model_name_or_path", "Salesforce/codet5-small")

    rows = read_jsonl(Path(args.data_dir) / f"{args.split}.jsonl")
    if not rows:
        print(f"no rows in {args.split}.jsonl")
        return 2
    if args.limit_per_language:
        import random
        random.Random(args.seed).shuffle(rows)
        buckets: dict[str, list[dict]] = {}
        for row in rows:
            buckets.setdefault(row["language"], []).append(row)
        rows = [row for language in sorted(buckets)
                for row in buckets[language][: args.limit_per_language]]
    if args.limit:
        rows = rows[: args.limit]
    print(f"evaluating {len(rows)} unseen {args.split} pairs from {args.data_dir}")

    # transformers 5.x cannot rebuild the CodeT5 tokenizer from its published config; the
    # checkpoint carries a working copy, so prefer it and fall back only if absent.
    # Prefer a tokenizer directory this project already produced (the v3 checkpoint carries
    # a full, loadable tokenizer); a bare tokenizer.json is not a valid directory argument.
    tokenizer_source = base_name
    for candidate in (adapter_dir, Path("ml/checkpoints/codet5-v3/adapter")):
        if (candidate / "tokenizer.json").is_file() and (candidate / "tokenizer_config.json").is_file():
            tokenizer_source = str(candidate)
            break
    tokenizer = AutoTokenizer.from_pretrained(tokenizer_source)
    model = AutoModelForSeq2SeqLM.from_pretrained(base_name)
    model = PeftModel.from_pretrained(model, str(adapter_dir)).eval()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)

    results = []
    with torch.no_grad():
        for index, row in enumerate(rows, 1):
            prompt = f"repair {row['language']}: {row.get('buggy_code') or row['before']}"  # PROMPT in train_codet5_lowmem.py
            encoded = tokenizer(prompt, return_tensors="pt", truncation=True,
                                max_length=args.max_input_length).to(device)
            generated = model.generate(**encoded, max_new_tokens=args.max_new_tokens,
                                       num_beams=args.beam_size, do_sample=False)
            output = tokenizer.decode(generated[0], skip_special_tokens=True).strip()
            reference = row.get("fixed_code") or row["after"]
            buggy = row.get("buggy_code") or row["before"]

            entry = {
                "language": row["language"],
                "source_id": row.get("source_id"),
                "output": output[:4000],
                "reference": reference[:2000],
                "exact_match": output.strip() == reference.strip(),
                "normalised_match": normalise(output) == normalise(reference),
                "identity_output": normalise(output) == normalise(buggy),
                "different_from_input": normalise(output) != normalise(buggy),
                "syntax_valid": parses(output, row["language"]),
                "looks_copied": looks_copied(output, buggy),
                # whitespace-only edits are not repairs; this is the honest "changed" signal
                "meaningful_change": meaningful_change(output, buggy),
                # tokens the reference added that the output also contains -- a repair that
                # actually moves toward the fix, not just away from the bug
                "reference_overlap": round(
                    len(set(output.split()) & (set(reference.split()) - set(buggy.split())))
                    / max(1, len(set(reference.split()) - set(buggy.split()))), 4),
                "degenerate_repetition": degenerate_repetition(output, reference),
                "edit_distance_to_reference": edit_distance(output, reference),
            }
            # `different_from_input` alone let a whitespace reformat count as a patch, which is how
            # java reached 0.886 while generating `return a - b ;` for `return a - b ;`. A patch now
            # has to change tokens, parse, and reuse at least some of what the fix introduced.
            entry["plausible_patch"] = (entry["meaningful_change"] and entry["syntax_valid"]
                                        and entry["reference_overlap"] >= 0.5)
            results.append(entry)
            if index % 5 == 0 or index == len(rows):
                print(f"  {index}/{len(rows)}")

    total = len(results)

    def rate(key: str) -> float:
        return round(sum(1 for r in results if r[key]) / total, 4) if total else 0.0

    distances = sorted(r["edit_distance_to_reference"] for r in results)
    median = distances[len(distances) // 2] if distances else 0
    by_language = {}
    for language in sorted({r["language"] for r in results}):
        subset = [r for r in results if r["language"] == language]
        by_language[language] = {
            "records": len(subset),
            "plausible_patch_rate": round(sum(1 for r in subset if r["plausible_patch"]) / len(subset), 4),
            "identity_rate": round(sum(1 for r in subset if r["identity_output"]) / len(subset), 4),
            "syntax_valid_rate": round(sum(1 for r in subset if r["syntax_valid"]) / len(subset), 4),
        }

    report = {
        "split": args.split, "records": total,
        "adapter": str(adapter_dir), "base_model": base_name,
        "exact_match": rate("exact_match"),
        "normalised_match": rate("normalised_match"),
        "identity_output_rate": rate("identity_output"),
        "syntax_valid_rate": rate("syntax_valid"),
        "different_from_input_rate": rate("different_from_input"),
        "plausible_patch_rate": rate("plausible_patch"),
        "looks_copied_rate": rate("looks_copied"),
        "degenerate_repetition_rate": rate("degenerate_repetition"),
        "median_edit_distance": median,
        "mean_edit_distance": round(sum(distances) / len(distances), 2) if distances else 0,
        "by_language": by_language,
        "note": ("plausible_patch means 'tokens changed, still parses, and at least half of the "
                 "tokens the real fix introduced are present'. Earlier versions used "
                 "'changed and still parses', which a whitespace reformat satisfied. It is NOT proof the bug is "
                 "fixed: no generated patch is applied automatically, and none of these were "
                 "verified against the reference behaviour."),
    }

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"repair_metrics_{args.split}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    with (out_dir / f"repair_predictions_{args.split}.jsonl").open("w", encoding="utf-8") as handle:
        for result in results:
            handle.write(json.dumps(result) + "\n")

    print(f"\nexact match        {report['exact_match']:.3f}")
    print(f"normalised match   {report['normalised_match']:.3f}")
    print(f"identity output    {report['identity_output_rate']:.3f}   (copied the input)")
    print(f"syntax valid       {report['syntax_valid_rate']:.3f}")
    print(f"plausible patch    {report['plausible_patch_rate']:.3f}   (changed AND parses)")
    print(f"degenerate repeat  {report['degenerate_repetition_rate']:.3f}")
    print(f"median edit dist   {median}")
    print(f"\nwrote {out_dir}/repair_metrics_{args.split}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
