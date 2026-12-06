"""Audit fixtures — realistic buggy files I wrote myself, with the defects I planted.

Why this file exists: every finding the project reports so far was measured on corpora the project
built, or on one login script a user pasted. Both are narrow. This is a self-audit: files written the
way a student actually writes them, with a known list of planted defects, run through the real engine
so the misses are visible instead of hypothetical.

**Defects are located by anchor text, not by a hand-written line number.** The first version of this
file listed line numbers by hand and eleven of them were wrong, which made the first audit report
nonsense (it scored a fix as a miss because the finding landed on the right line but the anchor said
a different one). The line is now derived from the source at import time and the anchor must be
unique, so a fixture edit cannot silently move a defect.
"""
from __future__ import annotations


def _line_of(source: str, anchor: str) -> int:
    """1-based line number of `anchor`. Raises if absent or ambiguous — both are fixture bugs."""
    lines = source.splitlines()
    hits = [index for index, text in enumerate(lines, start=1) if anchor in text]
    if not hits:
        raise AssertionError(f"anchor not found in fixture: {anchor!r}")
    if len(hits) > 1:
        raise AssertionError(f"anchor {anchor!r} matches {len(hits)} lines ({hits}); make it unique")
    return hits[0]


FIXTURES: dict[str, str] = {}

FIXTURES["python_login.py"] = '''import sqlite3
import sys


def check_login(username, password):
    conn = sqlite3.connect("users.db")
    cursor = conn.cursor()
    query = "SELECT * FROM users WHERE username = '" + username + "' AND password = '" + password + "'"
    cursor.execute(query)
    user = cursor.fetchone()
    conn.close()
    return user is not None


def can_vote(age):
    if age > 18:
        return "Tum vote nahi de sakte"
    else:
        return "Tum vote de sakte ho"


ADMIN_PASSWORD = "supersecret123"


def average(values):
    total = 0
    for value in values:
        total += value
    return total / len(values)


def print_all(names):
    for index in range(len(names) + 1):
        print(names[index])


def read_age():
    text = input("Age: ")
    return int(text)


def run_expression(expression):
    return eval(expression)


def collect(item, bucket=[]):
    bucket.append(item)
    return bucket


def safe_read(path):
    try:
        return open(path).read()
    except:
        return ""


def same_user(a, b):
    return a is "admin" and b is "admin"


if __name__ == "__main__":
    print(check_login(sys.argv[1], sys.argv[2]))
'''

FIXTURES["python_order.py"] = '''import subprocess
import pickle


def status(code):
    return "ok"
    print("unreachable line")


def price_of(order):
    return order["items"]["price"]


def total_with_tax(price, tax):
    discount = None
    return price + tax + discount


def run_command(user_input):
    return subprocess.run(user_input, shell=True)


def load_session(blob):
    return pickle.loads(blob)


def summarize(list):
    return len(list)


def last_item(items):
    return items[len(items)]
'''

FIXTURES["java_service.java"] = '''import java.sql.Statement;

public class UserService {

    public int nameLength(String name) {
        return name.length();
    }

    public int readScore(int[] scores) {
        return scores[scores.length];
    }

    public boolean isAdmin(String role) {
        String expected = "admin";
        if (role == expected) {
            return true;
        }
        return false;
    }

    public void printAll(int[] values) {
        for (int i = 0; i <= values.length; i++) {
            System.out.println(values[i]);
        }
    }

    public void find(String username, Statement statement) throws Exception {
        statement.executeQuery("SELECT * FROM users WHERE name = '" + username + "'");
    }

    public int divide(int a, int b) {
        return a / b;
    }

    public void check(int state) {
        if (state = 1) {
            System.out.println("one");
        }
    }

    private static final String API_KEY = "sk-live-abcdef123456";

    public String label(int count) {
        return count > 0 ? "none" : "some";
    }

    public int unwrap(Integer value) {
        return value;
    }
}
'''

FIXTURES["cpp_buffer.cpp"] = '''#include <cstdio>
#include <iostream>

int read_input() {
    char buffer[16];
    gets(buffer);
    return 0;
}

void write_past_end() {
    int values[3] = {1, 2, 3};
    values[3] = 99;
}

void use_after_free() {
    int* data = new int(5);
    delete data;
    *data = 10;
}

int deref_null() {
    int* pointer = nullptr;
    return *pointer;
}

int read_uninitialised() {
    int value;
    return value;
}

void check_assignment() {
    int state = 0;
    if (state = 1) {
        std::cout << "one" << std::endl;
    }
}

void leak() {
    int* buffer = new char[64];
    std::cout << "done" << std::endl;
}

void print_all(int values[3]) {
    for (int i = 0; i <= 3; i++) {
        std::cout << values[i] << std::endl;
    }
}
'''

FIXTURES["javascript_cart.js"] = '''function total(items) {
  let sum = 0
  for (let i = 0; i <= items.length; i++) {
    sum += items[i].price
  }
  return sum
}

function render(container, html) {
  container.innerHTML = html
}

function calculate(expression) {
  return eval(expression)
}

function checkTotal(value) {
  if (value == 0) {
    return 0
  }
  return value
}

const config = { apiKey: 'sk-live-abcdef123456' }

function loadSettings(raw) {
  const parsed = JSON.parse(raw)
  return parsed
}

function loopScope() {
  if (true) {
    var leaked = 1
  }
  return leaked
}

function storeSession(name) {
  document.cookie = 'user=' + name
}

function check(state) {
  if (state = 1) {
    return 'one'
  }
  return 'other'
}
'''

# name, expected category, anchor text (must be unique in the file), human description
_SPEC: dict[str, list[tuple[str, str, str]]] = {
    "python_login.py": [
        ("security", 'query = "SELECT * FROM users WHERE username', "SQL injection: string-built query"),
        ("logic", 'return "Tum vote nahi de sakte"', "inverted condition in the vote check"),
        ("security", 'ADMIN_PASSWORD = "supersecret123"', "hardcoded password"),
        ("runtime", "return total / len(values)", "division by zero on an empty list"),
        ("logic", "for index in range(len(names) + 1):", "off-by-one index in range()"),
        ("runtime", "return int(text)", "unguarded int() on user input"),
        ("security", "return eval(expression)", "eval() on user input"),
        ("logic", "def collect(item, bucket=[]):", "mutable default argument"),
        # `logic`, not `runtime`: a bare except does not crash, it hides the exception - including
        # KeyboardInterrupt and SystemExit - and makes real defects look like handled cases. The
        # first pass of this audit listed it as runtime and scored a correct finding as wrong.
        ("logic", "    except:", "bare except swallows everything"),
        ("logic", 'return a is "admin"', "`is` used to compare strings"),
    ],
    "python_order.py": [
        ("logic", 'print("unreachable line")', "unreachable statement after return"),
        ("runtime", 'return order["items"]["price"]', "KeyError: dict access without a guard"),
        ("runtime", "return price + tax + discount", "TypeError: None arithmetic"),
        ("security", "subprocess.run(user_input, shell=True)", "subprocess with shell=True"),
        ("security", "return pickle.loads(blob)", "pickle.loads on untrusted data"),
        ("logic", "def summarize(list):", "shadowed built-in"),
        ("runtime", "return items[len(items)]", "index equal to length"),
    ],
    "java_service.java": [
        ("runtime", "return name.length();", "NPE: method call on a null String"),
        ("runtime", "return scores[scores.length];", "array index == length"),
        ("logic", "if (role == expected) {", "String identity comparison with == "),
        ("logic", "for (int i = 0; i <= values.length; i++) {", "off-by-one loop bound"),
        ("security", 'statement.executeQuery("SELECT * FROM users', "SQL injection through concatenation"),
        ("runtime", "return a / b;", "integer division by zero"),
        ("logic", "if (state = 1) {", "assignment inside a condition (int, not boolean)"),
        ("security", 'private static final String API_KEY = "sk-live', "hardcoded credential"),
        ("logic", 'return count > 0 ? "none" : "some";', "inverted boolean return"),
        ("runtime", "public int unwrap(Integer value) {", "unboxing a null Integer"),
    ],
    "cpp_buffer.cpp": [
        ("security", "gets(buffer);", "gets() unbounded read"),
        ("runtime", "values[3] = 99;", "array write past the end"),
        ("runtime", "*data = 10;", "use after free"),
        ("runtime", "return *pointer;", "null pointer dereference"),
        ("runtime", "return value;", "uninitialised variable read"),
        ("logic", "if (state = 1) {", "assignment in condition"),
        ("runtime", "int* buffer = new char[64];", "memory leak (new without delete)"),
        ("logic", "for (int i = 0; i <= 3; i++) {", "off-by-one loop bound"),
    ],
    "javascript_cart.js": [
        ("runtime", "for (let i = 0; i <= items.length; i++) {", "off-by-one loop (`<=` length)"),
        ("security", "container.innerHTML = html", "innerHTML sink"),
        ("security", "return eval(expression)", "eval() on user input"),
        ("logic", "if (value == 0) {", "loose equality coerces '0' and false"),
        ("security", "const config = { apiKey:", "hardcoded API key"),
        ("runtime", "const parsed = JSON.parse(raw)", "unguarded JSON.parse"),
        ("logic", "var leaked = 1", "`var` leaking out of a block"),
        ("security", "document.cookie = 'user=' + name", "document.cookie assignment"),
        ("logic", "if (state = 1) {", "assignment inside an if condition"),
    ],
}



# ============================================================================== round 11 fixtures
# The first five files were narrow on purpose: one login, one cart, one service class. These seven
# add the shapes a student actually hits later - a Flask route, a file importer, a retry loop, a CSV
# report, a binary parser, a bank model, and a Tree-sitter-free JS module. Defects are again planted
# before anything runs; none of these lines was written to match an existing rule.

FIXTURES["python_flask_api.py"] = '''from flask import Flask, request, jsonify
import hashlib
import os

app = Flask(__name__)
app.config["SECRET_KEY"] = "dev-secret-key-1234"


@app.route("/user/<user_id>")
def get_user(user_id):
    conn = get_connection()
    row = conn.execute("SELECT * FROM users WHERE id = %s" % user_id).fetchone()
    return jsonify({"name": row[0], "email": row[1]})


@app.route("/upload", methods=["POST"])
def upload():
    data = request.files["file"]
    path = "/tmp/" + data.filename
    data.save(path)
    return "ok"


@app.route("/hash", methods=["POST"])
def make_hash(password):
    return hashlib.md5(password.encode()).hexdigest()


@app.route("/search")
def search():
    q = request.args.get("q")
    results = db.execute("SELECT * FROM items WHERE name LIKE '%" + q + "%'")
    return jsonify(list(results))


@app.route("/debug")
def debug():
    return str(os.environ)


@app.route("/divide")
def divide():
    a = request.args.get("a")
    b = request.args.get("b")
    return str(int(a) / int(b))
'''

FIXTURES["python_file_import.py"] = '''import csv
import os


def load_rows(path):
    handle = open(path)
    rows = handle.readlines()
    return rows


def import_contacts(path):
    with open(path) as handle:
        reader = csv.DictReader(handle)
        contacts = []
        for row in reader:
            contacts.append({
                "name": row["name"],
                "email": row["email"],
                "phone": row["phone"],
            })
    return contacts


def save_report(rows, out_path):
    handle = open(out_path, "w")
    for row in rows:
        handle.write(",".join(row))
    return True


def read_config(path="config.json"):
    import json
    with open("config.json") as handle:
        return json.loads(handle.read())


def delete_old_logs(folder):
    for name in os.listdir(folder):
        os.remove(os.path.join(folder, name))
'''

FIXTURES["python_retry_loop.py"] = '''import time
import logging

logger = logging.getLogger(__name__)


def fetch_with_retry(client, url, attempts=3):
    for attempt in range(attempts):
        try:
            return client.get(url)
        except Exception:
            pass
    return None


def wait_for_backoff(attempt):
    if attempt > 0:
        time.sleep(2 ** attempt)
    return attempt


def parse_ports(spec):
    ports = []
    for part in spec.split(","):
        ports.append(int(part))
    return ports


def first_port(spec):
    parts = spec.split(",")
    return parts[1]


def chunked(items, size):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def average_latency(samples):
    total = 0
    for sample in samples:
        total += sample
    return total / len(samples)
'''

FIXTURES["python_report.py"] = '''import sqlite3


def monthly_totals(conn, month):
    cursor = conn.cursor()
    cursor.execute("SELECT amount FROM payments WHERE month = '" + month + "'")
    return sum(row[0] for row in cursor.fetchall())


def format_currency(cents):
    return "$" + cents / 100


def top_customers(counts):
    ordered = sorted(counts.items(), key=lambda pair: pair[1])
    return ordered[:3]


def safe_ratio(part, whole):
    return part / whole


def lookup_rate(table, code):
    return table[code]


def summarize(rows):
    total = None
    for row in rows:
        total = total + row
    return total


def export(rows, out):
    handle = open(out, "w")
    for row in rows:
        handle.write(str(row) + "\\n")
'''

FIXTURES["java_bank_account.java"] = '''import java.util.HashMap;
import java.util.Map;

public class BankAccount {
    private final Map<String, Integer> balances = new HashMap<>();
    private static final String ADMIN_TOKEN = "admin-token-9f8e7d6c";

    public int balanceOf(String owner) {
        return balances.get(owner);
    }

    public void deposit(String owner, int amount) {
        balances.put(owner, balances.get(owner) + amount);
    }

    public int[] history(String owner) {
        int[] entries = {1, 2, 3};
        return entries;
    }

    public int last(String[] names) {
        return names[names.length];
    }

    public boolean isOverdrawn(String owner) {
        String value = "0";
        return value == balances.get(owner).toString();
    }

    public int average(int[] values) {
        int total = 0;
        for (int i = 0; i <= values.length; i++) {
            total += values[i];
        }
        return total / values.length;
    }

    public int parse(String text) {
        return Integer.parseInt(text);
    }
}
'''

FIXTURES["java_parser.java"] = '''public class CsvParser {

    public String[] splitLine(String line) {
        return line.split(",");
    }

    public String field(String line) {
        String[] parts = line.split(",");
        return parts[2];
    }

    public int countFields(String line) {
        String[] parts = line.split(",");
        int count = 0;
        for (int i = 0; i <= parts.length - 1; i++) {
            count++;
        }
        return count;
    }

    public String describe(long value) {
        return "value: " + value;
    }

    public double ratio(int a, int b) {
        return a / b;
    }

    public String label(int n) {
        if (n > 0) {
            return "negative";
        }
        return "positive";
    }
}
'''

FIXTURES["cpp_list.cpp"] = '''#include <cstring>
#include <iostream>

int copy_name(char* destination, const char* source) {
    return strcpy(destination, source);
}

void print_all(int* values, int count) {
    for (int i = 0; i <= count; i++) {
        std::cout << values[i] << std::endl;
    }
}

int compare_names(char* a, char* b) {
    if (a == b) {
        return 1;
    }
    return 0;
}

int read_count() {
    int count;
    return count;
}

void free_twice() {
    int* data = new int(7);
    delete data;
    delete (data);
}

int divide(int a, int b) {
    return a / b;
}

void copy_buffer(char* destination) {
    char buffer[16];
    strcpy(buffer, destination);
    std::cout << buffer << std::endl;
}
'''

_SPEC.update({
    "python_flask_api.py": [
        ("security", 'app.config["SECRET_KEY"] = "dev-secret-key-1234"', "hardcoded Flask secret key"),
        ("security", 'conn.execute("SELECT * FROM users WHERE id = %s" % user_id)',
         "SQL injection via %-formatting"),
        ("runtime", "return jsonify({\"name\": row[0]", "indexing a possibly-None row"),
        ("security", 'path = "/tmp/" + data.filename', "path traversal from uploaded filename"),
        ("security", "return hashlib.md5(password.encode())", "MD5 used for password hashing"),
        ("security", '''"SELECT * FROM items WHERE name LIKE '%" + q + "%'"''',
         "SQL injection through string concatenation"),
        ("security", "return str(os.environ)", "environment dumped to the response"),
        ("runtime", "return str(int(a) / int(b))", "division by an unvalidated request value"),
    ],
    "python_file_import.py": [
        ("runtime", "handle = open(path)", "file handle never closed"),
        ("runtime", 'row["phone"]', "KeyError on a CSV column that may be absent"),
        ("runtime", 'handle = open(out_path, "w")', "report handle never closed"),
        ("runtime", "return json.loads(handle.read())", "JSON parsed without a guard"),
        ("logic", 'def read_config(path="config.json"):', "ignored parameter in the signature"),
        ("security", "os.remove(os.path.join(folder, name))",
         "files deleted from a caller-supplied path"),
    ],
    "python_retry_loop.py": [
        ("logic", "except Exception:", "retry swallows every exception"),
        ("runtime", "ports.append(int(part))", "int() on an unvalidated CSV part"),
        ("runtime", "return parts[1]", "index beyond what split() guarantees"),
        ("runtime", "return total / len(samples)", "division by zero on an empty sample"),
    ],
    "python_report.py": [
        ("security", '''"SELECT amount FROM payments WHERE month = '" + month + "'"''',
         "SQL injection in the report query"),
        ("runtime", 'return "$" + cents / 100', "str + float raises TypeError"),
        ("runtime", "return part / whole", "division by a possibly-zero denominator"),
        ("runtime", "total = total + row", "arithmetic on a None accumulator"),
        ("runtime", 'handle = open(out, "w")', "export handle never closed"),
    ],
    "java_bank_account.java": [
        ("security", 'private static final String ADMIN_TOKEN = "admin-token-9f8e7d6c"',
         "hardcoded admin token"),
        ("runtime", "return balances.get(owner);", "unboxing a missing map value"),  # noqa: line shares the truncation heuristic
        ("runtime", "return names[names.length];", "array index equal to length"),
        ("logic", "return value == balances.get(owner).toString();",
         "String identity comparison with =="),
        ("logic", "for (int i = 0; i <= values.length; i++) {", "off-by-one loop bound"),
        ("runtime", "return Integer.parseInt(text);", "NumberFormatException on bad input"),
    ],
    "java_parser.java": [
        ("runtime", "return parts[2];", "split() result indexed without a length check"),
        ("runtime", "return a / b;", "integer division by a possibly-zero argument"),
    ],
    "cpp_list.cpp": [
        ("security", "return strcpy(destination, source);", "unbounded strcpy"),
        ("runtime", "for (int i = 0; i <= count; i++) {", "off-by-one past the array"),
        ("logic", "if (a == b) {", "char* compared by pointer, not contents"),
        ("runtime", "int count;", "uninitialised variable read"),
        ("runtime", "    delete data;", "double free"),
        ("runtime", "return a / b;", "division by a possibly-zero argument"),
        ("security", "strcpy(buffer, destination);", "unbounded copy into a fixed buffer"),
    ],
})

# Rebuild PLANTED so it covers every fixture, and fail loudly on a missing or duplicated spec.
_missing = set(FIXTURES) - set(_SPEC)
assert not _missing, f"fixtures with no planted-defect spec: {sorted(_missing)}"

PLANTED: dict[str, list[dict]] = {
    name: [{"line": _line_of(FIXTURES[name], anchor), "category": category,
            "name": description, "anchor": anchor}
           for category, anchor, description in defects]
    for name, defects in _SPEC.items()
}
