"""Audio preparation: probing, MP3 encoding, cover extraction, metadata."""

from __future__ import annotations

import base64
import json
import shutil
import wave
from pathlib import Path
from typing import Any

from .config import Job
from .constants import MAX_UPLOAD_BYTES
from .util import (
    SmuleAutoError,
    ensure_dir,
    info,
    now_iso,
    read_lines,
    run_cmd,
    which,
    write_json,
    write_lines,
)

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
MIME_BY_SUFFIX = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def ffprobe(path: str | Path) -> dict[str, Any]:
    """Return basic media information using ffprobe."""
    p = Path(path)
    if not p.exists():
        raise SmuleAutoError(f"Media file not found: {p}")
    proc = run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(p),
        ],
        check=True,
    )
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise SmuleAutoError(f"Could not parse ffprobe output for {p}") from exc
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    duration_raw = fmt.get("duration") or audio_stream.get("duration") or 0
    bit_rate_raw = fmt.get("bit_rate") or audio_stream.get("bit_rate") or 0
    size_raw = fmt.get("size") or p.stat().st_size
    try:
        duration = float(duration_raw)
    except (TypeError, ValueError):
        duration = 0.0
    try:
        bit_rate = int(float(bit_rate_raw))
    except (TypeError, ValueError):
        bit_rate = 0
    try:
        size = int(float(size_raw))
    except (TypeError, ValueError):
        size = p.stat().st_size
    return {
        "path": str(p),
        "name": p.name,
        "size": size,
        "duration": round(duration, 6),
        "bit_rate": bit_rate,
        "bitrate_kbps": round(bit_rate / 1000) if bit_rate else None,
        "format_name": fmt.get("format_name"),
        "codec_name": audio_stream.get("codec_name") or video_stream.get("codec_name"),
        "sample_rate": int(audio_stream.get("sample_rate") or 0) or None,
        "channels": int(audio_stream.get("channels") or 0) or None,
        "codec_type": audio_stream.get("codec_type") or video_stream.get("codec_type"),
        "width": int(video_stream.get("width") or 0) or None,
        "height": int(video_stream.get("height") or 0) or None,
    }


def image_dimensions(path: str | Path) -> tuple[int, int] | None:
    try:
        probe = ffprobe(path)
    except Exception:
        return None
    w, h = probe.get("width"), probe.get("height")
    if w and h:
        return int(w), int(h)
    return None


def extract_embedded_cover(path: str | Path) -> tuple[bytes, str] | None:
    """Try to read embedded cover art from an audio file using mutagen."""
    p = Path(path)
    if not p.exists():
        return None
    try:
        import mutagen
        from mutagen.flac import Picture
    except Exception:
        return None
    try:
        f = mutagen.File(str(p))
    except Exception:
        return None
    if f is None or getattr(f, "tags", None) is None:
        return None
    tags = f.tags

    # ID3 APIC
    try:
        if hasattr(tags, "getall"):
            pics = tags.getall("APIC")
            if pics:
                pic = pics[0]
                return bytes(pic.data), (pic.mime or "image/jpeg")
    except Exception:
        pass

    # MP4 / M4A covr
    try:
        covr = tags.get("covr") if hasattr(tags, "get") else None
        if covr:
            item = covr[0]
            image_format = getattr(item, "imageformat", None)
            mime = "image/png" if image_format == 14 else "image/jpeg"
            return bytes(item), mime
    except Exception:
        pass

    # FLAC pictures
    try:
        pictures = getattr(f, "pictures", None)
        if pictures:
            pic = pictures[0]
            return bytes(pic.data), (pic.mime or "image/jpeg")
    except Exception:
        pass

    # Ogg Vorbis / Opus metadata_block_picture
    try:
        raw = tags.get("metadata_block_picture") if hasattr(tags, "get") else None
        if raw:
            value = raw[0] if isinstance(raw, list) else raw
            pic = Picture(base64.b64decode(value))
            return bytes(pic.data), (pic.mime or "image/jpeg")
    except Exception:
        pass

    return None


def cover_data_url(path: str | Path) -> str:
    p = Path(path)
    if not p.exists():
        raise SmuleAutoError(f"Cover image not found: {p}")
    mime = MIME_BY_SUFFIX.get(p.suffix.lower(), "image/jpeg")
    data = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{data}"


def load_wav16k(path: str | Path):
    """Load the prepared 16 kHz mono 16-bit WAV as float32 numpy audio."""
    import numpy as np

    p = Path(path)
    if not p.exists():
        raise SmuleAutoError(f"Prepared vocals WAV not found: {p}")
    with wave.open(str(p), "rb") as w:
        sr, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(n)
    if sw != 2 or sr != 16000 or ch != 1:
        raise SmuleAutoError(
            f"Expected 16 kHz mono 16-bit WAV for alignment, got sr={sr} ch={ch} sample_width={sw}: {p}"
        )
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def voiced_mask(wav_path: str | Path, frame: float = 0.05):
    """Return (RMS frames, hop_seconds, threshold) for a 16-bit WAV, or Nones."""
    import numpy as np

    p = Path(wav_path)
    if not p.exists():
        return None, None, None
    try:
        with wave.open(str(p), "rb") as w:
            sr, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
            raw = w.readframes(n)
    except Exception:
        return None, None, None
    if sw != 2 or sr <= 0 or not raw:
        return None, None, None
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    hop = int(sr * frame)
    if hop <= 0 or len(x) < hop:
        return None, None, None
    frames = len(x) // hop
    rms = np.sqrt(np.mean(x[: frames * hop].reshape(frames, hop) ** 2, axis=1) + 1e-12)
    thr = float(np.percentile(rms, 60) * 0.35)
    return rms, hop / sr, thr


def compute_voiced_flags(ts_values: list[float], wav_path: str | Path) -> list[bool | None]:
    rms, hop_s, thr = voiced_mask(wav_path)
    if rms is None or hop_s is None or thr is None:
        return [None] * len(ts_values)
    flags: list[bool | None] = []
    for t in ts_values:
        i0 = max(0, int((float(t) - 0.25) / hop_s))
        i1 = min(len(rms), int((float(t) + 0.6) / hop_s) + 1)
        flags.append(bool(i1 > i0 and float(rms[i0:i1].max()) > thr))
    return flags


def _write_cover_from_bytes(work_dir: Path, data: bytes, mime: str) -> Path:
    ext = ".png" if "png" in (mime or "").lower() else ".jpg"
    path = work_dir / f"cover{ext}"
    path.write_bytes(data)
    return path


def _prepare_cover(job: Job, metadata_sources: list[Path], log) -> dict[str, Any] | None:
    work_dir = job.work_dir
    cover_src = job.input_path("cover")
    cover_path: Path | None = None
    source_label: str | None = None

    if cover_src is not None:
        if not cover_src.exists():
            raise SmuleAutoError(f"Cover image not found: {cover_src}")
        dims = image_dimensions(cover_src)
        if dims is None:
            raise SmuleAutoError(f"Cover file does not look like a readable image: {cover_src}")
        suffix = cover_src.suffix.lower()
        if suffix == ".jpeg":
            suffix = ".jpg"
        if suffix in {".jpg", ".png"}:
            cover_path = work_dir / f"cover{suffix}"
            if cover_src.resolve() != cover_path.resolve():
                shutil.copy2(cover_src, cover_path)
        else:
            cover_path = work_dir / "cover.jpg"
            run_cmd(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(cover_src),
                    "-frames:v",
                    "1",
                    str(cover_path),
                ]
            )
        source_label = "provided"
    else:
        for src in metadata_sources:
            if not src or not src.exists():
                continue
            embedded = extract_embedded_cover(src)
            if embedded:
                data, mime = embedded
                cover_path = _write_cover_from_bytes(work_dir, data, mime)
                source_label = f"embedded:{src.name}"
                break

    if cover_path is None or not cover_path.exists():
        log("No cover image found (provide --cover at init or embedded art in original/instrumental).")
        return None

    dims = image_dimensions(cover_path)
    if dims is None:
        raise SmuleAutoError(f"Prepared cover is not a readable image: {cover_path}")
    width, height = dims
    if width < 300 or height < 300:
        log(f"WARNING: cover is {width}x{height}; Smule may require a larger image (300x300+ recommended).")
    # Remove stale alternate cover extension from an earlier prep run.
    for other in (work_dir / "cover.jpg", work_dir / "cover.png"):
        if other != cover_path and other.exists():
            try:
                other.unlink()
            except OSError:
                pass
    log(f"Cover: {cover_path.name} ({width}x{height}, {source_label})")
    return {
        "path": str(cover_path),
        "file": cover_path.name,
        "source": source_label,
        "width": width,
        "height": height,
        "size": cover_path.stat().st_size,
    }


def _encode_upload_mp3(
    source: Path,
    destination: Path,
    source_probe: dict[str, Any],
    target_kbps: int,
    max_bytes: int,
    log,
) -> tuple[int, bool]:
    """Create an uploadable MP3 <= max_bytes. Returns (actual_kbps, was_copied)."""
    src_size = source.stat().st_size
    src_kbps = int(source_probe.get("bitrate_kbps") or 0)
    if (
        source.suffix.lower() == ".mp3"
        and src_size <= max_bytes
        and src_kbps
        and src_kbps <= target_kbps * 1.05
    ):
        shutil.copy2(source, destination)
        log(f"Upload audio: copied already-small MP3 ({src_kbps} kbps, {src_size / 1048576:.2f} MiB)")
        return src_kbps, True

    bitrate = max(32, int(target_kbps))
    while True:
        run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-vn",
                "-map_metadata",
                "-1",
                "-c:a",
                "libmp3lame",
                "-b:a",
                f"{bitrate}k",
                "-id3v2_version",
                "3",
                str(destination),
            ]
        )
        size = destination.stat().st_size
        if size <= max_bytes:
            log(
                f"Upload audio: encoded MP3 at {bitrate} kbps "
                f"({size / 1048576:.2f} MiB, limit {max_bytes / 1048576:.2f} MiB)"
            )
            return bitrate, False
        if bitrate <= 64:
            raise SmuleAutoError(
                f"Could not fit the instrumental under {max_bytes / 1048576:.2f} MiB even at 64 kbps "
                f"(got {size / 1048576:.2f} MiB). Shorten the track or raise options.max_upload_mb if Smule allows it."
            )
        bitrate = max(64, bitrate - 16)
        log(f"Upload audio still {size / 1048576:.2f} MiB at {bitrate + 16} kbps; retrying at {bitrate} kbps")


def prepare_audio(job: Job, log=info) -> dict[str, Any]:
    """Prepare all offline audio/text assets under <job>/work/."""
    job.ensure_dirs()
    work_dir = job.work_dir
    log(f"Job: {job.title} - {job.artist}  ({job.dir})")

    if not which("ffmpeg") or not which("ffprobe"):
        raise SmuleAutoError("ffmpeg and ffprobe must both be installed and available on PATH.")

    inst = job.input_path("instrumental")
    voc = job.input_path("vocals")
    if inst is None or not inst.exists():
        raise SmuleAutoError(f"Instrumental input not found: {inst}")
    if voc is None or not voc.exists():
        raise SmuleAutoError(f"Vocals input not found: {voc}")
    orig = job.input_path("original")
    if orig is not None and not orig.exists():
        orig = None

    inst_probe = ffprobe(inst)
    voc_probe = ffprobe(voc)
    orig_probe = ffprobe(orig) if orig is not None else None

    duration = float(inst_probe.get("duration") or 0.0)
    if duration <= 0:
        raise SmuleAutoError(f"Could not read a positive duration from the instrumental: {inst}")
    max_duration = float(job.option("max_audio_duration_sec", 600.0))
    if duration > max_duration + 0.5:
        raise SmuleAutoError(
            f"Instrumental is {duration:.1f}s; Smule's configured maximum is about {max_duration:.0f}s. "
            "Shorten the instrumental or adjust options.max_audio_duration_sec only if Smule allows it."
        )

    target_kbps = int(job.option("upload_bitrate_kbps", 160))
    max_bytes = int(float(job.option("max_upload_mb", 5.0)) * 1024 * 1024)
    if max_bytes <= 0:
        max_bytes = MAX_UPLOAD_BYTES
    upload_path = work_dir / "instrumental_upload.mp3"
    actual_kbps, copied = _encode_upload_mp3(inst, upload_path, inst_probe, target_kbps, max_bytes, log)
    upload_probe = ffprobe(upload_path)
    if upload_probe["size"] > max_bytes:
        raise SmuleAutoError(
            f"Prepared upload is {upload_probe['size'] / 1048576:.2f} MiB, above the {max_bytes / 1048576:.2f} MiB limit."
        )
    log(
        f"Instrumental: {duration:.2f}s, {inst_probe.get('bitrate_kbps')} kbps source -> "
        f"{upload_probe['size'] / 1048576:.2f} MiB upload ({actual_kbps} kbps)"
    )

    # 16 kHz mono WAV of the vocal stem, used only for alignment/verification.
    vocals_wav = work_dir / "vocals16k.wav"
    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(voc),
            "-vn",
            "-map_metadata",
            "-1",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-sample_fmt",
            "s16",
            str(vocals_wav),
        ]
    )
    log(f"Vocals stem: {float(voc_probe.get('duration') or 0):.2f}s -> {vocals_wav.name} (alignment only, never uploaded)")

    cover_info = _prepare_cover(job, [p for p in (orig, inst, voc) if p is not None], log)

    lyrics_src = job.input_path("lyrics")
    if lyrics_src is not None and lyrics_src.exists():
        lines = read_lines(lyrics_src)
        if not lines:
            raise SmuleAutoError(f"Lyrics file has no non-empty lines: {lyrics_src}")
        write_lines(work_dir / "lyrics.source.txt", lines)
        write_lines(work_dir / "lyrics.txt", lines)
        lyrics_kind = "supplied"
        lyrics_info = {"source": str(lyrics_src), "kind": lyrics_kind, "line_count": len(lines)}
        log(f"Lyrics: supplied, {len(lines)} lines (canonical; will be checked against vocals)")
    else:
        lyrics_kind = "asr_draft"
        lyrics_info = {"source": None, "kind": lyrics_kind, "line_count": None}
        log("Lyrics: not supplied; transcribe will create an ASR draft at work/lyrics.draft.txt")

    metadata: dict[str, Any] = {
        "slug": job.slug,
        "title": job.title,
        "artist": job.artist,
        "prepared_at": now_iso(),
        "duration": round(float(upload_probe.get("duration") or duration), 3),
        "instrumental": inst_probe,
        "upload": {
            "file": upload_path.name,
            "path": str(upload_path),
            "size": upload_probe["size"],
            "duration": upload_probe["duration"],
            "bitrate_kbps": upload_probe.get("bitrate_kbps") or actual_kbps,
            "codec_name": upload_probe.get("codec_name"),
            "was_copied": copied,
            "max_upload_bytes": max_bytes,
        },
        "vocals": {
            **voc_probe,
            "prepared_wav": str(vocals_wav),
        },
        "original": orig_probe,
        "cover": cover_info,
        "lyrics": lyrics_info,
    }
    write_json(work_dir / "metadata.json", metadata)
    log(f"Wrote {work_dir / 'metadata.json'}")
    return metadata
