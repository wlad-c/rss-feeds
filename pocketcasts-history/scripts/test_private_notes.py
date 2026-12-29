#!/usr/bin/env python3
"""notes.json must not publish full-transcript snippets."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from transcript_store import connect, write_slim_notes


class PrivateNotesTests(unittest.TestCase):
    def test_transcript_rows_keep_flags_without_text(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "full.sqlite"
            conn = connect(db)
            conn.execute(
                """
                INSERT INTO transcripts(episode_idx, podcast, episode, src, url, chars, text)
                VALUES (0, 'The Daily', 'Example', 'stt', 'https://example.test', 2400, ?)
                """,
                ("secret transcript text " * 40,),
            )
            conn.execute(
                """
                INSERT INTO transcripts(episode_idx, podcast, episode, src, url, chars, text)
                VALUES (1, 'The Daily', 'Notes only', 'show-notes', '', 80, ?)
                """,
                ("Publisher show notes stay searchable.",),
            )
            conn.commit()
            notes_path = root / "notes.json"
            write_slim_notes(conn, notes_path, root / "notes-meta.json", total_episodes=2)
            conn.close()
            notes = json.loads(notes_path.read_text(encoding="utf-8"))
            self.assertEqual(notes["0"]["src"], "stt")
            self.assertEqual(notes["0"]["text"], "")
            self.assertEqual(notes["0"]["chars"], 2400)
            self.assertTrue(notes["0"]["full"])
            self.assertIn("Publisher show notes", notes["1"]["text"])


if __name__ == "__main__":
    unittest.main()
