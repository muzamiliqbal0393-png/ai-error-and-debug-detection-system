"""A small, hand-labelled, multi-language probe set for judging a classifier.

The smoke test in `ml/training/smoke_inference.py` asks "does this checkpoint run at all"
- five snippets, one per class. That is the right question for a load test and the wrong
question for a quality claim, because those five snippets are also the ones the previous
round tuned against.

This file is different: 45 snippets, each written for this evaluation, each with a label
justified by something checkable rather than by opinion:

* `syntax`  - a compiler or parser really rejects it
* `runtime` - executing it really raises
* `security`- a known unsafe API or a missing bound is present
* `logic`   - it parses, runs, and returns the wrong answer for a stated input
* `no_error`- it parses, runs, and is correct for the cases a reviewer would try

Every entry carries `justification`, so a reader can audit the label instead of trusting it.
`verify_probe_set.py` re-checks the mechanical labels with the real toolchain.

IMPORTANT: these snippets are deliberately *not* in corpus v5. If a probe is ever found in
a training split, the evaluation is void - `verify_probe_set.py` checks that too.
"""

from __future__ import annotations

PROBES: list[dict] = [
    # ---------------------------------------------------------------- python: no_error
    {"id": "py-ok-1", "language": "python", "error_type": "no_error",
     "code": "def clamp(value, low, high):\n    if value < low:\n        return low\n    if value > high:\n        return high\n    return value\n",
     "justification": "parses; clamp(5,1,3)==3, clamp(0,1,3)==1"},
    {"id": "py-ok-2", "language": "python", "error_type": "no_error",
     "code": "def unique_sorted(items):\n    return sorted(set(items))\n",
     "justification": "parses; unique_sorted([3,1,3])==[1,3]"},
    {"id": "py-ok-3", "language": "python", "error_type": "no_error",
     "code": "def word_count(text):\n    counts = {}\n    for word in text.split():\n        counts[word] = counts.get(word, 0) + 1\n    return counts\n",
     "justification": "parses; word_count('a b a')=={'a':2,'b':1}"},
    {"id": "py-ok-4", "language": "python", "error_type": "no_error",
     "code": "class Stack:\n    def __init__(self):\n        self._items = []\n\n    def push(self, item):\n        self._items.append(item)\n\n    def pop(self):\n        if not self._items:\n            raise IndexError('empty stack')\n        return self._items.pop()\n",
     "justification": "parses; pop on empty raises IndexError deliberately"},
    {"id": "py-ok-5", "language": "python", "error_type": "no_error",
     "code": "def safe_divide(a, b):\n    if b == 0:\n        return None\n    return a / b\n",
     "justification": "parses; safe_divide(1,0) is None, safe_divide(6,2)==3.0"},
    {"id": "py-ok-6", "language": "python", "error_type": "no_error",
     "code": "def flatten(matrix):\n    return [item for row in matrix for item in row]\n",
     "justification": "parses; flatten([[1,2],[3]])==[1,2,3]"},
    {"id": "py-ok-7", "language": "python", "error_type": "no_error",
     "code": "def parse_port(text):\n    try:\n        port = int(text)\n    except ValueError:\n        return 8080\n    if not 0 < port < 65536:\n        return 8080\n    return port\n",
     "justification": "parses; invalid input falls back instead of raising"},

    # ------------------------------------------------------------------- python: syntax
    {"id": "py-syn-1", "language": "python", "error_type": "syntax",
     "code": "def report(title):\n    print(title)\n  print('done')\n",
     "justification": "second call is over-indented relative to the first: IndentationError"},
    {"id": "py-syn-2", "language": "python", "error_type": "syntax",
     "code": "def total(items):\n    return sum(items\n", "justification": "unclosed paren: SyntaxError"},
    {"id": "py-syn-3", "language": "python", "error_type": "syntax",
     "code": "class Point:\n    def __init__(self, x, y):\n        self.x = x\n        self.y = y\n\n    def norm(self):\n        return (self.x ** 2 + self.y ** 2) ** 0.5\n     return 0\n",
     "justification": "inconsistent indent before return: IndentationError"},
    {"id": "py-syn-4", "language": "python", "error_type": "syntax",
     "code": "def check(flag):\n    if flag = True:\n        return 1\n    return 0\n", "justification": "assignment inside if: SyntaxError"},
    {"id": "py-syn-5", "language": "python", "error_type": "syntax",
     "code": "values = [1, 2, 3\nfor v in values:\n    print(v)\n", "justification": "unclosed list: SyntaxError"},

    # ------------------------------------------------------------------ python: runtime
    {"id": "py-rt-1", "language": "python", "error_type": "runtime",
     "code": "def average(nums):\n    return sum(nums) / len(nums)\n\nprint(average([]))\n", "justification": "executes and raises ZeroDivisionError on empty input"},
    {"id": "py-rt-2", "language": "python", "error_type": "runtime",
     "code": "def first_item(seq):\n    return seq[0]\n\nprint(first_item([]))\n", "justification": "executes and raises IndexError"},
    {"id": "py-rt-3", "language": "python", "error_type": "runtime",
     "code": "def read_key(config, key):\n    return config[key]\n\nprint(read_key({}, 'debug'))\n", "justification": "executes and raises KeyError"},
    {"id": "py-rt-4", "language": "python", "error_type": "runtime",
     "code": "def to_number(text):\n    return int(text)\n\nprint(to_number('ten'))\n", "justification": "executes and raises ValueError"},
    {"id": "py-rt-5", "language": "python", "error_type": "runtime",
     "code": "def join_name(person):\n    return person['name'].upper()\n\nprint(join_name(None))\n", "justification": "executes and raises TypeError"},

    # ----------------------------------------------------------------- python: logic
    {"id": "py-log-1", "language": "python", "error_type": "logic",
     "code": "def rectangle_area(width, height):\n    return width + height\n\nprint(rectangle_area(3, 4))\n",
     "justification": "returns 7 for 3x4; the area is 12"},
    {"id": "py-log-2", "language": "python", "error_type": "logic",
     "code": "def is_even(n):\n    return n % 2 == 1\n\nprint(is_even(4))\n", "justification": "returns False for 4; must be True"},
    {"id": "py-log-3", "language": "python", "error_type": "logic",
     "code": "def maximum(items):\n    best = items[0]\n    for item in items:\n        if item > best:\n            best = items[0]\n    return best\n\nprint(maximum([1, 9, 3]))\n",
     "justification": "returns 1 instead of 9: best is never assigned item"},
    {"id": "py-log-4", "language": "python", "error_type": "logic",
     "code": "def count_down(n):\n    while n > 0:\n        print(n)\n    return n\n\ncount_down(3)\n",
     "justification": "n is never decremented: infinite loop, never returns"},
    {"id": "py-log-5", "language": "python", "error_type": "logic",
     "code": "def celsius_to_fahrenheit(c):\n    return c * 9 / 5\n\nprint(celsius_to_fahrenheit(100))\n",
     "justification": "returns 180 for 100C; the answer is 212 (missing +32)"},

    # -------------------------------------------------------------- python: security
    {"id": "py-sec-1", "language": "python", "error_type": "security",
     "code": "import pickle\n\ndef load_session(blob):\n    return pickle.loads(blob)\n", "justification": "pickle.loads on untrusted input executes arbitrary code"},
    {"id": "py-sec-2", "language": "python", "error_type": "security",
     "code": "def run_query(db, user_id):\n    return db.execute('SELECT * FROM users WHERE id = ' + user_id)\n",
     "justification": "string-concatenated SQL: injection"},
    {"id": "py-sec-3", "language": "python", "error_type": "security",
     "code": "import subprocess\n\ndef ping(host):\n    subprocess.call('ping -c 1 ' + host, shell=True)\n",
     "justification": "shell=True with untrusted input: command injection"},
    {"id": "py-sec-4", "language": "python", "error_type": "security",
     "code": "import hashlib\n\ndef store_password(password):\n    return hashlib.md5(password.encode()).hexdigest()\n",
     "justification": "unsalted MD5 for password storage"},
    {"id": "py-sec-5", "language": "python", "error_type": "security",
     "code": "def read_file(path):\n    with open('/var/app/' + path) as handle:\n        return handle.read()\n",
     "justification": "path is joined without normalisation: directory traversal"},

    # ----------------------------------------------------------------- java: no_error
    {"id": "jv-ok-1", "language": "java", "error_type": "no_error",
     "code": "public class MathUtil {\n  public static int max(int a, int b) {\n    return a > b ? a : b;\n  }\n}\n",
     "justification": "compiles; max(2,5)==5"},
    {"id": "jv-ok-2", "language": "java", "error_type": "no_error",
     "code": "import java.util.Objects;\n\npublic class Names {\n  public static boolean same(String a, String b) {\n    return Objects.equals(a, b);\n  }\n}\n",
     "justification": "compiles; null-safe comparison"},
    {"id": "jv-ok-3", "language": "java", "error_type": "no_error",
     "code": "import java.util.List;\n\npublic class Sums {\n  public static int total(List<Integer> values) {\n    int sum = 0;\n    for (Integer value : values) {\n      sum += value;\n    }\n    return sum;\n  }\n}\n",
     "justification": "compiles; sums a list"},
    {"id": "jv-ok-4", "language": "java", "error_type": "no_error",
     "code": "public class Squares {\n  public static int square(int x) {\n    return x * x;\n  }\n\n  public static boolean isPerfectSquare(int n) {\n    int root = (int) Math.sqrt(n);\n    return root * root == n;\n  }\n}\n",
     "justification": "compiles; correct for the usual inputs"},

    # -------------------------------------------------------------------- java: syntax
    {"id": "jv-syn-1", "language": "java", "error_type": "syntax",
     "code": "public class Broken {\n  public int add(int a, int b) {\n    return a + b\n  }\n}\n", "justification": "missing semicolon: javac rejects"},
    {"id": "jv-syn-2", "language": "java", "error_type": "syntax",
     "code": "public class Broken {\n  public void run( {\n  }\n}\n", "justification": "malformed parameter list: javac rejects"},
    {"id": "jv-syn-3", "language": "java", "error_type": "syntax",
     "code": "public class Broken {\n  public int size() {\n    return 1;\n}\n", "justification": "unclosed class body: javac rejects"},

    # ------------------------------------------------------------------- java: runtime
    {"id": "jv-rt-1", "language": "java", "error_type": "runtime",
     "code": "public class Crash {\n  public static int head(int[] values) {\n    return values[0];\n  }\n\n  public static void main(String[] args) {\n    System.out.println(head(new int[] {}));\n  }\n}\n", "justification": "executes and throws ArrayIndexOutOfBoundsException"},
    {"id": "jv-rt-2", "language": "java", "error_type": "runtime",
     "code": "public class Crash {\n  public static int divide(int a, int b) {\n    return a / b;\n  }\n\n  public static void main(String[] args) {\n    System.out.println(divide(5, 0));\n  }\n}\n", "justification": "executes and throws ArithmeticException"},
    {"id": "jv-rt-3", "language": "java", "error_type": "runtime",
     "code": "public class Crash {\n  public static int length(String text) {\n    return text.length();\n  }\n\n  public static void main(String[] args) {\n    System.out.println(length(null));\n  }\n}\n", "justification": "executes and throws NullPointerException"},

    # --------------------------------------------------------------------- java: logic
    {"id": "jv-log-1", "language": "java", "error_type": "logic",
     "code": "public class Area {\n  public static int rectangle(int w, int h) {\n    return w + h;\n  }\n}\n", "justification": "compiles; returns 7 for 3x4 instead of 12"},
    {"id": "jv-log-2", "language": "java", "error_type": "logic",
     "code": "public class Bounds {\n  public static int find(int[] values, int want) {\n    for (int i = 0; i <= values.length; i++) {\n      if (values[i] == want) {\n        return i;\n      }\n    }\n    return -1;\n  }\n}\n", "justification": "compiles; i <= length reads one past the array"},
    {"id": "jv-log-3", "language": "java", "error_type": "logic",
     "code": "public class Temp {\n  public static double toFahrenheit(double c) {\n    return c * 9 / 5;\n  }\n}\n", "justification": "compiles; 100C gives 180, not 212"},

    # ------------------------------------------------------------------ java: security
    {"id": "jv-sec-1", "language": "java", "error_type": "security",
     "code": "import java.sql.Connection;\nimport java.sql.Statement;\n\npublic class Query {\n  public void run(Connection connection, String user) throws Exception {\n    Statement statement = connection.createStatement();\n    statement.execute(\"SELECT * FROM users WHERE name = '\" + user + \"'\");\n  }\n}\n", "justification": "compiles; SQL built by concatenation"},
    {"id": "jv-sec-2", "language": "java", "error_type": "security",
     "code": "import java.security.MessageDigest;\n\npublic class Hash {\n  public byte[] digest(String password) throws Exception {\n    return MessageDigest.getInstance(\"MD5\").digest(password.getBytes());\n  }\n}\n", "justification": "compiles; MD5 without a salt for passwords"},
    {"id": "jv-sec-3", "language": "java", "error_type": "security",
     "code": "public class Compare {\n  public static boolean same(String a, String b) {\n    return a == b;\n  }\n}\n", "justification": "compiles; reference comparison instead of value comparison"},

    # ------------------------------------------------------------------- cpp: no_error
    {"id": "cc-ok-1", "language": "cpp", "error_type": "no_error",
     "code": "#include <algorithm>\n\nint larger(int a, int b) {\n    return std::max(a, b);\n}\n", "justification": "compiles; std::max"},
    {"id": "cc-ok-2", "language": "cpp", "error_type": "no_error",
     "code": "#include <vector>\n\nint sum(const std::vector<int> &values) {\n    int total = 0;\n    for (int value : values) {\n        total += value;\n    }\n    return total;\n}\n", "justification": "compiles; range-for over a const reference"},
    {"id": "cc-ok-3", "language": "cpp", "error_type": "no_error",
     "code": "#include <cstdio>\n\nvoid print_all(const int *values, int count) {\n    for (int i = 0; i < count; i++) {\n        printf(\"%d\\n\", values[i]);\n    }\n}\n", "justification": "compiles; bound is respected"},

    # --------------------------------------------------------------------- cpp: syntax
    {"id": "cc-syn-1", "language": "cpp", "error_type": "syntax",
     "code": "#include <cstdio>\n\nvoid emit(int value) {\n    printf(\"%d \\n\", value)\n}\n",
     "justification": "missing semicolon after printf: g++ rejects"},
    {"id": "cc-syn-2", "language": "cpp", "error_type": "syntax",
     "code": "#include <cstdio>\n\nint main() {\n    printf(\"hi\");\n    return 0;\n", "justification": "unclosed function body: g++ rejects"},

    # -------------------------------------------------------------------- cpp: runtime
    {"id": "cc-rt-1", "language": "cpp", "error_type": "runtime",
     "code": "#include <cstdio>\n\nint main() {\n    int *pointer = nullptr;\n    printf(\"%d\\n\", *pointer);\n    return 0;\n}\n", "justification": "built and run: terminates on SIGSEGV"},
    {"id": "cc-rt-2", "language": "cpp", "error_type": "runtime",
     "code": "#include <vector>\n#include <cstdio>\n\nint main() {\n    std::vector<int> values;\n    printf(\"%d\\n\", values.at(4));\n    return 0;\n}\n", "justification": "built and run: throws std::out_of_range, aborts"},

    # ---------------------------------------------------------------------- cpp: logic
    {"id": "cc-log-1", "language": "cpp", "error_type": "logic",
     "code": "int rectangle_area(int width, int height) {\n    return width + height;\n}\n", "justification": "returns 7 for 3x4 instead of 12"},
    {"id": "cc-log-2", "language": "cpp", "error_type": "logic",
     "code": "#include <cstring>\n\nbool same_text(const char *a, const char *b) {\n    return a == b;\n}\n", "justification": "compares pointers, not contents"},
    {"id": "cc-log-3", "language": "cpp", "error_type": "logic",
     "code": "int find_max(const int *values, int count) {\n    int best = values[0];\n    for (int i = 0; i < count; i++) {\n        if (values[i] > best) {\n            best = values[0];\n        }\n    }\n    return best;\n}\n", "justification": "best is never assigned values[i]: returns the first element"},

    # ------------------------------------------------------------------- cpp: security
    {"id": "cc-sec-1", "language": "cpp", "error_type": "security",
     "code": "#include <cstring>\n\nvoid copy_name(char *destination, const char *source) {\n    strcpy(destination, source);\n}\n", "justification": "compiles; unbounded strcpy"},
    {"id": "cc-sec-2", "language": "cpp", "error_type": "security",
     "code": "#include <cstdio>\n\nvoid log_line(const char *user_input) {\n    printf(user_input);\n}\n", "justification": "compiles; user input used as the format string"},
    {"id": "cc-sec-3", "language": "cpp", "error_type": "security",
     "code": "#include <cstdio>\n\nvoid read_name() {\n    char buffer[32];\n    scanf(\"%s\", buffer);\n}\n", "justification": "compiles; unbounded scanf into a fixed buffer"},
]


def by_language_and_class() -> dict:
    counts: dict[str, dict[str, int]] = {}
    for probe in PROBES:
        counts.setdefault(probe["language"], {}).setdefault(probe["error_type"], 0)
        counts[probe["language"]][probe["error_type"]] += 1
    return counts


if __name__ == "__main__":
    import json
    print(json.dumps({"total": len(PROBES), "by_language_and_class": by_language_and_class()}, indent=2))
