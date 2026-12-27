# Podcast transcripts

Live catalog: https://wlad-c.github.io/rss-feeds/transcripts/

Each show has its own folder, for example `xadrez-verbal/`. Write episode files
only into that show’s folder as `YYYY-MM-DD_title.txt`. Do not put episode
`.txt` files in `docs/transcripts/` itself.

Then rebuild the catalog, show indexes, and Overall pages:

```bash
python3 pocketcasts-history/scripts/export_transcripts.py --shows "Show Name"
python3 pocketcasts-history/scripts/export_transcripts.py --rebuild
```

Every show folder has an **Overall** page (`overall.html`) that gathers the
show’s transcripts for NotebookLM. Parts stay under 500,000 words so each URL
can be added as one source. Do not hand-edit generated HTML.

Full agent rules: [`AGENTS.md`](../../AGENTS.md#transcript-folders-hard-rule).
