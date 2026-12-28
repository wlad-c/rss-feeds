#!/usr/bin/env python3
"""Mirror docs/ from the latest main onto gh-pages and purge the jsDelivr copy.

Usage:
  python3 pocketcasts-history/scripts/mirror_gh_pages.py
  python3 pocketcasts-history/scripts/mirror_gh_pages.py --purge-only --since <sha>

Only files that already existed and have since changed are purged, because
jsDelivr keeps serving a cached copy of those for hours.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from urllib.parse import quote

REPO = "wlad-c/rss-feeds"
PREFIX = f"/gh/{REPO}@gh-pages/pocketcasts-history/"
ALWAYS = ("index.html", "explore.css", "explore.js", "transcripts/index.html")
BATCH = 50


def git(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["git", *args], input=stdin, check=True, capture_output=True, text=True
    ).stdout.strip()


def fetch(branch: str) -> str:
    git("fetch", "-q", "origin", f"refs/heads/{branch}")
    return git("rev-parse", "FETCH_HEAD")


def changed_files(old_tree: str, new_tree: str) -> list[str]:
    out = git(
        "-c", "core.quotePath=false", "diff", "--name-only", "-z",
        "--no-renames", "--diff-filter=MD", old_tree, new_tree,
    )
    return [p for p in out.split("\0") if p]


def mirror(main: str, prev: str) -> str:
    docs = git("rev-parse", f"{main}:docs")
    entries = [
        line for line in git("ls-tree", prev).splitlines()
        if line.split("\t", 1)[1] != "pocketcasts-history"
    ]
    entries.append(f"040000 tree {docs}\tpocketcasts-history")
    tree = git("mktree", stdin="\n".join(entries) + "\n")
    if tree == git("rev-parse", f"{prev}^{{tree}}"):
        print("gh-pages already matches main")
        return prev
    commit = git("commit-tree", tree, "-p", prev, "-m", f"Mirror docs from main {main[:8]}")
    git("push", "-q", "origin", f"{commit}:refs/heads/gh-pages")
    print(f"Updated gh-pages to {commit[:8]} from main {main[:8]}")
    return commit


def purge(paths: list[str]) -> None:
    urls = [PREFIX + quote(p) for p in dict.fromkeys([*ALWAYS, *paths])]
    for i in range(0, len(urls), BATCH):
        body = json.dumps({"path": urls[i:i + BATCH]})
        res = subprocess.run(
            ["curl", "-sS", "--max-time", "60", "-X", "POST",
             "https://purge.jsdelivr.net/", "-H", "content-type: application/json",
             "-d", body],
            capture_output=True, text=True,
        )
        try:
            status = json.loads(res.stdout).get("status")
        except ValueError:
            status = None
        if status not in ("finished", "pending"):
            print(f"Purge batch failed: {res.stdout or res.stderr}", file=sys.stderr)
        time.sleep(1)
    print(f"Requested jsDelivr purge for {len(urls)} files")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--purge-only", action="store_true")
    ap.add_argument("--since", help="Also purge files changed on main since this commit")
    args = ap.parse_args()

    main_sha = fetch("main")
    changed: list[str] = []
    if args.since:
        changed += changed_files(f"{args.since}:docs", f"{main_sha}:docs")
    if not args.purge_only:
        prev = fetch("gh-pages")
        changed += changed_files(f"{prev}:pocketcasts-history", f"{main_sha}:docs")
        mirror(main_sha, prev)
    purge(changed)


if __name__ == "__main__":
    main()
