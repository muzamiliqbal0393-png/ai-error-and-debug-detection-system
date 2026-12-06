#!/usr/bin/env bash
# SAFE_BACKUP.sh — create a real, verifiable backup of the project.
#
# Why this file exists: three separate workspace rollbacks destroyed a phase of work each.
# The previous version of this script silently produced nothing but a SHA256SUMS file because
# the disk was full, and it reported success. This version fails loudly, checks free space first,
# and leaves behind a single zip you can download immediately.
#
# Usage:
#   ./SAFE_BACKUP.sh            # incremental: only commits + a source zip (fast)
#   ./SAFE_BACKUP.sh full       # also include ml/checkpoints (42 MB) and reports
set -euo pipefail

cd "$(dirname "$0")"
REPO="$(pwd)"
OUT="$REPO/backups"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
MODE="${1:-quick}"

mkdir -p "$OUT"

# ---------------------------------------------------------------- disk check
NEED_MB=$([ "$MODE" = "full" ] && echo 250 || echo 60)
AVAIL_MB=$(df -Pm "$OUT" | awk 'NR==2 {print $4}')
if [ "$AVAIL_MB" -lt "$NEED_MB" ]; then
  echo "FATAL: only ${AVAIL_MB} MB free in $OUT, need ${NEED_MB} MB." >&2
  echo "       Free space (or delete old backups/*.zip) and retry. Refusing to write a silent empty backup." >&2
  exit 1
fi

# ---------------------------------------------------------------- git bundle
# A bundle is a single file that holds the whole git history; `git clone x.bundle` restores it.
if git rev-parse --git-dir >/dev/null 2>&1; then
  BUNDLE="$OUT/debugmind-$STAMP.bundle"
  git bundle create "$BUNDLE" --all 2>/dev/null
  git bundle verify "$BUNDLE" >/dev/null 2>&1 || { echo "FATAL: bundle failed verification: $BUNDLE" >&2; exit 1; }
  echo "ok   bundle   $(du -h "$BUNDLE" | cut -f1)  $BUNDLE"
fi

# ---------------------------------------------------------------- working tree
# The bundle only holds committed work, so also zip the working tree: uncommitted edits are
# exactly what has been lost in past rollbacks.
ZIP="$OUT/debugmind-$STAMP-$MODE.zip"
EXCLUDES=(
  -x '*/node_modules/*' -x '*/node_modules' -x '*/.git/*' -x '*/.git'
  -x '*/__pycache__/*' -x '*.pyc' -x '*/venv/*' -x '*/.venv/*'
  -x '*/test-results/*' -x '*/dist/*' -x '*/build/*' -x '*/.vercel/*'
  -x 'backups/*' -x '*.db'
  # browser/ is the downloaded chrome-headless-shell plus system libs (400 MB). It is rebuilt by
  # scripts/setup_browser_sandbox.sh, so backing it up only makes the zip unshippable.
  -x 'browser/*'
)
if [ "$MODE" != "full" ]; then
  EXCLUDES+=(-x 'ml/checkpoints/*' -x 'reports/screenshots/*' -x 'logs/*' \
    -x 'ml/data/raw/*' -x 'ml/data/processed/*' -x 'browser/*' -x 'backups/*')
fi

zip -q -r -y "$ZIP" . "${EXCLUDES[@]}"

# A zip that cannot be opened is worse than no zip, because it looks like a backup.
unzip -t "$ZIP" >/dev/null 2>&1 || { echo "FATAL: zip failed integrity test: $ZIP" >&2; exit 1; }
echo "ok   zip      $(du -h "$ZIP" | cut -f1)  $ZIP"

# ---------------------------------------------------------------- manifest
{
  echo "created_utc: $STAMP"
  echo "mode: $MODE"
  echo "head: $(git rev-parse HEAD 2>/dev/null || echo 'no git')"
  echo "dirty_files: $(git status --porcelain 2>/dev/null | wc -l)"
  echo "--- sha256 ---"
  sha256sum "$ZIP" "$([ -f "$BUNDLE" ] && echo "$BUNDLE" || echo /dev/null)" 2>/dev/null | grep -v '/dev/null'
} > "$OUT/manifest-$STAMP.txt"

# ---------------------------------------------------------------- prune
# Keep only the 5 newest of each kind so the disk cannot fill up again.
ls -1t "$OUT"/*.zip 2>/dev/null | tail -n +6 | xargs -r rm -f
ls -1t "$OUT"/*.bundle 2>/dev/null | tail -n +6 | xargs -r rm -f
ls -1t "$OUT"/manifest-*.txt 2>/dev/null | tail -n +11 | xargs -r rm -f

echo
echo "Backup complete."
echo "DOWNLOAD THIS FILE NOW: $ZIP"
echo "Restore with:  git clone $([ -f "$BUNDLE" ] && basename "$BUNDLE") restored-repo"
