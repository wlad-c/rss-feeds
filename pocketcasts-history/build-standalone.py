#!/usr/bin/env python3
"""Build listening-log-standalone.html (fully offline, no external URLs)."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> None:
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "explore.css").read_text(encoding="utf-8")
    js = (ROOT / "explore.js").read_text(encoding="utf-8")
    chart = (ROOT / "vendor/chart.umd.min.js").read_text(encoding="utf-8")

    if "loadAll" not in js or "__LISTENING_DATA__" not in js:
        raise SystemExit("explore.js missing offline data loader")

    agg = json.loads((ROOT / "tables/aggregates.json").read_text(encoding="utf-8"))
    episodes = json.loads((ROOT / "tables/episodes.json").read_text(encoding="utf-8"))
    podcasts = json.loads((ROOT / "tables/podcasts.json").read_text(encoding="utf-8"))
    themes_path = ROOT / "tables/themes.json"
    episode_themes_path = ROOT / "tables/episode-themes.json"
    episode_theme_weights_path = ROOT / "tables/episode-theme-weights.json"
    notes_path = ROOT / "tables/notes.json"
    countries_path = ROOT / "tables/podcast-countries.json"
    word_cloud_path = ROOT / "tables/word-cloud.json"
    themes = json.loads(themes_path.read_text(encoding="utf-8")) if themes_path.exists() else None
    episode_themes = (
        json.loads(episode_themes_path.read_text(encoding="utf-8"))
        if episode_themes_path.exists()
        else None
    )
    episode_theme_weights = (
        json.loads(episode_theme_weights_path.read_text(encoding="utf-8"))
        if episode_theme_weights_path.exists()
        else None
    )
    notes = json.loads(notes_path.read_text(encoding="utf-8")) if notes_path.exists() else {}
    countries = (
        json.loads(countries_path.read_text(encoding="utf-8")) if countries_path.exists() else None
    )
    word_cloud = (
        json.loads(word_cloud_path.read_text(encoding="utf-8")) if word_cloud_path.exists() else None
    )
    n_eps = len(episodes)
    if isinstance(episode_themes, list) and len(episode_themes) != n_eps:
        raise SystemExit(
            f"episode-themes.json length {len(episode_themes)} != episodes {n_eps}"
        )
    if isinstance(episode_theme_weights, list) and len(episode_theme_weights) != n_eps:
        raise SystemExit(
            f"episode-theme-weights.json length {len(episode_theme_weights)} != episodes {n_eps}"
        )
    wc_n = int(((word_cloud or {}).get("meta") or {}).get("episodeCount") or 0)
    if word_cloud and wc_n and wc_n != n_eps:
        raise SystemExit(
            f"word-cloud.json episodeCount {wc_n} != episodes {n_eps}"
        )

    # Optional local webfonts (Apple redesign uses system SF stack; keep for any leftovers).
    fonts = {
        "./vendor/fonts/fraunces-latin-500-normal.woff2": "vendor/fonts/fraunces-latin-500-normal.woff2",
        "./vendor/fonts/fraunces-latin-700-normal.woff2": "vendor/fonts/fraunces-latin-700-normal.woff2",
        "./vendor/fonts/figtree-latin-400-normal.woff2": "vendor/fonts/figtree-latin-400-normal.woff2",
        "./vendor/fonts/figtree-latin-500-normal.woff2": "vendor/fonts/figtree-latin-500-normal.woff2",
        "./vendor/fonts/figtree-latin-600-normal.woff2": "vendor/fonts/figtree-latin-600-normal.woff2",
        "./vendor/fonts/figtree-latin-700-normal.woff2": "vendor/fonts/figtree-latin-700-normal.woff2",
    }
    for ref, rel in fonts.items():
        path = ROOT / rel
        if not path.exists():
            continue
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        css = css.replace(f'url("{ref}")', f'url("data:font/woff2;base64,{b64}")')

    html, css_n = re.subn(
        r'<link rel="stylesheet" href="explore\.css(?:\?[^"]*)?" />',
        f"<style>\n{css}\n</style>",
        html,
        count=1,
    )
    if css_n != 1:
        raise SystemExit("could not inline explore.css link from index.html")
    html, js_n = re.subn(
        r'<script src="vendor/chart\.umd\.min\.js" defer></script>\s*'
        r'<script src="explore\.js(?:\?[^"]*)?" defer></script>',
        "",
        html,
        count=1,
    )
    if js_n != 1:
        raise SystemExit("could not strip chart/explore script tags from index.html")
    html = html.replace(
        "Built from your Pocket Casts export in this repo.",
        "Standalone offline build from your GitHub Pocket Casts export. No external network requests.",
    )

    payload = json.dumps(
        {
            "aggregates": agg,
            "episodes": episodes,
            "podcasts": podcasts,
            "themes": themes,
            "episodeThemes": episode_themes,
            "episodeThemeWeights": episode_theme_weights,
            "notes": notes,
            "countries": countries,
            "wordCloud": word_cloud,
        },
        separators=(",", ":"),
    )
    boot = (
        f"<script>window.__LISTENING_DATA__={payload};</script>\n"
        f"<script>{chart}</script>\n"
        f"<script>{js}</script>\n"
    )
    html = html.replace("</body>", boot + "</body>")

    out = ROOT / "listening-log-standalone.html"
    out.write_text(html, encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
