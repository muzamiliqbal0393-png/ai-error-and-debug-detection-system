#!/usr/bin/env python3
"""Train a fast, 3-language (Python, Java, C++) security vs clean classifier.

Uses pure scikit-learn FeatureUnion (word + char_wb + syntax-punctuation n-grams) +
LogisticRegression so the saved .pkl needs no custom class imports at inference time.
Strictly excludes `ml/evaluation/probe_set.py` and `tests/audit_fixtures.py` so unseen
benchmarks remain 100% independent.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pickle
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ml" / "evaluation"))

MODEL_VERSION = "1.1"


def _normalise(code: str) -> str:
    text = re.sub(r"//[^\n]*|#(?!!)[^\n]*|/\*.*?\*/", "", code or "", flags=re.S)
    return re.sub(r"\s+", " ", text).strip().lower()


def _fingerprint(code: str) -> str:
    return hashlib.sha256(_normalise(code).encode("utf-8")).hexdigest()


def _excluded_fingerprints() -> set[str]:
    excluded: set[str] = set()
    try:
        from probe_set import PROBES
        for row in PROBES:
            excluded.add(_fingerprint(row["code"]))
    except Exception:
        pass
    try:
        sys.path.insert(0, str(ROOT / "tests"))
        from audit_fixtures import FIXTURES
        for text in FIXTURES.values():
            excluded.add(_fingerprint(text))
    except Exception:
        pass
    return excluded


def _load_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# Diverse, realistic security-vs-safe twin pairs across Python, Java, and C++.
# Every snippet is strictly distinct from probe_set.py and tests/audit_fixtures.py.
_CURATED_SECURITY_PAIRS: list[tuple[str, str, str, str]] = [
    # ---- PYTHON ----
    ("python", "security", "py-sqli-1",
     "def fetch_account(conn, email):\n    sql = f\"SELECT id, role FROM accounts WHERE email = '{email}'\"\n    return conn.execute(sql).fetchall()\n"),
    ("python", "no_error", "py-sqli-1-safe",
     "def fetch_account(conn, email):\n    sql = 'SELECT id, role FROM accounts WHERE email = ?'\n    return conn.execute(sql, (email,)).fetchall()\n"),
    ("python", "security", "py-sqli-2",
     "def search_orders(cursor, status):\n    query = 'SELECT * FROM orders WHERE status = \"%s\"' % status\n    cursor.execute(query)\n    return cursor.fetchall()\n"),
    ("python", "no_error", "py-sqli-2-safe",
     "def search_orders(cursor, status):\n    cursor.execute('SELECT * FROM orders WHERE status = %s', (status,))\n    return cursor.fetchall()\n"),
    ("python", "security", "py-sqli-3",
     "def delete_item(db, item_id):\n    return db.execute(\"DELETE FROM items WHERE id = \" + item_id)\n"),
    ("python", "no_error", "py-sqli-3-safe",
     "def delete_item(db, item_id):\n    return db.execute('DELETE FROM items WHERE id = ?', (int(item_id),))\n"),
    ("python", "security", "py-cmd-1",
     "import subprocess\ndef list_folder(folder):\n    return subprocess.check_output('ls -la ' + folder, shell=True, text=True)\n"),
    ("python", "no_error", "py-cmd-1-safe",
     "import subprocess\ndef list_folder(folder):\n    return subprocess.check_output(['ls', '-la', folder], shell=False, text=True)\n"),
    ("python", "security", "py-cmd-2",
     "import subprocess\ndef run_task(arg):\n    return subprocess.run(f'echo {arg}', shell=True)\n"),
    ("python", "no_error", "py-cmd-2-safe",
     "import subprocess\ndef run_task(arg):\n    return subprocess.run(['echo', arg], shell=False)\n"),
    ("python", "security", "py-cmd-3",
     "import os\ndef compress_log(name):\n    os.system('gzip /var/log/' + name)\n"),
    ("python", "no_error", "py-cmd-3-safe",
     "import subprocess\nfrom pathlib import Path\ndef compress_log(name):\n    safe = Path(name).name\n    subprocess.run(['gzip', str(Path('/var/log') / safe)], check=True)\n"),
    ("python", "security", "py-deser-1",
     "import pickle\ndef restore_state(raw_bytes):\n    return pickle.loads(raw_bytes)\n"),
    ("python", "no_error", "py-deser-1-safe",
     "import json\ndef restore_state(raw_bytes):\n    return json.loads(raw_bytes.decode('utf-8'))\n"),
    ("python", "security", "py-yaml-1",
     "import yaml\ndef parse_manifest(payload):\n    return yaml.load(payload, Loader=yaml.Loader)\n"),
    ("python", "no_error", "py-yaml-1-safe",
     "import yaml\ndef parse_manifest(payload):\n    return yaml.safe_load(payload)\n"),
    ("python", "security", "py-eval-1",
     "def evaluate_filter(expr):\n    return eval(expr)\n"),
    ("python", "no_error", "py-eval-1-safe",
     "import ast\ndef evaluate_filter(expr):\n    return ast.literal_eval(expr)\n"),
    ("python", "security", "py-exec-1",
     "def run_template(snippet, env):\n    exec(snippet, env)\n"),
    ("python", "no_error", "py-exec-1-safe",
     "def render_greeting(name):\n    return f'Hello, {name}'\n"),
    ("python", "security", "py-hash-1",
     "import hashlib\ndef hash_secret(secret):\n    return hashlib.md5(secret.encode('utf-8')).hexdigest()\n"),
    ("python", "no_error", "py-hash-1-safe",
     "import hashlib, os\ndef hash_secret(secret):\n    salt = os.urandom(16)\n    return hashlib.pbkdf2_hmac('sha256', secret.encode('utf-8'), salt, 310000).hex()\n"),
    ("python", "security", "py-hash-2",
     "import hashlib\ndef digest_pw(pw):\n    return hashlib.sha1(pw.encode()).hexdigest()\n"),
    ("python", "no_error", "py-hash-2-safe",
     "import hashlib\ndef digest_data(data):\n    return hashlib.sha256(data.encode()).hexdigest()\n"),
    ("python", "security", "py-secret-1",
     "SERVICE_API_KEY = 'sk_live_984237498237498237'\ndef connect():\n    return SERVICE_API_KEY\n"),
    ("python", "no_error", "py-secret-1-safe",
     "import os\ndef connect():\n    return os.environ['SERVICE_API_KEY']\n"),
    ("python", "security", "py-path-1",
     "def load_upload(filename):\n    with open('/srv/uploads/' + filename, 'rb') as f:\n        return f.read()\n"),
    ("python", "no_error", "py-path-1-safe",
     "from pathlib import Path\ndef load_upload(filename):\n    base = Path('/srv/uploads').resolve()\n    target = (base / Path(filename).name).resolve()\n    if base not in target.parents:\n        raise ValueError('invalid path')\n    return target.read_bytes()\n"),
    ("python", "security", "py-path-2",
     "def read_template(user_file):\n    with open('/opt/templates/' + user_file) as fp:\n        return fp.read()\n"),
    ("python", "no_error", "py-path-2-safe",
     "from pathlib import Path\ndef read_template(user_file):\n    safe_name = Path(user_file).name\n    return (Path('/opt/templates') / safe_name).read_text(encoding='utf-8')\n"),
    ("python", "security", "py-xml-1",
     "import xml.etree.ElementTree as ET\ndef parse_invoice(xml_path):\n    return ET.parse(xml_path).getroot()\n"),
    ("python", "no_error", "py-xml-1-safe",
     "import defusedxml.ElementTree as ET\ndef parse_invoice(xml_path):\n    return ET.parse(xml_path).getroot()\n"),
    ("python", "security", "py-ssl-1",
     "import requests\ndef fetch_feed(url):\n    return requests.get(url, verify=False, timeout=5).text\n"),
    ("python", "no_error", "py-ssl-1-safe",
     "import requests\ndef fetch_feed(url):\n    return requests.get(url, verify=True, timeout=5).text\n"),

    # ---- JAVA ----
    ("java", "security", "jv-sqli-1",
     "import java.sql.*;\npublic class Repo {\n  public ResultSet findUser(Statement st, String id) throws SQLException {\n    return st.executeQuery(\"SELECT * FROM accounts WHERE id = '\" + id + \"'\");\n  }\n}\n"),
    ("java", "no_error", "jv-sqli-1-safe",
     "import java.sql.*;\npublic class Repo {\n  public ResultSet findUser(Connection conn, String id) throws SQLException {\n    PreparedStatement ps = conn.prepareStatement(\"SELECT * FROM accounts WHERE id = ?\");\n    ps.setString(1, id);\n    return ps.executeQuery();\n  }\n}\n"),
    ("java", "security", "jv-sqli-2",
     "import java.sql.*;\npublic class OrderDao {\n  public void remove(Statement stmt, String orderId) throws Exception {\n    stmt.executeUpdate(\"DELETE FROM orders WHERE id = '\" + orderId + \"'\");\n  }\n}\n"),
    ("java", "no_error", "jv-sqli-2-safe",
     "import java.sql.*;\npublic class OrderDao {\n  public void remove(Connection conn, String orderId) throws Exception {\n    PreparedStatement ps = conn.prepareStatement(\"DELETE FROM orders WHERE id = ?\");\n    ps.setString(1, orderId);\n    ps.executeUpdate();\n  }\n}\n"),
    ("java", "security", "jv-cmd-1",
     "public class Runner {\n  public Process execTool(String arg) throws Exception {\n    return Runtime.getRuntime().exec(\"convert \" + arg);\n  }\n}\n"),
    ("java", "no_error", "jv-cmd-1-safe",
     "import java.util.List;\npublic class Runner {\n  public Process execTool(String arg) throws Exception {\n    return new ProcessBuilder(List.of(\"/usr/bin/convert\", arg)).start();\n  }\n}\n"),
    ("java", "security", "jv-deser-1",
     "import java.io.*;\npublic class Loader {\n  public Object load(InputStream stream) throws Exception {\n    try (ObjectInputStream ois = new ObjectInputStream(stream)) {\n      return ois.readObject();\n    }\n  }\n}\n"),
    ("java", "no_error", "jv-deser-1-safe",
     "import java.io.*;\npublic class Loader {\n  public Object load(InputStream stream) throws Exception {\n    try (ObjectInputStream ois = new ObjectInputStream(stream)) {\n      ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter(\"com.example.*;!*\"));\n      return ois.readObject();\n    }\n  }\n}\n"),
    ("java", "security", "jv-xxe-1",
     "import javax.xml.parsers.*;\nimport java.io.*;\npublic class XmlUtil {\n  public void parse(InputStream in) throws Exception {\n    DocumentBuilderFactory dbf = DocumentBuilderFactory.newInstance();\n    dbf.newDocumentBuilder().parse(in);\n  }\n}\n"),
    ("java", "no_error", "jv-xxe-1-safe",
     "import javax.xml.parsers.*;\nimport java.io.*;\npublic class XmlUtil {\n  public void parse(InputStream in) throws Exception {\n    DocumentBuilderFactory dbf = DocumentBuilderFactory.newInstance();\n    dbf.setFeature(\"http://apache.org/xml/features/disallow-doctype-decl\", true);\n    dbf.newDocumentBuilder().parse(in);\n  }\n}\n"),
    ("java", "security", "jv-cipher-1",
     "import javax.crypto.Cipher;\npublic class Crypto {\n  public Cipher getCipher() throws Exception {\n    return Cipher.getInstance(\"AES/ECB/PKCS5Padding\");\n  }\n}\n"),
    ("java", "no_error", "jv-cipher-1-safe",
     "import javax.crypto.Cipher;\npublic class Crypto {\n  public Cipher getCipher() throws Exception {\n    return Cipher.getInstance(\"AES/GCM/NoPadding\");\n  }\n}\n"),
    ("java", "security", "jv-secret-1",
     "public class AuthCfg {\n  private static final String ADMIN_PASSWORD = \"SuperSecretPass123\";\n  public String getPass() { return ADMIN_PASSWORD; }\n}\n"),
    ("java", "no_error", "jv-secret-1-safe",
     "public class AuthCfg {\n  public String getPass() { return System.getenv(\"ADMIN_PASSWORD\"); }\n}\n"),
    ("java", "security", "jv-hash-1",
     "import java.security.MessageDigest;\npublic class PassHash {\n  public byte[] hash(String raw) throws Exception {\n    return MessageDigest.getInstance(\"MD5\").digest(raw.getBytes());\n  }\n}\n"),
    ("java", "no_error", "jv-hash-1-safe",
     "import java.security.MessageDigest;\npublic class PassHash {\n  public byte[] hash(String raw) throws Exception {\n    return MessageDigest.getInstance(\"SHA-256\").digest(raw.getBytes());\n  }\n}\n"),
    ("java", "security", "jv-hash-2",
     "import java.security.MessageDigest;\npublic class TokenDigest {\n  public byte[] compute(String token) throws Exception {\n    return MessageDigest.getInstance(\"SHA-1\").digest(token.getBytes());\n  }\n}\n"),
    ("java", "no_error", "jv-hash-2-safe",
     "import java.security.MessageDigest;\npublic class TokenDigest {\n  public byte[] compute(String token) throws Exception {\n    return MessageDigest.getInstance(\"SHA-256\").digest(token.getBytes());\n  }\n}\n"),
    ("java", "security", "jv-eq-1",
     "public class AuthCheck {\n  public static boolean checkToken(String given, String expected) {\n    return given == expected;\n  }\n}\n"),
    ("java", "no_error", "jv-eq-1-safe",
     "import java.security.MessageDigest;\npublic class AuthCheck {\n  public static boolean checkToken(String given, String expected) {\n    if (given == null || expected == null) return false;\n    return MessageDigest.isEqual(given.getBytes(), expected.getBytes());\n  }\n}\n"),
    ("java", "security", "jv-path-1",
     "import java.io.File;\npublic class FilesApi {\n  public File openUpload(String name) {\n    return new File(\"/var/data/\" + name);\n  }\n}\n"),
    ("java", "no_error", "jv-path-1-safe",
     "import java.nio.file.*;\npublic class FilesApi {\n  public Path openUpload(String name) {\n    Path base = Paths.get(\"/var/data\").normalize();\n    Path target = base.resolve(name).normalize();\n    if (!target.startsWith(base)) throw new IllegalArgumentException(\"invalid path\");\n    return target;\n  }\n}\n"),

    # ---- CPP ----
    ("cpp", "security", "cc-gets-1",
     "#include <cstdio>\nvoid read_line() {\n    char buf[64];\n    gets(buf);\n}\n"),
    ("cpp", "no_error", "cc-gets-1-safe",
     "#include <cstdio>\nvoid read_line() {\n    char buf[64];\n    if (fgets(buf, sizeof(buf), stdin)) {\n        buf[63] = '\\0';\n    }\n}\n"),
    ("cpp", "security", "cc-strcpy-1",
     "#include <cstring>\nvoid save_user(char* out, const char* input) {\n    strcpy(out, input);\n}\n"),
    ("cpp", "no_error", "cc-strcpy-1-safe",
     "#include <string>\nstd::string save_user(const std::string& input) {\n    return input;\n}\n"),
    ("cpp", "security", "cc-memcpy-1",
     "#include <cstring>\nvoid store_packet(const char* payload, int len) {\n    char buf[32];\n    memcpy(buf, payload, len);\n}\n"),
    ("cpp", "no_error", "cc-memcpy-1-safe",
     "#include <algorithm>\n#include <cstring>\nvoid store_packet(const char* payload, size_t len) {\n    char buf[32];\n    memcpy(buf, payload, std::min(len, sizeof(buf)));\n}\n"),
    ("cpp", "security", "cc-fmt-1",
     "#include <cstdio>\nvoid emit_alert(const char* msg) {\n    printf(msg);\n}\n"),
    ("cpp", "no_error", "cc-fmt-1-safe",
     "#include <cstdio>\nvoid emit_alert(const char* msg) {\n    printf(\"%s\", msg);\n}\n"),
    ("cpp", "security", "cc-scanf-1",
     "#include <cstdio>\nvoid ask_user() {\n    char username[24];\n    scanf(\"%s\", username);\n}\n"),
    ("cpp", "no_error", "cc-scanf-1-safe",
     "#include <cstdio>\nvoid ask_user() {\n    char username[24];\n    scanf(\"%23s\", username);\n}\n"),
    ("cpp", "security", "cc-sprintf-1",
     "#include <cstdio>\nvoid build_msg(char* dst, const char* user) {\n    sprintf(dst, \"Hello %s\", user);\n}\n"),
    ("cpp", "no_error", "cc-sprintf-1-safe",
     "#include <cstdio>\nvoid build_msg(char* dst, size_t cap, const char* user) {\n    std::snprintf(dst, cap, \"Hello %s\", user);\n}\n"),
    ("cpp", "security", "cc-system-1",
     "#include <cstdlib>\nvoid run_cmd(const char* host) {\n    std::system(host);\n}\n"),
    ("cpp", "no_error", "cc-system-1-safe",
     "#include <string>\nbool is_valid_host(const std::string& host) {\n    return !host.empty() && host.find(';') == std::string::npos;\n}\n"),
    ("cpp", "security", "cc-popen-1",
     "#include <cstdio>\nFILE* open_pipe(const char* arg) {\n    return popen(arg, \"r\");\n}\n"),
    ("cpp", "no_error", "cc-popen-1-safe",
     "#include <fstream>\n#include <string>\nstd::ifstream open_log(const std::string& path) {\n    return std::ifstream(path);\n}\n"),
    ("cpp", "security", "cc-secret-1",
     "#include <string>\nconst char* DB_PASSWORD = \"ProdSecretPassword99!\";\n"),
    ("cpp", "no_error", "cc-secret-1-safe",
     "#include <cstdlib>\nconst char* get_db_password() { return std::getenv(\"DB_PASSWORD\"); }\n"),
    ("cpp", "security", "cc-strcat-1",
     "#include <cstring>\nvoid append_tag(char* out, const char* tag) {\n    strcat(out, tag);\n}\n"),
    ("cpp", "no_error", "cc-strcat-1-safe",
     "#include <string>\nstd::string append_tag(std::string out, const std::string& tag) {\n    return out + tag;\n}\n"),
]

# Juliet CWEs that represent actual security sinks/vulnerabilities (exclude dead code/TODO comments).
_REAL_SECURITY_CWES = {"CWE-114", "CWE-193", "CWE-209", "CWE-369", "CWE-511", "CWE-526", "CWE-617"}


def load_training_rows(excluded: set[str]) -> tuple[list[dict], list[dict]]:
    train_rows: list[dict] = []
    eval_rows: list[dict] = []

    def add_row(bucket: list[dict], language: str, label: str, code: str, source: str):
        if not code or not code.strip() or _fingerprint(code) in excluded:
            return
        bucket.append({
            "language": language,
            "label": "security" if label == "security" else "no_error",
            "code": code,
            "source": source,
        })

    # 1. Filtered Juliet Java twin pairs
    juliet_dir = ROOT / "ml" / "data" / "processed" / "juliet_pairs"
    for split, target in (("train", train_rows), ("validation", train_rows), ("test", eval_rows)):
        for row in _load_jsonl(juliet_dir / f"{split}.jsonl"):
            if row.get("cwe") in _REAL_SECURITY_CWES:
                add_row(target, "java", row["error_type"], row["buggy_code"], f"juliet:{split}")

    # 2. corpus_v5 C++ security + multi-line clean records (skip single-line sstub fragments)
    v5_dir = ROOT / "ml" / "data" / "processed" / "corpus_v5" / "classification"
    for split, target in (("train", train_rows), ("validation", train_rows), ("test", eval_rows)):
        for row in _load_jsonl(v5_dir / f"{split}.jsonl"):
            etype = row.get("error_type")
            lang = row.get("language")
            code = row.get("buggy_code", "")
            if etype in {"security", "no_error"} and lang in {"python", "java", "cpp"}:
                if row.get("dataset", "").startswith("ManySStuBs4J"):
                    continue
                add_row(target, lang, etype, code, f"corpus_v5:{split}")

    # 3. QuixBugs clean fixed functions for Python/Java no_error realism
    quix_dir = ROOT / "ml" / "data" / "processed" / "quixbugs"
    for split, target in (("train", train_rows), ("validation", train_rows), ("test", eval_rows)):
        for row in _load_jsonl(quix_dir / f"{split}.jsonl"):
            if row.get("fixed_code") and row.get("language") in {"python", "java"}:
                add_row(target, row["language"], "no_error", row["fixed_code"], f"quixbugs:{split}")

    # 4. Curated multi-language security pairs (80/20 pair-disjoint split)
    pairs_by_prefix: dict[str, list[tuple[str, str, str, str]]] = collections.defaultdict(list)
    for item in _CURATED_SECURITY_PAIRS:
        base_id = item[2].replace("-safe", "")
        pairs_by_prefix[base_id].append(item)
    keys = sorted(pairs_by_prefix)
    random.Random(42).shuffle(keys)
    cutoff = max(1, int(len(keys) * 0.8))
    for i, key in enumerate(keys):
        bucket = train_rows if i < cutoff else eval_rows
        for lang, label, cid, code in pairs_by_prefix[key]:
            add_row(bucket, lang, label, code, f"curated:{cid}")

    return train_rows, eval_rows


def _build_pipeline():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import FeatureUnion, Pipeline

    features = FeatureUnion([
        ("word", TfidfVectorizer(
            max_features=45000,
            ngram_range=(1, 3),
            sublinear_tf=True,
            token_pattern=r"[A-Za-z_][A-Za-z0-9_]*|==|!=|<=|>=|[^\sA-Za-z0-9_]",
        )),
        ("char", TfidfVectorizer(
            max_features=35000,
            analyzer="char_wb",
            ngram_range=(3, 5),
            sublinear_tf=True,
        )),
    ])
    return Pipeline([
        ("features", features),
        ("clf", LogisticRegression(max_iter=3000, C=3.0, class_weight="balanced", random_state=42)),
    ])


def _score(model, rows: list[dict]) -> dict:
    if not rows:
        return {"records": 0}
    preds = list(model.predict([r["code"] for r in rows]))
    return _score_preds(preds, rows)


def _score_per_lang(models_by_lang: dict[str, object], rows: list[dict]) -> dict:
    if not rows:
        return {"records": 0}
    preds = [models_by_lang[r["language"]].predict([r["code"]])[0] for r in rows]
    return _score_preds(preds, rows)


def _score_preds(preds: list[str], rows: list[dict]) -> dict:
    truth = [r["label"] for r in rows]
    tp = sum(1 for p, t in zip(preds, truth) if p == "security" and t == "security")
    tn = sum(1 for p, t in zip(preds, truth) if p == "no_error" and t == "no_error")
    fp = sum(1 for p, t in zip(preds, truth) if p == "security" and t == "no_error")
    fn = sum(1 for p, t in zip(preds, truth) if p == "no_error" and t == "security")
    acc = (tp + tn) / len(rows)
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
    per_lang = {}
    for lang in ("python", "java", "cpp"):
        sub_idx = [i for i, r in enumerate(rows) if r["language"] == lang]
        if sub_idx:
            ok = sum(1 for i in sub_idx if preds[i] == truth[i])
            per_lang[lang] = {"records": len(sub_idx), "accuracy": round(ok / len(sub_idx), 4)}
    return {
        "records": len(rows),
        "accuracy": round(acc, 4),
        "precision_security": round(prec, 4),
        "recall_security": round(rec, 4),
        "f1_security": round(f1, 4),
        "confusion": {"tp": tp, "tn": tn, "fp": fp, "fn": fn},
        "by_language": per_lang,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(ROOT / "ml" / "checkpoints" / "security-3lang-tfidf.pkl"))
    args = parser.parse_args()

    excluded = _excluded_fingerprints()
    train_rows, eval_rows = load_training_rows(excluded)
    if not train_rows:
        print("No training rows available.", file=sys.stderr)
        return 1

    rng = random.Random(42)

    def balance(rows: list[dict], target_per_cell: int = 80) -> list[dict]:
        by_cell: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
        for r in rows:
            by_cell[(r["language"], r["label"])].append(r)
        out: list[dict] = []
        for key in sorted(by_cell):
            items = list(by_cell[key])
            rng.shuffle(items)
            # Keep curated pairs well-represented alongside corpus templates
            curated = [r for r in items if r["source"].startswith("curated:")]
            corpus = [r for r in items if not r["source"].startswith("curated:")]
            cell: list[dict] = []
            if curated:
                for i in range(max(len(curated), target_per_cell // 2)):
                    cell.append(curated[i % len(curated)])
            need = max(0, target_per_cell - len(cell))
            if corpus and need:
                for i in range(min(len(corpus), need)):
                    cell.append(corpus[i])
            while len(cell) < target_per_cell and items:
                cell.append(items[len(cell) % len(items)])
            out.extend(cell)
        rng.shuffle(out)
        return out

    balanced_train = balance(train_rows, target_per_cell=80)
    model = _build_pipeline()
    model.fit([r["code"] for r in balanced_train], [r["label"] for r in balanced_train])
    models_pre = {}
    for lang in ("python", "java", "cpp"):
        sub = [r for r in balanced_train if r["language"] == lang]
        pipe = _build_pipeline()
        pipe.fit([r["code"] for r in sub], [r["label"] for r in sub])
        models_pre[lang] = pipe
    eval_metrics = _score_per_lang(models_pre, eval_rows)

    from probe_set import PROBES
    probe_rows = [
        {"language": p["language"], "label": p["error_type"], "code": p["code"]}
        for p in PROBES if p["error_type"] in {"security", "no_error"}
    ]
    probe_metrics = _score_per_lang(models_pre, probe_rows)

    final_rows = balance(train_rows + eval_rows, target_per_cell=90)
    final_model = _build_pipeline()
    final_model.fit([r["code"] for r in final_rows], [r["label"] for r in final_rows])
    models_by_language = {}
    for lang in ("python", "java", "cpp"):
        sub = [r for r in final_rows if r["language"] == lang]
        pipe = _build_pipeline()
        pipe.fit([r["code"] for r in sub], [r["label"] for r in sub])
        models_by_language[lang] = pipe
    final_probe_metrics = _score_per_lang(models_by_language, probe_rows)

    counts = collections.Counter((r["language"], r["label"]) for r in final_rows)
    payload = {
        "model": final_model,
        "models_by_language": models_by_language,
        "version": MODEL_VERSION,
        "labels": ["no_error", "security"],
        "languages": ["python", "java", "cpp"],
        "scope": "Three-language (Python, Java, C++) security vulnerability vs safe code classifier.",
        "training_counts": {f"{k[0]}/{k[1]}": v for k, v in sorted(counts.items())},
        "metrics": {
            "heldout_split": eval_metrics,
            "unseen_probes_before_merge": probe_metrics,
            "unseen_probes_final": final_probe_metrics,
        },
    }

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pickle.dumps(payload, protocol=5))
    meta = out.with_suffix(".json")
    meta.write_text(json.dumps({k: v for k, v in payload.items() if k not in ("model", "models_by_language")}, indent=2), encoding="utf-8")

    print(f"Trained 3-language security classifier on {len(final_rows)} balanced records")
    print(f"  Held-out split        : acc={eval_metrics.get('accuracy')} f1_sec={eval_metrics.get('f1_security')}")
    print(f"  Unseen probes (pre)   : acc={probe_metrics.get('accuracy')} f1_sec={probe_metrics.get('f1_security')} {probe_metrics.get('by_language')}")
    print(f"  Unseen probes (final) : acc={final_probe_metrics.get('accuracy')} f1_sec={final_probe_metrics.get('f1_security')} {final_probe_metrics.get('by_language')}")
    print(f"Wrote {out} ({out.stat().st_size // 1024} KB) and {meta}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
