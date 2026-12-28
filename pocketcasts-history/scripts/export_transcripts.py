#!/usr/bin/env python3
"""Publish readable transcripts into docs/transcripts/<show-slug>/.

Each show folder holds:
  - one .txt file per episode
  - index.html with a fixed Overall item at the top
  - overall.html plus NotebookLM-sized overall-NN.html / overall-NN.txt parts
  - <show-slug>-notebooklm.zip with those text parts, for one download and multi-file upload

The catalog at docs/transcripts/index.html lists every show folder.

NotebookLM / Gemini Notebook caps one source at 500,000 words and scrapes a
single HTML URL (it does not follow episode links). Overall parts stay under
that word cap so a show can be added as a handful of sources.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sqlite3
import unicodedata
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
EPISODES = ROOT / "tables" / "episodes.json"
DB = ROOT / "transcripts" / "full.sqlite"
OUT = REPO / "docs" / "transcripts"
PUBLIC_BASE = "https://wlad-c.github.io/rss-feeds/transcripts"
MIN_CHARS = 2000
# Stay under NotebookLM's 500,000-word source cap, with room for headings.
NOTEBOOKLM_WORD_CAP = 480_000
PUBLIC_SOURCES = ("youtube", "stt", "transcript")

# Shows that already have a public folder, including ones still being harvested.
SHOW_NAMES = [
    "7am",
    "A Hora",
    "ABC News Daily",
    "Asia Geopolitics",
    "Australian Politics",
    "Beyond the Ballot Box",
    "Boletim Folha",
    "Bridget's Kerusi Panas",
    "CNA Correspondent",
    "Curtin’s Cast",
    "Democracy Sausage with Mark Kenny",
    "Durma com essa",
    "Foro de Teresina",
    "Global Roaming with Geraldine Doogue and Hamish Macdonald",
    "Lowy Institute",
    "Morning Brief",
    "O Assunto",
    "Petit Journal",
    "Politics Now",
    "Politics with Michelle Grattan",
    "Sinica Podcast",
    "Sources & Methods",
    "Straight Talk Southeast Asia",
    "The Daily",
    "The Ezra Klein Show",
    "The Morning Edition",
    "The National Security Podcast",
    "The Run-Up",
    "Up First from NPR",
    "What's the Focus",
    "Xadrez Verbal",
]

PAGE_CSS = """
    body { font: 16px/1.45 system-ui, sans-serif; margin: 24px; max-width: 52rem; }
    h1 { font-size: 1.4rem; }
    h2 { font-size: 1.1rem; margin-top: 1.6rem; }
    li { margin: 0.35rem 0; }
    a { color: #0b57d0; }
    .overall {
      border: 1px solid #d0d7de;
      border-radius: 10px;
      padding: 12px 16px;
      margin: 16px 0 20px;
      background: #f6f8fa;
    }
    .overall a { font-weight: 600; }
    .muted { color: #57606a; }
    pre.transcript {
      white-space: pre-wrap;
      word-wrap: break-word;
      font: 15px/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }
    article { margin: 0 0 2.2rem; }
    nav { margin: 0 0 1rem; }
"""


def slug(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = text.replace("/", "-").replace("–", "-").replace("—", "-")
    text = re.sub(r"[^\w.\-]+", "_", text, flags=re.UNICODE)
    text = re.sub(r"_+", "_", text).strip("._")
    return text[:120] or "episode"


def show_slug(name: str) -> str:
    text = unicodedata.normalize("NFC", name or "")
    text = text.replace("'", "").replace("’", "")
    text = re.sub(r"[^\w]+", "-", text, flags=re.UNICODE)
    return text.strip("-").lower() or "show"


def word_count(text: str) -> int:
    return len((text or "").split())


def shows_path() -> Path:
    return OUT / "shows.json"


def load_shows() -> dict[str, dict]:
    path = shows_path()
    data: dict[str, dict] = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    for name in SHOW_NAMES:
        data.setdefault(show_slug(name), {"name": name})
    return data


def save_shows(shows: dict[str, dict]) -> None:
    ordered = dict(sorted(shows.items(), key=lambda kv: kv[1].get("name", kv[0]).lower()))
    shows_path().write_text(
        json.dumps(ordered, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def page(title: str, body: str, lang: str = "en") -> str:
    return f"""<!DOCTYPE html>
<html lang="{html.escape(lang)}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <style>{PAGE_CSS}
  </style>
</head>
<body>
{body}
</body>
</html>
"""


def episode_txt_files(folder: Path) -> list[Path]:
    files = []
    for path in folder.glob("*.txt"):
        if (
            path.name.startswith("overall")
            or path.name == "notebooklm-urls.txt"
            or path.name.endswith("-notebooklm-urls.txt")
        ):
            continue
        files.append(path)
    return files


def load_manifest(folder: Path) -> dict:
    path = folder / "manifest.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def write_manifest(folder: Path, show: str, episodes: list[dict]) -> None:
    payload = {"show": show, "episodes": episodes}
    (folder / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def episodes_from_folder(folder: Path, show: str) -> list[dict]:
    manifest = load_manifest(folder)
    by_file = {
        item.get("file"): item
        for item in manifest.get("episodes") or []
        if item.get("file")
    }
    items = []
    for path in episode_txt_files(folder):
        meta = by_file.get(path.name) or {}
        date = meta.get("date") or path.name[:10]
        title = meta.get("title") or path.stem
        text = path.read_text(encoding="utf-8")
        items.append(
            {
                "date": date,
                "title": title,
                "file": path.name,
                "words": word_count(text),
                "text": text,
            }
        )
    items.sort(key=lambda row: (row.get("date") or "", row.get("title") or ""), reverse=True)
    return items


def pack_overall_parts(episodes_newest_first: list[dict]) -> list[list[dict]]:
    chronological = list(reversed(episodes_newest_first))
    parts: list[list[dict]] = []
    current: list[dict] = []
    words = 0
    for ep in chronological:
        extra = ep["words"]
        if current and words + extra > NOTEBOOKLM_WORD_CAP:
            parts.append(current)
            current = []
            words = 0
        current.append(ep)
        words += extra
    if current:
        parts.append(current)
    return parts


def pack_zip_name(slug_name: str) -> str:
    return f"{slug_name}-notebooklm.zip"


def pack_urls_name(slug_name: str) -> str:
    return f"{slug_name}-notebooklm-urls.txt"


def clear_overall_parts(folder: Path) -> None:
    for path in folder.glob("overall-*.html"):
        path.unlink()
    for path in folder.glob("overall-*.txt"):
        path.unlink()
    stale = {
        "notebooklm.zip",
        "notebooklm-urls.txt",
    }
    for name in stale:
        path = folder / name
        if path.exists():
            path.unlink()


def part_plain_text(show: str, index: int, total: int, chunk: list[dict]) -> str:
    words = sum(ep["words"] for ep in chunk)
    lines = [
        f"{show} overall — part {index} of {total}",
        f"{len(chunk)} episodes, {chunk[0]['date']} to {chunk[-1]['date']}, {words} words.",
        "This file is one NotebookLM source.",
        "",
    ]
    for ep in chunk:
        lines.append(f"===== {ep['date']} — {ep['title']} =====")
        lines.append("")
        lines.append(ep["text"].rstrip())
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_notebooklm_pack(
    folder: Path, show: str, part_meta: list[dict], txt_bodies: list[str]
) -> None:
    slug_name = folder.name
    if not part_meta:
        (folder / pack_zip_name(slug_name)).unlink(missing_ok=True)
        (folder / pack_urls_name(slug_name)).unlink(missing_ok=True)
        return
    urls = [
        f"{PUBLIC_BASE}/{slug_name}/overall-{i:02d}.html"
        for i in range(1, len(part_meta) + 1)
    ]
    url_text = "\n".join(urls) + "\n"
    (folder / pack_urls_name(slug_name)).write_text(url_text, encoding="utf-8")
    readme = (
        f"{show} transcripts for NotebookLM\n\n"
        "A single file with every transcript will not import: NotebookLM caps one\n"
        "source at 500,000 words. This zip holds the full corpus as "
        f"{len(part_meta)} text files under that cap.\n\n"
        "Upload:\n"
        "1. Unzip this archive.\n"
        "2. In NotebookLM, Add sources → Upload.\n"
        "3. Select every .txt file in the folder (not urls.txt).\n\n"
        "Or paste every URL from urls.txt into Add sources → Website in one go.\n"
    )
    zip_path = folder / pack_zip_name(slug_name)
    entries = [("README.txt", readme), ("urls.txt", url_text)]
    entries += [(f"{slug_name}-part-{i:02d}.txt", body) for i, body in enumerate(txt_bodies, start=1)]
    if zip_path.exists():
        try:
            with zipfile.ZipFile(zip_path) as zf:
                if zf.namelist() == [n for n, _ in entries] and all(
                    zf.read(n) == body.encode("utf-8") for n, body in entries
                ):
                    return
        except zipfile.BadZipFile:
            pass
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for entry_name, body in entries:
            info = zipfile.ZipInfo(entry_name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, body)


def write_overall(folder: Path, show: str, episodes: list[dict], lang: str) -> dict:
    clear_overall_parts(folder)
    parts = pack_overall_parts(episodes)
    part_meta = []
    txt_bodies: list[str] = []
    for i, chunk in enumerate(parts, start=1):
        name = f"overall-{i:02d}.html"
        words = sum(ep["words"] for ep in chunk)
        start = chunk[0]["date"]
        end = chunk[-1]["date"]
        plain = part_plain_text(show, i, len(parts), chunk)
        txt_bodies.append(plain)
        articles = []
        for ep in chunk:
            articles.append(
                "<article>\n"
                f"  <h2>{html.escape(ep['date'])} — {html.escape(ep['title'])}</h2>\n"
                f"  <pre class=\"transcript\">{html.escape(ep['text'].rstrip())}</pre>\n"
                "</article>"
            )
        body = (
            f'  <nav><a href="overall.html">Overall</a> · '
            f'<a href="index.html">{html.escape(show)}</a></nav>\n'
            f"  <h1>{html.escape(show)} overall — part {i} of {len(parts)}</h1>\n"
            f"  <p class=\"muted\">{len(chunk)} episodes, {html.escape(start)} to "
            f"{html.escape(end)}, {words:,} words. This page is one NotebookLM source.</p>\n"
            + "\n".join(articles)
        )
        (folder / name).write_text(
            page(f"{show} overall part {i}", body, lang=lang), encoding="utf-8"
        )
        part_meta.append(
            {
                "file": name,
                "episodes": len(chunk),
                "words": words,
                "start": start,
                "end": end,
            }
        )
    write_notebooklm_pack(folder, show, part_meta, txt_bodies)

    if not episodes:
        body = (
            f'  <nav><a href="../">All shows</a></nav>\n'
            f"  <h1>Overall — {html.escape(show)}</h1>\n"
            f"  <p>No published transcripts yet.</p>\n"
        )
    elif len(part_meta) == 1:
        # Still keep overall.html as the stable single URL.
        only = part_meta[0]
        body = (
            f'  <nav><a href="../">All shows</a> · <a href="index.html">{html.escape(show)}</a></nav>\n'
            f"  <h1>Overall — {html.escape(show)}</h1>\n"
            f"  <p>All {len(episodes)} transcripts in one NotebookLM source "
            f"({only['words']:,} words).</p>\n"
            f'  <p class="overall"><a href="{html.escape(only["file"])}">'
            f"Open the combined transcript</a></p>\n"
        )
    else:
        items = "\n".join(
            (
                f'<li><a href="{html.escape(part["file"])}">Part {i} — '
                f'{html.escape(part["start"])} to {html.escape(part["end"])} '
                f'({part["episodes"]} episodes, {part["words"]:,} words)</a></li>'
            )
            for i, part in enumerate(part_meta, start=1)
        )
        total_words = sum(ep["words"] for ep in episodes)
        url_block = html.escape(
            "\n".join(
                f"{PUBLIC_BASE}/{folder.name}/overall-{i:02d}.html"
                for i in range(1, len(part_meta) + 1)
            )
        )
        body = (
            f'  <nav><a href="../">All shows</a> · <a href="index.html">{html.escape(show)}</a></nav>\n'
            f"  <h1>Overall — {html.escape(show)}</h1>\n"
            f"  <p>All {len(episodes)} transcripts, {total_words:,} words. "
            f"A single file with every transcript will not import into NotebookLM: "
            f"one source is capped at 500,000 words. Download the pack, unzip it, "
            f"then upload every .txt file in one go.</p>\n"
            f'  <p class="overall"><a href="{html.escape(pack_zip_name(folder.name))}" '
            f'download="{html.escape(pack_zip_name(folder.name))}">'
            f"Download {html.escape(show)} NotebookLM pack</a>"
            f' · <a href="{html.escape(pack_urls_name(folder.name))}">URL list</a></p>\n'
            f"  <p class=\"muted\">Or paste this URL list into Add sources → Website. "
            f"NotebookLM accepts several links separated by new lines.</p>\n"
            f"  <pre class=\"transcript\">{url_block}</pre>\n"
            f"  <ol>\n{items}\n  </ol>\n"
        )
    (folder / "overall.html").write_text(
        page(f"Overall — {show}", body, lang=lang), encoding="utf-8"
    )
    return {"parts": part_meta, "episodes": len(episodes)}


def write_show_index(folder: Path, show: str, episodes: list[dict], lang: str) -> None:
    years = sorted({(ep.get("date") or "")[:4] for ep in episodes if ep.get("date")})
    span = f"{years[0]}–{years[-1]}" if years else ""
    if episodes:
        lis = "\n".join(
            f'<li><a href="{html.escape(ep["file"])}">{html.escape(ep["title"])}</a></li>'
            for ep in episodes
        )
        count_line = (
            f"{len(episodes)} full transcripts"
            + (f", {html.escape(span)}" if span else "")
            + ". Click an episode to read it."
        )
        overall = (
            '  <div class="overall">\n'
            '    <a href="overall.html">Overall — all transcripts in one place</a>\n'
            '    <div class="muted">Combined pages for NotebookLM and other tools that need a single URL.</div>\n'
            "  </div>\n"
        )
        listing = f"  <ol>\n{lis}\n  </ol>\n"
    else:
        count_line = "No published transcripts yet."
        overall = (
            '  <div class="overall">\n'
            '    <a href="overall.html">Overall — all transcripts in one place</a>\n'
            '    <div class="muted">This folder is reserved for transcripts from this show.</div>\n'
            "  </div>\n"
        )
        listing = ""
    body = (
        f'  <nav><a href="../">All shows</a></nav>\n'
        f"  <h1>{html.escape(show)} transcripts</h1>\n"
        f"{overall}"
        f"  <p>{count_line}</p>\n"
        f"{listing}"
    )
    (folder / "index.html").write_text(
        page(f"{show} transcripts", body, lang=lang), encoding="utf-8"
    )


def write_catalog(shows: dict[str, dict]) -> None:
    rows = []
    overall_rows = []
    ranked = []
    for slug_name, meta in shows.items():
        folder = OUT / slug_name
        name = meta.get("name") or slug_name
        episodes = episodes_from_folder(folder, name) if folder.exists() else []
        ranked.append((0 if episodes else 1, name.lower(), slug_name, name, episodes))
    for _rank, _key, slug_name, name, episodes in sorted(ranked):
        if episodes:
            detail = f"{len(episodes)} transcripts"
            overall = f' · <a href="{html.escape(slug_name)}/overall.html">Overall</a>'
            overall_rows.append(
                f'<div class="overall">\n'
                f'    <a href="{html.escape(slug_name)}/overall.html">Overall — {html.escape(name)} transcripts</a>\n'
                f'    <div class="muted">All {len(episodes)} transcripts from this show in one place.</div>\n'
                f"  </div>"
            )
        else:
            detail = "folder ready"
            overall = ""
        rows.append(
            f'<li><a href="{html.escape(slug_name)}/">{html.escape(name)}</a>'
            f' <span class="muted">({html.escape(detail)})</span>{overall}</li>'
        )
    pinned = ("\n".join(overall_rows) + "\n") if overall_rows else ""
    body = (
        "  <h1>Podcast transcripts</h1>\n"
        f"{pinned}"
        "  <p>Each show has its own folder. Open a show, then use the Overall item at the top to get every transcript from that show in one place.</p>\n"
        "  <ul>\n"
        + "\n".join(rows)
        + "\n  </ul>\n"
    )
    (OUT / "index.html").write_text(page("Podcast transcripts", body), encoding="utf-8")


def ensure_show_folder(name: str) -> Path:
    folder = OUT / show_slug(name)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def rebuild_show(name: str) -> dict:
    folder = ensure_show_folder(name)
    lang = "pt-BR" if name == "Xadrez Verbal" else "en"
    episodes = episodes_from_folder(folder, name)
    write_manifest(
        folder,
        name,
        [
            {
                "date": ep["date"],
                "title": ep["title"],
                "file": ep["file"],
                "words": ep["words"],
            }
            for ep in episodes
        ],
    )
    write_show_index(folder, name, episodes, lang)
    overall = write_overall(folder, name, episodes, lang)
    return {"show": name, "slug": folder.name, "episodes": len(episodes), **overall}


def rebuild_all(only: list[str] | None = None) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    shows = load_shows()
    # Keep any extra folder an agent already created.
    for folder in sorted(p for p in OUT.iterdir() if p.is_dir()):
        shows.setdefault(folder.name, {"name": folder.name})
    save_shows(shows)
    scope = {show_slug(name) for name in only} if only else None
    for slug_name, meta in shows.items():
        if scope is not None and slug_name not in scope:
            continue
        rebuild_show(meta.get("name") or slug_name)
    write_catalog(shows)
    published = sum(
        1
        for slug_name in shows
        if episode_txt_files(OUT / slug_name)
    )
    print(f"rebuilt catalog for {len(shows)} shows ({published} with transcripts)")


def migrate_flat_xadrez_verbal() -> int:
    """Move the original flat Xadrez Verbal files into their show folder."""
    dest = ensure_show_folder("Xadrez Verbal")
    moved = 0
    titles: dict[str, str] = {}
    old_index = OUT / "index.html"
    if old_index.exists():
        html_text = old_index.read_text(encoding="utf-8")
        for href, title in re.findall(
            r'<li><a href="([^"]+)">([^<]*)</a></li>', html_text
        ):
            titles[href] = html.unescape(title)
    for path in list(OUT.glob("*.txt")):
        target = dest / path.name
        path.replace(target)
        moved += 1
    if moved:
        episodes = []
        for path in episode_txt_files(dest):
            text = path.read_text(encoding="utf-8")
            episodes.append(
                {
                    "date": path.name[:10],
                    "title": titles.get(path.name) or path.stem,
                    "file": path.name,
                    "words": word_count(text),
                }
            )
        episodes.sort(key=lambda row: row["date"], reverse=True)
        write_manifest(dest, "Xadrez Verbal", episodes)
    return moved


def connect_db() -> sqlite3.Connection:
    from transcript_store import ensure_sqlite_materialized

    if not ensure_sqlite_materialized(DB):
        raise SystemExit(f"transcript store missing: {DB}")
    return sqlite3.connect(DB)


def episode_filename(ep: dict) -> str:
    return f"{ep.get('d')}_{slug(ep.get('e') or 'episode')}.txt"


def export_show(name: str) -> int:
    episodes = json.loads(EPISODES.read_text(encoding="utf-8"))
    conn = connect_db()
    rows = []
    for idx, ep in enumerate(episodes):
        if ep.get("p") != name:
            continue
        hit = conn.execute(
            "SELECT src, chars, episode, text FROM transcripts WHERE episode_idx=?",
            (idx,),
        ).fetchone()
        if not hit or hit[2] != ep.get("e") or (hit[1] or 0) < MIN_CHARS:
            # A second listen of the same episode can sit on a different index
            # after a history rebuild. Publish the identity match in that case.
            ident = conn.execute(
                "SELECT src, chars, episode, text FROM transcripts "
                "WHERE lower(trim(coalesce(podcast,''))) = lower(trim(?)) "
                "AND lower(trim(coalesce(episode,''))) = lower(trim(?)) "
                "ORDER BY chars DESC LIMIT 1",
                (ep.get("p") or "", ep.get("e") or ""),
            ).fetchone()
            hit = ident
        if not hit or (hit[1] or 0) < MIN_CHARS:
            continue
        if hit[0] not in PUBLIC_SOURCES:
            continue
        rows.append((ep, hit[3], hit[0], hit[1]))
    conn.close()

    folder = ensure_show_folder(name)
    existing = episodes_from_folder(folder, name)
    for old in episode_txt_files(folder):
        old.unlink()

    manifest_eps = []
    written_files: set[str] = set()
    written_keys: set[tuple[str, str]] = set()
    for ep, text, _src, _chars in rows:
        filename = episode_filename(ep)
        cleaned = text.strip() + "\n"
        (folder / filename).write_text(cleaned, encoding="utf-8")
        written_files.add(filename)
        written_keys.add((ep.get("d") or "", ep.get("e") or ""))
        manifest_eps.append(
            {
                "date": ep.get("d") or "",
                "title": ep.get("e") or "",
                "file": filename,
                "words": word_count(cleaned),
            }
        )
    # Keep transcripts that only exist in the folder so an export never drops them.
    kept = 0
    for item in existing:
        key = (item["date"], item["title"])
        if item["file"] in written_files or key in written_keys:
            continue
        (folder / item["file"]).write_text(item["text"], encoding="utf-8")
        manifest_eps.append({k: item[k] for k in ("date", "title", "file", "words")})
        kept += 1
    if kept:
        print(f"kept {kept} folder-only {name} transcripts")
    manifest_eps.sort(key=lambda row: row["date"], reverse=True)
    write_manifest(folder, name, manifest_eps)
    print(f"exported {len(manifest_eps)} {name} transcripts to {folder}")
    return len(manifest_eps)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--shows",
        nargs="*",
        default=None,
        help="Export these shows from full.sqlite into docs/transcripts/<slug>/",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Rebuild catalog, show indexes, and overall pages from files on disk",
    )
    parser.add_argument(
        "--migrate-flat-xv",
        action="store_true",
        help="Move legacy docs/transcripts/*.txt files into xadrez-verbal/",
    )
    parser.add_argument(
        "--ensure-folders",
        action="store_true",
        help="Create a folder and stub index for every known show",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    shows = load_shows()
    save_shows(shows)

    if args.migrate_flat_xv:
        moved = migrate_flat_xadrez_verbal()
        print(f"moved {moved} flat Xadrez Verbal transcripts")

    default_run = not any(
        [args.shows, args.rebuild, args.migrate_flat_xv, args.ensure_folders]
    )
    if args.ensure_folders or default_run:
        for name in SHOW_NAMES:
            ensure_show_folder(name)

    if args.shows:
        for name in args.shows:
            shows[show_slug(name)] = {"name": name}
            export_show(name)
        save_shows(shows)
        from transcript_store import persist_sqlite_archive

        persist_sqlite_archive(DB)

    # Exporting named shows must leave every other show's folder untouched.
    rebuild_all(only=args.shows if args.shows and not args.rebuild else None)


if __name__ == "__main__":
    main()
