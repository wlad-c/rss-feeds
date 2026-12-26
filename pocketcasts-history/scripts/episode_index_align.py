#!/usr/bin/env python3
"""Keep index-keyed Listening Log artifacts aligned with episodes.json.

episodes.json is rebuilt newest-first on every Pocket Casts sync. Parallel
arrays (episode-themes, weights, word-cloud `i` lists) and sqlite
episode_idx values are only valid for the episode order they were built
against. When new listens are prepended, stale indices attach another
episode's tags, notes, or word-cloud hits.

This module remaps those artifacts by stable episode identity and asserts
that shipped tables still match the current episodes.json.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TABLES = ROOT / "tables"
STAMP_NAME = "episode-index-stamp.json"


def norm(value: str | None) -> str:
    return " ".join((value or "").casefold().split())


def listen_key(ep: dict) -> tuple[str, str, str]:
    return (str(ep.get("t") or ""), norm(ep.get("p")), norm(ep.get("e")))


def title_key(ep: dict) -> tuple[str, str]:
    return (norm(ep.get("p")), norm(ep.get("e")))


def episode_digest(episodes: list[dict]) -> str:
    digest = hashlib.sha256()
    for ep in episodes:
        t, p, e = listen_key(ep)
        digest.update(f"{t}|{p}|{e}\n".encode("utf-8"))
    return digest.hexdigest()[:24]


def old_to_new_index_map(
    old_episodes: list[dict], new_episodes: list[dict]
) -> dict[int, int]:
    """Map old episode indices onto the rebuilt list by identity.

    Prefer listen timestamp + podcast + title (unique). Fall back to
    podcast + title queues so duplicate listens still remap in order.
    """
    new_by_listen: dict[tuple[str, str, str], deque[int]] = defaultdict(deque)
    new_by_title: dict[tuple[str, str], deque[int]] = defaultdict(deque)
    for i, ep in enumerate(new_episodes):
        new_by_listen[listen_key(ep)].append(i)
        new_by_title[title_key(ep)].append(i)

    claimed: set[int] = set()
    mapping: dict[int, int] = {}

    def take(queue: deque[int]) -> int | None:
        while queue:
            idx = queue.popleft()
            if idx not in claimed:
                claimed.add(idx)
                return idx
        return None

    for old_i, ep in enumerate(old_episodes):
        hit = take(new_by_listen[listen_key(ep)])
        if hit is None:
            hit = take(new_by_title[title_key(ep)])
        if hit is not None:
            mapping[old_i] = hit
    return mapping


def remap_parallel_rows(
    old_episodes: list[dict],
    new_episodes: list[dict],
    old_rows: list[Any],
    fill: Any,
) -> list[Any]:
    mapping = old_to_new_index_map(old_episodes, new_episodes)
    out = [fill() if callable(fill) else fill for _ in new_episodes]
    for old_i, new_i in mapping.items():
        if 0 <= old_i < len(old_rows):
            out[new_i] = old_rows[old_i]
    return out


def remap_notes(
    old_episodes: list[dict],
    new_episodes: list[dict],
    old_notes: dict,
) -> dict[str, dict]:
    mapping = old_to_new_index_map(old_episodes, new_episodes)
    remapped: dict[str, dict] = {}
    for old_i, new_i in mapping.items():
        note = old_notes.get(str(old_i))
        if not isinstance(note, dict):
            continue
        entry = dict(note)
        ep = new_episodes[new_i]
        entry["p"] = ep.get("p")
        entry["e"] = ep.get("e")
        remapped[str(new_i)] = entry
    # Keep labeled notes that already match the new list (sqlite rewrite path).
    for key, note in old_notes.items():
        if not str(key).isdigit() or not isinstance(note, dict):
            continue
        idx = int(key)
        if str(idx) in remapped:
            continue
        if 0 <= idx < len(new_episodes):
            ep = new_episodes[idx]
            if title_key(ep) == (norm(note.get("p")), norm(note.get("e"))):
                remapped[str(idx)] = note
    return remapped


def remap_word_cloud(
    old_episodes: list[dict],
    new_episodes: list[dict],
    doc: dict,
) -> dict:
    mapping = old_to_new_index_map(old_episodes, new_episodes)
    terms_out = []
    for term in doc.get("terms") or []:
        idxs = sorted(
            {
                mapping[old_i]
                for old_i in (term.get("i") or [])
                if old_i in mapping
            }
        )
        terms_out.append({**term, "i": idxs, "eps": len(idxs)})
    meta = dict(doc.get("meta") or {})
    # Keep the last full-build digest. Remapping indexes is not a rebuild:
    # new listens stay invisible to Words until titles/transcripts are reindexed.
    if not meta.get("indexedEpisodeDigest"):
        meta["indexedEpisodeDigest"] = meta.get("episodeDigest") or episode_digest(
            old_episodes
        )
    meta["episodeCount"] = len(new_episodes)
    meta["episodeDigest"] = episode_digest(new_episodes)
    meta["realignedFromEpisodeCount"] = len(old_episodes)
    meta["needsFullRebuild"] = meta.get("indexedEpisodeDigest") != meta["episodeDigest"]
    return {"meta": meta, "terms": terms_out}


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: Any, *, indent: int | None = None) -> None:
    if indent is None:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(payload, ensure_ascii=False, indent=indent) + "\n"
    path.write_text(text, encoding="utf-8")


def write_stamp(
    tables: Path,
    episodes: list[dict],
    *,
    extra: dict | None = None,
) -> dict:
    payload = {
        "episodeCount": len(episodes),
        "episodeDigest": episode_digest(episodes),
        **(extra or {}),
    }
    write_json(tables / STAMP_NAME, payload, indent=2)
    return payload


def _theme_lengths(tables: Path) -> tuple[int | None, int | None, int | None]:
    themes_len = weights_len = meta_total = None
    et_path = tables / "episode-themes.json"
    wt_path = tables / "episode-theme-weights.json"
    th_path = tables / "themes.json"
    if et_path.exists():
        et = load_json(et_path)
        themes_len = len(et) if isinstance(et, list) else -1
    if wt_path.exists():
        wt = load_json(wt_path)
        weights_len = len(wt) if isinstance(wt, list) else -1
    if th_path.exists():
        doc = load_json(th_path)
        meta_total = int((doc.get("meta") or {}).get("totalEpisodes") or 0)
    return themes_len, weights_len, meta_total


def alignment_errors(
    tables: Path,
    episodes: list[dict] | None = None,
    *,
    docs_tables: Path | None = None,
) -> list[str]:
    if episodes is None:
        episodes = load_json(tables / "episodes.json")
    n = len(episodes)
    digest = episode_digest(episodes)
    errors: list[str] = []

    def check_dir(label: str, folder: Path) -> None:
        themes_len, weights_len, meta_total = _theme_lengths(folder)
        if themes_len is None:
            errors.append(f"{label} episode-themes.json missing")
        elif themes_len != n:
            errors.append(
                f"{label} episode-themes.json length {themes_len} != episodes {n}"
            )
        if weights_len is None:
            errors.append(f"{label} episode-theme-weights.json missing")
        elif weights_len != n:
            errors.append(
                f"{label} episode-theme-weights.json length {weights_len} != episodes {n}"
            )
        if meta_total is None:
            errors.append(f"{label} themes.json missing")
        elif meta_total != n:
            errors.append(
                f"{label} themes.json meta.totalEpisodes {meta_total} != episodes {n}"
            )
        wc_path = folder / "word-cloud.json"
        if wc_path.exists():
            wc = load_json(wc_path)
            wc_n = int((wc.get("meta") or {}).get("episodeCount") or 0)
            if wc_n != n:
                errors.append(
                    f"{label} word-cloud.json episodeCount {wc_n} != episodes {n}"
                )
            max_i = -1
            covered: set[int] = set()
            for term in wc.get("terms") or []:
                for idx in term.get("i") or []:
                    if not isinstance(idx, int) or idx < 0 or idx >= n:
                        errors.append(
                            f"{label} word-cloud.json index {idx} out of range for {n} episodes"
                        )
                        return
                    covered.add(idx)
                    if idx > max_i:
                        max_i = idx
            newest = min(80, n)
            if newest:
                hit = sum(1 for i in range(newest) if i in covered)
                if hit / newest < 0.5:
                    errors.append(
                        f"{label} word-cloud.json covers only {hit}/{newest} newest episodes"
                    )
            if (wc.get("meta") or {}).get("needsFullRebuild"):
                errors.append(
                    f"{label} word-cloud.json still needs a full rebuild after episode changes"
                )
        notes_path = folder / "notes.json"
        if notes_path.exists():
            notes = load_json(notes_path)
            poison = 0
            for key, note in notes.items():
                if not str(key).isdigit() or not isinstance(note, dict):
                    continue
                idx = int(key)
                if not (0 <= idx < n):
                    poison += 1
                    continue
                np_, ne = note.get("p"), note.get("e")
                if not (np_ or "").strip() and not (ne or "").strip():
                    continue
                ep = episodes[idx]
                if title_key(ep) != (norm(np_), norm(ne)):
                    poison += 1
            if poison:
                errors.append(f"{label} notes.json has {poison} index mismatches")
        stamp_path = folder / STAMP_NAME
        if stamp_path.exists():
            stamp = load_json(stamp_path)
            if int(stamp.get("episodeCount") or 0) != n:
                errors.append(f"{label} {STAMP_NAME} episodeCount mismatch")
            if stamp.get("episodeDigest") and stamp.get("episodeDigest") != digest:
                errors.append(f"{label} {STAMP_NAME} episodeDigest mismatch")

    check_dir(str(tables), tables)
    if docs_tables is not None and docs_tables.exists():
        docs_eps_path = docs_tables / "episodes.json"
        if docs_eps_path.exists():
            docs_eps = load_json(docs_eps_path)
            if len(docs_eps) != n or episode_digest(docs_eps) != digest:
                errors.append("docs/tables/episodes.json does not match source episodes")
        check_dir(str(docs_tables), docs_tables)
    return errors


def assert_aligned(
    tables: Path = TABLES,
    episodes: list[dict] | None = None,
    *,
    docs_tables: Path | None = None,
) -> None:
    errors = alignment_errors(tables, episodes, docs_tables=docs_tables)
    if errors:
        raise SystemExit("FATAL episode index alignment:\n  - " + "\n  - ".join(errors))


def realign_index_artifacts(
    old_episodes: list[dict],
    new_episodes: list[dict],
    tables: Path = TABLES,
) -> dict:
    """Remap parallel theme/word-cloud/notes tables onto a rebuilt episode list."""
    stats = {
        "oldEpisodes": len(old_episodes),
        "newEpisodes": len(new_episodes),
        "mapped": len(old_to_new_index_map(old_episodes, new_episodes)),
        "themesRemapped": False,
        "weightsRemapped": False,
        "wordCloudRemapped": False,
        "notesRemapped": False,
    }
    if not old_episodes:
        return stats

    et_path = tables / "episode-themes.json"
    if et_path.exists():
        old_rows = load_json(et_path)
        if isinstance(old_rows, list) and len(old_rows) == len(old_episodes):
            write_json(
                et_path,
                remap_parallel_rows(old_episodes, new_episodes, old_rows, list),
            )
            stats["themesRemapped"] = True
            # Remap keeps tags aligned, but themes.json meta still describes the
            # previous episode count. Alignment checks require the new total.
            th_path = tables / "themes.json"
            if th_path.exists():
                doc = load_json(th_path)
                if isinstance(doc, dict):
                    meta = dict(doc.get("meta") or {})
                    meta["totalEpisodes"] = len(new_episodes)
                    doc["meta"] = meta
                    write_json(th_path, doc, indent=2)
                    stats["themesMetaUpdated"] = True
        elif isinstance(old_rows, list):
            stats["themesRemapSkipped"] = (
                f"theme rows {len(old_rows)} != old episodes {len(old_episodes)}"
            )

    wt_path = tables / "episode-theme-weights.json"
    if wt_path.exists():
        old_rows = load_json(wt_path)
        if isinstance(old_rows, list) and len(old_rows) == len(old_episodes):
            write_json(
                wt_path,
                remap_parallel_rows(old_episodes, new_episodes, old_rows, dict),
            )
            stats["weightsRemapped"] = True
        elif isinstance(old_rows, list):
            stats["weightsRemapSkipped"] = (
                f"weight rows {len(old_rows)} != old episodes {len(old_episodes)}"
            )

    wc_path = tables / "word-cloud.json"
    if wc_path.exists():
        doc = load_json(wc_path)
        wc_n = int((doc.get("meta") or {}).get("episodeCount") or 0) if isinstance(doc, dict) else 0
        if isinstance(doc, dict) and wc_n == len(old_episodes):
            write_json(wc_path, remap_word_cloud(old_episodes, new_episodes, doc))
            stats["wordCloudRemapped"] = True
        elif isinstance(doc, dict):
            stats["wordCloudRemapSkipped"] = (
                f"word-cloud episodeCount {wc_n} != old episodes {len(old_episodes)}"
            )

    notes_path = tables / "notes.json"
    if notes_path.exists():
        old_notes = load_json(notes_path)
        if isinstance(old_notes, dict):
            write_json(
                notes_path,
                remap_notes(old_episodes, new_episodes, old_notes),
            )
            stats["notesRemapped"] = True

    write_stamp(
        tables,
        new_episodes,
        extra={"realign": stats, "themesNeedRebuild": True},
    )
    return stats
