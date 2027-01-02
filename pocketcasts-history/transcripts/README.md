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

Xadrez Verbal pack: https://wlad-c.github.io/rss-feeds/transcripts/xadrez-verbal/xadrez-verbal-notebooklm.zip

Every show folder has an **Overall** page (`overall.html`) that gathers the
show’s transcripts for NotebookLM. A single file with every transcript will not
import: NotebookLM caps one source at 500,000 words. Download
`<show-slug>-notebooklm.zip`, unzip it, and upload every `.txt` part in one go.
Do not publish a generic `notebooklm.zip`; the filename must include the show
slug so Downloads stays identifiable. Do not hand-edit generated HTML.

Once a show folder has published transcripts, later episodes of that show are
harvested automatically into the transcript database, this folder, and the
Listening Log stats. Full agent rules: [`AGENTS.md`](../../AGENTS.md#transcript-folders-hard-rule).
