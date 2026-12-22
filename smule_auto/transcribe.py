"""Whisper transcription of the vocal stem (word timestamps for alignment)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .audio import load_wav16k
from .config import Job
from .util import (
    SmuleAutoError,
    fmt_time,
    info,
    now_iso,
    read_json,
    read_lines,
    write_json,
    write_lines,
    write_text,
)


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\n", " ")).strip()


def transcribe_job(job: Job, log=info) -> dict[str, Any]:
    work_dir = job.work_dir
    wav_path = work_dir / "vocals16k.wav"
    metadata = read_json(work_dir / "metadata.json")
    if not wav_path.exists() or not metadata:
        raise SmuleAutoError("Prepared files are missing. Run: smule-auto prep --job <job>")

    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        raise SmuleAutoError(
            "faster-whisper is not installed. Install dependencies with: pip install -r requirements.txt"
        ) from exc

    supplied_lyrics_path = work_dir / "lyrics.source.txt"
    lyrics_kind = ((metadata.get("lyrics") or {}).get("kind") or "").strip()
    if not lyrics_kind:
        lyrics_kind = "supplied" if supplied_lyrics_path.exists() else "asr_draft"
    supplied_lines: list[str] = []
    if lyrics_kind == "supplied" and supplied_lyrics_path.exists():
        supplied_lines = read_lines(supplied_lyrics_path)

    prompt = job.option("prompt")
    if not prompt and supplied_lines:
        prompt = " ".join(supplied_lines)[:900]
    if prompt:
        prompt = str(prompt).replace("\n", " ")[:900]

    configured_language = job.language
    raw_lang = configured_language.strip().lower().replace("_", "-")
    whisper_language = None if raw_lang in ("", "auto", "none") else raw_lang.split("-")[0]

    model_name = str(job.option("model", "medium"))
    device = str(job.option("device", "cpu"))
    compute_type = str(job.option("compute_type", "int8"))
    model_dir = job.option("model_dir")
    log(
        f"Loading Whisper model {model_name!r} (device={device}, compute_type={compute_type}, "
        f"language={whisper_language or 'auto'})..."
    )
    try:
        model = WhisperModel(
            model_name,
            device=device,
            compute_type=compute_type,
            download_root=str(model_dir) if model_dir else None,
        )
    except Exception as exc:
        raise SmuleAutoError(
            f"Could not load Whisper model {model_name!r}: {exc}\n"
            "The first run downloads the model. Check network access, or set options.model_dir / a smaller model."
        ) from exc

    log(f"Transcribing {wav_path.name} with word timestamps...")
    audio = load_wav16k(wav_path)
    try:
        segments_iter, whisper_info = model.transcribe(
            audio,
            language=whisper_language,
            word_timestamps=True,
            beam_size=5,
            vad_filter=False,
            initial_prompt=prompt or None,
            condition_on_previous_text=False,
        )
        words: list[dict[str, Any]] = []
        asr_segments: list[dict[str, Any]] = []
        draft_lines: list[str] = []
        for seg in segments_iter:
            seg_text = _clean_text(getattr(seg, "text", "") or "")
            seg_words = []
            for w in getattr(seg, "words", None) or []:
                word_text = (getattr(w, "word", "") or "").strip()
                if not word_text:
                    continue
                item = {
                    "s": round(float(w.start), 3),
                    "e": round(float(w.end), 3),
                    "w": word_text,
                    "p": round(float(getattr(w, "probability", 0.0) or 0.0), 3),
                }
                words.append(item)
                seg_words.append(word_text)
            if seg_text or seg_words:
                text = seg_text or _clean_text(" ".join(seg_words))
                if text:
                    draft_lines.append(text)
                asr_segments.append(
                    {
                        "start": round(float(seg.start), 3),
                        "end": round(float(seg.end), 3),
                        "text": text,
                    }
                )
    except Exception as exc:
        raise SmuleAutoError(f"Whisper transcription failed: {exc}") from exc

    if not words:
        raise SmuleAutoError(
            "Whisper returned no words from the vocal stem. Check that the vocal stem is not silent or corrupt."
        )
    if not draft_lines:
        draft_lines = [seg["text"] for seg in asr_segments if seg.get("text")]
    if not draft_lines:
        raise SmuleAutoError("Whisper returned no text segments.")

    write_json(work_dir / "words.json", words, indent=0)
    write_json(work_dir / "asr_segments.json", asr_segments)

    transcript = "\n".join(f"[{fmt_time(seg['start'], 1)}] {seg['text']}" for seg in asr_segments) + "\n"
    write_text(work_dir / "transcript.txt", transcript)

    draft_path = work_dir / "lyrics.draft.txt"
    write_lines(draft_path, draft_lines)
    if lyrics_kind != "supplied":
        write_lines(work_dir / "lyrics.txt", draft_lines)
        log(f"No supplied lyrics: wrote ASR draft to {draft_path.name} and {work_dir / 'lyrics.txt'}")
        log("Review/edit work/lyrics.txt before align, or re-run init/prep with --lyrics to make lyrics canonical.")
    else:
        log(f"Supplied lyrics remain canonical in work/lyrics.txt; ASR draft saved separately as {draft_path.name}")

    result: dict[str, Any] = {
        "model": model_name,
        "device": device,
        "compute_type": compute_type,
        "language": configured_language,
        "whisper_language": whisper_language,
        "detected_language": getattr(whisper_info, "language", None),
        "language_probability": round(float(getattr(whisper_info, "language_probability", 0.0) or 0.0), 3),
        "duration": round(float(getattr(whisper_info, "duration", 0.0) or 0.0), 3),
        "segment_count": len(asr_segments),
        "word_count": len(words),
        "lyrics_kind": lyrics_kind,
        "prompt_used": bool(prompt),
        "created_at": now_iso(),
    }
    write_json(work_dir / "transcribe.json", result)
    log(
        f"Transcribed {result['word_count']} words in {result['segment_count']} segments; "
        f"detected={result['detected_language']} ({result['language_probability']:.2f})"
    )
    log(f"Wrote {work_dir / 'words.json'} and {work_dir / 'transcript.txt'}")
    return result
