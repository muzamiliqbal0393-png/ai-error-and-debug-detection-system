import re
from ml.datasets.adapters.base import BaseAdapter
from ml.datasets.schema import make_record


def extract_functions(source: str):
    """Extract balanced bad/good function bodies from Juliet C/C++/Java test cases."""
    pattern = re.compile(r"\b(?:static\s+|public\s+|private\s+|protected\s+|final\s+|synchronized\s+)*[\w:<>,\[\]*&\s]+\s+([A-Za-z_]\w*(?:bad|good)[A-Za-z_0-9]*)\s*\([^;{}]*\)\s*\{")
    for match in pattern.finditer(source):
        start = match.start()
        brace = source.find("{", match.start(), match.end())
        depth, index = 0, brace
        while index < len(source):
            if source[index] == "{":
                depth += 1
            elif source[index] == "}":
                depth -= 1
                if depth == 0:
                    yield match.group(1), source[start:index + 1]
                    break
            index += 1


class JulietAdapter(BaseAdapter):
    name = "juliet"

    def records(self):
        paths = [p for p in self.root.rglob("*") if p.suffix.lower() in {".c", ".cpp", ".java"}]
        if not paths:
            raise FileNotFoundError("No Juliet .c/.cpp/.java source files found under the selected root.")
        for path in sorted(paths):
            cwe_match = re.search(r"CWE(\d+)", str(path), re.I)
            cwe = f"CWE-{cwe_match.group(1)}" if cwe_match else "CWE (see path)"
            source = path.read_text(encoding="utf-8", errors="replace")
            functions = list(extract_functions(source))
            bad = next(((name, code) for name, code in functions if "bad" in name.lower() and "good" not in name.lower()), None)
            good = next(((name, code) for name, code in functions if "good" in name.lower()), None)
            if bad:
                yield make_record(dataset=self.name, source_id=f"{path.relative_to(self.root)}:{bad[0]}", language="Java" if path.suffix == ".java" else "C++",
                    buggy_code=bad[1], fixed_code=good[1] if good else None, error_type="security",
                    explanation=f"Juliet {cwe} bad/good test-case functions.", label_source="juliet_function_name_and_cwe",
                    metadata={"cwe": cwe, "source_file": str(path), "synthetic": True})
