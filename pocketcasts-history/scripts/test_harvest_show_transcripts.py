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


if __name__ == "__main__":
    test_clip_id_from_omny_url()
    test_match_prefers_clip_id_over_title()
    test_match_title_when_clip_missing()
    print("ok")
