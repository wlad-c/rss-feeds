#!/usr/bin/env python3
"""Rebuild themes when the transcript store gains new full-text evidence.

Designed for hourly scheduling (GitHub Actions + Cursor timer):

  1. Fingerprint transcripts/full.sqlite (row counts, chars, max updated_at).
  2. Optionally adopt a newer store from a harvest branch (e.g. ongoing Gemini
     Xadrez Verbal harvest) when that branch has more youtube/transcript chars.
  3. If the fingerprint differs from tables/theme-refresh-stamp.json, rebuild
     themes (with within-episode time shares), sync docs/, rebuild standalone.
  4. Write a new stamp and exit 0. Exit 0 with "unchanged" when nothing to do.

Usage:
  python3 scripts/refresh_themes_from_transcripts.py
  python3 scripts/refresh_themes_from_transcripts.py \\
      --adopt-remote-branch cursor/xv-gemini-transcripts-8084
  python3 scripts/refresh_themes_from_transcripts.py --force
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
TABLES = ROOT / "tables"
TRANSCRIPTS = ROOT / "transcripts"
DB_PATH = TRANSCRIPTS / "full.sqlite"
STAMP_PATH = TABLES / "theme-refresh-stamp.json"
SCRIPTS = ROOT / "scripts"

def fingerprint(db_path: Path = DB_PATH) -> dict:
    from transcript_store import active_db_path

    if db_path == DB_PATH:
        db_path = active_db_path()
    if not db_path.exists():
        return {"missing": True}
    conn = sqlite3.connect(db_path)
    try:
        by_src = {
            src: {"count": int(n), "chars": int(chars or 0)}
            for src, n, chars in conn.execute(
                "SELECT src, COUNT(*), SUM(chars) FROM transcripts GROUP BY src"
            )
        }
        n, chars, updated = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(chars),0), MAX(updated_at) FROM transcripts"
        ).fetchone()
        # Stable digest of (idx, src, chars) — detects replacements even if totals match.
        rows = conn.execute(
            "SELECT episode_idx, src, chars FROM transcripts ORDER BY episode_idx"
        ).fetchall()
    finally:
        conn.close()
    h = hashlib.sha256()
    for idx, src, c in rows:
        h.update(f"{idx}|{src}|{c}\n".encode())
    return {
        "rows": int(n),
        "chars": int(chars or 0),
        "maxUpdatedAt": updated,
        "bySrc": by_src,
        "digest": h.hexdigest()[:24],
        "youtubeChars": int((by_src.get("youtube") or {}).get("chars") or 0),
        "transcriptishChars": int(
            (by_src.get("transcript") or {}).get("chars", 0)
            + (by_src.get("stt") or {}).get("chars", 0)
            + (by_src.get("youtube") or {}).get("chars", 0)
        ),
    }


def load_stamp() -> dict | None:
    if not STAMP_PATH.exists():
        return None
    try:
        return json.loads(STAMP_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def write_stamp(fp: dict, *, reason: str) -> None:
    TABLES.mkdir(parents=True, exist_ok=True)
    payload = {
        **fp,
        "refreshedAt": datetime.now(timezone.utc).isoformat(),
        "reason": reason,
    }
    STAMP_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def run(cmd: list[str], *, cwd: Path = ROOT) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.check_call(cmd, cwd=str(cwd))


def remote_branch_exists(branch: str) -> bool:
    r = subprocess.run(
        ["git", "rev-parse", "--verify", f"refs/remotes/origin/{branch}"],
        cwd=str(REPO),
        capture_output=True,
    )
    if r.returncode == 0:
        return True
    subprocess.run(
        ["git", "fetch", "origin", branch, "--depth", "1"],
        cwd=str(REPO),
        capture_output=True,
    )
    r2 = subprocess.run(
        ["git", "rev-parse", "--verify", f"refs/remotes/origin/{branch}"],
        cwd=str(REPO),
        capture_output=True,
    )
    return r2.returncode == 0


def adopt_remote_store(branch: str) -> bool:
    """Merge transcripts from origin/<branch> into the local store."""
    if not remote_branch_exists(branch):
        print(f"adopt: origin/{branch} not found — skip", flush=True)
        return False
    from transcript_store import (
        connect,
        ensure_sqlite_materialized,
        upsert_full,
    )

    ref = f"origin/{branch}"
    tmp = REPO / ".theme-refresh-tmp"
    tmp.mkdir(exist_ok=True)
    for old in tmp.iterdir():
        old.unlink()
    listing = subprocess.run(
        ["git", "ls-tree", "--name-only", ref, "pocketcasts-history/transcripts/"],
        cwd=str(REPO), capture_output=True, text=True,
    ).stdout.split()
    names = [
        rel for rel in listing
        if Path(rel).name == "full.sqlite.gz" or Path(rel).name.startswith("full.sqlite.gz.")
    ]
    if not names:
        print("adopt: remote has no transcript archive — skip", flush=True)
        return False
    for rel in names:
        (tmp / Path(rel).name).write_bytes(
            subprocess.check_output(["git", "show", f"{ref}:{rel}"], cwd=str(REPO))
        )
    remote_db = tmp / "full.sqlite"
    if not ensure_sqlite_materialized(remote_db):
        print("adopt: cannot read remote sqlite — skip", flush=True)
        return False

    ensure_sqlite_materialized(DB_PATH)
    local_fp = fingerprint(DB_PATH)
    remote_fp = fingerprint(remote_db)
    print(
        f"adopt: local youtubeChars={local_fp.get('youtubeChars')} "
        f"digest={local_fp.get('digest')} | remote youtubeChars="
        f"{remote_fp.get('youtubeChars')} digest={remote_fp.get('digest')}",
        flush=True,
    )
    if remote_fp.get("transcriptishChars", 0) <= local_fp.get("transcriptishChars", 0):
        print("adopt: remote not richer — keep local store", flush=True)
        return False

    episodes = json.loads((TABLES / "episodes.json").read_text(encoding="utf-8"))
    index: dict[tuple[str, str], int] = {}
    for i, ep in enumerate(episodes):
        index.setdefault(((ep.get("p") or "").strip().lower(), (ep.get("e") or "").strip().lower()), i)
    src_conn = sqlite3.connect(remote_db)
    dst = connect(DB_PATH)
    merged = 0
    try:
        have = {
            ((p or "").strip().lower(), (e or "").strip().lower()): (i, int(c or 0))
            for i, p, e, c in dst.execute("SELECT episode_idx, podcast, episode, chars FROM transcripts")
        }
        for p, e, src, url, chars, text in src_conn.execute(
            "SELECT podcast, episode, src, url, chars, text FROM transcripts"
        ):
            key = ((p or "").strip().lower(), (e or "").strip().lower())
            if key not in index:
                continue
            cur = have.get(key)
            if cur and cur[1] >= int(chars or 0):
                continue
            idx = cur[0] if cur else index[key]
            ep = episodes[idx]
            merged += int(upsert_full(dst, idx, text, src=src, podcast=ep.get("p"), episode=ep.get("e"), url=url))
        dst.commit()
    finally:
        src_conn.close()
        dst.close()
    print(f"adopt: merged {merged} transcripts", flush=True)
    return merged > 0


def word_cloud_stale() -> bool:
    from transcript_store import content_digest

    path = TABLES / "word-cloud.json"
    if not path.exists():
        return True
    meta = json.loads(path.read_text(encoding="utf-8")).get("meta") or {}
    from episode_index_align import episode_digest

    episodes = json.loads((TABLES / "episodes.json").read_text(encoding="utf-8"))
    return (
        bool(meta.get("needsFullRebuild"))
        or meta.get("indexedEpisodeDigest") != episode_digest(episodes)
        or meta.get("transcriptDigest") != content_digest(DB_PATH)
    )


def publish_tables() -> None:
    run([sys.executable, str(SCRIPTS / "sync_docs_tables.py")], cwd=REPO)
    standalone = ROOT / "build-standalone.py"
    if standalone.exists():
        run([sys.executable, str(standalone)])


def rebuild() -> None:
    run([sys.executable, str(SCRIPTS / "rebuild_theme_hierarchy.py")])
    if word_cloud_stale():
        run([sys.executable, str(SCRIPTS / "build_word_cloud.py")])
    publish_tables()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--adopt-remote-branch",
        default="",
        help="If set, pull a richer transcript store from origin/<branch> first.",
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help="Rebuild even when the fingerprint matches the stamp.",
    )
    ap.add_argument(
        "--skip-export",
        action="store_true",
        help="Do not re-export followed-show transcript folders.",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Print fingerprint / decide only; do not rebuild or write stamp.",
    )
    ap.add_argument(
        "--private-store",
        default="",
        help="Path to the private transcript repository. Full text stays there.",
    )
    args = ap.parse_args()

    sys.path.insert(0, str(SCRIPTS))
    from episode_index_align import alignment_errors, episode_digest
    from followed_shows import discover_followed_shows, write_followed_registry
    from publish_followed_transcripts import export_followed, import_folder_transcripts
    from transcript_store import connect, ensure_sqlite_materialized, repair_episode_indices, persist_sqlite_archive

    private_store = (args.private_store or "").strip()
    if private_store:
        from import_private_transcripts import build_working_db
        from transcript_store import PRIVATE_WORKING_DB

        build_working_db(Path(private_store))
        os.environ["LISTENING_LOG_TRANSCRIPT_DB"] = str(PRIVATE_WORKING_DB)
        args.skip_export = True

    if not ensure_sqlite_materialized():
        print("transcript store missing", flush=True)
        return 1

    adopted = False
    if args.adopt_remote_branch and not args.dry_run:
        adopted = adopt_remote_store(args.adopt_remote_branch.strip())

    episodes = json.loads((TABLES / "episodes.json").read_text(encoding="utf-8"))
    followed = discover_followed_shows()
    imported = 0
    if not args.dry_run:
        conn = connect()
        try:
            repair_episode_indices(conn, episodes)
        finally:
            conn.close()
        # Folder-only transcripts must reach the store before stats are built.
        imported = import_folder_transcripts(followed) if followed else 0
        print(f"imported_from_folders={imported}", flush=True)

    fp = fingerprint()
    episode_fp = {
        "episodeCount": len(episodes),
        "episodeDigest": episode_digest(episodes),
    }
    stamp = load_stamp()
    theme_errors = alignment_errors(TABLES, episodes)
    same_store = (
        stamp is not None
        and stamp.get("digest") == fp.get("digest")
        and stamp.get("chars") == fp.get("chars")
    )
    same_episodes = (
        stamp is not None
        and stamp.get("episodeDigest") == episode_fp["episodeDigest"]
        and int(stamp.get("episodeCount") or 0) == episode_fp["episodeCount"]
    )
    same = same_store and same_episodes and not theme_errors
    cloud_stale = word_cloud_stale()
    print(
        json.dumps(
            {
                "fingerprint": fp,
                "episodeFingerprint": episode_fp,
                "stampDigest": (stamp or {}).get("digest"),
                "stampEpisodeDigest": (stamp or {}).get("episodeDigest"),
                "themeAlignmentErrors": theme_errors,
                "same": same,
                "wordCloudStale": cloud_stale,
                "adopted": adopted,
            },
            indent=2,
        )
    )

    if same and not args.force and not adopted:
        if not cloud_stale:
            print("unchanged — themes already match transcript store and episodes.json", flush=True)
            return 0
        if args.dry_run:
            print("dry-run — would rebuild word cloud", flush=True)
            return 0
        run([sys.executable, str(SCRIPTS / "build_word_cloud.py")])
        publish_tables()
        if not private_store:
            persist_sqlite_archive()
        print("refreshed word cloud", flush=True)
        return 0

    if args.dry_run:
        print("dry-run — would rebuild themes", flush=True)
        return 0

    if args.force:
        reason = "force"
    elif adopted:
        reason = "adopted-remote"
    elif theme_errors or not same_episodes:
        reason = "episodes-changed"
    else:
        reason = "store-changed"
    rebuild()
    # Keep public show folders aligned with the store the stats just used.
    if followed and not args.skip_export:
        export_followed(followed)
        write_followed_registry(followed)
    if not private_store:
        persist_sqlite_archive()
    episodes = json.loads((TABLES / "episodes.json").read_text(encoding="utf-8"))
    write_stamp(
        {
            **fingerprint(),
            "episodeCount": len(episodes),
            "episodeDigest": episode_digest(episodes),
        },
        reason=reason,
    )
    print(f"refreshed themes ({reason})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
