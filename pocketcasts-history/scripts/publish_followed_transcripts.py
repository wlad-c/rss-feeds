#!/usr/bin/env python3
"""Keep followed-show transcripts in sqlite, the public folder, and site stats.

For every show that already has published transcripts:
  1. Import any folder .txt that is missing or longer than the sqlite row.
  2. Harvest publisher transcripts or Whisper STT for listens still missing text.
  3. Export sqlite rows back into docs/transcripts/<show-slug>/.
  4. Rebuild themes, notes, and word-cloud tables used by the Listening Log.

Usage:
  python3 scripts/publish_followed_transcripts.py
  python3 scripts/publish_followed_transcripts.py --max-episodes 4 --skip-harvest
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

from export_transcripts import export_show, rebuild_all, show_slug  # noqa: E402
from followed_shows import (  # noqa: E402
    DOCS_TRANSCRIPTS,
    discover_followed_shows,
    episode_transcripts,
    whisper_model,
    write_followed_registry,
)
from harvest_show_transcripts import main as harvest_main  # noqa: E402
from refresh_themes_from_transcripts import fingerprint  # noqa: E402
from refresh_themes_from_transcripts import main as refresh_main  # noqa: E402
from transcript_store import (  # noqa: E402
    TABLES,
    connect,
    ensure_sqlite_materialized,
    get_full,
    persist_sqlite_archive,
    repair_episode_indices,
    upsert_full,
)

ROOT = SCRIPTS.parent
MIN_CHARS = 2000


def episode_index(episodes: list[dict], show: str, date: str, title: str) -> int | None:
    for i, ep in enumerate(episodes):
        if (ep.get("p") or "") != show:
            continue
        if (ep.get("d") or "") == date and (ep.get("e") or "") == title:
            return i
    return None


def import_folder_transcripts(shows: list[str]) -> int:
    """Copy published folder text into sqlite when the store is missing it."""
    ensure_sqlite_materialized()
    episodes = json.loads((TABLES / "episodes.json").read_text(encoding="utf-8"))
    conn = connect()
    imported = 0
    try:
        repair_episode_indices(conn, episodes)
        for show in shows:
            folder = DOCS_TRANSCRIPTS / show_slug(show)
            manifest_path = folder / "manifest.json"
            by_file = {}
            if manifest_path.exists():
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                by_file = {
                    item.get("file"): item
                    for item in manifest.get("episodes") or []
                    if item.get("file")
                }
            for path in episode_transcripts(folder):
                meta = by_file.get(path.name) or {}
                date = meta.get("date") or path.name[:10]
                title = meta.get("title") or ""
                if not title:
                    continue
                idx = episode_index(episodes, show, date, title)
                if idx is None:
                    continue
                text = path.read_text(encoding="utf-8").strip()
                if len(text) < MIN_CHARS:
                    continue
                current = get_full(
                    conn,
                    idx,
                    expect_podcast=show,
                    expect_episode=title,
                    identity_fallback=True,
                )
                if current and (
                    int(current.get("chars") or 0) >= len(text)
                    or (
                        current.get("src") in ("transcript", "stt", "youtube")
                        and int(current.get("chars") or 0) >= MIN_CHARS
                    )
                ):
                    continue
                if upsert_full(
                    conn,
                    idx,
                    text,
                    src="transcript",
                    podcast=show,
                    episode=title,
                    url=None,
                ):
                    imported += 1
        conn.commit()
    finally:
        conn.close()
    return imported


def export_followed(shows: list[str]) -> dict[str, int]:
    # Never let an older store wipe transcripts that only exist in a folder.
    import_folder_transcripts(shows)
    counts = {}
    for show in shows:
        counts[show] = export_show(show)
    rebuild_all(only=shows)
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--max-episodes", type=int, default=4)
    ap.add_argument("--skip-harvest", action="store_true")
    ap.add_argument("--skip-themes", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    shows = discover_followed_shows()
    write_followed_registry(shows)
    print(json.dumps({"followed": shows}, ensure_ascii=False), flush=True)
    if not shows:
        print("no followed shows", flush=True)
        return 0

    imported = 0 if args.dry_run else import_folder_transcripts(shows)
    print(f"imported_from_folders={imported}", flush=True)
    before = {} if args.dry_run else fingerprint()

    harvest_rc = 0
    if not args.skip_harvest:
        harvest_args = [
            "--shows",
            *shows,
            "--max-episodes",
            str(args.max_episodes),
            "--model",
            whisper_model(shows),
            "--no-gzip",
        ]
        if args.dry_run:
            harvest_args.append("--dry-run")
        harvest_rc = harvest_main_with(harvest_args)

    if args.dry_run:
        return harvest_rc

    changed = bool(imported) or fingerprint().get("digest") != before.get("digest")
    if not changed:
        print("no new transcripts", flush=True)
        return harvest_rc

    exported = export_followed(shows)
    print(json.dumps({"exported": exported}, ensure_ascii=False), flush=True)
    persist_sqlite_archive()

    if not args.skip_themes:
        theme_rc = refresh_with(["--force", "--skip-export"])
        if theme_rc:
            return theme_rc
    return harvest_rc


def harvest_main_with(harvest_args: list[str]) -> int:
    old = sys.argv
    try:
        sys.argv = ["harvest_show_transcripts.py", *harvest_args]
        return int(harvest_main() or 0)
    finally:
        sys.argv = old


def refresh_with(refresh_args: list[str]) -> int:
    old = sys.argv
    try:
        sys.argv = ["refresh_themes_from_transcripts.py", *refresh_args]
        return int(refresh_main() or 0)
    finally:
        sys.argv = old


if __name__ == "__main__":
    raise SystemExit(main())
