"""End-to-end acceptance gate: the flows a teacher or senior developer clicks through, in order.

Run from the repository root with the app importable:

    PYTHONPATH=$PWD:$PWD/backend python3 scripts/qa_end_to_end.py

It drives the real ASGI app through `TestClient` (no mocks, no monkeypatching) and prints
`N passed, M failed`, exiting non-zero on any failure so CI can gate on it. Every assertion is
about observable behaviour: status codes, finding counts, PDF bytes, ownership, revocation.
"""
import io, json, os, time, uuid, zipfile
os.environ["DEBUG_RATE_LIMIT_ENABLED"] = "false"
from fastapi.testclient import TestClient
from app.main import app

# `TestClient(app)` on its own does NOT run the app's lifespan, so `init_db()` never fires and every
# query fails with "no such table: users" -- which is what happened on a clean checkout (the local
# copy had a debugmind.db left over from earlier runs, so the bug was invisible here). Entering the
# client as a context manager runs startup and shutdown like a real server.
c = TestClient(app); c.__enter__(); ok = fail = 0
def check(name, cond, detail=""):
    global ok, fail
    if cond: ok += 1; print(f"  PASS {name}")
    else: fail += 1; print(f"  FAIL {name} {detail}")

# 1. health
h = c.get("/api/health").json()
check("health ok", h["status"] == "ok", h)
_dist = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend", "dist")
# The check must hold whichever way it is launched. If the operator did not point the app at a
# build, use the one in the repo and say which state was tested -- never silently skip.
if not h["frontend"].startswith("serving:") and os.path.exists(os.path.join(_dist, "index.html")):
    from app.main import mount_frontend
    app.state.frontend_status = mount_frontend(app, _dist)   # same call startup() makes
    h = c.get("/api/health").json()
check("frontend served from real dist", h["frontend"].startswith("serving:"),
      f'{h["frontend"]} (build present at {_dist}: {os.path.exists(os.path.join(_dist, "index.html"))})')
check("accounts advertised", h["accounts"]["jwt_algorithm"] == "HS256")

# 2. account journey
email = f"final-{uuid.uuid4().hex[:8]}@example.com"
reg = c.post("/api/auth/register", json={"email": email, "password": "StrongPass123", "display_name": "QA"})
check("register 201", reg.status_code == 201, reg.text)
tok = reg.json()["access_token"]; H = {"Authorization": f"Bearer {tok}"}
check("me", c.get("/api/auth/me", headers=H).json()["email"] == email)
check("login", c.post("/api/auth/login", json={"email": email, "password": "StrongPass123"}).status_code == 200)

# 3. analyze each language
cases = {
 "python": "def avg(xs):\n    return sum(xs) / len(xs)\n",
 "java": "class A {\n  void g(String s) {\n    if (s.length() > 0) { System.out.println(s); }\n  }\n}\n",
 "cpp": "int f(int c){\n  int r;\n  if(c>0){ r=1; }\n  return r;\n}\n",
}
ids = {}
for lang, code in cases.items():
    r = c.post("/api/analyze", json={"code": code, "language": lang, "filename": f"q.{lang}"}, headers=H)
    check(f"{lang} analyze 201 + findings", r.status_code == 201 and len(r.json()["findings"]) >= 1,
          r.status_code)
    ids[lang] = r.json()["id"]

# 4. fix journey
r = c.post("/api/analyze", json={"code": cases["python"], "language": "python"}, headers=H).json()
target = r["findings"][0]
fx = c.post("/api/fix", json={"analysis_id": r["id"], "error_id": target["id"]})
check("fix endpoint returns code", fx.status_code == 200 and fx.json().get("fixed_code"), fx.text[:100])
val = c.post("/api/fixes/validate", json={"language": "python", "original_code": cases["python"],
                                          "corrected_code": fx.json().get("fixed_code")})
check("fix validate parses", val.status_code == 200 and val.json().get("parses") is True, val.text[:120])

# 5. report journey. The analyses above were submitted with the account token, so they belong to
# that account (FR-11) and every read must carry the same token -- that is the point of the rule.
pdf = c.get(f"/api/history/{ids['python']}/report.pdf", headers=H)
check("pdf 200 + magic", pdf.status_code == 200 and pdf.content.startswith(b"%PDF-1.4"),
      f"status={pdf.status_code}")
md = c.get(f"/api/history/{ids['python']}/report.md", headers=H)
check("markdown 200", md.status_code == 200 and "DebugMind" in md.text, f"status={md.status_code}")
reports = c.get("/api/reports?limit=5", headers=H).json()
check("reports lists a working url",
      reports["items"] and c.get(reports["items"][0]["pdf"], headers=H).status_code == 200)
# and the other half of the rule: a different account cannot read that report by id
other = c.post("/api/auth/register", json={"email": f"e2e-other-{uuid.uuid4().hex[:8]}@example.com",
                                           "password": "StrongPass123"}).json()["access_token"]
check("another account cannot read the report",
      c.get(f"/api/history/{ids['python']}/report.pdf",
            headers={"Authorization": f"Bearer {other}"}).status_code == 403)

# 6. project journey
b = io.BytesIO()
with zipfile.ZipFile(b, "w") as z:
    z.writestr("src/a.java", cases["java"]); z.writestr("src/b.cpp", cases["cpp"]); z.writestr("src/c.py", cases["python"])
proj = c.post("/api/projects/upload", files={"file": ("multi.zip", b.getvalue(), "application/zip")}, headers=H)
check("project upload 201", proj.status_code == 201, proj.text[:120])
body = proj.json()
check("three languages found", set(body["project"]["languages"]) == {"java", "cpp", "python"}, body["project"]["languages"])
check("findings across files", body["result"]["totals"]["findings"] >= 3)
check("dependency map present", "edges" in body["result"]["dependency_map"])
check("project detail", c.get(f"/api/projects/{body['project']['id']}").json()["report"]["totals"]["files"] == 3)

# 7. analytics/issues
an = c.get("/api/analytics/summary?days=7").json()
check("analytics 7 buckets", len(an["per_day"]) == 7)
check("analytics sources honest", an["sources"] == ["sqlalchemy_aggregate_queries"])
iss = c.get("/api/issues?language=java&limit=50").json()
check("issue filter by language", all(i["language"] == "java" for i in iss["items"]) and iss["items"])

# 8. logout
check("logout", c.post("/api/auth/logout", headers=H).json()["logged_out"] is True)
check("token revoked", c.get("/api/auth/me", headers=H).status_code == 401)

print(f"\n{ok} passed, {fail} failed")
raise SystemExit(1 if fail else 0)
