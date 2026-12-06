"""Turn a technical finding into an explanation a beginner can act on.

The analyzer's `reason` is precise but written for a reviewer ("len(nums) is zero when nums is
empty, causing ZeroDivisionError"). A beginner needs three different things:

  1. what the computer will actually do, in everyday words
  2. one concrete example — an input where it breaks and the result they expected
  3. the smallest fix, shown as code, not described as prose

This module produces that. It is rule-based on purpose: every sentence is derived from the
finding's own category, line and code, so nothing is invented when a model is unavailable.
"""
from __future__ import annotations

import re

# Everyday-word story per category: what the computer does and why it hurts.
CATEGORY_STORY = {
    "syntax": (
        "Python/Java/C++ reads code like a sentence and stops at the first word it cannot parse. "
        "Nothing in the file runs until this is fixed — the program never even starts."
    ),
    "runtime": (
        "The code is valid, so it starts running. It only blows up later, when the input reaches "
        "this line — which is why it can pass every test you ran by hand."
    ),
    "logic": (
        "The program runs without any error but quietly gives the wrong answer. This is the "
        "hardest kind to notice, because nothing crashes and the output looks plausible."
    ),
    "security": (
        "An attacker controls part of the input. Because that input is trusted here, a stranger "
        "can make your program do something you never intended — read data, run commands, or "
        "crash the service."
    ),
}

SEVERITY_STORY = {
    "critical": "Everything that reaches this line is affected, immediately.",
    "high": "It fails on realistic input, so users will hit it.",
    "medium": "It fails on unusual input, or does damage that is easy to miss.",
    "low": "It is a cleanliness problem rather than a breakage.",
}

# A beginner-level "what you probably meant" example, keyed by the defect family.
FIX_EXAMPLES = [
    (("empty container", "subscripts it", "index out of range", "out of bounds index"),
     "def first(items):\n    if not items:         # nothing here to subscript\n        return None\n"
     "    return items[0]",
     "The guard `if not items` answers the empty case, so `items[0]` is never asked for a missing element.",
     ("python",)),
    (("division by zero", "divide by zero", "zero length divisor", "empty collection"),
     "def mean(nums):\n    if not nums:          # nothing to average\n        return 0\n"
     "    return sum(nums) / len(nums)",
     "The guard `if not nums: return 0` answers the empty list before the division runs, so the "
     "denominator is never zero.",
     ("python",)),
    (("unboxing", "map entry"),
     'int current = limits.getOrDefault(merchant, 0);',
     "`getOrDefault` returns 0 when the key is missing, so the unboxing can never see null.",
     ("java",)),
    (("string compared", "reference comparison"),
     'if ("USD".equals(currency)) {          // constant on the left, so null is safe',
     "`==` asks 'is this the same object', `.equals` asks 'is this the same text'.",
     ("java",)),
    (("integer division",),
     "double average = (double) total / count;",
     "Casting one side to double makes the result a fraction instead of dropping the remainder.",
     ("java", "cpp")),
    (("off-by-one", "loop bound"),
     "for (int i = 0; i < items.size(); i++) {   // '<' not '<='",
     "An index runs from 0 to size-1. Using `<=` asks for one element that does not exist.",
     ("java", "cpp")),
    (("unbounded memory", "strcpy"),
     'std::snprintf(buffer, sizeof buffer, "%s", carrier);',
     "`snprintf` copies at most the space you give it; `strcpy` keeps writing past the end.",
     ("cpp",)),
    (("sql injection",),
     'cursor.execute("SELECT * FROM users WHERE name = %s", (name,))',
     "The `%s` and the value travel separately, so the value can never become part of the SQL command.",
     ("python",)),
    (("shell", "command execution"),
     'subprocess.run(["ping", "-c", "1", host], shell=False)',
     "Passing a list means the input is one argument, not extra shell commands.",
     ("python",)),
    (("eval", "dynamic code"),
     "import ast\nreturn ast.literal_eval(expression)",
     "`ast.literal_eval` reads data; `eval` runs whatever code the text contains.",
     ("python",)),
    (("pickle",),
     "import json\nreturn json.loads(blob.decode('utf-8'))",
     "JSON can only describe data. Loading a pickle can execute code hidden in it.",
     ("python",)),
    (("split()", "beyond what split"),
     "parts = text.split('|')\nreturn parts[2] if len(parts) > 2 else ''",
     "Check the length first; a string without the separator produces only one part.",
     ("python",)),
    (("signed value",),
     "static_cast<std::size_t>(limit) < values.size()",
     "When a negative number is compared with an unsigned size, it becomes huge and the test lies.",
     ("cpp",)),
    (("checked cast", "unchecked cast"),
     "if (payload instanceof String text) { return text.trim(); }",
     "Check the type first, otherwise a different type throws ClassCastException.",
     ("java",)),
    (("deserialization", "objectinputstream"),
     "ObjectInputFilter filter = ObjectInputFilter.Config.createFilter(\"com.example.model.*;!*\");\nois.setObjectInputFilter(filter);",
     "An allow-list filter stops untrusted streams from instantiating arbitrary gadget classes.",
     ("java",)),
    (("xxe", "external entities"),
     "factory.setFeature(\"http://apache.org/xml/features/disallow-doctype-decl\", true);",
     "Disabling DOCTYPE declarations prevents external entity file reads and SSRF.",
     ("java",)),
    (("memcpy", "memmove", "fixed buffer"),
     "std::memcpy(dest, src, std::min(len, sizeof(dest)));",
     "Capping the copy length at sizeof(dest) prevents writing past the stack buffer.",
     ("cpp",)),
]


def _clean_line(finding) -> str:
    return (finding.code or "").strip()


def example_for(finding, language: str = "") -> tuple[str, str] | None:
    """Return (smallest-correct-code, one-line why) for this defect family, if known.

    Two guards, both from real defects seen in a rendered report:

    * the description is matched with word boundaries, not "substring anywhere" — ``"eval" in "first
      evaluates items[0]"`` was True and showed an ``ast.literal_eval`` snippet under an empty-container
      finding;
    * an entry only answers for the languages it is actually written in, so a Java snippet can never sit
      under a Python finding. An unknown language (``""``) matches on the plain keywords, which is the
      behaviour when the caller sent no language at all.
    """
    description = f"{finding.description or ''} {getattr(finding, 'reason', '') or ''}".lower()
    language = (language or "").lower()
    for keys, snippet, why, entry_languages in FIX_EXAMPLES:
        if language and language not in entry_languages:
            continue
        if language:
            hit = any(re.search(rf"\b{re.escape(key)}\b", description) for key in keys)
        else:
            hit = any(key in description for key in keys)
        if hit:
            return snippet, why
    return None


def explain_for_beginners(finding, language: str) -> dict:
    """Build the plain-language block that accompanies every finding."""
    category = (finding.category or "logic").lower()
    severity = (finding.severity or "medium").lower()
    story = CATEGORY_STORY.get(category, CATEGORY_STORY["logic"])
    severity_story = SEVERITY_STORY.get(severity, SEVERITY_STORY["medium"])
    line = _clean_line(finding)

    what_happens = f"{story} {severity_story}"
    if line:
        what_happens += f"\n\nHere it is on line {finding.line}: `{line}`"

    # the "why it is wrong" sentence, stripped of jargon where possible
    plain_reason = finding.reason
    replacements = [
        (r"\bthrows\b", "stops with"),
        (r"\bIndexError\b", "an 'index out of range' error"),
        (r"\bZeroDivisionError\b", "a 'cannot divide by zero' error"),
        (r"\bNullPointerException\b", "a 'tried to use null' error"),
        (r"\bArrayIndexOutOfBoundsException\b", "an 'index out of range' error"),
        (r"\bClassCastException\b", "a 'wrong type' error"),
        (r"\bunboxing\b", "converting a missing value into a number"),
        (r"\buntrusted\b", "outside"),
    ]
    for pattern, replacement in replacements:
        plain_reason = re.sub(pattern, replacement, plain_reason)

    example = example_for(finding)
    block = {
        "in_plain_words": what_happens,
        "why_it_is_wrong": plain_reason,
        "what_to_change": finding.suggestion,
        "severity_reason": f"{severity.upper()}: {severity_story}",
        "example": None,
    }
    if example:
        snippet, why = example
        block["example"] = {"code": snippet, "comment": why}
    return block


def render_text(block: dict) -> str:
    """Plain-text version for the report / API response."""
    parts = [block["in_plain_words"], "", f"**Why it is wrong:** {block['why_it_is_wrong']}",
             f"**What to change:** {block['what_to_change']}"]
    if block.get("example"):
        parts += ["", "**Smallest fix, for example:**", "```", block["example"]["code"], "```",
                  block["example"]["comment"]]
    parts += ["", f"_{block['severity_reason']}_"]
    return "\n".join(parts)
