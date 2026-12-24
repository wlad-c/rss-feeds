#!/usr/bin/env python3
"""Regression tests for episode theme assignment."""

from __future__ import annotations

import unittest

from rebuild_theme_hierarchy import GEO_RE, matches, primary_evidence, tag_episode


def geo_for(title: str, show: str) -> dict[str, bool]:
    title_show = f"{title}\n{show}\n"
    return {k: matches(rs, title_show) for k, rs in GEO_RE.items()}


class ThemeTaggingTests(unittest.TestCase):
    def test_title_fallback_ignores_show_name_tokens(self) -> None:
        text, src, _long = primary_evidence(
            0,
            {},
            {},
            "The Cost of Resistance\nBeyond the Ballot Box\n",
            ep_p="Beyond the Ballot Box",
            ep_e="The Cost of Resistance",
            title_only="The Cost of Resistance",
        )
        self.assertEqual(src, "title")
        self.assertNotIn("ballot", text.casefold())

    def test_nickel_episode_is_not_brazilian_or_indonesian_election(self) -> None:
        title = "The Cost of Resistance: Women Fighting Indonesia's Nickel Industry"
        show = "Beyond the Ballot Box"
        hits = tag_episode(
            title_show=f"{title}\n{show}\n",
            primary=title,
            primary_long=False,
            show=show,
            geo_hit=geo_for(title, show),
        )
        self.assertIn("my-government", hits)
        self.assertFalse(any(tid.startswith("br-") for tid in hits))
        self.assertNotIn("id-elections", hits)
        self.assertNotIn("my-elections", hits)

    def test_pakatan_title_keeps_malaysian_election_tags(self) -> None:
        title = "What's Behind Pakatan Harapan's Losing Streak?"
        show = "Beyond the Ballot Box"
        hits = tag_episode(
            title_show=f"{title}\n{show}\n",
            primary=title,
            primary_long=False,
            show=show,
            geo_hit=geo_for(title, show),
        )
        self.assertIn("my-government", hits)
        self.assertIn("my-elections", hits)
        self.assertFalse(any(tid.startswith("br-") for tid in hits))


if __name__ == "__main__":
    unittest.main()
