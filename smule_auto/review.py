"""Generate a local, dependency-free review page for timing and structure."""

from __future__ import annotations

import base64
import html
import json
import mimetypes
import os
import webbrowser
from pathlib import Path
from typing import Any

from .config import Job
from .util import SmuleAutoError, fmt_time, info, read_json, write_text


def _voiced_label(value: Any) -> str:
    if value is True:
        return "T"
    if value is False:
        return "F"
    return "?"


def _safe_json(data: Any) -> str:
    text = json.dumps(data, ensure_ascii=False)
    return text.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _rows_html(lines: list[dict[str, Any]]) -> str:
    out: list[str] = []
    for line in lines:
        i = int(line.get("i", 0))
        ts = float(line.get("ts", 0.0))
        needs = bool(line.get("needs_review"))
        classes = "line" + (" needs-review" if needs else "")
        voiced = _voiced_label(line.get("voiced"))
        flags: list[str] = []
        if needs:
            flags.append('<span class="badge warn">CHECK</span>')
        parts = int(line.get("parts") or 1)
        part = int(line.get("part") or 1)
        if parts > 1:
            flags.append(f'<span class="badge split">split {part}/{parts}</span>')
        src_i = line.get("source_i")
        source_note = ""
        if parts > 1 and src_i is not None:
            source_note = f'<div class="source-note">source line {int(src_i) + 1}, part {part}/{parts}</div>'
        title = str(line.get("source_text") or line.get("text") or "")
        anchor = line.get("anchor")
        title_attr = html.escape(title + (f" | anchor: {anchor}" if anchor else ""), quote=True)
        out.append(
            f'<tr class="{classes}" data-i="{i}" data-ts="{ts:.3f}" title="{title_attr}">'
            f'<td class="num">{i + 1}</td>'
            f'<td class="time">{html.escape(fmt_time(ts))}</td>'
            f'<td class="num">{float(line.get("conf") or 0.0):.2f}</td>'
            f'<td class="num">{int(line.get("hits") or 0)}</td>'
            f'<td class="num voiced-{voiced}">{voiced}</td>'
            f'<td class="flags">{" ".join(flags)}</td>'
            f'<td class="lyric">{html.escape(str(line.get("text") or ""))}{source_note}</td>'
            f"</tr>"
        )
    return "\n".join(out)


def _chips_html(segments: list[dict[str, Any]]) -> str:
    out: list[str] = []
    for seg in segments:
        stype = str(seg.get("type") or "Miscellaneous")
        label = str(seg.get("label") or stype)
        start = float(seg.get("start") or 0.0)
        end = float(seg.get("end") or start)
        out.append(
            f'<button type="button" class="chip seg-{html.escape(stype.lower(), quote=True)}" '
            f'data-start="{start:.3f}" data-end="{end:.3f}" '
            f'title="{html.escape(f"{stype}: {fmt_time(start)} - {fmt_time(end)}", quote=True)}">'
            f'<span class="chip-label">{html.escape(label)}</span>'
            f'<span class="chip-meta">{html.escape(stype)} · {html.escape(fmt_time(start))}</span>'
            f"</button>"
        )
    return "\n".join(out)


_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  :root {
    --bg: #0f1218; --panel: #161b24; --panel2: #1c2330; --line: #2a3445;
    --text: #e6edf3; --muted: #9aa7b8; --accent: #6ee7b7; --warn: #fbbf24;
    --bad: #fb7185; --blue: #60a5fa; --violet: #c084fc; --cyan: #22d3ee;
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--text);
    font: 14px/1.45 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  header { position: sticky; top: 0; z-index: 10; background: rgba(15,18,24,.96);
    backdrop-filter: blur(8px); border-bottom: 1px solid var(--line); padding: 14px 20px; }
  h1 { margin: 0 0 4px; font-size: 20px; }
  .sub { color: var(--muted); font-size: 13px; }
  .banner { margin: 10px 0 0; padding: 9px 12px; border-radius: 8px; font-size: 13px;
    background: #13231f; border: 1px solid #245447; color: #b7f7df; }
  .banner.warn { background: #2a2110; border-color: #6b4e16; color: #fde68a; }
  main { max-width: 1250px; margin: 0 auto; padding: 16px 20px 60px; }
  .player-wrap { background: var(--panel); border: 1px solid var(--line); border-radius: 10px;
    padding: 12px; margin-bottom: 14px; }
  audio { width: 100%; height: 38px; }
  .toolbar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-top: 10px; }
  .toolbar button { background: var(--panel2); color: var(--text); border: 1px solid var(--line);
    border-radius: 7px; padding: 6px 10px; cursor: pointer; font-size: 13px; }
  .toolbar button:hover { border-color: var(--accent); }
  .stat { color: var(--muted); font-size: 13px; }
  .stat b { color: var(--text); }
  .chips { display: flex; gap: 8px; flex-wrap: wrap; margin: 4px 0 16px; }
  .chip { text-align: left; cursor: pointer; border: 1px solid var(--line); border-radius: 9px;
    background: var(--panel); color: var(--text); padding: 7px 10px; min-width: 115px; }
  .chip:hover { border-color: var(--accent); }
  .chip-label { display: block; font-weight: 650; font-size: 13px; }
  .chip-meta { display: block; color: var(--muted); font-size: 11px; margin-top: 1px; }
  .seg-intro { border-left: 4px solid var(--cyan); }
  .seg-verse { border-left: 4px solid var(--blue); }
  .seg-prechorus { border-left: 4px solid var(--violet); }
  .seg-chorus { border-left: 4px solid var(--accent); }
  .seg-bridge { border-left: 4px solid var(--warn); }
  .seg-outro { border-left: 4px solid #94a3b8; }
  .seg-miscellaneous { border-left: 4px solid #64748b; }
  .table-wrap { border: 1px solid var(--line); border-radius: 10px; overflow: auto; background: var(--panel); }
  table { width: 100%; border-collapse: collapse; }
  th { position: sticky; top: 0; background: var(--panel2); color: var(--muted); text-align: left;
    font-size: 12px; font-weight: 600; padding: 9px 10px; border-bottom: 1px solid var(--line); }
  td { padding: 7px 10px; border-bottom: 1px solid #202938; vertical-align: top; }
  tr.line { cursor: pointer; }
  tr.line:hover { background: #1b2330; }
  tr.line.current { background: #1e2a3a; outline: 1px solid #3b82f6; }
  tr.line.needs-review { background: rgba(251,191,36,.07); }
  tr.line.needs-review.current { background: #2a2a1d; }
  .num, .time { font-variant-numeric: tabular-nums; white-space: nowrap; color: #cbd5e1; }
  .time { color: var(--accent); font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
  .lyric { font-size: 15px; }
  .source-note { color: var(--muted); font-size: 11px; margin-top: 2px; }
  .voiced-T { color: var(--accent); }
  .voiced-F { color: var(--bad); font-weight: 700; }
  .badge { display: inline-block; font-size: 11px; font-weight: 700; border-radius: 5px;
    padding: 2px 6px; margin: 1px 3px 1px 0; white-space: nowrap; }
  .badge.warn { background: #4a3410; color: #fde68a; border: 1px solid #785a1b; }
  .badge.split { background: #172554; color: #bfdbfe; border: 1px solid #2b4d9b; }
  .note { color: var(--muted); font-size: 12px; margin: 12px 0; }
  code { background: #0b0e13; border: 1px solid var(--line); padding: 1px 5px; border-radius: 4px; }
</style>
</head>
<body>
<header>
  <h1>__TITLE__</h1>
  <div class="sub">__SUBTITLE__</div>
  <div class="banner">This is a local review aid only. Smule's own Structure screen is the final source of truth. Automation never clicks Save.</div>
  __WARN_BANNER__
</header>
<main>
  <div class="player-wrap">
    <audio id="audio" controls preload="metadata" src="__AUDIO_SRC__"></audio>
    <div class="toolbar">
      <button type="button" id="playFlagged">▶ Play from first flagged line</button>
      <span class="stat"><b>__LINE_COUNT__</b> lines · <b>__SEG_COUNT__</b> segments · <b>__FLAG_COUNT__</b> flagged · coverage <b>__COVERAGE__</b> · lyrics: <b>__LYRICS_SOURCE__</b></span>
    </div>
  </div>
  <div class="chips">
    __CHIPS__
  </div>
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>#</th><th>start</th><th>conf</th><th>hits</th><th>v</th><th>flags</th><th>lyric</th>
        </tr>
      </thead>
      <tbody>
        __ROWS__
      </tbody>
    </table>
  </div>
  <div class="note">
    Click a line or segment chip to seek. <b>conf</b> is average word similarity to ASR, <b>hits</b> is matched word count,
    <b>v</b> is whether vocal energy was detected at the start time. Flagged lines are hints, not errors.
    Fix timings with <code>overrides.json</code> (source lines), <code>final_overrides.json</code> (final/Smule lines),
    or <code>splits.json</code>, then re-run <code>align</code> / <code>split</code> / <code>structure</code>.
  </div>
</main>
<script>
const DATA = __DATA__;
(function () {
  const audio = document.getElementById('audio');
  const rows = Array.from(document.querySelectorAll('tr.line'));
  const chips = Array.from(document.querySelectorAll('.chip'));
  function seek(t) {
    if (!audio || !isFinite(t)) return;
    const max = isFinite(audio.duration) ? Math.max(0, audio.duration - 0.05) : t;
    audio.currentTime = Math.min(Math.max(0, t), max);
    audio.play().catch(function () {});
  }
  rows.forEach(function (row) {
    row.addEventListener('click', function () { seek(parseFloat(row.dataset.ts)); });
  });
  chips.forEach(function (chip) {
    chip.addEventListener('click', function () { seek(parseFloat(chip.dataset.start)); });
  });
  const playFlagged = document.getElementById('playFlagged');
  if (playFlagged) {
    playFlagged.addEventListener('click', function () {
      const first = (DATA.lines || []).find(function (l) { return l.needs_review; });
      if (first) seek(first.ts);
    });
  }
  let lastIdx = -2;
  if (audio) {
    audio.addEventListener('timeupdate', function () {
      const t = audio.currentTime;
      let idx = -1;
      for (let i = 0; i < DATA.lines.length; i++) {
        if (DATA.lines[i].ts <= t + 0.03) idx = i; else break;
      }
      if (idx !== lastIdx) {
        lastIdx = idx;
        rows.forEach(function (row, i) { row.classList.toggle('current', i === idx); });
      }
    });
  }
})();
</script>
</body>
</html>
"""


def generate_review(
    job: Job,
    log=info,
    *,
    open_browser: bool = False,
    embed_audio: bool = False,
) -> Path:
    work_dir = job.work_dir
    timing = read_json(work_dir / "timing.json")
    if not timing or not timing.get("lines"):
        raise SmuleAutoError("work/timing.json not found or empty. Run: smule-auto align --job <job>")
    structure = read_json(work_dir / "structure.json", {}) or {}
    metadata = read_json(work_dir / "metadata.json", {}) or {}
    check = read_json(work_dir / "lyrics_check.json", {}) or {}
    lines = timing["lines"]
    segments = structure.get("segments") or []

    upload = metadata.get("upload") or {}
    audio_path = Path(str(upload.get("path") or (work_dir / "instrumental_upload.mp3")))
    if not audio_path.exists():
        audio_path = work_dir / "instrumental_upload.mp3"
    audio_src = "instrumental_upload.mp3"
    if audio_path.exists():
        if embed_audio:
            mime = mimetypes.guess_type(audio_path.name)[0] or "audio/mpeg"
            encoded = base64.b64encode(audio_path.read_bytes()).decode("ascii")
            audio_src = f"data:{mime};base64,{encoded}"
            log(
                f"Embedding {audio_path.stat().st_size / (1024 * 1024):.1f} MiB audio "
                f"in review.html for sandboxed preview panes"
            )
        else:
            try:
                audio_src = os.path.relpath(audio_path, work_dir).replace("\\", "/")
            except ValueError:
                audio_src = audio_path.as_uri()

    counts = check.get("counts") or {}
    flag_count = int(counts.get("needs_review", sum(1 for l in lines if l.get("needs_review"))))
    coverage = check.get("coverage")
    coverage_text = f"{float(coverage) * 100:.0f}%" if coverage is not None else "n/a"
    lyrics_source = str(check.get("lyrics_source") or "unknown")
    warnings = list(check.get("warnings") or [])

    js_data = {
        "lines": [
            {
                "i": line.get("i"),
                "ts": line.get("ts"),
                "text": line.get("text"),
                "needs_review": bool(line.get("needs_review")),
                "source_i": line.get("source_i"),
                "part": line.get("part"),
                "parts": line.get("parts"),
            }
            for line in lines
        ],
        "segments": segments,
        "duration": timing.get("duration"),
        "title": job.title,
        "artist": job.artist,
    }

    title = f"{job.title} — {job.artist} · timing review"
    subtitle = (
        f"duration {fmt_time(float(timing.get('duration') or 0))} · "
        f"language {timing.get('alignment_language') or timing.get('language') or job.language} · "
        f"structure source: {structure.get('source', 'n/a')}"
    )
    warn_banner = ""
    if warnings:
        preview = " · ".join(html.escape(w) for w in warnings[:3])
        more = f" (+{len(warnings) - 3} more in lyrics_check.json)" if len(warnings) > 3 else ""
        warn_banner = f'<div class="banner warn">{preview}{more}</div>'

    html_text = (
        _TEMPLATE.replace("__TITLE__", html.escape(title))
        .replace("__SUBTITLE__", html.escape(subtitle))
        .replace("__WARN_BANNER__", warn_banner)
        .replace("__AUDIO_SRC__", html.escape(audio_src, quote=True))
        .replace("__LINE_COUNT__", str(len(lines)))
        .replace("__SEG_COUNT__", str(len(segments)))
        .replace("__FLAG_COUNT__", str(flag_count))
        .replace("__COVERAGE__", html.escape(coverage_text))
        .replace("__LYRICS_SOURCE__", html.escape(lyrics_source))
        .replace("__CHIPS__", _chips_html(segments) or '<span class="stat">No structure.json yet; run structure.</span>')
        .replace("__ROWS__", _rows_html(lines))
        .replace("__DATA__", _safe_json(js_data))
    )

    out_path = work_dir / "review.html"
    write_text(out_path, html_text)
    log(f"Wrote {out_path} ({len(lines)} lines, {flag_count} flagged, {len(segments)} segments)")
    if not audio_path.exists():
        log("WARNING: instrumental_upload.mp3 is missing, so the review page's audio player will not work.")
    if open_browser:
        try:
            webbrowser.open(out_path.resolve().as_uri())
        except Exception as exc:
            log(f"Could not open browser automatically: {exc}")
    return out_path
