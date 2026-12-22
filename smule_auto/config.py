"""Job manifest creation, loading, and path resolution."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .constants import (
    DEFAULT_OPTIONS,
    DEFAULT_SMULE,
    LANGUAGE_NAMES,
    MAX_ARTIST_LENGTH,
    MAX_TAG_CSV_LENGTH,
    MAX_TAG_LENGTH,
    MAX_TITLE_LENGTH,
)
from .util import SmuleAutoError, ensure_dir, now_iso, read_json, safe_filename, smule_len, write_json


@dataclass
class Job:
    dir: Path
    data: dict[str, Any]

    @property
    def job_file(self) -> Path:
        return self.dir / "job.json"

    @property
    def work_dir(self) -> Path:
        return self.dir / "work"

    @property
    def logs_dir(self) -> Path:
        return self.dir / "logs"

    @property
    def slug(self) -> str:
        return str(self.data.get("slug") or safe_filename(self.data.get("title") or "song"))

    @property
    def title(self) -> str:
        return str(self.data.get("title") or "")

    @property
    def artist(self) -> str:
        return str(self.data.get("artist") or "")

    @property
    def language(self) -> str:
        return str(self.data.get("language") or "ms")

    def option(self, key: str, default: Any = None) -> Any:
        opts = self.data.setdefault("options", {})
        if key in opts and opts[key] is not None:
            return opts[key]
        return DEFAULT_OPTIONS.get(key, default)

    def smule_opt(self, key: str, default: Any = None) -> Any:
        opts = self.data.setdefault("smule", {})
        if key in opts and opts[key] is not None:
            return opts[key]
        return DEFAULT_SMULE.get(key, default)

    def resolve_path(self, value: str | os.PathLike[str] | None) -> Path | None:
        if value is None or str(value).strip() == "":
            return None
        p = Path(str(value)).expanduser()
        if not p.is_absolute():
            p = self.dir / p
        return p.resolve()

    def input_path(self, key: str) -> Path | None:
        inputs = self.data.get("inputs") or {}
        return self.resolve_path(inputs.get(key))

    def save(self) -> None:
        write_json(self.job_file, self.data)

    def ensure_dirs(self) -> None:
        ensure_dir(self.work_dir)
        ensure_dir(self.logs_dir)


def load_job(job_arg: str | os.PathLike[str]) -> Job:
    p = Path(job_arg).expanduser()
    if p.is_file() and p.name.lower() == "job.json":
        p = p.parent
    p = p.resolve()
    job_file = p / "job.json"
    if not job_file.exists():
        raise SmuleAutoError(
            f"Job manifest not found: {job_file}\n"
            f"Create one first with: smule-auto init --job \"{p}\" --title ... --artist ... "
            f"--instrumental ... --vocals ..."
        )
    data = read_json(job_file)
    if not isinstance(data, dict):
        raise SmuleAutoError(f"Invalid job manifest (expected a JSON object): {job_file}")
    return Job(dir=p, data=data)


def _parse_genre(value: str) -> dict[str, Any]:
    raw = value.strip()
    if not raw:
        raise SmuleAutoError("Empty --genre value")
    label = raw
    id_part: str | None = None
    for sep in ("=", "|"):
        if sep in raw:
            left, right = raw.rsplit(sep, 1)
            if right.strip().isdigit():
                label, id_part = left.strip(), right.strip()
                break
    if not label:
        raise SmuleAutoError(f"Could not parse --genre value: {value!r}")
    genre_id = int(id_part) if id_part is not None else None
    return {"id": genre_id, "label": label}


def _parse_tags(values: list[str] | None) -> list[str]:
    tags: list[str] = []
    for value in values or []:
        for part in value.replace(";", ",").split(","):
            tag = part.strip()
            if tag and tag not in tags:
                tags.append(tag)
    for tag in tags:
        if smule_len(tag) > MAX_TAG_LENGTH:
            raise SmuleAutoError(
                f"Tag {tag!r} is {smule_len(tag)} characters; Smule's maximum is {MAX_TAG_LENGTH}."
            )
    if smule_len(",".join(tags)) > MAX_TAG_CSV_LENGTH:
        raise SmuleAutoError(
            f"Tags are too long as a CSV ({smule_len(','.join(tags))} > {MAX_TAG_CSV_LENGTH}). "
            "Remove or shorten tags."
        )
    return tags


def _copy_input(src: Path, dest_dir: Path, stem: str) -> str:
    dest_dir.mkdir(parents=True, exist_ok=True)
    suffix = src.suffix.lower()
    if suffix == ".jpeg":
        suffix = ".jpg"
    dest = dest_dir / f"{stem}{suffix}"
    if src.resolve() != dest.resolve():
        shutil.copy2(src, dest)
    return dest.relative_to(dest_dir.parent).as_posix()


def init_job(
    job_dir: str | os.PathLike[str],
    *,
    title: str,
    artist: str,
    instrumental: str | os.PathLike[str],
    vocals: str | os.PathLike[str],
    lyrics: str | os.PathLike[str] | None = None,
    original: str | os.PathLike[str] | None = None,
    cover: str | os.PathLike[str] | None = None,
    language: str = "ms",
    language_name: str | None = None,
    genres: list[str] | None = None,
    tags: list[str] | None = None,
    slug: str | None = None,
    model: str = "medium",
    device: str = "cpu",
    compute_type: str = "int8",
    model_dir: str | None = None,
    prompt: str | None = None,
    max_line_chars: int = 40,
    p_min: float = 0.35,
    match_threshold: float = 0.66,
    upload_bitrate_kbps: int = 160,
    max_upload_mb: float = 5.0,
    max_audio_duration_sec: float = 600.0,
    auto_split: bool = True,
    profile_dir: str | None = None,
    channel: str = "chrome",
    headless: bool = False,
    login_timeout_sec: int = 600,
    save_timeout_sec: int = 900,
    copy_inputs: bool = False,
    force: bool = False,
) -> Job:
    job_dir = Path(job_dir).expanduser().resolve()
    job_file = job_dir / "job.json"
    if job_file.exists() and not force:
        raise SmuleAutoError(f"Job already exists: {job_file}\nUse --force to overwrite it.")

    title = (title or "").strip()
    artist = (artist or "").strip()
    if not title:
        raise SmuleAutoError("--title is required and cannot be empty")
    if not artist:
        raise SmuleAutoError("--artist is required and cannot be empty")
    if smule_len(title) > MAX_TITLE_LENGTH:
        raise SmuleAutoError(
            f"Title is {smule_len(title)} characters; Smule's maximum is {MAX_TITLE_LENGTH}."
        )
    if smule_len(artist) > MAX_ARTIST_LENGTH:
        raise SmuleAutoError(
            f"Artist is {smule_len(artist)} characters; Smule's maximum is {MAX_ARTIST_LENGTH}."
        )

    def _resolve_input(value: str | os.PathLike[str] | None, label: str, required: bool = False) -> Path | None:
        if value is None or str(value).strip() == "":
            if required:
                raise SmuleAutoError(f"--{label} is required")
            return None
        p = Path(value).expanduser().resolve()
        if not p.exists():
            raise SmuleAutoError(f"{label.capitalize()} file not found: {p}")
        if not p.is_file():
            raise SmuleAutoError(f"{label.capitalize()} path is not a file: {p}")
        return p

    inst_path = _resolve_input(instrumental, "instrumental", required=True)
    voc_path = _resolve_input(vocals, "vocals", required=True)
    lyr_path = _resolve_input(lyrics, "lyrics")
    orig_path = _resolve_input(original, "original")
    cover_path = _resolve_input(cover, "cover")
    assert inst_path and voc_path

    inputs_dir = job_dir / "inputs"
    if copy_inputs:
        inst_value = _copy_input(inst_path, inputs_dir, "instrumental")
        voc_value = _copy_input(voc_path, inputs_dir, "vocals")
        lyr_value = _copy_input(lyr_path, inputs_dir, "lyrics") if lyr_path else None
        orig_value = _copy_input(orig_path, inputs_dir, "original") if orig_path else None
        cover_value = _copy_input(cover_path, inputs_dir, "cover") if cover_path else None
    else:
        inst_value = str(inst_path)
        voc_value = str(voc_path)
        lyr_value = str(lyr_path) if lyr_path else None
        orig_value = str(orig_path) if orig_path else None
        cover_value = str(cover_path) if cover_path else None

    lang = (language or "ms").strip()
    lang_key = lang.lower().replace("_", "-").split("-")[0]
    lang_name = (language_name or LANGUAGE_NAMES.get(lang_key, "")).strip()
    parsed_genres = [_parse_genre(g) for g in (genres or [])]
    parsed_tags = _parse_tags(tags)

    profile_value = str(Path(profile_dir).expanduser().resolve()) if profile_dir else None
    data: dict[str, Any] = {
        "schema_version": 1,
        "slug": (slug or title).strip() and safe_filename((slug or title).strip()).lower().replace(" ", "-"),
        "title": title,
        "artist": artist,
        "language": lang,
        "language_name": lang_name,
        "genres": parsed_genres,
        "tags": parsed_tags,
        "inputs": {
            "instrumental": inst_value,
            "vocals": voc_value,
            "lyrics": lyr_value,
            "original": orig_value,
            "cover": cover_value,
        },
        "options": {
            **DEFAULT_OPTIONS,
            "model": model,
            "device": device,
            "compute_type": compute_type,
            "model_dir": str(Path(model_dir).expanduser().resolve()) if model_dir else None,
            "prompt": prompt,
            "max_line_chars": int(max_line_chars),
            "p_min": float(p_min),
            "match_threshold": float(match_threshold),
            "upload_bitrate_kbps": int(upload_bitrate_kbps),
            "max_upload_mb": float(max_upload_mb),
            "max_audio_duration_sec": float(max_audio_duration_sec),
            "auto_split": bool(auto_split),
        },
        "smule": {
            **DEFAULT_SMULE,
            "profile_dir": profile_value,
            "channel": channel,
            "headless": bool(headless),
            "login_timeout_sec": int(login_timeout_sec),
            "save_timeout_sec": int(save_timeout_sec),
        },
        "created_at": now_iso(),
    }

    job = Job(dir=job_dir, data=data)
    job.ensure_dirs()
    job.save()
    return job
