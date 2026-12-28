#!/usr/bin/env python3
"""Checks for followed-show discovery and transcript import matching."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from followed_shows import (  # noqa: E402
    discover_followed_shows,
    whisper_language,
    whisper_model,
)
import export_transcripts  # noqa: E402
import transcript_store  # noqa: E402
from publish_followed_transcripts import episode_index, import_folder_transcripts  # noqa: E402


def test_discover_only_shows_with_transcripts() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "shows.json").write_text(
            json.dumps(
                {
                    "xadrez-verbal": {"name": "Xadrez Verbal"},
                    "the-daily": {"name": "The Daily"},
                }
            ),
            encoding="utf-8",
        )
        xv = root / "xadrez-verbal"
        xv.mkdir()
        (xv / "2026-12-19_episode.txt").write_text("transcript\n", encoding="utf-8")
        (xv / "xadrez-verbal-notebooklm-urls.txt").write_text("https://example\n", encoding="utf-8")
        daily = root / "the-daily"
        daily.mkdir()
        (daily / "index.html").write_text("stub\n", encoding="utf-8")
        assert discover_followed_shows(root) == ["Xadrez Verbal"]


def test_whisper_model_follows_language() -> None:
    assert whisper_language("Xadrez Verbal") == "pt"
    assert whisper_model(["Beyond the Ballot Box"]) == "small.en"
    assert whisper_model(["Beyond the Ballot Box", "Xadrez Verbal"]) == "small"


def test_episode_index_matches_show_date_title() -> None:
    episodes = [
        {"p": "Petit Journal", "d": "2026-12-01", "e": "One"},
        {"p": "Xadrez Verbal", "d": "2026-12-01", "e": "One"},
    ]
    assert episode_index(episodes, "Xadrez Verbal", "2026-12-01", "One") == 1
    assert episode_index(episodes, "Xadrez Verbal", "2026-12-02", "One") is None


def test_folder_only_transcripts_survive_export_and_import() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        docs = root / "docs"
        folder = docs / "the-daily"
        folder.mkdir(parents=True)
        episodes = [
            {"p": "The Daily", "d": "2026-12-02", "e": "Stored"},
            {"p": "The Daily", "d": "2026-12-01", "e": "Folder only"},
        ]
        eps_path = root / "episodes.json"
        eps_path.write_text(json.dumps(episodes), encoding="utf-8")
        db = root / "full.sqlite"
        conn = transcript_store.connect(db)
        transcript_store.upsert_full(conn, 0, "stored " * 400, src="stt", podcast="The Daily", episode="Stored")
        transcript_store.upsert_full(conn, 1, "notes " * 50, src="show-notes", podcast="The Daily", episode="Folder only")
        conn.commit()
        conn.close()
        name = export_transcripts.episode_filename(episodes[1])
        (folder / name).write_text("folder " * 400, encoding="utf-8")
        (folder / "2026-11-01_Unknown.txt").write_text("other " * 400, encoding="utf-8")

        saved = export_transcripts.OUT, export_transcripts.EPISODES, export_transcripts.DB
        export_transcripts.OUT, export_transcripts.EPISODES, export_transcripts.DB = docs, eps_path, db
        try:
            assert export_transcripts.export_show("The Daily") == 3
            assert (folder / name).exists()
            assert (folder / "2026-11-01_Unknown.txt").exists()
            kwargs = {"docs_root": docs, "episodes": episodes, "db_path": db}
            assert import_folder_transcripts(["The Daily"], **kwargs) == 1
            assert import_folder_transcripts(["The Daily"], **kwargs) == 0
            assert export_transcripts.export_show("The Daily") == 3
        finally:
            export_transcripts.OUT, export_transcripts.EPISODES, export_transcripts.DB = saved
        conn = transcript_store.connect(db)
        assert transcript_store.get_full(conn, 0)["src"] == "stt"
        assert transcript_store.get_full(conn, 1)["src"] == "transcript"
        conn.close()


def test_store_archive_round_trip() -> None:
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "full.sqlite"
        conn = transcript_store.connect(db)
        transcript_store.upsert_full(conn, 0, "hello world " * 500, src="stt", podcast="A", episode="B")
        conn.commit()
        conn.close()
        before = transcript_store.content_digest(db)
        old = transcript_store.ARCHIVE_PART_BYTES
        transcript_store.ARCHIVE_PART_BYTES = 128
        try:
            parts = transcript_store.persist_sqlite_archive(db)
            assert len(parts) > 1
            stamp = parts[0].stat().st_mtime_ns
            transcript_store.persist_sqlite_archive(db)
            assert parts[0].stat().st_mtime_ns == stamp
        finally:
            transcript_store.ARCHIVE_PART_BYTES = old
        db.unlink()
        assert transcript_store.ensure_sqlite_materialized(db)
        assert transcript_store.content_digest(db) == before


if __name__ == "__main__":
    test_folder_only_transcripts_survive_export_and_import()
    test_store_archive_round_trip()
    test_discover_only_shows_with_transcripts()
    test_whisper_model_follows_language()
    test_episode_index_matches_show_date_title()
    print("ok")
