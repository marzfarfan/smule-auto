"""Small shared helpers: JSON, subprocesses, time formatting, logging."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence


class SmuleAutoError(RuntimeError):
    """User-facing error with a concise message."""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def ensure_dir(path: str | os.PathLike[str]) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def read_json(path: str | os.PathLike[str], default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8-sig"))


def write_json(path: str | os.PathLike[str], data: Any, indent: int = 1) -> Path:
    p = Path(path)
    ensure_dir(p.parent)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=indent) + "\n", encoding="utf-8")
    return p


def write_text(path: str | os.PathLike[str], text: str) -> Path:
    p = Path(path)
    ensure_dir(p.parent)
    p.write_text(text, encoding="utf-8", newline="\n")
    return p


def read_lines(path: str | os.PathLike[str]) -> list[str]:
    """Read non-empty, stripped lyric lines from a plain text file."""
    p = Path(path)
    if not p.exists():
        raise SmuleAutoError(f"Lyrics file not found: {p}")
    text = p.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    return [line.strip() for line in text.split("\n") if line.strip()]


def write_lines(path: str | os.PathLike[str], lines: Iterable[str]) -> Path:
    items = [str(x) for x in lines]
    return write_text(path, "\n".join(items) + ("\n" if items else ""))


def run_cmd(
    cmd: Sequence[str],
    *,
    check: bool = True,
    capture: bool = True,
    cwd: str | os.PathLike[str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run an external command, raising a readable error on failure."""
    try:
        proc = subprocess.run(
            [str(c) for c in cmd],
            cwd=str(cwd) if cwd is not None else None,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise SmuleAutoError(f"Executable not found: {cmd[0]}. Install it or add it to PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise SmuleAutoError(f"Command timed out after {timeout}s: {' '.join(str(c) for c in cmd)}") from exc
    if check and proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise SmuleAutoError(
            f"Command failed ({proc.returncode}): {' '.join(str(c) for c in cmd)}\n{err[-2000:]}"
        )
    return proc


def which(name: str) -> str | None:
    return shutil.which(name)


def smule_len(text: str) -> int:
    """Length as JavaScript's String.length (UTF-16 code units)."""
    return len(text.encode("utf-16-le")) // 2


def fmt_time(ts: float, decimals: int = 2) -> str:
    """mm:ss.ss, with minutes possibly exceeding 59."""
    ts = max(0.0, float(ts))
    m = int(ts // 60)
    s = ts - m * 60
    width = 3 + decimals if decimals else 2
    return f"{m:02d}:{s:0{width}.{decimals}f}"


def human_ts(ts: float) -> str:
    """Smule's mm:ss (seconds truncated)."""
    ts = max(0.0, float(ts))
    total = int(ts)
    return f"{total // 60:02d}:{total % 60:02d}"


def srt_timestamp(ts: float) -> str:
    total_ms = max(0, int(round(float(ts) * 1000)))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def lrc_timestamp(ts: float) -> str:
    ts = max(0.0, float(ts))
    m = int(ts // 60)
    s = ts - m * 60
    return f"[{m:02d}:{s:05.2f}]"


def safe_filename(name: str) -> str:
    keep = []
    for ch in name:
        if ch.isalnum() or ch in "._- ":
            keep.append(ch)
        else:
            keep.append("_")
    return "".join(keep).strip().strip(".") or "file"


def default_profile_dir() -> Path:
    override = os.environ.get("SMULE_AUTO_PROFILE_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".smule-auto" / "chrome-profile"


def info(msg: str = "") -> None:
    print(msg, flush=True)


def warn(msg: str) -> None:
    print(f"WARNING: {msg}", file=sys.stderr, flush=True)


def print_rows(headers: Sequence[str], rows: Iterable[Sequence[Any]], aligns: Sequence[str] | None = None) -> None:
    rows = [list(map(str, r)) for r in rows]
    widths = [len(str(h)) for h in headers]
    for r in rows:
        for i, cell in enumerate(r):
            if i < len(widths):
                widths[i] = max(widths[i], len(cell))
    if aligns is None:
        aligns = ["<"] * len(headers)
    fmt = "  ".join(
        "{:" + (aligns[i] if i < len(aligns) else "<") + str(widths[i]) + "}"
        for i in range(len(headers))
    )
    print(fmt.format(*[str(h) for h in headers]))
    print(fmt.format(*["-" * w for w in widths]))
    for r in rows:
        print(fmt.format(*r))
