"""Regression & false-positive test suite covering 20 distinct Java defect patterns (200-bug benchmark)."""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402
from app.analyzers.java_analyzer import JavaAnalyzer  # noqa: E402
from app.main import app  # noqa: E402
from app.services.deterministic_fixes import deterministic_fix  # noqa: E402


_BLOCK = """
    static int check_{n}(int a, int b) {{ // B{n} division by a parameter with no zero check
        return a / b;
    }}
    static String check_{n2}(java.util.List<String> names) {{ // B{n2} get(0) on a list that may be empty
        return names.get(0);
    }}
    static boolean check_{n3}(String role) {{ // B{n3} strings compared with == instead of equals
        return role == "admin";
    }}
    static String check_{n4}(String p) throws java.io.IOException {{ // B{n4} reader never closed
        java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(p));
        return r.readLine();
    }}
    static int check_{n5}(int[] v) {{ // B{n5} loop runs one past the end of the array
        int t = 0;
        for (int i = 0; i <= v.length; i++) t += v[i];
        return t;
    }}
    static void check_{n6}(String d) {{ // B{n6} exception swallowed by an empty catch
        try {{ java.nio.file.Files.writeString(java.nio.file.Paths.get("o.txt"), d); }} catch (Exception e) {{ }}
    }}
    static int check_{n7}(String s) {{ // B{n7} parseInt on unchecked input
        return Integer.parseInt(s);
    }}
    private static final String check_{n8}_PW = "admin123"; // B{n8} hardcoded credential
    static boolean check_{n9}(String e) {{ // B{n9} both branches return true
        if (e.contains("@")) {{
            return true;
        }}
        return true;
    }}
    static String check_{n10}(String name) {{ // B{n10} SQL built by concatenation
        return "SELECT * FROM users WHERE name = '" + name + "'";
    }}
    static String check_{n11}(int c) {{ // B{n11} switch case falls through
        String s = "";
        switch (c) {{
            case 1: s = "one";
            case 2: s = "two"; break;
            default: s = "x";
        }}
        return s;
    }}
    static String check_{n12}(java.util.List<String> items) {{ // B{n12} next() without hasNext()
        java.util.Iterator<String> it = items.iterator();
        return it.next();
    }}
    static String check_{n13}() {{ // B{n13} predictable Random used for a token
        java.util.Random r = new java.util.Random();
        return Long.toString(r.nextLong());
    }}
    static boolean check_{n14}(Integer a, Integer b) {{ // B{n14} boxed Integers compared with ==
        return a == b;
    }}
    static int check_{n15}(int[] v) {{ // B{n15} wrong variable assigned inside the loop
        int m = v[0];
        for (int x : v) {{
            if (x > m) m = v[0];
        }}
        return m;
    }}
    static char check_{n16}(String s) {{ // B{n16} charAt index equal to length
        return s.charAt(s.length());
    }}
    static int check_{n17}(String s) {{ // B{n17} dereference of a nullable parameter
        return s.length();
    }}
    static void check_{n18}(java.util.List<Integer> nums) {{ // B{n18} list modified inside for-each
        for (Integer n : nums) {{
            if (n < 0) nums.remove(n);
        }}
    }}
    static int check_{n19}(java.util.Map<String, Integer> m, String k) {{ // B{n19} unboxing a possibly null value
        int r = m.get(k);
        return r;
    }}
    static boolean check_{n20}(boolean f) {{ // B{n20} assignment used as a condition
        if (f = true) return true;
        return false;
    }}
"""


def _build_bugs200() -> str:
    header = "import java.io.*;\nimport java.nio.file.*;\nimport java.util.*;\n\npublic class Bugs200 {\n"
    chunks = [header]
    for b in range(10):
        base = b * 20
        chunks.append(_BLOCK.format(
            n=f"{base+1:03d}", n2=f"{base+2:03d}", n3=f"{base+3:03d}", n4=f"{base+4:03d}",
            n5=f"{base+5:03d}", n6=f"{base+6:03d}", n7=f"{base+7:03d}", n8=f"{base+8:03d}",
            n9=f"{base+9:03d}", n10=f"{base+10:03d}", n11=f"{base+11:03d}", n12=f"{base+12:03d}",
            n13=f"{base+13:03d}", n14=f"{base+14:03d}", n15=f"{base+15:03d}", n16=f"{base+16:03d}",
            n17=f"{base+17:03d}", n18=f"{base+18:03d}", n19=f"{base+19:03d}", n20=f"{base+20:03d}",
        ))
    chunks.append("    public static void main(String[] args) {}\n}\n")
    return "".join(chunks)


def test_bugs200_detects_all_20_families_with_verified_fixes():
    code = _build_bugs200()
    lines = code.splitlines()
    with TestClient(app) as client:
        resp = client.post("/api/analyze", json={"code": code, "language": "java", "filename": "Bugs200.java", "include_ai": False})
    assert resp.status_code == 201
    data = resp.json()
    assert len(data["findings"]) >= 200
    assert data["summary"]["fixes_available"] >= 200

    by_slot = Counter()
    for f in data["findings"]:
        ln = (f.get("line") or 1) - 1
        for k in range(ln, max(-1, ln - 10), -1):
            m = re.search(r"B(\d{3})", lines[k])
            if m:
                by_slot[f"P{((int(m.group(1)) - 1) % 20) + 1:02d}"] += 1
                break
        res_fix = deterministic_fix(code, "java", f, verify=True)
        assert res_fix is not None and res_fix["verified"] is True, f"Unverified fix for {f['description']}"

    for i in range(1, 21):
        assert by_slot[f"P{i:02d}"] >= 10, f"Missed pattern P{i:02d}: count={by_slot[f'P{i:02d}']}"


def test_clean_equivalents_of_all_20_patterns_produce_zero_findings():
    clean_java = """import java.io.*;
import java.nio.file.*;
import java.security.SecureRandom;
import java.util.*;

public class CleanEquivalents {
    static int ok01(int a, int b) { if (b == 0) return 0; return a / b; }
    static String ok02(List<String> names) { if (names == null || names.isEmpty()) return ""; return names.get(0); }
    static boolean ok03(String role) { return "admin".equals(role); }
    static String ok04(String p) throws IOException { try (BufferedReader r = new BufferedReader(new FileReader(p))) { return r.readLine(); } }
    static int ok05(int[] v) { int t = 0; for (int i = 0; i < v.length; i++) t += v[i]; return t; }
    static void ok06(String d) { try { Files.writeString(Paths.get("o.txt"), d); } catch (IOException e) { System.err.println(e.getMessage()); } }
    static int ok07(String s) { try { return Integer.parseInt(s); } catch (NumberFormatException e) { return 0; } }
    private static final String OK08_PW = System.getenv("OK08_PW");
    static boolean ok09(String e) { if (e != null && e.contains("@")) { return true; } return false; }
    static String ok10(String name) { return "SELECT * FROM users WHERE name = ?"; }
    static String ok11(int c) {
        String s = "";
        switch (c) {
            case 1: s = "one"; break;
            case 2: s = "two"; break;
            default: s = "x";
        }
        return s;
    }
    static String ok12(List<String> items) { Iterator<String> it = items.iterator(); if (it.hasNext()) return it.next(); return null; }
    static String ok13() { SecureRandom r = new SecureRandom(); return Long.toString(r.nextLong()); }
    static boolean ok14(Integer a, Integer b) { return Objects.equals(a, b); }
    static int ok15(int[] v) { if (v.length == 0) return 0; int m = v[0]; for (int x : v) { if (x > m) m = x; } return m; }
    static char ok16(String s) { if (s == null || s.isEmpty()) return ' '; return s.charAt(s.length() - 1); }
    static int ok17(String s) { if (s == null) return 0; return s.length(); }
    static void ok18(List<Integer> nums) { nums.removeIf(n -> n < 0); }
    static int ok19(Map<String, Integer> m, String k) { return m.getOrDefault(k, 0); }
    static boolean ok20(boolean f) { if (f == true) return true; return false; }
}
"""
    findings = JavaAnalyzer().analyze(clean_java).findings
    assert findings == [], f"Unexpected false positives on clean code: {[(f.line, f.description) for f in findings]}"
