"""Static guards for two frontend mistakes that the Python suite could not see.

Both checks come from real breakage:

1. `src/editor/CodeEditor.jsx` called `useState` without importing it. Nothing in the Python suite
   looks at JSX, `vite build` happily compiles an undefined identifier (it is a runtime
   ReferenceError, not a build error), and the whole analyzer page rendered blank. It was found only
   by driving a real browser — so a cheap static check is worth having.
2. The backend grew a fourth language (JavaScript) while every language picker in the UI still listed
   three. A feature the API exposes but the browser cannot reach is not delivered.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src"

HOOKS = ("useState", "useEffect", "useRef", "useMemo", "useCallback", "useContext",
         "useReducer", "useLayoutEffect", "useId")

jsx_files = sorted([p for p in SRC.rglob("*.jsx")] + [p for p in SRC.rglob("*.js")])


def test_the_scan_finds_the_frontend_sources():
    """Guard the guard: a wrong path would make every check below vacuously pass."""
    assert len(jsx_files) > 20, f"only {len(jsx_files)} source files found under {SRC}"


@pytest.mark.parametrize("path", jsx_files, ids=lambda p: p.name)
def test_every_react_hook_used_is_imported(path: Path):
    """A hook called without an import is a runtime ReferenceError that blanks the page."""
    source = path.read_text(encoding="utf-8")
    # Skip comment lines so prose like "useState is not needed here" cannot trip the check.
    code = "\n".join(line for line in source.splitlines() if not line.strip().startswith(("//", "*", "/*")))
    imported = set()
    for match in re.finditer(r"import\s*\{([^}]*)\}\s*from\s*['\"]react['\"]", code):
        imported.update(name.strip().split(" as ")[-1].strip() for name in match.group(1).split(","))
    missing = [hook for hook in HOOKS
               if re.search(rf"\b{hook}\s*\(", code) and hook not in imported]
    assert not missing, f"{path.relative_to(ROOT)} calls {missing} without importing them from 'react'"


def test_the_language_pickers_offer_every_language_the_api_supports():
    """The analyzer page must be able to select each language the backend accepts."""
    from app.services.language import SUPPORTED  # noqa: PLC0415 - imported late on purpose

    analyzer = (SRC / "pages" / "Analyzer.jsx").read_text(encoding="utf-8")
    selector = re.search(r"\{(\[[^\]]*\]|\[\])\.map\(\(item\)", analyzer)
    if selector is None:  # the selector was rewritten; fail loudly rather than pass silently
        pytest.fail("could not locate the language selector in pages/Analyzer.jsx")
    offered = set(re.findall(r"'([a-z+]+)'", selector.group(1)))
    missing = [language for language in SUPPORTED if language not in offered]
    assert not missing, f"the analyzer cannot select {missing}; the API supports {sorted(SUPPORTED)}"

    for language in SUPPORTED:
        assert f"{language}:" in analyzer, f"no example snippet and file extension for {language}"
