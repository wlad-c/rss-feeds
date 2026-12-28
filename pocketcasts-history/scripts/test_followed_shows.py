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
from publish_followed_transcripts import episode_index  # noqa: E402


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


if __name__ == "__main__":
    test_discover_only_shows_with_transcripts()
    test_whisper_model_follows_language()
    test_episode_index_matches_show_date_title()
    print("ok")
