#!/usr/bin/env python3
"""Regression tests for word-cloud duplicate collapsing."""

from __future__ import annotations

import unittest

from build_word_cloud import collapse_duplicate_terms, collapse_word_cloud_doc


class WordCloudDedupeTests(unittest.TestCase):
    def test_surname_folds_into_full_person_name(self) -> None:
        merged = {
            "trump": {1, 2, 3},
            "donald trump": {2, 4},
            "biden": {5},
            "joe biden": {5, 6},
            "bolsonaro": {7},
            "flavio bolsonaro": {8},
        }
        display = {key: key for key in merged}
        collapsed, labels = collapse_duplicate_terms(merged, display)
        self.assertEqual(collapsed["donald trump"], {1, 2, 3, 4})
        self.assertEqual(collapsed["joe biden"], {5, 6})
        self.assertNotIn("trump", collapsed)
        self.assertNotIn("biden", collapsed)
        self.assertEqual(collapsed["bolsonaro"], {7})
        self.assertEqual(collapsed["flavio bolsonaro"], {8})
        self.assertEqual(labels["donald trump"], "Donald Trump")

    def test_aliases_demonyms_and_plurals_merge(self) -> None:
        doc = {
            "meta": {},
            "terms": [
                {"w": "China", "eps": 2, "i": [1, 2]},
                {"w": "china's", "eps": 1, "i": [3]},
                {"w": "chinese", "eps": 1, "i": [2]},
                {"w": "election", "eps": 2, "i": [1, 4]},
                {"w": "elections", "eps": 1, "i": [5]},
                {"w": "climate", "eps": 1, "i": [6]},
                {"w": "Climate Change", "eps": 2, "i": [6, 7]},
                {"w": "World War", "eps": 1, "i": [8]},
                {"w": "war", "eps": 1, "i": [9]},
            ],
        }
        out = collapse_word_cloud_doc(doc)
        by_label = {term["w"]: term for term in out["terms"]}
        self.assertEqual(by_label["China"]["i"], [1, 2, 3])
        self.assertNotIn("chinese", {term["w"].casefold() for term in out["terms"]})
        self.assertEqual(by_label["election"]["i"], [1, 4, 5])
        self.assertEqual(by_label["Climate Change"]["i"], [6, 7])
        self.assertIn("World War", by_label)
        self.assertIn("war", {term["w"].casefold() for term in out["terms"]})


if __name__ == "__main__":
    unittest.main()
