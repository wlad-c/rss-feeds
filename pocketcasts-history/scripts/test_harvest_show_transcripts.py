#!/usr/bin/env python3
"""Unit tests for show-transcript harvest helpers."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harvest_show_transcripts import (  # noqa: E402
    clip_id_from_url,
    match_feed_item,
    normalize,
)


def test_clip_id_from_omny_url() -> None:
    url = (
        "https://traffic.omny.fm/d/clips/"
        "de62ff84-6498-49d0-a266-a9d50120c712/"
        "189fdf10-6536-441e-95bb-ad1e0053c01b/"
        "4151846b-a650-4ac4-9b2c-b52300523bfc/audio.mp3"
        "?utm_source=Podcast"
    )
    assert clip_id_from_url(url) == "4151846b-a650-4ac4-9b2c-b52300523bfc"
    assert clip_id_from_url("") is None


def test_match_prefers_clip_id_over_title() -> None:
    item = {
        "title": "Highs and Lows of 2026",
        "norm": normalize("Highs and Lows of 2026"),
        "audio": (
            "https://traffic.omny.fm/d/clips/org/prog/"
            "4151846b-a650-4ac4-9b2c-b52300523bfc/audio.mp3"
        ),
        "transcripts": [],
    }
    feed = {
        "by_norm": {item["norm"]: item},
        "by_clip": {"4151846b-a650-4ac4-9b2c-b52300523bfc": item},
    }
    ep = {"e": "A completely different Pocket Casts title"}
    hit = match_feed_item(feed, ep, item["audio"])
    assert hit is item


def test_match_renamed_episode_by_audio_url() -> None:
    item = {
        "title": "Johor Hot Seats",
        "norm": normalize("Johor Hot Seats"),
        "audio": "https://api.spreaker.com/download/episode/72909112/johor.mp3",
        "transcripts": [],
    }
    feed = {"by_norm": {item["norm"]: item}, "by_clip": {}, "items": [item]}
    assert match_feed_item(feed, {"e": "Johor Hot Races"}, item["audio"]) is item


def test_match_title_when_clip_missing() -> None:
    item = {
        "title": "DAP Must Embrace Its Social Democratic Roots",
        "norm": normalize("DAP Must Embrace Its Social Democratic Roots"),
        "audio": "",
        "transcripts": [],
    }
    feed = {"by_norm": {item["norm"]: item}, "by_clip": {}}
    ep = {"e": "DAP Must Embrace is Social Democratic Roots"}
    # Typo in the listen row is not a substring of the RSS title, so this
    # particular mismatch stays unmatched unless audio/clip id is present.
    assert match_feed_item(feed, ep, "") is None
    ep_ok = {"e": "DAP Must Embrace Its Social Democratic Roots"}
    assert match_feed_item(feed, ep_ok, "") is item


def test_split_archive_round_trip() -> None:
    import sqlite3
    import tempfile

    import transcript_store

    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "full.sqlite"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE t(x TEXT)")
        conn.executemany("INSERT INTO t VALUES (?)", [(f"row {i}" * 20,) for i in range(2000)])
        conn.commit()
        conn.close()
        original = db.read_bytes()
        old = transcript_store.ARCHIVE_PART_BYTES
        transcript_store.ARCHIVE_PART_BYTES = 4096
        try:
            parts = transcript_store.persist_sqlite_archive(db)
        finally:
            transcript_store.ARCHIVE_PART_BYTES = old
        assert len(parts) > 1
        db.unlink()
        sqlite3.connect(db).execute("CREATE TABLE empty(x)").connection.close()
        assert transcript_store.ensure_sqlite_materialized(db)
        assert db.read_bytes() == original


def test_republished_item_needs_same_day_and_length() -> None:
    from harvest_show_transcripts import republished_item

    item = {"title": "Renamed", "pub": "2025-04-15", "secs": 2605}
    feed = {"items": [item]}
    assert republished_item(feed, {"pub": "2025-04-15", "dur": "43:25"}) is item
    assert republished_item(feed, {"pub": "2025-04-15", "dur": "30:00"}) is None
    assert republished_item(feed, {"pub": "2025-04-16", "dur": "43:25"}) is None


if __name__ == "__main__":
    test_republished_item_needs_same_day_and_length()
    test_split_archive_round_trip()
    test_clip_id_from_omny_url()
    test_match_prefers_clip_id_over_title()
    test_match_renamed_episode_by_audio_url()
    test_match_title_when_clip_missing()
    print("ok")
