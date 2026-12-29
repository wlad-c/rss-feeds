#!/usr/bin/env python3
"""Full-transcript store + slim Pages notes helpers.

Full text lives under pocketcasts-history/transcripts/ (not copied to docs/).
notes.json keeps searchable snippets + coverage flags for GitHub Pages.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
TABLES = ROOT / "tables"
TRANSCRIPTS = ROOT / "transcripts"
DB_PATH = TRANSCRIPTS / "full.sqlite"
PRIVATE_WORKING_DB = TRANSCRIPTS / "private-working.sqlite"
SNIPPET_CHARS = 900
TRANSCRIPT_SRCS = {"transcript", "stt", "youtube"}
_LFS_PREFIX = b"version https://git-lfs"


def active_db_path() -> Path:
    """Working transcript DB. Private refreshes point this at a local overlay."""
    override = os.environ.get("LISTENING_LOG_TRANSCRIPT_DB")
    return Path(override) if override else DB_PATH


def sqlite_is_lfs_pointer(db_path: Path = DB_PATH) -> bool:
    if not db_path.exists() or db_path.stat().st_size < 32:
        return False
    with db_path.open("rb") as fh:
        return fh.read(32).startswith(_LFS_PREFIX)


def sqlite_ready(db_path: Path = DB_PATH) -> bool:
    db_path = active_db_path() if db_path == DB_PATH else db_path
    return (
        db_path.exists()
        and db_path.stat().st_size > 1024
        and not sqlite_is_lfs_pointer(db_path)
    )


# GitHub rejects blobs over 100 MiB, so the gzip store is split into parts.
ARCHIVE_PART_BYTES = 90 * 1024 * 1024


def _legacy_gz(db_path: Path) -> Path:
    return db_path.with_name(db_path.name + ".gz")


def _archive_parts(db_path: Path = DB_PATH) -> list[Path]:
    """Committed archive parts: full.sqlite.gz.part-00, full.sqlite.gz.part-01, …"""
    return sorted(p for p in db_path.parent.glob(f"{db_path.name}.gz.part-*") if not p.name.endswith(".tmp"))


def _archive_sets(db_path: Path) -> list[list[Path]]:
    sets = []
    chunks = _archive_parts(db_path)
    if chunks:
        sets.append(chunks)
    legacy = _legacy_gz(db_path)
    if legacy.exists() and legacy.stat().st_size >= 1024:
        sets.append([legacy])
    return sets


def _files_digest(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for path in paths:
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(block)
    return h.hexdigest()


def _archive_digest(db_path: Path) -> str:
    return _files_digest([p for group in _archive_sets(db_path) for p in group])


def _sidecar(db_path: Path) -> Path:
    return db_path.with_name(db_path.name + ".source")


def _read_sidecar(db_path: Path) -> dict:
    try:
        return json.loads(_sidecar(db_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_sidecar(db_path: Path, content: str) -> None:
    _sidecar(db_path).write_text(
        json.dumps({"archive": _archive_digest(db_path), "content": content}) + "\n",
        encoding="utf-8",
    )


def content_digest(db_path: Path = DB_PATH) -> str:
    """Digest of the stored rows, independent of SQLite file layout."""
    db_path = active_db_path() if db_path == DB_PATH else db_path
    conn = sqlite3.connect(db_path)
    h = hashlib.sha256()
    try:
        for row in conn.execute(
            "SELECT episode_idx, podcast, episode, src, url, chars, updated_at "
            "FROM transcripts ORDER BY episode_idx"
        ):
            h.update(repr(row).encode("utf-8"))
    except sqlite3.Error:
        h.update(_files_digest([db_path]).encode())
    finally:
        conn.close()
    return h.hexdigest()[:24]


def _freshness(db_path: Path) -> tuple[str, int]:
    conn = sqlite3.connect(db_path)
    try:
        updated, chars = conn.execute(
            "SELECT COALESCE(MAX(updated_at), ''), COALESCE(SUM(chars), 0) FROM transcripts"
        ).fetchone()
    except sqlite3.Error:
        return ("", 0)
    finally:
        conn.close()
    return (updated or "", int(chars or 0))


def _inflate(paths: list[Path], dest: Path) -> None:
    joined = dest.with_name(dest.name + ".joined")
    try:
        with joined.open("wb") as out:
            for path in paths:
                with path.open("rb") as src:
                    shutil.copyfileobj(src, out, 1024 * 1024)
        with gzip.open(joined, "rb") as src, dest.open("wb") as out:
            shutil.copyfileobj(src, out, 1024 * 1024)
    finally:
        joined.unlink(missing_ok=True)


def ensure_sqlite_materialized(db_path: Path = DB_PATH) -> bool:
    db_path = active_db_path() if db_path == DB_PATH else db_path
    """Restore the working full.sqlite from the committed compressed archive.

    full.sqlite itself is a local working copy and is not committed. The
    archive is split into pieces that stay under GitHub's 100 MiB file limit.
    A working copy loaded from the current archive is kept as is.
    """
    sets = _archive_sets(db_path)
    if not sets:
        return sqlite_ready(db_path)
    ready = sqlite_ready(db_path)
    if (
        ready
        and _read_sidecar(db_path).get("archive") == _archive_digest(db_path)
        and _freshness(db_path)[1] > 0
    ):
        return True

    candidates: list[Path] = []
    try:
        for n, group in enumerate(sets):
            tmp = db_path.with_name(f"{db_path.name}.tmp{n}")
            candidates.append(tmp)
            _inflate(group, tmp)
        best = max(candidates, key=_freshness)
        if ready and _freshness(db_path) > _freshness(best):
            # Local edits are newer than the archive; keep them and mark dirty.
            _write_sidecar(db_path, content_digest(best))
            return True
        for suffix in ("-wal", "-shm"):
            db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)
        best.replace(db_path)
        _write_sidecar(db_path, content_digest(db_path))
    except (OSError, EOFError, sqlite3.Error) as exc:
        print(f"sqlite archive restore failed ({exc})")
        return sqlite_ready(db_path)
    finally:
        for tmp in candidates:
            tmp.unlink(missing_ok=True)
    return sqlite_ready(db_path)


def persist_sqlite_archive(db_path: Path = DB_PATH) -> list[Path]:
    """Write full.sqlite as gzip parts that each stay under GitHub's file cap."""
    if not sqlite_ready(db_path):
        return []
    conn = sqlite3.connect(db_path, timeout=60)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    content = content_digest(db_path)
    side = _read_sidecar(db_path)
    legacy = _legacy_gz(db_path)
    if (
        _archive_parts(db_path)
        and not legacy.exists()
        and side.get("content") == content
        and side.get("archive") == _archive_digest(db_path)
    ):
        return _archive_parts(db_path)

    tmp = db_path.with_name(db_path.name + ".gz.tmp")
    pieces: list[Path] = []
    try:
        with db_path.open("rb") as src, tmp.open("wb") as raw:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0) as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        with tmp.open("rb") as src:
            while True:
                block = src.read(ARCHIVE_PART_BYTES)
                if not block:
                    break
                piece = db_path.with_name(f"{db_path.name}.gz.part-{len(pieces):02d}.tmp")
                piece.write_bytes(block)
                pieces.append(piece)
        for old in _archive_parts(db_path):
            old.unlink()
        for piece in pieces:
            piece.replace(piece.with_suffix(""))
        legacy.unlink(missing_ok=True)
    finally:
        tmp.unlink(missing_ok=True)
        for piece in pieces:
            piece.unlink(missing_ok=True)
    _write_sidecar(db_path, content)
    total = sum(p.stat().st_size for p in _archive_parts(db_path))
    print(f"saved transcript store ({len(pieces)} archive parts, {total} bytes)", flush=True)
    return _archive_parts(db_path)


def _norm(s: str | None) -> str:
    return " ".join((s or "").casefold().split())


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path = active_db_path() if db_path == DB_PATH else db_path
    TRANSCRIPTS.mkdir(parents=True, exist_ok=True)
    if db_path == active_db_path() and not sqlite_ready(db_path):
        ensure_sqlite_materialized(db_path)
    # timeout helps when parallel harvest workers commit concurrently
    conn = sqlite3.connect(db_path, timeout=60)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=60000")
    except sqlite3.Error:
        pass
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS transcripts (
          episode_idx INTEGER PRIMARY KEY,
          podcast TEXT,
          episode TEXT,
          src TEXT NOT NULL,
          url TEXT,
          chars INTEGER NOT NULL,
          text TEXT NOT NULL,
          updated_at TEXT DEFAULT (datetime('now'))
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_transcripts_src ON transcripts(src)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_transcripts_podcast ON transcripts(podcast)"
    )
    conn.commit()
    return conn


def _row_to_dict(row: tuple) -> dict:
    return {
        "i": row[0],
        "p": row[1],
        "e": row[2],
        "src": row[3],
        "url": row[4],
        "chars": row[5],
        "text": row[6],
    }


def get_full_by_identity(
    conn: sqlite3.Connection,
    podcast: str | None,
    episode: str | None,
) -> dict | None:
    """Lookup by (podcast, episode) — stable across episodes.json rebuilds."""
    if not (podcast and episode):
        return None
    rows = conn.execute(
        "SELECT episode_idx, podcast, episode, src, url, chars, text FROM transcripts "
        "WHERE lower(trim(coalesce(podcast,''))) = lower(trim(?)) "
        "AND lower(trim(coalesce(episode,''))) = lower(trim(?))",
        (podcast, episode),
    ).fetchall()
    if not rows:
        return None
    # Prefer higher-trust / longer text if duplicates somehow exist.
    trust = {"youtube": 3, "transcript": 3, "stt": 2, "show-notes": 1}

    def _key(r: tuple) -> tuple:
        return (trust.get(r[3], 0), int(r[5] or 0))

    return _row_to_dict(max(rows, key=_key))


def upsert_full(
    conn: sqlite3.Connection,
    episode_idx: int,
    text: str,
    *,
    src: str,
    podcast: str | None = None,
    episode: str | None = None,
    url: str | None = None,
) -> bool:
    """Upsert full transcript. Returns True when a row was written/updated."""
    text = (text or "").strip()
    if len(text) < 80:
        return False
    # Identity is (podcast, episode). episode_idx can drift after rebuilds.
    # If this idx holds a different episode, write to the identity's idx instead
    # when known; otherwise refuse (caller should repair_episode_indices).
    write_idx = int(episode_idx)
    existing = conn.execute(
        "SELECT podcast, episode FROM transcripts WHERE episode_idx=?",
        (write_idx,),
    ).fetchone()
    if existing is not None and podcast is not None and episode is not None:
        if _norm(existing[0]) != _norm(podcast) or _norm(existing[1]) != _norm(
            episode
        ):
            by_id = get_full_by_identity(conn, podcast, episode)
            if by_id is not None:
                write_idx = int(by_id["i"])
            else:
                return False
    before = conn.total_changes
    conn.execute(
        """
        INSERT INTO transcripts(episode_idx, podcast, episode, src, url, chars, text, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(episode_idx) DO UPDATE SET
          podcast=excluded.podcast,
          episode=excluded.episode,
          src=excluded.src,
          url=excluded.url,
          chars=excluded.chars,
          text=excluded.text,
          updated_at=datetime('now')
        WHERE
          -- Only update when identity matches (also enforced in Python above).
          lower(trim(coalesce(transcripts.podcast,''))) = lower(trim(coalesce(excluded.podcast,'')))
          AND lower(trim(coalesce(transcripts.episode,''))) = lower(trim(coalesce(excluded.episode,'')))
          AND (
            -- Trust order: publisher transcript / YouTube captions > STT > show-notes.
            (
              excluded.src IN ('transcript', 'youtube')
              AND transcripts.src IN ('stt', 'show-notes')
            )
            OR (
              excluded.src IN ('transcript', 'stt', 'youtube')
              AND transcripts.src = 'show-notes'
            )
            OR (
              excluded.chars >= transcripts.chars
              AND NOT (
                excluded.src = 'stt'
                AND transcripts.src IN ('transcript', 'youtube')
                AND transcripts.chars >= 1200
              )
            )
            -- Allow STT to replace short publisher/caption stubs only.
            OR (
              excluded.src = 'stt'
              AND transcripts.src IN ('transcript', 'youtube')
              AND transcripts.chars < 1200
              AND excluded.chars >= 2000
            )
          )
        """,
        (
            write_idx,
            podcast,
            episode,
            src,
            url,
            len(text),
            text,
        ),
    )
    return conn.total_changes > before


def get_full(
    conn: sqlite3.Connection,
    episode_idx: int,
    *,
    expect_podcast: str | None = None,
    expect_episode: str | None = None,
    identity_fallback: bool = False,
) -> dict | None:
    """Lookup by episode_idx.

    When ``expect_*`` is set and the idx row is missing or mismatched, optionally
    fall back to (podcast, episode) identity. Default off so bulk scans
    (pick_candidates) stay O(1) per episode after repair.
    """
    row = conn.execute(
        "SELECT episode_idx, podcast, episode, src, url, chars, text FROM transcripts WHERE episode_idx=?",
        (int(episode_idx),),
    ).fetchone()
    if row:
        if expect_podcast is None and expect_episode is None:
            return _row_to_dict(row)
        if _norm(row[1]) == _norm(expect_podcast) and _norm(row[2]) == _norm(
            expect_episode
        ):
            return _row_to_dict(row)
    if identity_fallback and (
        expect_podcast is not None or expect_episode is not None
    ):
        return get_full_by_identity(conn, expect_podcast, expect_episode)
    return None


def assert_aligned(conn: sqlite3.Connection, episodes: list[dict]) -> dict:
    """Return alignment stats; raise if any row disagrees with episodes[idx]."""
    exact = poison = 0
    examples: list[dict] = []
    for idx, podcast, episode in conn.execute(
        "SELECT episode_idx, podcast, episode FROM transcripts"
    ):
        if not (0 <= int(idx) < len(episodes)):
            poison += 1
            continue
        ep = episodes[int(idx)]
        if _norm(ep.get("p")) == _norm(podcast) and _norm(ep.get("e")) == _norm(
            episode
        ):
            exact += 1
        else:
            poison += 1
            if len(examples) < 5:
                examples.append(
                    {
                        "idx": idx,
                        "store": {"p": podcast, "e": episode},
                        "actual": {"p": ep.get("p"), "e": ep.get("e")},
                    }
                )
    stats = {"exact": exact, "poison": poison, "examples": examples}
    if poison:
        raise RuntimeError(
            f"transcript index poison detected: {poison} bad / {exact} ok; "
            f"examples={examples}"
        )
    return stats


def full_text_map(
    conn: sqlite3.Connection,
    episodes: list[dict] | None = None,
) -> dict[str, str]:
    """episode_idx(str) → full text for theme tagging.

    If ``episodes`` is provided, only attach text when the stored podcast+episode
    labels match that index (or can be remapped by those labels). This guards
    against stale episode_idx after episodes.json was rebuilt/reordered.
    """
    rows = list(
        conn.execute(
            "SELECT episode_idx, podcast, episode, text FROM transcripts"
        )
    )
    if not episodes:
        return {str(idx): text for idx, _p, _e, text in rows if text}

    by_idx_ok: dict[str, str] = {}
    by_key: dict[tuple[str, str], str] = {}
    for idx, podcast, episode, text in rows:
        if not text:
            continue
        key = (_norm(podcast), _norm(episode))
        if key[0] and key[1]:
            # Prefer longer text if duplicate keys
            prev = by_key.get(key)
            if prev is None or len(text) > len(prev):
                by_key[key] = text
        if 0 <= int(idx) < len(episodes):
            ep = episodes[int(idx)]
            if _norm(ep.get("p")) == _norm(podcast) and _norm(ep.get("e")) == _norm(
                episode
            ):
                by_idx_ok[str(idx)] = text

    out: dict[str, str] = dict(by_idx_ok)
    for i, ep in enumerate(episodes):
        si = str(i)
        if si in out:
            continue
        key = (_norm(ep.get("p")), _norm(ep.get("e")))
        if key in by_key:
            out[si] = by_key[key]
    return out


def repair_episode_indices(
    conn: sqlite3.Connection, episodes: list[dict]
) -> dict:
    """Re-key transcript rows onto current episode indices by podcast+title.

    Orphan rows (no matching episode) are deleted so stale idx cannot poison tagging.
    """
    # O(1) lookup — nested scan was ~minutes on 8k×22k rows and invited drift bugs.
    by_key: dict[tuple[str, str], list[int]] = {}
    for i, ep in enumerate(episodes):
        key = (_norm(ep.get("p")), _norm(ep.get("e")))
        if key[0] and key[1]:
            by_key.setdefault(key, []).append(i)

    rows = list(
        conn.execute(
            "SELECT episode_idx, podcast, episode, src, url, chars, text, updated_at "
            "FROM transcripts ORDER BY episode_idx"
        )
    )
    target: dict[int, tuple] = {}
    orphans = 0
    collisions = 0
    for row in rows:
        _idx, podcast, episode, src, url, chars, text, updated_at = row
        key = (_norm(podcast), _norm(episode))
        slots = by_key.get(key) if key[0] and key[1] else None
        match_i = None
        if slots:
            # Repeated listens of one title keep their own rows in order.
            match_i = next((s for s in slots if s not in target), slots[0])
        if match_i is None:
            orphans += 1
            continue
        # Canonical labels from episodes.json (prevents case/whitespace drift)
        can_p = episodes[match_i].get("p") or podcast
        can_e = episodes[match_i].get("e") or episode
        prev = target.get(match_i)
        if prev is None or int(chars or 0) >= int(prev[5] or 0):
            if prev is not None:
                collisions += 1
            target[match_i] = (
                match_i,
                can_p,
                can_e,
                src,
                url,
                chars,
                text,
                updated_at,
            )
        else:
            collisions += 1

    conn.execute("DELETE FROM transcripts")
    conn.executemany(
        """
        INSERT INTO transcripts(episode_idx, podcast, episode, src, url, chars, text, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        list(target.values()),
    )
    conn.commit()
    return {
        "inputRows": len(rows),
        "kept": len(target),
        "orphansDeleted": orphans,
        "collisionsResolved": collisions,
    }


def coverage_stats(conn: sqlite3.Connection, total_episodes: int) -> dict:
    rows = conn.execute(
        "SELECT src, COUNT(*), SUM(chars) FROM transcripts GROUP BY src"
    ).fetchall()
    by_src = {src: {"count": n, "chars": int(chars or 0)} for src, n, chars in rows}
    n_full = conn.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0]
    n_transcriptish = conn.execute(
        "SELECT COUNT(*) FROM transcripts WHERE src IN ('transcript','stt','youtube')"
    ).fetchone()[0]
    long_n = conn.execute(
        "SELECT COUNT(*) FROM transcripts WHERE chars >= 2000"
    ).fetchone()[0]
    return {
        "totalEpisodes": total_episodes,
        "withAnyText": int(n_full),
        "withPublisherOrSttTranscript": int(n_transcriptish),
        "withLongText2000plus": int(long_n),
        "pctAnyText": round(100 * n_full / total_episodes, 2) if total_episodes else 0,
        "pctTranscript": round(100 * n_transcriptish / total_episodes, 2)
        if total_episodes
        else 0,
        "pctLongText": round(100 * long_n / total_episodes, 2) if total_episodes else 0,
        "bySrc": by_src,
    }


def snippet(text: str, limit: int = SNIPPET_CHARS) -> tuple[str, bool]:
    text = (text or "").strip()
    if len(text) <= limit:
        return text, False
    cut = text[:limit].rsplit(" ", 1)[0] or text[:limit]
    return cut.rstrip() + "…", True


def write_slim_notes(
    conn: sqlite3.Connection,
    notes_path: Path,
    meta_path: Path,
    total_episodes: int,
    *,
    preserve_notes: dict | None = None,
    episodes: list[dict] | None = None,
) -> dict:
    """Build Pages-friendly notes.json from the full store.

    When ``preserve_notes`` + ``episodes`` are given, keep prior note entries that
    are absent from sqlite but still label-aligned — so show-notes-only rows are
    not wiped by a transcript-index repair.
    """
    notes: dict[str, dict] = {}
    for idx, podcast, episode, src, url, chars, text in conn.execute(
        "SELECT episode_idx, podcast, episode, src, url, chars, text FROM transcripts"
    ):
        # Full transcripts stay in the private store. Pages may keep only
        # publisher show notes, plus coverage flags for transcript rows.
        if src in TRANSCRIPT_SRCS:
            snip, truncated = "", False
        else:
            snip, truncated = snippet(text)
        notes[str(idx)] = {
            "src": src,
            "text": snip,
            "chars": int(chars),
            "full": bool(chars > SNIPPET_CHARS),
            "truncated": truncated,
            "url": url,
            "p": podcast,
            "e": episode,
        }
    if preserve_notes and episodes:
        stored_by_key = {(_norm(row["p"]), _norm(row["e"])): row for row in notes.values()}
        by_key = {
            (_norm(ep.get("p")), _norm(ep.get("e"))): i
            for i, ep in enumerate(episodes)
            if (ep.get("p") or "").strip() and (ep.get("e") or "").strip()
        }
        for _k, row in preserve_notes.items():
            if not isinstance(row, dict):
                continue
            text = (row.get("text") or "").strip()
            if len(text) < 40:
                continue
            key = (_norm(row.get("p")), _norm(row.get("e")))
            match = by_key.get(key) if key[0] and key[1] else None
            if match is None:
                continue
            si = str(match)
            if si in notes:
                continue  # sqlite wins
            entry = dict(stored_by_key.get(key) or row)
            entry["p"] = episodes[match].get("p")
            entry["e"] = episodes[match].get("e")
            entry.setdefault("src", "show-notes")
            notes[si] = entry
    stats = coverage_stats(conn, total_episodes)
    notes_path.write_text(
        json.dumps(notes, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    meta = {
        **stats,
        "notesStored": len(notes),
        "snippetChars": SNIPPET_CHARS,
        "store": "transcripts/full.sqlite",
        "note": (
            "notes.json keeps publisher show notes and transcript coverage flags. "
            "Full transcript text stays in the private store and is not shipped to Pages."
        ),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (TRANSCRIPTS / "coverage.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return meta


if __name__ == "__main__":
    import sys

    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "load":
        raise SystemExit(0 if ensure_sqlite_materialized() else 1)
    if cmd == "save":
        if not ensure_sqlite_materialized():
            raise SystemExit(1)
        persist_sqlite_archive()
        raise SystemExit(0)
    raise SystemExit("usage: transcript_store.py load|save")
