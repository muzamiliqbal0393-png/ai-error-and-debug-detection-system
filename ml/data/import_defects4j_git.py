"""Turn Defects4J bug metadata into real repair pairs by reading the upstream git history.

Defects4J does not ship source. `active-bugs.csv` gives, per bug, the buggy revision id and
the fixed revision id in the project's own repository. This module clones each project
(shallow, blobless, no working tree) and asks git for the diff between those two revisions.

Why these pairs are trustworthy:
  * both revisions are upstream commits by the real maintainers, so the change is a genuine
    fix, not a synthesised mutation;
  * git itself produces the diff, so the "before" text is exactly what the buggy revision
    contained — there is no hunk arithmetic here to get wrong;
  * only Java files are taken, only hunks where lines were both removed and added, and the
    bug's own changed files are used as the group key so one bug cannot span splits.

Two revision sources exist and they are not equivalent:
  * `active-bugs.csv` has positional ids (1, 2, 3...) that must be resolved by index into
    `git rev-list --reverse`. The clones on GitHub are moving mirrors, so an index can point
    at a different commit than the one Defects4J meant — Chart resolved fine, Codec and Gson
    resolved to revisions with no Java change at all, which is exactly that failure.
  * `commit-db` maps bug id straight to **full git SHAs**, which cannot drift.
So `commit-db` is used when present and the positional route is only a fallback.

Anything that cannot be resolved (failed clone, revision out of range, no Java change) is
counted and reported, never guessed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "raw" / "Defects4J"
OUT = HERE / "processed" / "repair_v6" / "defects4j_pairs.jsonl"
WORK = Path("/home/user/d4j_repos")  # /tmp is a 992 MB tmpfs and runs out

# The 17 Defects4J projects and their upstream repositories (framework/projects/*/Project.xml).
REPOS = {
    "Chart": "https://github.com/jfree/jfreechart.git",
    "Cli": "https://github.com/apache/commons-cli.git",
    "Closure": "https://github.com/google/closure-compiler.git",
    "Codec": "https://github.com/apache/commons-codec.git",
    "Collections": "https://github.com/apache/commons-collections.git",
    "Compress": "https://github.com/apache/commons-compress.git",
    "Csv": "https://github.com/apache/commons-csv.git",
    "Gson": "https://github.com/google/gson.git",
    "JacksonCore": "https://github.com/FasterXML/jackson-core.git",
    "JacksonDatabind": "https://github.com/FasterXML/jackson-databind.git",
    "JacksonXml": "https://github.com/FasterXML/jackson-dataformat-xml.git",
    "Jsoup": "https://github.com/jhy/jsoup.git",
    "JxPath": "https://github.com/apache/commons-jxpath.git",
    "Lang": "https://github.com/apache/commons-lang.git",
    "Math": "https://github.com/apache/commons-math.git",
    "Mockito": "https://github.com/mockito/mockito.git",
    "Time": "https://github.com/JodaOrg/joda-time.git",
}

MIN_CHARS = 40
MAX_PAIR_CHARS = 6000
MAX_BUGS_PER_PROJECT = 60


def run(args: list[str], cwd: Path | None = None, timeout: int = 300) -> str:
    # Some project files are not UTF-8 (Jackson's fixture data is Latin-1); decoding with
    # errors="replace" keeps the diff usable instead of aborting the whole project.
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          timeout=timeout, check=True).stdout


def clone(project: str, url: str) -> Path | None:
    target = WORK / project
    if target.is_dir():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout",
                        url, str(target)], capture_output=True, timeout=900, check=True)
        return target
    except subprocess.SubprocessError:
        return None


def load_bugs() -> list[dict]:
    input_path = HERE / "processed" / "repair_v6" / "defects4j_bugs.jsonl"
    if not input_path.is_file():
        return []
    bugs: list[dict] = []
    for line in input_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            bugs.append(json.loads(line))
    return bugs


def load_commit_db(project: str) -> dict[str, tuple[str, str]]:
    """bug id -> (buggy sha, fixed sha), from the project's commit-db when it exists."""
    path = RAW / project / "commit-db"
    if not path.is_file():
        return {}
    mapping: dict[str, tuple[str, str]] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.strip().split(",")
        if len(parts) >= 3 and all(part for part in parts[:3]):
            mapping[parts[0]] = (parts[1], parts[2])
    return mapping


def main() -> int:
    only = sys.argv[1:] or None
    bugs = load_bugs()
    if not bugs:
        print("run ml/data/import_missing_datasets.py first: defects4j_bugs.jsonl is missing")
        return 1

    by_project: dict[str, list[dict]] = {}
    for bug in bugs:
        by_project.setdefault(bug["project"], []).append(bug)

    report: dict = {"projects": {}, "pairs": 0}
    all_rows: list[dict] = []
    OUT.parent.mkdir(parents=True, exist_ok=True)

    for project, project_bugs in sorted(by_project.items()):
        if only and project not in only:
            continue
        url = REPOS.get(project)
        stats = Counter()
        stats["bugs"] = len(project_bugs)
        if not url:
            report["projects"][project] = {"status": "no_repository_known", **stats}
            print(f"{project:<16} no repository known")
            continue

        repo = clone(project, url)
        if repo is None:
            report["projects"][project] = {"status": "clone_failed", **stats}
            print(f"{project:<16} clone failed")
            continue

        try:
            # Positional revision ids: the csv numbers commits in first-parent history order.
            history = run(["git", "rev-list", "--reverse", "HEAD"], cwd=repo).split()
        except subprocess.SubprocessError:
            report["projects"][project] = {"status": "history_failed", **stats}
            print(f"{project:<16} history failed")
            continue
        stats["history_len"] = len(history)

        commit_db = load_commit_db(project)
        stats["commit_db_entries"] = len(commit_db)

        for bug in project_bugs[:MAX_BUGS_PER_PROJECT]:
            if bug["bug.id"] in commit_db:
                buggy, fixed = commit_db[bug["bug.id"]]
                stats["resolved_by_sha"] += 1
            else:
                # Fallback: positional ids, only meaningful for repos that never rebased.
                try:
                    buggy_index = int(bug["revision.id.buggy"]) - 1
                    fixed_index = int(bug["revision.id.fixed"]) - 1
                except (KeyError, ValueError):
                    stats["bad_revision_id"] += 1
                    continue
                if not (0 <= buggy_index < len(history) and 0 <= fixed_index < len(history)):
                    stats["revision_out_of_range"] += 1
                    continue
                buggy, fixed = history[buggy_index], history[fixed_index]
                stats["resolved_by_index"] += 1
            try:
                diff = run(["git", "diff", "--unified=3", buggy, fixed, "--", "*.java"],
                           cwd=repo, timeout=120)
            except subprocess.SubprocessError:
                stats["diff_failed"] += 1
                continue
            if not diff.strip():
                stats["no_java_change"] += 1
                continue

            # Split the multi-file diff into per-file hunks.
            for block in diff.split("diff --git ")[1:]:
                removed, added, filename = [], [], None
                for line in block.splitlines():
                    if line.startswith("--- a/"):
                        filename = line[6:]
                    elif line.startswith("-") and not line.startswith("---"):
                        removed.append(line[1:])
                    elif line.startswith("+") and not line.startswith("+++"):
                        added.append(line[1:])
                if not removed or not added or removed == added or not filename:
                    continue
                before, after = "\n".join(removed), "\n".join(added)
                if not after.strip() or not before.strip():
                    # a pure deletion has no repair target for a generation model
                    stats["empty_side"] += 1
                    continue
                if len(before) < MIN_CHARS or len(before) > MAX_PAIR_CHARS:
                    stats["size_out_of_range"] += 1
                    continue
                all_rows.append({
                    "dataset": "Defects4J", "source_id": f"d4j/{project}/{bug['bug.id']}/{filename}",
                    "language": "java", "before": before, "after": after,
                    "label_source": "upstream-fix-commit",
                    "group": f"d4j:{project}:{bug['bug.id']}",
                    "meta": {"project": project, "bug_id": bug["bug.id"], "file": filename,
                             "report": bug.get("report.url")},
                })
                stats["kept"] += 1

        report["projects"][project] = {"status": "ok", **stats}
        print(f"{project:<16} bugs={stats['bugs']:>3} kept={stats['kept']:>4} "
              f"(out_of_range={stats['revision_out_of_range']}, "
              f"no_java_change={stats['no_java_change']})")

    with OUT.open("w", encoding="utf-8") as handle:
        for row in all_rows:
            handle.write(json.dumps(row) + "\n")
    report["pairs"] = len(all_rows)
    (OUT.parent / "defects4j_statistics.json").write_text(json.dumps(report, indent=2),
                                                          encoding="utf-8")
    print(f"\nDefects4J pairs: {len(all_rows)}  -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
