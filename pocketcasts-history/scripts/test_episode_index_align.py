#!/usr/bin/env python3
"""Regression tests for episode index realignment."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from episode_index_align import (
    alignment_errors,
    episode_digest,
    old_to_new_index_map,
    realign_index_artifacts,
    remap_parallel_rows,
    remap_word_cloud,
)


def ep(t: str, p: str, e: str) -> dict:
    return {"t": t, "p": p, "e": e, "d": t[:10]}


class EpisodeIndexAlignTests(unittest.TestCase):
    def setUp(self) -> None:
        self.old = [
            ep("2026-10-28 08:00:00", "Boletim Folha", "Lula no Itamaraty"),
            ep("2026-10-28 07:00:00", "Beyond the Ballot Box", "Pakatan Harapan"),
            ep("2026-10-27 09:00:00", "The Daily", "Midterms"),
        ]
        self.new = [
            ep(
                "2026-12-20 10:00:00",
                "Beyond the Ballot Box",
                "The Cost of Resistance: Women Fighting Indonesia's Nickel Industry",
            ),
            *self.old,
        ]
        self.old_themes = [
            ["br-government", "br-elections"],
            ["my-government", "my-elections"],
            ["us-government"],
        ]

    def test_prepend_maps_old_rows_forward(self) -> None:
        mapping = old_to_new_index_map(self.old, self.new)
        self.assertEqual(mapping, {0: 1, 1: 2, 2: 3})

    def test_theme_rows_follow_identity_not_index(self) -> None:
        remapped = remap_parallel_rows(
            self.old, self.new, self.old_themes, list
        )
        self.assertEqual(len(remapped), 4)
        self.assertEqual(remapped[0], [])
        self.assertEqual(remapped[1], ["br-government", "br-elections"])
        self.assertEqual(remapped[2], ["my-government", "my-elections"])
        self.assertEqual(remapped[3], ["us-government"])
        # The bug: reading old index 0 against the new list would paint
        # Brazilian tags onto the Indonesian nickel episode.
        self.assertNotEqual(remapped[0], self.old_themes[0])

    def test_word_cloud_indices_follow_identity(self) -> None:
        doc = {
            "meta": {"episodeCount": 3},
            "terms": [{"w": "Brazil", "eps": 1, "i": [0]}, {"w": "Malaysia", "eps": 1, "i": [1]}],
        }
        remapped = remap_word_cloud(self.old, self.new, doc)
        self.assertEqual(remapped["meta"]["episodeCount"], 4)
        self.assertTrue(remapped["meta"]["needsFullRebuild"])
        by_word = {t["w"]: t["i"] for t in remapped["terms"]}
        self.assertEqual(by_word["Brazil"], [1])
        self.assertEqual(by_word["Malaysia"], [2])

    def test_alignment_errors_detect_stale_theme_length(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tables = Path(tmp)
            (tables / "episodes.json").write_text(
                json.dumps(self.new), encoding="utf-8"
            )
            (tables / "episode-themes.json").write_text(
                json.dumps(self.old_themes), encoding="utf-8"
            )
            (tables / "episode-theme-weights.json").write_text(
                json.dumps([{"br-government": 1}, {"my-government": 1}, {"us-government": 1}]),
                encoding="utf-8",
            )
            (tables / "themes.json").write_text(
                json.dumps({"meta": {"totalEpisodes": 3}, "themes": []}),
                encoding="utf-8",
            )
            errors = alignment_errors(tables, self.new)
            self.assertTrue(any("episode-themes.json length" in e for e in errors))
            self.assertTrue(any("totalEpisodes" in e for e in errors))

    def test_realign_writes_matching_lengths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tables = Path(tmp)
            (tables / "episode-themes.json").write_text(
                json.dumps(self.old_themes), encoding="utf-8"
            )
            (tables / "episode-theme-weights.json").write_text(
                json.dumps(
                    [
                        {"br-government": 0.5, "br-elections": 0.5},
                        {"my-government": 0.5, "my-elections": 0.5},
                        {"us-government": 1},
                    ]
                ),
                encoding="utf-8",
            )
            (tables / "word-cloud.json").write_text(
                json.dumps(
                    {
                        "meta": {"episodeCount": 3},
                        "terms": [{"w": "Brazil", "eps": 1, "i": [0]}],
                    }
                ),
                encoding="utf-8",
            )
            (tables / "notes.json").write_text(
                json.dumps(
                    {
                        "0": {
                            "p": "Boletim Folha",
                            "e": "Lula no Itamaraty",
                            "text": "nota",
                        }
                    }
                ),
                encoding="utf-8",
            )
            stats = realign_index_artifacts(self.old, self.new, tables)
            self.assertTrue(stats["themesRemapped"])
            themes = json.loads((tables / "episode-themes.json").read_text())
            self.assertEqual(len(themes), 4)
            self.assertEqual(themes[0], [])
            self.assertEqual(themes[2], ["my-government", "my-elections"])
            notes = json.loads((tables / "notes.json").read_text())
            self.assertIn("1", notes)
            self.assertEqual(notes["1"]["p"], "Boletim Folha")
            wc = json.loads((tables / "word-cloud.json").read_text())
            self.assertEqual(wc["terms"][0]["i"], [1])
            self.assertEqual(wc["meta"]["episodeCount"], 4)
            self.assertEqual(
                json.loads((tables / "episode-index-stamp.json").read_text())[
                    "episodeDigest"
                ],
                episode_digest(self.new),
            )


if __name__ == "__main__":
    unittest.main()
