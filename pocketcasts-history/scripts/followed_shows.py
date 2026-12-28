#!/usr/bin/env python3
"""Shows whose transcripts should keep publishing without a manual export.

A show is followed once its docs/transcripts/<slug>/ folder has at least one
episode transcript. New listens for those shows are harvested, written to
full.sqlite, exported back to the folder, and folded into Listening Log stats.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DOCS_TRANSCRIPTS = REPO / "docs" / "transcripts"
FOLLOWED_PATH = DOCS_TRANSCRIPTS / "followed-shows.json"

SHOW_LANGUAGE = {
    "Are We OK?": "en",
    "Australia in the World": "en",
    "Asia Geopolitics": "en",
    "Beyond the Ballot Box": "en",
    "Bridget's Kerusi Panas": "en",
    "Lowy Institute": "en",
    "O Assunto": "pt",
    "Petit Journal": "pt",
    "Xadrez Verbal": "pt",
}


def load_show_names(docs_root: Path = DOCS_TRANSCRIPTS) -> dict[str, str]:
    path = docs_root / "shows.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        slug: (meta.get("name") or slug)
        for slug, meta in data.items()
        if isinstance(meta, dict)
    }


def episode_transcripts(folder: Path) -> list[Path]:
    files = []
    for path in folder.glob("*.txt"):
        if path.name.startswith("overall") or path.name.endswith("-notebooklm-urls.txt"):
            continue
        files.append(path)
    return files


def discover_followed_shows(docs_root: Path = DOCS_TRANSCRIPTS) -> list[str]:
    names = load_show_names(docs_root)
    found: list[str] = []
    if not docs_root.exists():
        return found
    for folder in sorted(p for p in docs_root.iterdir() if p.is_dir()):
        if not episode_transcripts(folder):
            continue
        found.append(names.get(folder.name) or folder.name)
    return found


def whisper_language(show: str) -> str | None:
    return SHOW_LANGUAGE.get(show)


def whisper_model(shows: list[str]) -> str:
    languages = {whisper_language(show) for show in shows}
    if languages and languages <= {"en"}:
        return "small.en"
    return "small"


def write_followed_registry(
    shows: list[str], docs_root: Path = DOCS_TRANSCRIPTS
) -> Path:
    docs_root.mkdir(parents=True, exist_ok=True)
    path = docs_root / "followed-shows.json"
    payload = {
        "shows": shows,
        "note": (
            "Shows with published transcripts. New listens are harvested "
            "automatically into full.sqlite, the show folder, and Listening Log stats."
        ),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    shows = discover_followed_shows()
    write_followed_registry(shows)
    print("\n".join(shows))
