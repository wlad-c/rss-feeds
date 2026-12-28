#!/usr/bin/env python3
"""Keep followed-show transcripts in sqlite, the public folder, and site stats.

For every show that already has published transcripts:
  1. Import any folder .txt that has no full transcript in sqlite.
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

from export_transcripts import (  # noqa: E402
    PUBLIC_SOURCES,
    episode_filename,
    episodes_from_folder,
    export_show,
    rebuild_all,
    show_slug,
)
from followed_shows import (  # noqa: E402
    DOCS_TRANSCRIPTS,
    discover_followed_shows,
    whisper_model,
    write_followed_registry,
)
from harvest_show_transcripts import main as harvest_main  # noqa: E402
from refresh_themes_from_transcripts import main as refresh_main  # noqa: E402
from transcript_store import (  # noqa: E402
    DB_PATH,
    TABLES,
    connect,
    ensure_sqlite_materialized,
    repair_episode_indices,
    persist_sqlite_archive,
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


def _identity(podcast: str | None, episode: str | None) -> tuple[str, str]:
    return (" ".join((podcast or "").casefold().split()), " ".join((episode or "").casefold().split()))


def import_folder_transcripts(
    shows: list[str],
    *,
    docs_root: Path = DOCS_TRANSCRIPTS,
    episodes: list[dict] | None = None,
    db_path: Path = DB_PATH,
) -> int:
    """Copy published folder text into sqlite when the store is missing it."""
    if episodes is None:
        ensure_sqlite_materialized(db_path)
        episodes = json.loads((TABLES / "episodes.json").read_text(encoding="utf-8"))
    conn = connect(db_path)
    imported = 0
    try:
        stored = {
            idx: (_identity(p, e), src, int(chars or 0))
            for idx, p, e, src, chars in conn.execute(
                "SELECT episode_idx, podcast, episode, src, chars FROM transcripts"
            )
        }
        good = {
            ident for ident, src, chars in stored.values()
            if src in PUBLIC_SOURCES and chars >= MIN_CHARS
        }
        for show in shows:
            folder = docs_root / show_slug(show)
            if not folder.is_dir():
                continue
            by_key: dict[tuple[str, str], int] = {}
            by_name: dict[str, int] = {}
            for i, ep in enumerate(episodes):
                if (ep.get("p") or "") != show:
                    continue
                by_key.setdefault((ep.get("d") or "", ep.get("e") or ""), i)
                by_name.setdefault(episode_filename(ep), i)
            unmatched = 0
            for item in episodes_from_folder(folder, show):
                idx = by_key.get((item["date"], item["title"]))
                if idx is None:
                    idx = by_name.get(item["file"])
                if idx is None:
                    unmatched += 1
                    continue
                text = item["text"].strip()
                if len(text) < MIN_CHARS:
                    continue
                ep = episodes[idx]
                ident = _identity(ep.get("p"), ep.get("e"))
                current = stored.get(idx)
                if current and current[0] == ident and current[1] in PUBLIC_SOURCES and current[2] >= MIN_CHARS:
                    continue
                if not current and ident in good:
                    continue
                if upsert_full(
                    conn,
                    idx,
                    text,
                    src="transcript",
                    podcast=ep.get("p"),
                    episode=ep.get("e"),
                    url=None,
                ):
                    stored[idx] = (ident, "transcript", len(text))
                    good.add(ident)
                    imported += 1
            if unmatched:
                print(f"{show}: {unmatched} folder transcripts match no listen", flush=True)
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

    imported = 0
    if not args.dry_run:
        if not ensure_sqlite_materialized():
            print("transcript store missing", flush=True)
            return 1
        episodes = json.loads((TABLES / "episodes.json").read_text(encoding="utf-8"))
        conn = connect()
        try:
            repair_episode_indices(conn, episodes)
        finally:
            conn.close()
        imported = import_folder_transcripts(shows)
    print(f"imported_from_folders={imported}", flush=True)

    harvest_rc = 0
    if not args.skip_harvest:
        harvest_args = [
            "--shows",
            *shows,
            "--max-episodes",
            str(args.max_episodes),
            "--model",
            whisper_model(shows),
        ]
        if args.dry_run:
            harvest_args.append("--dry-run")
        else:
            harvest_args.append("--no-gzip")
        try:
            harvest_rc = harvest_main_with(harvest_args)
        except Exception as exc:  # noqa: BLE001
            # Still publish what was imported if harvesting breaks.
            print(f"harvest failed: {exc}", flush=True)
            harvest_rc = 1

    if args.dry_run:
        return harvest_rc

    exported = export_followed(shows)
    print(json.dumps({"exported": exported}, ensure_ascii=False), flush=True)

    theme_rc = 0 if args.skip_themes else refresh_with(["--skip-export"])
    persist_sqlite_archive()
    if theme_rc:
        return theme_rc
    if harvest_rc:
        print(f"harvest exited {harvest_rc}; published imported transcripts anyway", flush=True)
    return 0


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
