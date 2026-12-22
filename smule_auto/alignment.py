"""Lyric-to-vocal alignment, Smule line splitting, overrides, and exports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .audio import compute_voiced_flags, ffprobe
from .config import Job
from .text import build_aliases, norm_word, sim, smule_wrap, tokenize_line
from .util import (
    SmuleAutoError,
    fmt_time,
    info,
    lrc_timestamp,
    now_iso,
    print_rows,
    read_json,
    read_lines,
    smule_len,
    srt_timestamp,
    warn,
    write_json,
    write_lines,
    write_text,
)


def align_dp(
    lyr_norms: list[str],
    asr_norms: list[str],
    match_thr: float = 0.66,
    gap: float = -0.7,
) -> dict[int, int]:
    """Global sequence alignment (Needleman-Wunsch) returning lyric->ASR pairs."""
    n, m = len(lyr_norms), len(asr_norms)
    if n == 0 or m == 0:
        return {}
    neg = -1e9
    dp = np.full((n + 1, m + 1), neg, dtype=np.float32)
    bt = np.zeros((n + 1, m + 1), dtype=np.int8)  # 0 diag, 1 up (lyric gap), 2 left (ASR gap)
    dp[0, 0] = 0.0
    for j in range(1, m + 1):
        dp[0, j] = dp[0, j - 1] + gap
        bt[0, j] = 2
    for i in range(1, n + 1):
        dp[i, 0] = dp[i - 1, 0] + gap
        bt[i, 0] = 1
    for i in range(1, n + 1):
        a = lyr_norms[i - 1]
        for j in range(1, m + 1):
            b = asr_norms[j - 1]
            s = sim(a, b)
            sub = s if s >= match_thr else -0.55
            best = float(dp[i - 1, j - 1]) + sub
            btc = 0
            up = float(dp[i - 1, j]) + gap
            if up > best:
                best, btc = up, 1
            left = float(dp[i, j - 1]) + gap
            if left > best:
                best, btc = left, 2
            dp[i, j] = best
            bt[i, j] = btc
    pairs: dict[int, int] = {}
    i, j = n, m
    while i > 0 and j > 0:
        c = int(bt[i, j])
        if c == 0:
            pairs[i - 1] = j - 1
            i -= 1
            j -= 1
        elif c == 1:
            i -= 1
        else:
            j -= 1
    return pairs


def load_overrides(path: str | Path) -> dict[int, float]:
    """Load index->seconds overrides from a JSON object or list."""
    p = Path(path)
    if not p.exists():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8-sig"))
    result: dict[int, float] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            try:
                idx = int(key)
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict):
                value = value.get("ts", value.get("time"))
            try:
                result[idx] = float(value)
            except (TypeError, ValueError):
                continue
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            idx = item.get("line", item.get("index", item.get("i")))
            value = item.get("ts", item.get("time"))
            if idx is None or value is None:
                continue
            try:
                result[int(idx)] = float(value)
            except (TypeError, ValueError):
                continue
    return result


def parse_forced_splits(path: str | Path, source_lines: list[dict[str, Any]]) -> dict[int, list[str]]:
    """Load splits.json.

    Accepted shapes:
      {"8": ["part one", "part two"]}
      {"<exact source line text>": ["part one", "part two"]}
      [{"line": 8, "parts": ["part one", "part two"]}, ...]
      [{"text": "<exact source line text>", "parts": ["part one", "part two"]}, ...]
    Integer keys are 0-based source line indices.
    """
    p = Path(path)
    if not p.exists():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8-sig"))
    result: dict[int, list[str]] = {}
    text_to_indices: dict[str, list[int]] = {}
    for i, line in enumerate(source_lines):
        text_to_indices.setdefault(line["text"].strip(), []).append(i)

    def _parts_from(value: Any) -> list[str] | None:
        if isinstance(value, dict):
            value = value.get("parts", value.get("split"))
        if isinstance(value, list) and value and all(isinstance(x, str) for x in value):
            parts = [x.strip() for x in value]
            if all(parts):
                return parts
        return None

    def _apply_text_key(text_key: str, parts: list[str]) -> None:
        indices = text_to_indices.get(text_key.strip(), [])
        if not indices:
            raise SmuleAutoError(
                f"splits.json text key not found in source lyrics: {text_key!r}. "
                "Use the exact source line text or a 0-based source line index."
            )
        for idx in indices:
            result[idx] = parts

    if isinstance(raw, dict):
        if isinstance(raw.get("splits"), list):
            raw = raw["splits"]
        else:
            for key, value in raw.items():
                parts = _parts_from(value)
                if parts is None:
                    raise SmuleAutoError(f"Invalid parts for splits.json key {key!r}")
                if isinstance(key, str) and key.strip().isdigit():
                    idx = int(key.strip())
                    if not (0 <= idx < len(source_lines)):
                        raise SmuleAutoError(f"splits.json line index {idx} is out of range 0..{len(source_lines) - 1}")
                    result[idx] = parts
                elif isinstance(key, int):
                    if not (0 <= key < len(source_lines)):
                        raise SmuleAutoError(f"splits.json line index {key} is out of range 0..{len(source_lines) - 1}")
                    result[key] = parts
                else:
                    _apply_text_key(str(key), parts)
            return result

    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                raise SmuleAutoError("Each splits.json list entry must be an object with line/text and parts")
            parts = _parts_from(item)
            if parts is None:
                raise SmuleAutoError(f"Invalid splits.json entry (missing parts): {item!r}")
            if "line" in item or "index" in item:
                idx = int(item.get("line", item.get("index")))
                if not (0 <= idx < len(source_lines)):
                    raise SmuleAutoError(f"splits.json line index {idx} is out of range 0..{len(source_lines) - 1}")
                result[idx] = parts
            elif "text" in item:
                _apply_text_key(str(item["text"]), parts)
            else:
                raise SmuleAutoError("splits.json entry needs 'line' or 'text'")
        return result

    raise SmuleAutoError("splits.json must be a JSON object or list")


def _line_stats(tokens: list[dict[str, Any]], match_thr: float) -> dict[str, Any]:
    hits = 0
    conf_sum = 0.0
    anchor: str | None = None
    for tok in tokens:
        match = tok.get("match")
        if not match:
            continue
        s = float(match.get("sim") or 0.0)
        if s < match_thr:
            continue
        hits += 1
        conf_sum += s
        if anchor is None:
            anchor = f"{match.get('asr', '')} @ {float(match.get('s', 0.0)):.2f}"
    conf = round(conf_sum / hits, 3) if hits else 0.0
    return {"hits": hits, "conf": conf, "anchor": anchor}


def _estimate_token_time(
    word_ts: list[float | None],
    idx: int,
    src_ts: float,
    span: float,
    n_tokens: int,
) -> float:
    if 0 <= idx < len(word_ts) and word_ts[idx] is not None:
        return float(word_ts[idx])  # type: ignore[arg-type]
    prev_idx = next((p for p in range(idx - 1, -1, -1) if p < len(word_ts) and word_ts[p] is not None), None)
    next_idx = next((q for q in range(idx + 1, len(word_ts)) if word_ts[q] is not None), None)
    if prev_idx is not None and next_idx is not None:
        p_ts = float(word_ts[prev_idx])  # type: ignore[arg-type]
        n_ts = float(word_ts[next_idx])  # type: ignore[arg-type]
        return p_ts + (n_ts - p_ts) * (idx - prev_idx) / max(1, next_idx - prev_idx)
    if prev_idx is not None:
        return float(word_ts[prev_idx]) + (idx - prev_idx) * 0.45  # type: ignore[arg-type]
    if next_idx is not None:
        return float(word_ts[next_idx]) - (next_idx - idx) * 0.45  # type: ignore[arg-type]
    return src_ts + span * (idx / max(1, n_tokens))


def _apply_source_overrides(
    job: Job,
    ts_values: list[float],
    min_gap: float,
    log,
) -> tuple[list[int], list[dict[str, Any]]]:
    applied: list[int] = []
    adjustments: list[dict[str, Any]] = []
    ov = load_overrides(job.dir / "overrides.json")
    if not ov:
        return applied, adjustments
    n = len(ts_values)
    for idx, value in sorted(ov.items()):
        if 0 <= idx < n:
            ts_values[idx] = float(value)
            applied.append(idx)
        else:
            warn(f"overrides.json index {idx} is out of range 0..{n - 1}; ignored")
    for i in range(1, n):
        min_allowed = ts_values[i - 1] + min_gap
        if ts_values[i] < min_allowed - 1e-9:
            adjustments.append({"line": i, "from": round(ts_values[i], 2), "to": round(min_allowed, 2)})
            ts_values[i] = min_allowed
    if applied:
        log(f"Applied {len(applied)} source override(s) from overrides.json")
    if adjustments:
        log(f"WARNING: {len(adjustments)} timing value(s) were pushed forward to keep the minimum gap")
    return applied, adjustments


def _source_summary(alignment: dict[str, Any]) -> dict[str, Any]:
    lines = []
    for line in alignment.get("lines", []):
        lines.append({k: v for k, v in line.items() if k != "tokens"})
    return {k: v for k, v in alignment.items() if k != "lines"} | {"lines": lines}


def align_source(
    job: Job,
    log=info,
    *,
    p_min_override: float | None = None,
    match_threshold_override: float | None = None,
) -> dict[str, Any]:
    work_dir = job.work_dir
    metadata = read_json(work_dir / "metadata.json")
    words = read_json(work_dir / "words.json")
    lyrics_path = work_dir / "lyrics.txt"
    if not metadata or not words or not lyrics_path.exists():
        raise SmuleAutoError(
            "Required work files are missing. Run prep and transcribe first: "
            "smule-auto prep --job <job> && smule-auto transcribe --job <job>"
        )
    lines = read_lines(lyrics_path)
    if not lines:
        raise SmuleAutoError(f"No non-empty lyric lines in {lyrics_path}")

    p_min = float(job.option("p_min", 0.35) if p_min_override is None else p_min_override)
    match_thr = float(
        job.option("match_threshold", 0.66) if match_threshold_override is None else match_threshold_override
    )
    min_gap = float(job.option("min_gap", 0.5))
    conf_min = float(job.option("conf_min", 0.75))
    min_hits = int(job.option("min_hits", 2))

    if not isinstance(words, list):
        raise SmuleAutoError("work/words.json is not a list of word timestamps")
    kept = [w for w in words if float(w.get("p", 0.0)) >= p_min]
    if not kept:
        warn(f"No ASR words passed p_min={p_min}; using all {len(words)} words instead")
        kept = list(words)
    kept = sorted(kept, key=lambda w: float(w.get("s", 0.0)))

    transcribe = read_json(work_dir / "transcribe.json", {}) or {}
    configured_language = job.language
    detected_language = transcribe.get("detected_language")
    raw_lang = configured_language.strip().lower().replace("_", "-")
    if raw_lang in ("", "auto", "none") and detected_language:
        alignment_language = str(detected_language)
    else:
        alignment_language = configured_language
    aliases = build_aliases(alignment_language, job.dir / "aliases.json")

    source_lines: list[dict[str, Any]] = []
    lyr_tokens: list[tuple[int, int, str, str]] = []
    for li, text in enumerate(lines):
        token_objs: list[dict[str, Any]] = []
        for ti, word in enumerate(tokenize_line(text)):
            nw = norm_word(word, alignment_language, aliases)
            token_objs.append({"w": word, "norm": nw, "match": None})
            if nw:
                lyr_tokens.append((li, ti, word, nw))
        source_lines.append(
            {
                "i": li,
                "ts": None,
                "text": text,
                "conf": 0.0,
                "hits": 0,
                "anchor": None,
                "voiced": None,
                "needs_review": True,
                "tokens": token_objs,
            }
        )

    asr_tokens: list[tuple[dict[str, Any], str]] = []
    for word in kept:
        nw = norm_word(str(word.get("w", "")), alignment_language, aliases)
        if nw:
            asr_tokens.append((word, nw))
    if not asr_tokens:
        raise SmuleAutoError("No usable ASR words after normalization. Check work/words.json and the language setting.")

    pairs = align_dp(
        [t[3] for t in lyr_tokens],
        [t[1] for t in asr_tokens],
        match_thr=match_thr,
    )

    # Per-source-line match state.
    first_ti: list[int | None] = [None] * len(source_lines)
    last_ti: list[int | None] = [None] * len(source_lines)
    first_asr_idx: list[int | None] = [None] * len(source_lines)
    last_asr_idx: list[int | None] = [None] * len(source_lines)
    first_s: list[float | None] = [None] * len(source_lines)
    last_s: list[float | None] = [None] * len(source_lines)
    conf_sum = [0.0] * len(source_lines)
    hits = [0] * len(source_lines)

    for ti_global, (li, ti, _word, nw) in enumerate(lyr_tokens):
        j = pairs.get(ti_global)
        if j is None:
            continue
        asr_word, asr_norm = asr_tokens[j]
        s = sim(nw, asr_norm)
        if s < match_thr:
            continue
        start = float(asr_word.get("s", 0.0))
        end = float(asr_word.get("e", start))
        source_lines[li]["tokens"][ti]["match"] = {
            "s": round(start, 3),
            "e": round(end, 3),
            "sim": round(s, 3),
            "asr": str(asr_word.get("w", "")),
        }
        hits[li] += 1
        conf_sum[li] += s
        if first_ti[li] is None:
            first_ti[li] = ti
            first_asr_idx[li] = j
            first_s[li] = start
            source_lines[li]["ts"] = start
            source_lines[li]["anchor"] = f"{asr_word.get('w', '')} @ {start:.2f}"
        last_ti[li] = ti
        last_asr_idx[li] = j
        last_s[li] = start

    for li, line in enumerate(source_lines):
        line["hits"] = hits[li]
        line["conf"] = round(conf_sum[li] / hits[li], 3) if hits[li] else 0.0

    # Back-extend lines whose opening words were not recognised.
    for li, line in enumerate(source_lines):
        if line["ts"] is None or first_ti[li] is None:
            continue
        k = int(first_ti[li])
        if k <= 0:
            continue
        if (
            hits[li] >= 2
            and last_asr_idx[li] != first_asr_idx[li]
            and last_ti[li] is not None
            and first_ti[li] is not None
            and last_ti[li] != first_ti[li]
            and first_s[li] is not None
            and last_s[li] is not None
        ):
            rate = (last_s[li] - first_s[li]) / (last_ti[li] - first_ti[li])  # type: ignore[operator]
            rate = min(max(rate, 0.25), 1.2)
        else:
            rate = 0.55
        est = float(line["ts"]) - k * rate
        prev_ts = next(
            (float(source_lines[p]["ts"]) for p in range(li - 1, -1, -1) if source_lines[p]["ts"] is not None),
            None,
        )
        floor = (prev_ts + min_gap) if prev_ts is not None else 0.0
        line["ts"] = max(est, floor)

    # Interpolate lines with no matched words.
    for li in range(len(source_lines)):
        if source_lines[li]["ts"] is not None:
            continue
        prev = next((p for p in range(li - 1, -1, -1) if source_lines[p]["ts"] is not None), None)
        nxt = next((p for p in range(li + 1, len(source_lines)) if source_lines[p]["ts"] is not None), None)
        if prev is not None and nxt is not None:
            prev_ts = float(source_lines[prev]["ts"])
            next_ts = float(source_lines[nxt]["ts"])
            source_lines[li]["ts"] = prev_ts + (next_ts - prev_ts) * (li - prev) / (nxt - prev)
        elif prev is not None:
            source_lines[li]["ts"] = float(source_lines[prev]["ts"]) + 3.0 * (li - prev)
        elif nxt is not None:
            source_lines[li]["ts"] = max(0.0, float(source_lines[nxt]["ts"]) - 3.0 * (nxt - li))
        else:
            source_lines[li]["ts"] = 0.0

    ts_values = [max(0.0, float(line["ts"])) for line in source_lines]
    for li in range(1, len(ts_values)):
        if ts_values[li] < ts_values[li - 1] + min_gap - 1e-9:
            ts_values[li] = ts_values[li - 1] + min_gap

    applied_overrides, override_adjustments = _apply_source_overrides(job, ts_values, min_gap, log)
    ts_values = [round(t, 2) for t in ts_values]
    # Rounding cannot break a 0.5s gap in practice, but keep it explicit.
    for li in range(1, len(ts_values)):
        if ts_values[li] < ts_values[li - 1] + min_gap - 0.005:
            ts_values[li] = round(ts_values[li - 1] + min_gap, 2)

    voiced_flags = compute_voiced_flags(ts_values, work_dir / "vocals16k.wav")
    for li, line in enumerate(source_lines):
        line["ts"] = ts_values[li]
        line["voiced"] = voiced_flags[li]
        line["needs_review"] = bool(
            line["hits"] == 0
            or line["conf"] < conf_min
            or line["hits"] < min_hits
            or line["voiced"] is False
        )

    params = {
        "p_min": p_min,
        "match_threshold": match_thr,
        "min_gap": min_gap,
        "conf_min": conf_min,
        "min_hits": min_hits,
        "gap": -0.7,
    }
    alignment: dict[str, Any] = {
        "track": (metadata.get("upload") or {}).get("file"),
        "model": transcribe.get("model") or job.option("model", "medium"),
        "language": configured_language,
        "alignment_language": alignment_language,
        "detected_language": detected_language,
        "params": params,
        "words_total": len(words),
        "words_kept": len(kept),
        "line_count": len(source_lines),
        "source_overrides_applied": applied_overrides,
        "source_override_adjustments": override_adjustments,
        "lines": source_lines,
        "created_at": now_iso(),
    }
    write_json(work_dir / "alignment.json", alignment)
    write_json(work_dir / "timing.source.json", _source_summary(alignment))

    log(
        f"Aligned {len(source_lines)} source lines against {len(asr_tokens)} ASR words "
        f"(kept {len(kept)}/{len(words)} at p>={p_min:.2f}; threshold={match_thr:.2f})"
    )
    rows = []
    for line in source_lines:
        v = "?" if line["voiced"] is None else ("T" if line["voiced"] else "F")
        rows.append(
            [
                line["i"],
                fmt_time(line["ts"]),
                f"{line['conf']:.2f}",
                line["hits"],
                v,
                "CHECK" if line["needs_review"] else "",
                line["text"][:72],
            ]
        )
    print_rows(["#", "ts", "conf", "hit", "v", "flag", "source lyric"], rows)
    log(f"Wrote {work_dir / 'alignment.json'} and {work_dir / 'timing.source.json'}")
    return alignment


def _enforce_final_monotonic(lines: list[dict[str, Any]], min_gap: float) -> list[dict[str, Any]]:
    adjustments: list[dict[str, Any]] = []
    for i in range(1, len(lines)):
        min_allowed = float(lines[i - 1]["ts"]) + min_gap
        if float(lines[i]["ts"]) < min_allowed - 1e-9:
            adjustments.append(
                {"line": i, "from": round(float(lines[i]["ts"]), 2), "to": round(min_allowed, 2)}
            )
            lines[i]["ts"] = round(min_allowed, 2)
    return adjustments


def _write_exports(timing: dict[str, Any], duration: float, work_dir: Path) -> None:
    lines = timing["lines"]
    lrc = "\n".join(f"{lrc_timestamp(float(line['ts']))} {line['text']}" for line in lines) + ("\n" if lines else "")
    write_text(work_dir / "timing.lrc", lrc)
    srt_parts: list[str] = []
    for i, line in enumerate(lines):
        start = float(line["ts"])
        end = float(lines[i + 1]["ts"]) if i + 1 < len(lines) else float(duration)
        if end <= start:
            end = start + 0.05
        srt_parts.append(f"{i + 1}\n{srt_timestamp(start)} --> {srt_timestamp(end)}\n{line['text']}\n")
    write_text(work_dir / "timing.srt", "\n".join(srt_parts))


def apply_splits(
    job: Job,
    alignment: dict[str, Any],
    log=info,
    *,
    auto_split: bool = True,
    use_forced: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    work_dir = job.work_dir
    metadata = read_json(work_dir / "metadata.json", {}) or {}
    duration = float((metadata.get("upload") or {}).get("duration") or metadata.get("duration") or 0.0)
    if duration <= 0:
        upload_path = work_dir / "instrumental_upload.mp3"
        if upload_path.exists():
            duration = float(ffprobe(upload_path).get("duration") or 0.0)
    if duration <= 0:
        raise SmuleAutoError("Could not determine the instrumental duration from work/metadata.json")

    params = dict(alignment.get("params") or {})
    min_gap = float(params.get("min_gap", job.option("min_gap", 0.5)))
    conf_min = float(params.get("conf_min", job.option("conf_min", 0.75)))
    min_hits = int(params.get("min_hits", job.option("min_hits", 2)))
    match_thr = float(params.get("match_threshold", job.option("match_threshold", 0.66)))
    max_chars = int(job.option("max_line_chars", 40))
    alignment_language = str(alignment.get("alignment_language") or alignment.get("language") or job.language)
    aliases = build_aliases(alignment_language, job.dir / "aliases.json")

    source_lines = alignment.get("lines") or []
    if not source_lines:
        raise SmuleAutoError("alignment.json has no lines; run align first.")

    forced = parse_forced_splits(job.dir / "splits.json", source_lines) if use_forced else {}

    final_lines: list[dict[str, Any]] = []
    split_details: list[dict[str, Any]] = []
    split_source_count = 0

    def _validate_parts(parts: list[str], tokens: list[dict[str, Any]], li: int) -> list[int]:
        counts: list[int] = []
        flat_norms: list[str] = []
        for part in parts:
            if smule_len(part) > max_chars:
                raise SmuleAutoError(
                    f"Line {li} part is {smule_len(part)} characters (max {max_chars}): {part!r}\n"
                    "Shorten the part in splits.json or lower options.max_line_chars."
                )
            part_tokens = tokenize_line(part)
            counts.append(len(part_tokens))
            flat_norms.extend(norm_word(w, alignment_language, aliases) for w in part_tokens)
        source_norms = [str(t.get("norm") or "") for t in tokens]
        if len(flat_norms) != len(source_norms) or flat_norms != source_norms:
            raise SmuleAutoError(
                f"Split parts for source line {li} do not match the source words.\n"
                f"Source: {[t.get('w') for t in tokens]}\n"
                f"Parts:  {parts}\n"
                "Keep the same words in the same order, only changing line breaks."
            )
        return counts

    for li, src in enumerate(source_lines):
        text = str(src.get("text") or "").strip()
        tokens: list[dict[str, Any]] = src.get("tokens") or []
        word_ts: list[float | None] = [
            float(tok["match"]["s"]) if tok.get("match") else None for tok in tokens
        ]
        parts: list[str]
        if li in forced:
            parts = forced[li]
        elif auto_split and smule_len(text) > max_chars:
            parts = smule_wrap(text, max_chars)
        else:
            parts = [text]
        if not parts:
            parts = [text]

        counts = _validate_parts(parts, tokens, li)
        if len(parts) > 1:
            split_source_count += 1
            split_details.append({"source_i": li, "source_text": text, "parts": parts, "auto": li not in forced})

        src_ts = float(src["ts"])
        next_src_ts = float(source_lines[li + 1]["ts"]) if li + 1 < len(source_lines) else None
        if next_src_ts is not None and next_src_ts > src_ts:
            span = min(max(next_src_ts - src_ts, 0.5), 12.0)
        else:
            span = min(max(duration - src_ts, 0.5), 8.0)

        offset = 0
        for k, part in enumerate(parts):
            count = counts[k]
            chunk_tokens = tokens[offset:offset + count]
            stats = _line_stats(chunk_tokens, match_thr)
            if k == 0:
                ts = src_ts
            else:
                ts = _estimate_token_time(word_ts, offset, src_ts, span, len(tokens))
                hi = (next_src_ts - 0.2) if next_src_ts is not None else min(duration - 0.1, src_ts + span)
                if hi <= src_ts + 0.1:
                    hi = src_ts + 0.1
                ts = max(src_ts + 0.2, min(ts, hi))
                prev_final_ts = float(final_lines[-1]["ts"])
                if ts < prev_final_ts + min_gap:
                    ts = prev_final_ts + min_gap
            final_lines.append(
                {
                    "i": len(final_lines),
                    "ts": round(float(ts), 2),
                    "text": part,
                    "conf": stats["conf"],
                    "hits": stats["hits"],
                    "anchor": stats["anchor"],
                    "voiced": None,
                    "needs_review": False,
                    "source_i": li,
                    "part": k + 1,
                    "parts": len(parts),
                    "source_text": text,
                }
            )
            offset += count

    adjustments = _enforce_final_monotonic(final_lines, min_gap)

    # Optional final-line overrides, applied after splitting.
    final_ov = load_overrides(job.dir / "final_overrides.json")
    applied_final_overrides: list[int] = []
    if final_ov:
        for idx, value in sorted(final_ov.items()):
            if 0 <= idx < len(final_lines):
                final_lines[idx]["ts"] = round(float(value), 2)
                applied_final_overrides.append(idx)
            else:
                warn(f"final_overrides.json index {idx} is out of range 0..{len(final_lines) - 1}; ignored")
        adjustments.extend(_enforce_final_monotonic(final_lines, min_gap))
        if applied_final_overrides:
            log(f"Applied {len(applied_final_overrides)} final override(s) from final_overrides.json")

    if final_lines and float(final_lines[-1]["ts"]) >= duration:
        raise SmuleAutoError(
            f"The last lyric starts at {final_lines[-1]['ts']:.2f}s, at/after the audio duration {duration:.2f}s. "
            "Check final_overrides.json, overrides.json, or the vocal stem duration."
        )

    # Re-index and score voiced/review flags using the final timestamps.
    voiced_flags = compute_voiced_flags([float(l["ts"]) for l in final_lines], work_dir / "vocals16k.wav")
    for i, line in enumerate(final_lines):
        line["i"] = i
        line["voiced"] = voiced_flags[i]
        line["needs_review"] = bool(
            line["hits"] == 0
            or line["conf"] < conf_min
            or line["hits"] < min_hits
            or line["voiced"] is False
        )

    final_texts = [str(l["text"]) for l in final_lines]
    write_lines(work_dir / "lyrics.final.txt", final_texts)

    timing: dict[str, Any] = {
        "track": alignment.get("track") or (metadata.get("upload") or {}).get("file"),
        "model": alignment.get("model"),
        "language": alignment.get("language"),
        "alignment_language": alignment_language,
        "detected_language": alignment.get("detected_language"),
        "duration": round(duration, 2),
        "params": params,
        "source_line_count": len(source_lines),
        "line_count": len(final_lines),
        "lines": final_lines,
        "generated_at": now_iso(),
    }
    write_json(work_dir / "timing.json", timing)
    _write_exports(timing, duration, work_dir)

    # Coverage over normalized lyric tokens.
    total_tokens = 0
    matched_tokens = 0
    for src in source_lines:
        for tok in src.get("tokens") or []:
            if not tok.get("norm"):
                continue
            total_tokens += 1
            match = tok.get("match")
            if match and float(match.get("sim") or 0.0) >= match_thr:
                matched_tokens += 1
    coverage = (matched_tokens / total_tokens) if total_tokens else 0.0

    warnings_list: list[str] = []
    for line in final_lines:
        if not line["needs_review"]:
            continue
        reasons: list[str] = []
        if line["hits"] == 0:
            reasons.append("no ASR match")
        if line["conf"] < conf_min:
            reasons.append(f"confidence {line['conf']:.2f} < {conf_min:.2f}")
        if line["hits"] < min_hits:
            reasons.append(f"{line['hits']} matched word(s)")
        if line["voiced"] is False:
            reasons.append("no vocal energy at this time")
        warnings_list.append(f"line {line['i'] + 1} ({fmt_time(line['ts'])}): {', '.join(reasons)}")
    if adjustments:
        warnings_list.append(
            f"timing pushed forward on {len(adjustments)} line(s) to keep min_gap={min_gap:.2f}s; "
            "see work/splits.applied.json"
        )
    if len(final_lines) > len(source_lines):
        warnings_list.append(
            f"{len(source_lines)} source lines became {len(final_lines)} Smule lines "
            f"({split_source_count} source line(s) split at max {max_chars} chars)"
        )

    counts = {
        "needs_review": sum(1 for l in final_lines if l["needs_review"]),
        "low_confidence": sum(1 for l in final_lines if l["conf"] < conf_min),
        "unvoiced": sum(1 for l in final_lines if l["voiced"] is False),
        "no_match": sum(1 for l in final_lines if l["hits"] == 0),
    }
    lyrics_source = ((metadata.get("lyrics") or {}).get("kind") or ("supplied" if (work_dir / "lyrics.source.txt").exists() else "asr_draft"))
    check: dict[str, Any] = {
        "generated_at": now_iso(),
        "language": alignment.get("language"),
        "alignment_language": alignment_language,
        "lyrics_source": lyrics_source,
        "source_line_count": len(source_lines),
        "final_line_count": len(final_lines),
        "split_source_line_count": split_source_count,
        "max_line_chars": max_chars,
        "params": params,
        "coverage": round(coverage, 3),
        "matched_tokens": matched_tokens,
        "total_tokens": total_tokens,
        "counts": counts,
        "warnings": warnings_list,
        "lines": final_lines,
        "source_lines": [
            {k: v for k, v in src.items() if k != "tokens"} for src in source_lines
        ],
    }
    write_json(work_dir / "lyrics_check.json", check)
    write_json(
        work_dir / "splits.applied.json",
        {
            "auto_split": auto_split,
            "use_forced": use_forced,
            "max_line_chars": max_chars,
            "forced_splits": forced,
            "splits": split_details,
            "source_overrides_applied": alignment.get("source_overrides_applied", []),
            "final_overrides_applied": applied_final_overrides,
            "adjustments": adjustments,
        },
    )

    log(
        f"Final timing: {len(final_lines)} lines ({len(source_lines)} source lines, "
        f"{split_source_count} source line(s) split); coverage {coverage:.1%}"
    )
    rows = []
    for line in final_lines:
        v = "?" if line["voiced"] is None else ("T" if line["voiced"] else "F")
        rows.append(
            [
                line["i"],
                fmt_time(line["ts"]),
                f"{line['conf']:.2f}",
                line["hits"],
                v,
                "CHECK" if line["needs_review"] else "",
                line["text"][:72],
            ]
        )
    print_rows(["#", "ts", "conf", "hit", "v", "flag", "final lyric"], rows)
    if counts["needs_review"]:
        log(
            f"{counts['needs_review']} line(s) flagged for review "
            f"(low confidence={counts['low_confidence']}, unvoiced={counts['unvoiced']}, no match={counts['no_match']})"
        )
    for warning_text in warnings_list[:20]:
        log(f"  - {warning_text}")
    if len(warnings_list) > 20:
        log(f"  ... and {len(warnings_list) - 20} more warning(s); see work/lyrics_check.json")
    log(f"Wrote {work_dir / 'timing.json'}, lyrics.final.txt, lyrics_check.json, timing.lrc, timing.srt")
    return timing, check


def align_job(
    job: Job,
    log=info,
    *,
    no_split: bool = False,
    p_min: float | None = None,
    match_threshold: float | None = None,
) -> dict[str, Any]:
    alignment = align_source(
        job,
        log,
        p_min_override=p_min,
        match_threshold_override=match_threshold,
    )
    timing, _check = apply_splits(
        job,
        alignment,
        log,
        auto_split=(not no_split) and bool(job.option("auto_split", True)),
        use_forced=not no_split,
    )
    return timing


def split_job(job: Job, log=info) -> dict[str, Any]:
    alignment = read_json(job.work_dir / "alignment.json")
    if not alignment:
        raise SmuleAutoError("work/alignment.json not found. Run: smule-auto align --job <job>")
    timing, _check = apply_splits(
        job,
        alignment,
        log,
        auto_split=bool(job.option("auto_split", True)),
        use_forced=True,
    )
    return timing
