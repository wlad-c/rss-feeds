#!/usr/bin/env python3
"""Multi-speaker voice-matched English audio dubbing for Xadrez Verbal episodes.

Synthesizes a translated script JSON using zero-shot voice cloning
(Resemble AI Chatterbox-Nano on CPU/GPU) conditioned on clean reference clips
extracted from each presenter's actual voice in the episode audio.

Every synthesized chunk is automatically verified for:
  1. Intelligibility via Whisper round-trip token similarity
  2. Speaker identity via VoiceEncoder cosine similarity against the presenter's
     original Portuguese reference clip
  3. Natural speaking rate (no runaway hallucinations or clipped endings)

Chunks that fall below quality thresholds are automatically retried with fresh
seeds and the highest-scoring take is kept. The final audio is stitched with
conversational pauses and mastered to -16 LUFS broadcast podcast loudness.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf
import torch
from chatterbox.tts_turbo import ChatterboxTurboTTS
from faster_whisper import WhisperModel


def patch_chatterbox_float32() -> None:
    """Keep Chatterbox loudness normalization in float32 on NumPy 1.26 / CPU."""
    orig_norm = ChatterboxTurboTTS.norm_loudness

    def _norm_f32(self, wav, sr, target_lufs=-27):
        return np.asarray(orig_norm(self, wav, sr, target_lufs), dtype=np.float32)

    ChatterboxTurboTTS.norm_loudness = _norm_f32


def extract_reference_wav(source: str, start: str, duration: str, out_wav: Path) -> None:
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-ss", start, "-t", duration,
        "-i", source,
        "-ar", "24000", "-ac", "1",
        str(out_wav),
    ]
    subprocess.run(cmd, check=True)


def normalize_words(text: str) -> list[str]:
    text = text.lower()
    text = text.replace("g-20", "g20").replace("g-7", "g7")
    text = text.replace("u.s.", "us")
    text = re.sub(r"[^a-z0-9'\s]", " ", text)
    return [w for w in text.split() if w]


def word_f1(expected: str, observed: str) -> float:
    exp = normalize_words(expected)
    obs = normalize_words(observed)
    if not exp or not obs:
        return 0.0
    from collections import Counter
    ce, co = Counter(exp), Counter(obs)
    overlap = sum((ce & co).values())
    prec = overlap / len(obs)
    rec = overlap / len(exp)
    if prec + rec == 0:
        return 0.0
    return 2 * prec * rec / (prec + rec)


def cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))


def trim_and_fade(wav: np.ndarray, sr: int, top_db: float = 44.0, fade_ms: float = 12.0) -> np.ndarray:
    trimmed, _ = librosa.effects.trim(wav, top_db=top_db, frame_length=1024, hop_length=256)
    if len(trimmed) < int(0.15 * sr):
        trimmed = wav
    # Keep generous breath margin so final consonants / quiet tails are never clipped
    pad_head = int(0.04 * sr)
    pad_tail = int(0.10 * sr)
    trimmed = np.pad(trimmed, (pad_head, pad_tail), mode="constant")
    n_fade = min(int(fade_ms * sr / 1000.0), len(trimmed) // 4)
    if n_fade > 1:
        ramp = np.linspace(0.0, 1.0, n_fade, dtype=np.float32)
        trimmed[:n_fade] *= ramp
        trimmed[-n_fade:] *= ramp[::-1]
    return trimmed.astype(np.float32)


def master_to_mp3(
    wav_path: Path,
    mp3_path: Path,
    bitrate: str,
    title: str,
    artist: str,
    album: str,
) -> None:
    mp3_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(wav_path),
        "-af", "highpass=f=65,loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:a", "libmp3lame", "-b:a", bitrate, "-ar", "24000", "-ac", "1",
        "-metadata", f"title={title}",
        "-metadata", f"artist={artist}",
        "-metadata", f"album={album}",
        str(mp3_path),
    ]
    subprocess.run(cmd, check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Synthesize voice-matched English audio for Xadrez Verbal.")
    ap.add_argument("--script", required=True, type=Path, help="Path to translated script JSON")
    ap.add_argument("--out-mp3", required=True, type=Path, help="Output mastered MP3 path")
    ap.add_argument("--out-report", type=Path, help="Optional JSON quality report path")
    ap.add_argument("--work-dir", type=Path, default=Path("/tmp/xv-dub-work"))
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--bitrate", default="112k")
    ap.add_argument("--max-retries", type=int, default=4)
    ap.add_argument("--whisper-model", default="base")
    args = ap.parse_args()

    torch.set_num_threads(args.threads)
    patch_chatterbox_float32()

    spec = json.loads(args.script.read_text(encoding="utf-8"))
    args.work_dir.mkdir(parents=True, exist_ok=True)

    print("Loading Chatterbox-Nano...", flush=True)
    t0 = time.time()
    model = ChatterboxTurboTTS.from_pretrained(device=args.device, nano=True)
    print(f"Loaded Chatterbox-Nano in {time.time() - t0:.1f}s (sr={model.sr})", flush=True)

    print(f"Loading faster-whisper ({args.whisper_model}) for quality verification...", flush=True)
    wm = WhisperModel(args.whisper_model, device="cpu", compute_type="int8", cpu_threads=args.threads)

    # Prepare per-speaker conditionals and reference embeddings for used speakers
    used_speakers = {ch["speaker"] for ch in spec["chunks"]}
    speaker_conds: dict[str, object] = {}
    speaker_embs: dict[str, np.ndarray] = {}
    for spk, cfg in spec["speakers"].items():
        if spk not in used_speakers:
            continue
        ref_path = args.work_dir / f"ref_{spk}.wav"
        if cfg.get("local_wav") and Path(cfg["local_wav"]).exists():
            ref_path = Path(cfg["local_wav"])
        elif not ref_path.exists():
            print(f"Extracting reference voice for {spk} ({cfg['ref_start']} +{cfg['ref_duration']})...", flush=True)
            extract_reference_wav(
                cfg.get("source_audio") or spec["source_audio_url"],
                cfg["ref_start"],
                cfg["ref_duration"],
                ref_path,
            )
        with torch.no_grad():
            model.prepare_conditionals(str(ref_path), exaggeration=0.0, norm_loudness=True)
        speaker_conds[spk] = model.conds
        ref_16k, _ = librosa.load(str(ref_path), sr=16000, mono=True)
        speaker_embs[spk] = model.ve.embeds_from_wavs([ref_16k], sample_rate=16000)[0]
        print(f"Prepared voice profile for '{spk}' from {ref_path}", flush=True)

    sr = model.sr
    chunks = spec["chunks"]
    stitched: list[np.ndarray] = []
    report_rows: list[dict] = []
    total_gen_s = 0.0
    t_all = time.time()

    for idx, ch in enumerate(chunks):
        spk = ch["speaker"]
        text = ch["text"].strip()
        pause_ms = int(ch.get("pause_after_ms", 260))
        model.conds = speaker_conds[spk]

        best = None
        for attempt in range(args.max_retries):
            seed = 1000 + idx * 31 + attempt * 7
            torch.manual_seed(seed)
            np.random.seed(seed)
            temp = 0.72 if attempt == 0 else max(0.55, 0.75 - 0.08 * attempt)
            t1 = time.time()
            wav_t = model.generate(
                text,
                temperature=temp,
                top_p=0.92,
                repetition_penalty=1.18,
            )
            dt = time.time() - t1
            wav = trim_and_fade(wav_t.squeeze(0).cpu().numpy(), sr)
            dur = len(wav) / sr

            # Quality check: Whisper round-trip + speaker cosine + speaking rate
            wav_16k = librosa.resample(wav, orig_sr=sr, target_sr=16000)
            segs, _ = wm.transcribe(wav_16k, language="en", vad_filter=False)
            heard = " ".join(s.text.strip() for s in segs).strip()
            f1 = word_f1(text, heard)
            emb = model.ve.embeds_from_wavs([wav_16k], sample_rate=16000)[0]
            sim = cosine_sim(emb, speaker_embs[spk])
            cps = len(text) / max(dur, 0.1)
            rate_ok = 9.0 <= cps <= 24.0
            score = f1 * 0.65 + sim * 0.35 - (0.0 if rate_ok else 0.25)

            cand = {
                "wav": wav,
                "dur": dur,
                "dt": dt,
                "f1": f1,
                "sim": sim,
                "cps": cps,
                "heard": heard,
                "attempt": attempt + 1,
                "score": score,
                "seed": seed,
            }
            if best is None or cand["score"] > best["score"]:
                best = cand
            if f1 >= 0.88 and sim >= 0.83 and rate_ok:
                break

        assert best is not None
        total_gen_s += best["dur"]
        chunk_wav = args.work_dir / f"chunk_{idx:02d}_{spk}.wav"
        sf.write(str(chunk_wav), best["wav"], sr)
        stitched.append(best["wav"])
        if idx < len(chunks) - 1 and pause_ms > 0:
            stitched.append(np.zeros(int(sr * pause_ms / 1000.0), dtype=np.float32))

        print(
            f"[{idx+1:02d}/{len(chunks):02d}] {spk:6s} dur={best['dur']:5.2f}s "
            f"f1={best['f1']:.3f} sim={best['sim']:.3f} cps={best['cps']:4.1f} "
            f"(try {best['attempt']}) | {text[:65]}",
            flush=True,
        )
        if best["f1"] < 0.88:
            print(f"    EXPECTED: {text}", flush=True)
            print(f"    HEARD:    {best['heard']}", flush=True)

        report_rows.append({
            "idx": idx,
            "speaker": spk,
            "source_time": ch.get("source_time"),
            "text": text,
            "heard": best["heard"],
            "duration_s": round(best["dur"], 3),
            "word_f1": round(best["f1"], 4),
            "speaker_cosine": round(best["sim"], 4),
            "chars_per_sec": round(best["cps"], 2),
            "attempts": best["attempt"],
            "seed": best["seed"],
        })

    full_wav = np.concatenate(stitched)
    raw_wav_path = args.work_dir / "stitched_raw.wav"
    sf.write(str(raw_wav_path), full_wav, sr)

    meta = spec.get("metadata", {})
    master_to_mp3(
        raw_wav_path,
        args.out_mp3,
        bitrate=args.bitrate,
        title=meta.get("title", "Xadrez Verbal (English Translation)"),
        artist=meta.get("artist", "Xadrez Verbal"),
        album=meta.get("album", "Xadrez Verbal — English Dub"),
    )

    elapsed = time.time() - t_all
    final_dur = len(full_wav) / sr
    avg_f1 = float(np.mean([r["word_f1"] for r in report_rows]))
    avg_sim = float(np.mean([r["speaker_cosine"] for r in report_rows]))
    summary = {
        "episode": meta.get("title"),
        "source_window": spec.get("source_window"),
        "output_mp3": str(args.out_mp3),
        "output_bytes": args.out_mp3.stat().st_size,
        "duration_s": round(final_dur, 2),
        "generation_wall_s": round(elapsed, 1),
        "avg_word_f1": round(avg_f1, 4),
        "avg_speaker_cosine": round(avg_sim, 4),
        "chunks": report_rows,
    }
    if args.out_report:
        args.out_report.parent.mkdir(parents=True, exist_ok=True)
        args.out_report.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"\nDONE! {final_dur:.1f}s audio written to {args.out_mp3} "
        f"({args.out_mp3.stat().st_size / 1024:.0f} KB) in {elapsed:.1f}s | "
        f"avg_word_f1={avg_f1:.3f}, avg_speaker_cosine={avg_sim:.3f}",
        flush=True,
    )


if __name__ == "__main__":
    main()
