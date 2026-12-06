from pathlib import Path

ALIASES = {"c++": "cpp", "cxx": "cpp", "cc": "cpp", "py": "python", "cp": "cpp",
           "js": "javascript", "jsx": "javascript", "mjs": "javascript", "node": "javascript",
           "ecmascript": "javascript"}
EXTENSIONS = {".py": "python", ".java": "java", ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp",
              ".h": "cpp", ".hpp": "cpp", ".js": "javascript", ".mjs": "javascript",
              ".cjs": "javascript", ".jsx": "javascript"}
SUPPORTED = ("python", "java", "cpp", "javascript")


def normalize_language(value: str | None) -> str:
    value = (value or "auto").lower().strip()
    return ALIASES.get(value, value)


def detect_language(source: str, requested: str = "auto", filename: str | None = None) -> str:
    requested = normalize_language(requested)
    if requested in set(SUPPORTED):
        return requested
    if filename and Path(filename).suffix.lower() in EXTENSIONS:
        return EXTENSIONS[Path(filename).suffix.lower()]
    head = source[:8000]
    # JavaScript before Java: `class X {` and `const` appear in both, but `=>`, `function`,
    # `const`/`let` and `require(` are unambiguous JavaScript signals.
    if ("require(" in head or "function " in head or "=>" in head or "const " in head
            or "let " in head or "console.log" in head or "document." in head) \
            and "public class" not in head and "#include" not in head:
        return "javascript"
    if "#include" in head or "std::" in head or "using namespace std" in head:
        return "cpp"
    if "public class" in head or "System.out." in head or "public static void main" in head:
        return "java"
    if "def " in head or "import " in head or "print(" in head:
        return "python"
    return "python"
