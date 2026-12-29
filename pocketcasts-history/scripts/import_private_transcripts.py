#!/usr/bin/env python3
"""Build a local working transcript DB from the private store.

The public repository keeps its existing archive untouched. Theme and word-cloud
rebuilds read the overlay written here, then publish only derived tables.
"""

from __future__ import annotations

import argparse
import gzip
import json
import shutil
import sqlite3
import sys
from pathlib import Path

from transcript_store import (
    DB_PATH,
    PRIVATE_WORKING_DB,
    TABLES,
    connect,
    ensure_sqlite_materialized,
    upsert_full,
)


def _archive_parts(folder: Path) -> list[Path]:
    return sorted(folder.glob("full.sqlite.gz.part-*"))


def materialize_private_db(private_root: Path, dest: Path) -> Path:
    parts = _archive_parts(private_root / "transcripts")
    if not parts:
        raise SystemExit(f"no private transcript archive in {private_root}")
    joined = dest.with_name(dest.name + ".gz")
    try:
        with joined.open("wb") as out:
            for part in parts:
                with part.open("rb") as src:
                    shutil.copyfileobj(src, out, 1024 * 1024)
        tmp = dest.with_name(dest.name + ".tmp")
        with gzip.open(joined, "rb") as src, tmp.open("wb") as out:
            shutil.copyfileobj(src, out, 1024 * 1024)
        tmp.replace(dest)
    finally:
        joined.unlink(missing_ok=True)
    return dest


def build_working_db(private_root: Path, working: Path = PRIVATE_WORKING_DB) -> int:
    if not ensure_sqlite_materialized(DB_PATH):
        raise SystemExit("public transcript archive missing")
    working.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(DB_PATH, working)
    private_db = working.with_name("private-source.sqlite")
    materialize_private_db(private_root, private_db)
    episodes = json.loads((TABLES / "episodes.json").read_text(encoding="utf-8"))
    index: dict[tuple[str, str], int] = {}
    for i, ep in enumerate(episodes):
        key = ((ep.get("p") or "").strip().lower(), (ep.get("e") or "").strip().lower())
        if key[0] and key[1]:
            index.setdefault(key, i)
    src = sqlite3.connect(private_db)
    dst = connect(working)
    merged = 0
    try:
        for podcast, episode, src_name, url, text in src.execute(
            "SELECT podcast, episode, src, url, text FROM transcripts"
        ):
            key = ((podcast or "").strip().lower(), (episode or "").strip().lower())
            idx = index.get(key)
            if idx is None:
                continue
            ep = episodes[idx]
            merged += int(
                upsert_full(
                    dst,
                    idx,
                    text,
                    src=src_name,
                    podcast=ep.get("p"),
                    episode=ep.get("e"),
                    url=url,
                )
            )
        dst.commit()
    finally:
        src.close()
        dst.close()
        private_db.unlink(missing_ok=True)
    print(f"private overlay rows written={merged} working={working}", flush=True)
    return merged


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-store", required=True)
    args = parser.parse_args()
    build_working_db(Path(args.private_store))
    return 0


if __name__ == "__main__":
    sys.exit(main())
