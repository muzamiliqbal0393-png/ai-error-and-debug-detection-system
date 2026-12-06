#!/usr/bin/env bash
# Deploy DebugMind AI to Vercel and prove it works.
#
# Usage:
#   VERCEL_TOKEN=xxx ./scripts/deploy_vercel.sh
#
# Everything here has already been verified locally against a read-only bundle (see DEPLOY_NOW.md),
# so this script's only job is to hand the project to Vercel and then check the result instead of
# assuming it. It stops at the first failure rather than printing a hopeful summary.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)

if [ -z "${VERCEL_TOKEN:-}" ]; then
  echo "VERCEL_TOKEN is not set. Create one at https://vercel.com/account/tokens"
  echo "then: VERCEL_TOKEN=xxx $0"
  exit 1
fi

# The token belongs in the environment, never on disk and never in the shell history of a file.
VERSION=$(npx --yes vercel@latest --version 2>/dev/null | tail -1 || echo unknown)
echo "[1/4] deploying with Vercel CLI $VERSION"

DEPLOY_LOG=$(mktemp)
if ! npx --yes vercel@latest deploy --prod --yes --token "$VERCEL_TOKEN" \
      --name debugmind-ai > "$DEPLOY_LOG" 2>&1; then
  echo "deploy failed -- log:"
  tail -40 "$DEPLOY_LOG"
  exit 1
fi
URL=$(grep -Eo 'https://[a-z0-9-]+\.vercel\.app' "$DEPLOY_LOG" | tail -1)
if [ -z "$URL" ]; then
  echo "could not read the deployment URL from the CLI output:"
  tail -40 "$DEPLOY_LOG"
  exit 1
fi
echo "      deployed: $URL"

echo "[2/4] waiting for the deployment to answer"
for attempt in $(seq 1 30); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$URL/api/health" || true)
  [ "$code" = "200" ] && break
  sleep 4
done

echo "[3/4] checking what actually serves"
fail=0
check() {
  local path=$1 expect=$2 code
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$URL$path" || echo 000)
  if [ "$code" = "$expect" ]; then
    printf '      %-16s %s ok\n' "$path" "$code"
  else
    printf '      %-16s %s WANTED %s  <-- FAILED\n' "$path" "$code" "$expect"
    fail=1
  fi
}
check "/" 200
check "/api/health" 200
check "/analyzer" 200
check "/docs" 200

# Status codes alone lied here once: /docs returned 200 with index.html in the body, because the
# SPA rewrite answered it. Assert the content, not just the code.
# Route changes propagate after the build finishes, so retry before calling it a failure: the
# first run reported both of these as broken while the deployment was already correct.
content_ok() { curl -s --max-time 20 "$URL$1" | grep -q "$2"; }
wait_for() {
  local path=$1 pattern=$2 label=$3
  for _ in $(seq 1 10); do
    if content_ok "$path" "$pattern"; then printf '      %-16s %s\n' "$label" "ok"; return 0; fi
    sleep 4
  done
  printf '      %-16s %s\n' "$label" "WRONG CONTENT <-- FAILED"
  return 1
}
wait_for "/docs" "swagger" "/docs content" || fail=1
wait_for "/openapi.json" '\"/api/analyze\"' "/openapi.json" || fail=1

echo "[4/4] analysing real code on the live deployment"
python3 - "$URL" <<'PY'
import json, sys, urllib.request, urllib.error
base = sys.argv[1].rstrip("/")
body = json.dumps({"code": "def first(items):\n    return items[0]\n\nprint(first([]))\n",
                   "language": "python", "include_ai": False}).encode()
req = urllib.request.Request(base + "/api/analyze", data=body,
                             headers={"Content-Type": "application/json"})
try:
    data = json.load(urllib.request.urlopen(req, timeout=90))
except urllib.error.HTTPError as exc:
    print("      analyze failed:", exc.code, exc.read()[:200]); sys.exit(1)
found = [(f["category"], f["line"]) for f in data.get("findings", [])]
print(f"      analyze {data['summary']['total']} finding(s) {found} mode={data['summary']['analysis_mode']}")
health = json.load(urllib.request.urlopen(base + "/api/health", timeout=30))
print(f"      runtime_mode={health['runtime_mode']} database={health['database']} frontend={health['frontend']}")
sys.exit(0 if found else 1)
PY

if [ "$fail" -ne 0 ]; then
  echo
  echo "One or more checks failed. The deployment exists at $URL but is not serving what it should."
  exit 1
fi

echo
echo "LIVE: $URL"
echo "      $URL/api/health"
echo "      $URL/docs"
