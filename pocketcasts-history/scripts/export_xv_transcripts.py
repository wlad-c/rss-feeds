#!/usr/bin/env python3
"""Export full Xadrez Verbal transcripts into docs/transcripts for reading."""
from __future__ import annotations

import html
import json
import re
import sqlite3
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
EPISODES = ROOT / "tables" / "episodes.json"
DB = ROOT / "transcripts" / "full.sqlite"
OUT = REPO / "docs" / "transcripts"
MIN_CHARS = 2000


def slug(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = text.replace("/", "-").replace("–", "-").replace("—", "-")
    text = re.sub(r"[^\w.\-]+", "_", text, flags=re.UNICODE)
    text = re.sub(r"_+", "_", text).strip("._")
    return text[:120] or "episode"


def main() -> None:
    episodes = json.loads(EPISODES.read_text())
    conn = sqlite3.connect(DB)
    rows = []
    for idx, ep in enumerate(episodes):
        if ep.get("p") != "Xadrez Verbal":
            continue
        hit = conn.execute(
            "SELECT src, chars, episode, text FROM transcripts WHERE episode_idx=?",
            (idx,),
        ).fetchone()
        if not hit or hit[2] != ep.get("e") or (hit[1] or 0) < MIN_CHARS:
            continue
        if hit[0] not in ("youtube", "stt", "transcript"):
            continue
        rows.append((ep, hit[3], hit[0], hit[1]))
    conn.close()

    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.txt"):
        old.unlink()

    items = []
    for ep, text, src, chars in rows:
        name = f"{ep.get('d')}_{slug(ep.get('e') or 'episode')}.txt"
        (OUT / name).write_text(text.strip() + "\n", encoding="utf-8")
        items.append((ep.get("d") or "", ep.get("e") or "", name, src, chars))
    items.sort(key=lambda r: r[0], reverse=True)

    years = sorted({(d or "")[:4] for d, *_ in items if d})
    span = f"{years[0]}–{years[-1]}" if years else ""
    lis = "\n".join(
        f'<li><a href="{html.escape(name)}">{html.escape(title)}</a></li>'
        for _d, title, name, _src, _chars in items
    )
    page = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Xadrez Verbal transcripts</title>
  <style>
    body {{ font: 16px/1.45 system-ui, sans-serif; margin: 24px; max-width: 52rem; }}
    h1 {{ font-size: 1.4rem; }}
    li {{ margin: 0.35rem 0; }}
    a {{ color: #0b57d0; }}
  </style>
</head>
<body>
  <h1>Xadrez Verbal transcripts</h1>
  <p>{len(items)} full transcripts, {html.escape(span)}. Click an episode to read it.</p>
  <ol>
{lis}
  </ol>
</body>
</html>
"""
    (OUT / "index.html").write_text(page, encoding="utf-8")
    print(f"exported {len(items)} transcripts to {OUT}")


if __name__ == "__main__":
    main()
