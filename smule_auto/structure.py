"""Build and validate Smule structure segments from final lyric timings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import Job
from .constants import MIN_SEGMENT_DURATION, SEGMENT_TYPE_ALIASES, SEGMENT_TYPES
from .util import (
    SmuleAutoError,
    fmt_time,
    info,
    now_iso,
    print_rows,
    read_json,
    write_json,
)


def normalize_segment_type(value: str) -> str:
    raw = (value or "").strip()
    if raw in SEGMENT_TYPES:
        return raw
    key = raw.lower().replace("_", " ").strip()
    if key in SEGMENT_TYPE_ALIASES:
        return SEGMENT_TYPE_ALIASES[key]
    key2 = key.replace(" ", "")
    if key2 in SEGMENT_TYPE_ALIASES:
        return SEGMENT_TYPE_ALIASES[key2]
    raise SmuleAutoError(
        f"Unknown segment type {value!r}. Allowed types: {', '.join(SEGMENT_TYPES)} "
        "(common aliases like Pre-Chorus and Interlude are also accepted)."
    )


def parse_sections(raw: Any) -> list[dict[str, Any]]:
    """Normalize sections.json/job.json sections into a list of sections."""
    if isinstance(raw, dict):
        raw = raw.get("sections", raw)
    if not isinstance(raw, list) or not raw:
        raise SmuleAutoError("sections must be a non-empty list (or {\"sections\": [...]}).")

    sections: list[dict[str, Any]] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise SmuleAutoError(f"Section {i} must be an object")
        stype = normalize_segment_type(str(item.get("type") or item.get("segment_type") or ""))
        label = item.get("label", item.get("name"))
        if label is None or str(label).strip() == "":
            label = stype
        label = str(label).strip()

        line_indices: list[int] = []
        if "lines" in item:
            raw_lines = item["lines"]
            if not isinstance(raw_lines, list):
                raise SmuleAutoError(f"Section {i} ({label}) field 'lines' must be a list of 0-based indices")
            for value in raw_lines:
                try:
                    line_indices.append(int(value))
                except (TypeError, ValueError) as exc:
                    raise SmuleAutoError(f"Section {i} ({label}) has a non-integer line index: {value!r}") from exc
        elif "start_line" in item or "end_line" in item:
            if "start_line" not in item or "end_line" not in item:
                raise SmuleAutoError(f"Section {i} ({label}) needs both start_line and end_line")
            try:
                start = int(item["start_line"])
                end = int(item["end_line"])
            except (TypeError, ValueError) as exc:
                raise SmuleAutoError(f"Section {i} ({label}) start_line/end_line must be integers") from exc
            if end < start:
                raise SmuleAutoError(f"Section {i} ({label}) has end_line {end} < start_line {start}")
            line_indices = list(range(start, end + 1))
        else:
            raise SmuleAutoError(f"Section {i} ({label}) needs a 'lines' list or start_line/end_line")

        if not line_indices:
            raise SmuleAutoError(f"Section {i} ({label}) has no lyric lines")
        sections.append({"type": stype, "label": label, "lines": line_indices})
    return sections


def validate_section_coverage(sections: list[dict[str, Any]], line_count: int) -> None:
    seen: dict[int, int] = {}
    flat: list[int] = []
    for si, section in enumerate(sections):
        for idx in section["lines"]:
            if idx < 0 or idx >= line_count:
                raise SmuleAutoError(
                    f"Section {si} ({section['label']}) references line {idx}, "
                    f"but final timing has {line_count} lines (0..{line_count - 1})."
                )
            if idx in seen:
                raise SmuleAutoError(
                    f"Line {idx} is used twice: section {seen[idx]} and section {si} ({section['label']})."
                )
            seen[idx] = si
            flat.append(idx)
    expected = list(range(line_count))
    if flat != expected:
        missing = [i for i in expected if i not in seen]
        details: list[str] = []
        if missing:
            details.append(f"missing lines: {missing}")
        if len(flat) != len(expected):
            details.append(f"got {len(flat)} line assignments for {line_count} lines")
        if not missing and flat != expected:
            details.append("lines are not in ascending order across sections")
        raise SmuleAutoError(
            "sections must cover every final lyric line exactly once, in order. " + "; ".join(details)
        )


def build_segments(
    sections: list[dict[str, Any]],
    lines: list[dict[str, Any]],
    duration: float,
    *,
    min_segment_duration: float = MIN_SEGMENT_DURATION,
) -> list[dict[str, Any]]:
    validate_section_coverage(sections, len(lines))
    duration = round(float(duration), 2)
    if duration <= 0:
        raise SmuleAutoError("Audio duration must be positive to build structure segments.")

    raw_segments: list[dict[str, Any]] = []
    for k, section in enumerate(sections):
        first_line = section["lines"][0]
        start = 0.0 if k == 0 else float(lines[first_line]["ts"])
        if k + 1 < len(sections):
            end = float(lines[sections[k + 1]["lines"][0]]["ts"])
        else:
            end = duration
        start = round(start, 2)
        end = round(end, 2)
        raw_segments.append(
            {
                "id": k,
                "type": section["type"],
                "label": section["label"],
                "start": start,
                "end": end,
                "lines": list(section["lines"]),
                "text": [str(lines[i]["text"]) for i in section["lines"]],
                "climax": False,
                "tags": [],
            }
        )

    errors: list[str] = []
    for seg in raw_segments:
        if seg["start"] >= seg["end"]:
            errors.append(
                f"segment {seg['id']} ({seg['label']}): start {seg['start']:.2f}s is not before end {seg['end']:.2f}s"
            )
        elif seg["end"] - seg["start"] < min_segment_duration - 1e-6:
            errors.append(
                f"segment {seg['id']} ({seg['label']}): duration {seg['end'] - seg['start']:.2f}s "
                f"is below Smule's minimum {min_segment_duration:.0f}s"
            )
    if errors:
        raise SmuleAutoError(
            "Invalid structure:\n  - " + "\n  - ".join(errors) + "\n"
            "Adjust sections.json so every segment is at least 1 second long and boundaries are in order."
        )
    return raw_segments


def _auto_sections(lines: list[dict[str, Any]], intro_min_start: float, group_size: int) -> list[dict[str, Any]]:
    n = len(lines)
    if n == 0:
        raise SmuleAutoError("timing.json has no lines; cannot generate sections")
    group_size = max(1, int(group_size))
    sections: list[dict[str, Any]] = []
    start_idx = 0
    if float(lines[0]["ts"]) >= float(intro_min_start):
        sections.append({"type": "Intro", "label": "Intro", "lines": [0]})
        start_idx = 1

    pattern = ["Verse", "Chorus", "Verse", "Chorus", "Bridge", "Chorus", "Verse", "Chorus", "Bridge", "Chorus"]
    counts: dict[str, int] = {}
    remaining = list(range(start_idx, n))
    for gi in range(0, len(remaining), group_size):
        idxs = remaining[gi:gi + group_size]
        if not idxs:
            continue
        # Count only non-intro groups for the pattern.
        group_index = gi // group_size
        stype = pattern[group_index] if group_index < len(pattern) else "Chorus"
        counts[stype] = counts.get(stype, 0) + 1
        sections.append({"type": stype, "label": f"{stype} {counts[stype]}", "lines": idxs})
    return sections


def _merge_short_auto_sections(
    sections: list[dict[str, Any]],
    lines: list[dict[str, Any]],
    duration: float,
    min_segment_duration: float,
) -> list[dict[str, Any]]:
    """Merge auto-generated sections that would violate Smule's minimum duration."""
    sections = [{"type": s["type"], "label": s["label"], "lines": list(s["lines"])} for s in sections]
    while len(sections) > 1:
        boundaries: list[tuple[float, float]] = []
        for k, section in enumerate(sections):
            start = 0.0 if k == 0 else float(lines[section["lines"][0]]["ts"])
            end = float(lines[sections[k + 1]["lines"][0]]["ts"]) if k + 1 < len(sections) else round(float(duration), 2)
            boundaries.append((round(start, 2), round(end, 2)))
        short_idx = next(
            (k for k, (s, e) in enumerate(boundaries) if e - s < min_segment_duration - 1e-6),
            None,
        )
        if short_idx is None:
            break
        if short_idx > 0:
            sections[short_idx - 1]["lines"].extend(sections[short_idx]["lines"])
            del sections[short_idx]
        else:
            sections[1]["lines"] = sections[0]["lines"] + sections[1]["lines"]
            del sections[0]
    return sections


def generate_structure(
    job: Job,
    log=info,
    *,
    sections_path: str | Path | None = None,
    group_size: int | None = None,
    intro_min_start: float | None = None,
) -> dict[str, Any]:
    work_dir = job.work_dir
    timing = read_json(work_dir / "timing.json")
    metadata = read_json(work_dir / "metadata.json", {}) or {}
    if not timing or not timing.get("lines"):
        raise SmuleAutoError("work/timing.json not found or empty. Run: smule-auto align --job <job>")
    lines = timing["lines"]
    duration = float(timing.get("duration") or metadata.get("duration") or 0.0)
    if duration <= 0:
        raise SmuleAutoError("Could not determine duration for structure. Check work/timing.json / metadata.json.")
    min_duration = float(job.option("min_segment_duration", MIN_SEGMENT_DURATION))

    raw_sections: Any = None
    source = "auto"
    chosen_path: Path | None = None
    if sections_path:
        chosen_path = Path(sections_path).expanduser().resolve()
        if not chosen_path.exists():
            raise SmuleAutoError(f"sections file not found: {chosen_path}")
        raw_sections = json.loads(chosen_path.read_text(encoding="utf-8-sig"))
        source = str(chosen_path)
    elif (job.dir / "sections.json").exists():
        chosen_path = job.dir / "sections.json"
        raw_sections = json.loads(chosen_path.read_text(encoding="utf-8-sig"))
        source = "sections.json"
    elif job.data.get("sections") is not None:
        raw_sections = job.data["sections"]
        source = "job.json"

    if raw_sections is not None:
        sections = parse_sections(raw_sections)
        segments = build_segments(sections, lines, duration, min_segment_duration=min_duration)
    else:
        gsize = int(group_size if group_size is not None else job.option("group_size", 4))
        intro_min = float(
            intro_min_start if intro_min_start is not None else job.option("intro_min_start", 6.0)
        )
        sections = _auto_sections(lines, intro_min, gsize)
        sections = _merge_short_auto_sections(sections, lines, duration, min_duration)
        segments = build_segments(sections, lines, duration, min_segment_duration=min_duration)
        write_json(
            work_dir / "sections.suggested.json",
            [{"type": s["type"], "label": s["label"], "lines": s["lines"]} for s in sections],
        )
        log("No sections.json/job sections found: generated heuristic sections.")
        log(
            f"Edit {work_dir / 'sections.suggested.json'} and copy it to {job.dir / 'sections.json'} "
            "for better Verse/Chorus/Bridge labels."
        )

    structure: dict[str, Any] = {
        "duration": round(duration, 2),
        "source": source,
        "line_count": len(lines),
        "segment_count": len(segments),
        "segments": segments,
        "generated_at": now_iso(),
    }
    write_json(work_dir / "structure.json", structure)

    rows = []
    for seg in segments:
        rows.append(
            [
                seg["id"],
                seg["type"],
                seg["label"],
                fmt_time(seg["start"]),
                fmt_time(seg["end"]),
                f"{seg['end'] - seg['start']:.2f}",
                f"{seg['lines'][0]}-{seg['lines'][-1]}",
                (seg["text"][0] if seg["text"] else "")[:46],
            ]
        )
    print_rows(["id", "type", "label", "start", "end", "dur", "lines", "first lyric"], rows)
    log(f"Wrote {work_dir / 'structure.json'} ({len(segments)} segments, source={source})")
    return structure
