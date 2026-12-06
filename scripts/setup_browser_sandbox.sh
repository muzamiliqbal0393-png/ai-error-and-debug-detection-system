#!/usr/bin/env bash
# Make the Playwright e2e suite runnable in a root-less sandbox with no system Chromium.
#
# Why this exists: `npx playwright install chromium` failed twice here (the CDN 307-redirects to
# storage.googleapis.com and the transfer stalls; a plain curl produced a truncated zip). The
# suite was reported "NOT RUN - browser nahi" for that reason. It turned out the download works
# when a browser User-Agent is sent, and the only real blocker was the missing shared libraries,
# which can be unpacked from Debian .deb files without root because we never install them into
# the system prefix -- we just point LD_LIBRARY_PATH at a directory in the workspace.
#
# Usage:
#   bash scripts/setup_browser_sandbox.sh
#   export LD_LIBRARY_PATH="$PWD/browser/libroot/usr/lib/x86_64-linux-gnu"
#   export PLAYWRIGHT_CHROME_BIN="$PWD/browser/chrome-headless-shell-linux64/chrome-headless-shell"
#   cd frontend && npx playwright test
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="$ROOT/browser"
VERSION="131.0.6778.85"
ZIP="chrome-headless-shell-linux64.zip"
URL="https://storage.googleapis.com/chrome-for-testing-public/${VERSION}/linux64/${ZIP}"
mkdir -p "$DEST/debs" "$DEST/work" "$DEST/libroot"

if [ ! -x "$DEST/chrome-headless-shell-linux64/chrome-headless-shell" ]; then
  echo "downloading chrome-headless-shell $VERSION"
  python3 - "$URL" "$DEST/$ZIP" <<'PY'
import sys, urllib.request
url, out = sys.argv[1], sys.argv[2]
req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})  # without this: 403
open(out, "wb").write(urllib.request.urlopen(req, timeout=180).read())
PY
  (cd "$DEST" && unzip -q -o "$ZIP" && rm -f "$ZIP")
  chmod +x "$DEST/chrome-headless-shell-linux64/chrome-headless-shell"
fi

echo "resolving shared libraries"
for _ in $(seq 1 20); do
  python3 "$ROOT/scripts/get_browser_deps.py" || true
  if LD_LIBRARY_PATH="$DEST/libroot/usr/lib/x86_64-linux-gnu" \
     "$DEST/chrome-headless-shell-linux64/chrome-headless-shell" --version >/dev/null 2>&1; then
    break
  fi
done
LD_LIBRARY_PATH="$DEST/libroot/usr/lib/x86_64-linux-gnu" \
  "$DEST/chrome-headless-shell-linux64/chrome-headless-shell" --version
echo "now: export LD_LIBRARY_PATH=$DEST/libroot/usr/lib/x86_64-linux-gnu"
echo "     export PLAYWRIGHT_CHROME_BIN=$DEST/chrome-headless-shell-linux64/chrome-headless-shell"
