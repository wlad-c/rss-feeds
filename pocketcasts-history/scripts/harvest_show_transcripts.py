#!/usr/bin/env python3
"""Harvest full transcripts for listened episodes of one or more shows.

Pipeline per episode:
  1. Publisher RSS ``podcast:transcript`` (Omny SRT/VTT/text) when present.
  2. Local faster-whisper STT of the Pocket Casts / RSS audio enclosure.

Designed for Beyond the Ballot Box (English BFM / Omny; almost no publisher
transcripts) and for unattended follow-up after daily listening-history sync.

Usage:
  python3 scripts/harvest_show_transcripts.py --shows "Beyond the Ballot Box"
  python3 scripts/harvest_show_transcripts.py --shows "Beyond the Ballot Box" \\
      --max-episodes 4 --model small.en
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import wave
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

from harvest_full_transcripts import (
    fetch_transcript_text,
    http_get_text,
    itunes_feed_url,
    parse_rss_items,
)
from transcript_store import (
    TABLES,
    TRANSCRIPTS,
    connect,
    ensure_sqlite_materialized,
    get_full,
    persist_sqlite_archive,
    repair_episode_indices,
    upsert_full,
    write_slim_notes,
)

ROOT = Path(__file__).resolve().parents[1]
EPISODES_CSV = TABLES / "episodes.csv"
DB_PATH = TRANSCRIPTS / "full.sqlite"
SKIP_PATH = TRANSCRIPTS / "show-harvest-skip.json"
UA = "rss-feeds-listening-log/1.2 (+https://github.com/wlad-c/rss-feeds)"
CLIP_RE = re.compile(
    r"/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/audio",
    re.I,
)

# Known Omny playlist feeds (skip iTunes lookup).
SHOW_FEEDS: dict[str, str] = {
    # iTunes search returns an unrelated show with the same name.
    "Are We OK?": "https://anchor.fm/s/ef6a6cd4/podcast/rss",
    "Beyond the Ballot Box": (
        "https://www.omnycontent.com/d/playlist/"
        "de62ff84-6498-49d0-a266-a9d50120c712/"
        "189fdf10-6536-441e-95bb-ad1e0053c01b/"
        "86a98568-05bc-4c07-8288-ad1e0054f2f2/podcast.rss"
    ),
}

SHOW_LANGUAGE: dict[str, str] = {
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


def normalize(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


def clip_id_from_url(url: str | None) -> str | None:
    m = CLIP_RE.search(url or "")
    return m.group(1).lower() if m else None


def dur_minutes(ep: dict) -> float:
    d = str(ep.get("dur") or "")
    parts = d.split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 60 + int(parts[1]) + int(parts[2]) / 60.0
        if len(parts) == 2:
            return int(parts[0]) + int(parts[1]) / 60.0
    except ValueError:
        return 0.0
    return 0.0


def already_good(conn, idx: int, ep: dict, min_chars: int = 2000) -> bool:
    row = get_full(
        conn,
        idx,
        expect_podcast=ep.get("p"),
        expect_episode=ep.get("e"),
        identity_fallback=True,
    )
    if not row:
        return False
    src = row.get("src") or ""
    chars = int(row.get("chars") or 0)
    if src in ("transcript", "youtube") and chars >= 1200:
        return True
    # Short clips legitimately produce fewer than min_chars characters.
    floor = min(min_chars, max(400, int(dur_minutes(ep) * 300))) if dur_minutes(ep) else min_chars
    if src == "stt" and chars >= floor:
        return True
    return False


def load_csv_rows() -> list[dict]:
    if not EPISODES_CSV.exists():
        return []
    with EPISODES_CSV.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def csv_audio_for(episodes: list[dict], idx: int, csv_rows: list[dict]) -> str:
    if idx < len(csv_rows):
        row = csv_rows[idx]
        url = (row.get("Episode URL") or "").strip()
        if url.startswith("http") and (row.get("Podcast") or "") == (
            episodes[idx].get("p") or ""
        ):
            return url
    # Identity fallback after a partial CSV rewrite.
    want_p = episodes[idx].get("p") or ""
    want_e = episodes[idx].get("e") or ""
    want_t = episodes[idx].get("t") or ""
    for row in csv_rows:
        if (row.get("Podcast") or "") != want_p:
            continue
        if (row.get("Episode") or "") != want_e:
            continue
        if want_t and (row.get("Listened at (UTC)") or "") not in ("", want_t):
            continue
        url = (row.get("Episode URL") or "").strip()
        if url.startswith("http"):
            return url
    return ""


def rss_publish_meta(xml_text: str) -> dict[str, dict]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {}
    out: dict[str, dict] = {}
    for elem in root.iter("item"):
        enc = elem.find("enclosure")
        audio = enc.get("url") if enc is not None else ""
        if not audio:
            continue
        info: dict = {}
        try:
            info["pub"] = parsedate_to_datetime(elem.findtext("pubDate") or "").date().isoformat()
        except (TypeError, ValueError):
            pass
        for child in elem:
            if child.tag.endswith("duration") and child.text:
                raw = child.text.strip()
                if raw.isdigit():
                    info["secs"] = int(raw)
                elif ":" in raw:
                    info["secs"] = int(dur_minutes({"dur": raw}) * 60)
        out[audio] = info
    return out


def republished_item(feed: dict, ep: dict) -> dict | None:
    """Find the live RSS copy of an episode whose old enclosure was removed."""
    secs = dur_minutes(ep) * 60
    if not ep.get("pub") or not secs:
        return None
    hits = [
        it for it in feed.get("items") or []
        if it.get("pub") == ep.get("pub") and abs((it.get("secs") or -999) - secs) <= 5
    ]
    return hits[0] if len(hits) == 1 else None


def load_feed_index(show: str) -> dict:
    try:
        feed = SHOW_FEEDS.get(show) or itunes_feed_url(show)
        if not feed:
            print(f"  no RSS feed for {show}", flush=True)
            return {"by_norm": {}, "by_clip": {}, "items": []}
        xml_text = http_get_text(
            feed, accept="application/rss+xml, application/xml, text/xml, */*"
        )
        items = parse_rss_items(xml_text)
        meta = rss_publish_meta(xml_text)
        for item in items:
            item.update(meta.get(item.get("audio") or "", {}))
    except Exception as exc:  # noqa: BLE001
        print(f"  RSS unavailable for {show}: {exc}", flush=True)
        return {"by_norm": {}, "by_clip": {}, "items": []}
    by_norm: dict[str, dict] = {}
    by_clip: dict[str, dict] = {}
    for item in items:
        by_norm[item["norm"]] = item
        cid = clip_id_from_url(item.get("audio") or "")
        if cid:
            by_clip[cid] = item
    print(
        f"  RSS {show}: items={len(items)} "
        f"transcripts={sum(1 for it in items if it.get('transcripts'))}",
        flush=True,
    )
    return {"by_norm": by_norm, "by_clip": by_clip, "items": items, "feed": feed}


def match_feed_item(feed: dict, ep: dict, audio_url: str) -> dict | None:
    cid = clip_id_from_url(audio_url)
    if cid and cid in feed["by_clip"]:
        return feed["by_clip"][cid]
    if audio_url:
        # Publishers sometimes rename an episode but keep the same enclosure.
        for item in feed.get("items") or []:
            if item.get("audio") == audio_url:
                return item
    norm = normalize(ep.get("e") or "")
    if norm in feed["by_norm"]:
        return feed["by_norm"][norm]
    if len(norm) >= 24:
        for key, item in feed["by_norm"].items():
            if norm in key or key in norm:
                return item
    return None


def fetch_publisher_transcript(item: dict | None) -> tuple[str, str] | None:
    if not item:
        return None
    for turl, ttype in item.get("transcripts") or []:
        try:
            text = fetch_transcript_text(turl, ttype)
        except Exception as exc:  # noqa: BLE001
            print(f"  publisher transcript fail {turl}: {exc}", flush=True)
            continue
        text = re.sub(r"\s+", " ", (text or "")).strip()
        if len(text) >= 1200:
            return text, turl
    return None


def download_audio(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": UA}, method="GET")
    with urllib.request.urlopen(req, timeout=180) as resp, dest.open("wb") as out:
        shutil.copyfileobj(resp, out, length=256 * 1024)
    if dest.stat().st_size < 8000:
        raise RuntimeError(f"audio too small ({dest.stat().st_size} bytes)")


def to_wav_16k(src: Path, wav: Path) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-vn",
            str(wav),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def load_wav_mono_f32(wav: Path):
    import numpy as np

    with wave.open(str(wav), "rb") as fh:
        if fh.getnchannels() != 1 or fh.getsampwidth() != 2:
            raise RuntimeError("expected mono 16-bit wav")
        frames = fh.readframes(fh.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


_WHISPER = None
_WHISPER_NAME = None


def transcribe_wav(wav: Path, model_name: str, language: str | None) -> str:
    global _WHISPER, _WHISPER_NAME
    from faster_whisper import WhisperModel

    if _WHISPER is None or _WHISPER_NAME != model_name:
        print(f"  loading faster-whisper model={model_name}", flush=True)
        _WHISPER = WhisperModel(model_name, device="cpu", compute_type="int8")
        _WHISPER_NAME = model_name
    audio = load_wav_mono_f32(wav)
    segments, _info = _WHISPER.transcribe(
        audio,
        language=language,
        vad_filter=True,
        beam_size=1,
    )
    parts = [seg.text.strip() for seg in segments if seg.text and seg.text.strip()]
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def gzip_store() -> None:
    if not DB_PATH.exists():
        return
    for part in persist_sqlite_archive(DB_PATH):
        print(f"  wrote {part.name} ({part.stat().st_size} bytes)", flush=True)


def skip_key(ep: dict) -> str:
    return f"{normalize(ep.get('p') or '')}|{normalize(ep.get('e') or '')}"


def load_skips() -> dict[str, str]:
    if not SKIP_PATH.exists():
        return {}
    return json.loads(SKIP_PATH.read_text(encoding="utf-8"))


def remember_skip(ep: dict, reason: str) -> None:
    skips = load_skips()
    skips[skip_key(ep)] = reason
    SKIP_PATH.write_text(json.dumps(skips, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def reuse_existing(conn, episodes: list[dict], idx: int, audio_url: str, title: str = "") -> bool:
    """Copy a transcript already stored for the same audio under another title."""
    ep = episodes[idx]
    show = ep.get("p") or ""
    clip = clip_id_from_url(audio_url)
    want = normalize(title)
    rows = conn.execute(
        "SELECT episode, src, url, text FROM transcripts "
        "WHERE podcast=? AND src IN ('transcript','stt','youtube') AND chars>=1200",
        (show,),
    ).fetchall()
    for episode, src, url, text in rows:
        same_clip = bool(clip) and clip_id_from_url(url) == clip
        # Title reuse is only safe for the same recording. A short clip must
        # not satisfy a full episode just because an RSS fallback title drifted.
        same_title = bool(want) and normalize(episode or "") == want
        if same_title and not same_clip:
            src_mins = None
            for other in episodes:
                if (other.get("p") or "") == show and (other.get("e") or "") == episode:
                    src_mins = dur_minutes(other)
                    break
            if src_mins is None or abs(src_mins - dur_minutes(ep)) > 1.0:
                same_title = False
        if same_clip or same_title:
            wrote = upsert_full(conn, idx, text, src=src, podcast=show, episode=ep.get("e"), url=url)
            conn.commit()
            return bool(wrote)
    return False


def refresh_notes(conn, episodes: list[dict]) -> None:
    prior = {}
    notes_path = TABLES / "notes.json"
    if notes_path.exists():
        prior = json.loads(notes_path.read_text(encoding="utf-8"))
    write_slim_notes(
        conn,
        notes_path,
        TABLES / "notes-meta.json",
        total_episodes=len(episodes),
        preserve_notes=prior,
        episodes=episodes,
    )


def pick_targets(
    episodes: list[dict],
    conn,
    shows: set[str],
    *,
    max_episodes: int,
    min_minutes: float,
) -> list[int]:
    picked: list[int] = []
    skips = load_skips()
    for i, ep in enumerate(episodes):
        if (ep.get("p") or "") not in shows:
            continue
        if skip_key(ep) in skips:
            continue
        if already_good(conn, i, ep):
            continue
        mins = dur_minutes(ep)
        if min_minutes and mins and mins < min_minutes:
            continue
        picked.append(i)
        if max_episodes and len(picked) >= max_episodes:
            break
    return picked


def remaining_count(episodes: list[dict], conn, shows: set[str]) -> tuple[int, int]:
    total = 0
    need = 0
    for i, ep in enumerate(episodes):
        if (ep.get("p") or "") not in shows:
            continue
        total += 1
        if not already_good(conn, i, ep):
            need += 1
    return need, total


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--shows", nargs="+", required=True)
    ap.add_argument("--max-episodes", type=int, default=0, help="0 = no limit")
    ap.add_argument("--model", default="small.en")
    ap.add_argument(
        "--min-minutes",
        type=float,
        default=0.0,
        help="Skip episodes shorter than this (0 = transcribe every listen).",
    )
    ap.add_argument("--publisher-only", action="store_true")
    ap.add_argument("--no-gzip", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    shows = set(args.shows)
    ensure_sqlite_materialized()
    episodes = json.loads((TABLES / "episodes.json").read_text(encoding="utf-8"))
    csv_rows = load_csv_rows()
    conn = connect()
    try:
        if not args.dry_run:
            repair_episode_indices(conn, episodes)
        need, total = remaining_count(episodes, conn, shows)
        print(f"need={need}/{total} shows={sorted(shows)}", flush=True)
        targets = pick_targets(
            episodes,
            conn,
            shows,
            max_episodes=args.max_episodes if args.dry_run else 0,
            min_minutes=args.min_minutes,
        )
        print(f"targets={len(targets)}", flush=True)
        if args.dry_run:
            for i in targets[:20]:
                ep = episodes[i]
                print(f"  {ep.get('d')} {ep.get('dur')} {ep.get('e')}", flush=True)
            return 0

        feeds: dict[str, dict] = {}
        dead = 0
        stats = {
            "publisher": 0,
            "stt": 0,
            "reused": 0,
            "skipped": 0,
            "failed": 0,
        }
        with tempfile.TemporaryDirectory(prefix="show-stt-") as td:
            tdir = Path(td)
            for n, idx in enumerate(targets, 1):
                # Dead audio links do not use up the batch.
                if args.max_episodes and n - 1 - dead >= args.max_episodes:
                    break
                ep = episodes[idx]
                show = ep.get("p") or ""
                title = ep.get("e") or ""
                if show not in feeds:
                    try:
                        feeds[show] = load_feed_index(show)
                    except Exception as exc:  # noqa: BLE001
                        print(f"  RSS lookup failed for {show}: {exc}", flush=True)
                        feeds[show] = {"by_norm": {}, "by_clip": {}, "items": []}
                audio_url = csv_audio_for(episodes, idx, csv_rows)
                item = match_feed_item(feeds.get(show) or {"by_norm": {}, "by_clip": {}}, ep, audio_url)
                if not audio_url and item:
                    audio_url = item.get("audio") or ""
                print(
                    f"[{n}/{len(targets)}] {show} · {title[:70]}",
                    flush=True,
                )
                if reuse_existing(conn, episodes, idx, audio_url):
                    stats["reused"] += 1
                    print("  reused transcript for the same audio", flush=True)
                    continue
                pub = fetch_publisher_transcript(item)
                if pub and show == "O Assunto" and len(pub[0]) < dur_minutes(ep) * 200:
                    # Some O Assunto publisher transcripts are garbled fragments.
                    print(f"  ignoring sparse publisher transcript chars={len(pub[0])}", flush=True)
                    pub = None
                if pub:
                    text, turl = pub
                    wrote = upsert_full(
                        conn,
                        idx,
                        text,
                        src="transcript",
                        podcast=show,
                        episode=title,
                        url=turl,
                    )
                    conn.commit()
                    stats["publisher"] += int(bool(wrote))
                    print(f"  publisher chars={len(text)} wrote={wrote}", flush=True)
                    continue
                if args.publisher_only:
                    stats["skipped"] += 1
                    print("  no publisher transcript", flush=True)
                    continue
                if not audio_url:
                    stats["failed"] += 1
                    remember_skip(ep, "no audio URL")
                    dead += 1
                    print("  skip: no audio URL", flush=True)
                    continue
                raw = tdir / f"{idx}.audio"
                wav = tdir / f"{idx}.wav"
                t0 = time.time()
                try:
                    try:
                        download_audio(audio_url, raw)
                    except Exception:
                        item = item or republished_item(feeds.get(show) or {}, ep)
                        alt = (item or {}).get("audio") or ""
                        if not alt or alt == audio_url:
                            raise
                        if reuse_existing(conn, episodes, idx, alt, item.get("title") or ""):
                            stats["reused"] += 1
                            print("  reused transcript for the RSS enclosure", flush=True)
                            continue
                        print("  audio URL failed; retrying RSS enclosure", flush=True)
                        audio_url = alt
                        download_audio(audio_url, raw)
                    to_wav_16k(raw, wav)
                    lang = SHOW_LANGUAGE.get(show)
                    text = transcribe_wav(wav, args.model, lang)
                except Exception as exc:  # noqa: BLE001
                    stats["failed"] += 1
                    print(f"  FAIL {exc}", flush=True)
                    if isinstance(exc, urllib.error.HTTPError) and exc.code in (404, 410):
                        remember_skip(ep, f"HTTP {exc.code}")
                        dead += 1
                    continue
                finally:
                    for p in (raw, wav):
                        if p.exists():
                            p.unlink()
                if len(text) < 400:
                    stats["failed"] += 1
                    print(f"  FAIL short transcript chars={len(text)}", flush=True)
                    remember_skip(ep, f"short transcript ({len(text)} chars)")
                    continue
                wrote = upsert_full(
                    conn,
                    idx,
                    text,
                    src="stt",
                    podcast=show,
                    episode=title,
                    url=audio_url,
                )
                conn.commit()
                stats["stt"] += int(bool(wrote))
                dt = time.time() - t0
                print(
                    f"  stt chars={len(text)} wrote={wrote} {dt:.1f}s",
                    flush=True,
                )
                if n % 5 == 0:
                    try:
                        refresh_notes(conn, episodes)
                    except sqlite3.Error as exc:
                        print(f"  notes refresh skipped: {exc}", flush=True)

        try:
            if stats["publisher"] or stats["stt"] or stats["reused"]:
                refresh_notes(conn, episodes)
        except sqlite3.Error as exc:
            print(f"  notes refresh skipped: {exc}", flush=True)
        need2, total2 = remaining_count(episodes, conn, shows)
        print(
            json.dumps(
                {"stats": stats, "remaining": need2, "total": total2},
                indent=2,
            ),
            flush=True,
        )
    finally:
        conn.close()

    if not args.no_gzip and (stats["publisher"] or stats["stt"] or stats["reused"]):
        gzip_store()
    return 0


if __name__ == "__main__":
    sys.exit(main())
