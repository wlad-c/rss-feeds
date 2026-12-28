#!/usr/bin/env python3
"""Sanity checks for transcript folder slugs and NotebookLM overall packing."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from export_transcripts import (  # noqa: E402
    NOTEBOOKLM_WORD_CAP,
    pack_overall_parts,
    show_slug,
    slug,
)


def test_slugs() -> None:
    assert show_slug("Xadrez Verbal") == "xadrez-verbal"
    assert show_slug("Up First from NPR") == "up-first-from-npr"
    assert show_slug("Bridget's Kerusi Panas") == "bridgets-kerusi-panas"
    assert show_slug("Curtin’s Cast") == "curtins-cast"
    assert slug("Xadrez Verbal #488 G-20") == "Xadrez_Verbal_488_G-20"


def test_pack_respects_word_cap() -> None:
    episodes = []
    for i in range(6):
        episodes.append(
            {
                "date": f"2020-01-0{i+1}",
                "title": f"Ep {i}",
                "file": f"ep{i}.txt",
                "words": 200_000,
                "text": "word " * 200_000,
            }
        )
    # newest-first input, same as the show index
    parts = pack_overall_parts(list(reversed(episodes)))
    assert parts, "expected at least one part"
    for part in parts:
        assert sum(ep["words"] for ep in part) <= NOTEBOOKLM_WORD_CAP
        dates = [ep["date"] for ep in part]
        assert dates == sorted(dates)
    packed = [ep["file"] for part in parts for ep in part]
    assert packed == [ep["file"] for ep in episodes]


def test_single_oversize_episode_kept() -> None:
    episodes = [
        {
            "date": "2020-01-01",
            "title": "Long",
            "file": "long.txt",
            "words": NOTEBOOKLM_WORD_CAP + 10,
            "text": "word",
        }
    ]
    parts = pack_overall_parts(episodes)
    assert len(parts) == 1
    assert parts[0][0]["file"] == "long.txt"


def test_catalog_links_only_to_shows() -> None:
    import tempfile

    import export_transcripts as et

    original = et.OUT
    with tempfile.TemporaryDirectory() as tmp:
        et.OUT = Path(tmp)
        try:
            folder = et.ensure_show_folder("The Daily")
            (folder / "2024-01-01_Ep.txt").write_text("hello world", encoding="utf-8")
            et.rebuild_show("The Daily")
            et.rebuild_show("7am")
            et.write_catalog({"the-daily": {"name": "The Daily"}, "7am": {"name": "7am"}})
            catalog = (et.OUT / "index.html").read_text(encoding="utf-8")
            assert 'href="the-daily/"' in catalog
            assert 'href="7am/"' in catalog
            assert "overall.html" not in catalog
            assert 'class="overall"' not in catalog
            for slug_name in ("the-daily", "7am"):
                show_page = (et.OUT / slug_name / "index.html").read_text(encoding="utf-8")
                assert 'href="overall.html"' in show_page
        finally:
            et.OUT = original


if __name__ == "__main__":
    test_catalog_links_only_to_shows()
    test_slugs()
    test_pack_respects_word_cap()
    test_single_oversize_episode_kept()
    print("ok")
