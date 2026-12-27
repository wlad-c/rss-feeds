# Podcast transcripts

Live catalog: https://wlad-c.github.io/rss-feeds/transcripts/

Each show has its own folder, for example `xadrez-verbal/`. Put episode files in
that folder as `YYYY-MM-DD_title.txt`, then rebuild:

```bash
python3 pocketcasts-history/scripts/export_transcripts.py --rebuild
```

Every show folder has an **Overall** page (`overall.html`) that gathers the
show’s transcripts for NotebookLM. Parts stay under 500,000 words so each URL
can be added as one source.
