"""Command-line interface for smule-auto."""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .config import Job, init_job, load_job
from .constants import APP_NAME, MAX_ARTIST_LENGTH, MAX_TAG_CSV_LENGTH, MAX_TAG_LENGTH, MAX_TITLE_LENGTH
from .util import SmuleAutoError, info, print_rows, read_json, smule_len


def _job_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--job", required=True, type=Path, help="Job directory containing job.json")
    return parent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=APP_NAME,
        description=(
            "Semi-automated Smule karaoke upload preparation. Prepares instrumental audio, "
            "aligns supplied lyrics to a vocal stem, builds timing/structure, and fills the "
            "Smule upload UI up to the Structure screen. It never clicks Save."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    job_parent = _job_parent()

    # doctor
    p = sub.add_parser("doctor", help="Check tools, dependencies, and optionally a job's files")
    p.add_argument("--job", type=Path, default=None, help="Optional job directory to inspect")

    # init
    p = sub.add_parser("init", help="Create a job manifest (job.json) for a song")
    p.add_argument("--job", required=True, type=Path, help="New job directory")
    p.add_argument("--title", required=True, help="Song title (max 45 chars)")
    p.add_argument("--artist", required=True, help="Artist name (max 70 chars)")
    p.add_argument("--instrumental", required=True, help="Minus-one / instrumental audio file")
    p.add_argument("--vocals", required=True, help="Vocals-only stem (alignment only; never uploaded)")
    p.add_argument("--lyrics", default=None, help="Optional plain lyrics file (one line per lyric line)")
    p.add_argument("--original", default=None, help="Optional original song audio (used for embedded cover)")
    p.add_argument("--cover", default=None, help="Optional cover image; otherwise embedded art is extracted")
    p.add_argument("--language", default="ms", help="Whisper/Smule language code: ms, id, en, auto, or another code (default: ms)")
    p.add_argument("--language-name", default=None, help="Optional Smule language name hint")
    p.add_argument("--genre", action="append", default=[], help="Genre label or 'Label=ID' (repeatable; e.g. 'Malay Pop=632')")
    p.add_argument("--tag", action="append", default=[], help="Tag (repeatable or comma-separated; max 25 chars each)")
    p.add_argument("--slug", default=None, help="Optional URL-safe job slug")
    p.add_argument("--model", default="medium", help="faster-whisper model name (default: medium)")
    p.add_argument("--device", default="cpu", help="Whisper device (default: cpu)")
    p.add_argument("--compute-type", default="int8", help="Whisper compute type (default: int8)")
    p.add_argument("--model-dir", default=None, help="Optional directory for downloaded Whisper models")
    p.add_argument("--prompt", default=None, help="Optional initial prompt for Whisper (defaults to supplied lyrics)")
    p.add_argument("--max-line-chars", type=int, default=40, help="Smule max lyric line chars (default: 40)")
    p.add_argument("--p-min", type=float, default=0.35, help="Minimum Whisper word probability (default: 0.35)")
    p.add_argument("--match-threshold", type=float, default=0.66, help="Word similarity threshold (default: 0.66)")
    p.add_argument("--upload-bitrate", type=int, default=160, help="MP3 upload bitrate in kbps (default: 160)")
    p.add_argument("--max-upload-mb", type=float, default=5.0, help="Max upload size in MiB (default: 5.0)")
    p.add_argument("--max-audio-duration", type=float, default=600.0, help="Max instrumental duration in seconds (default: 600)")
    p.add_argument("--no-auto-split", action="store_true", help="Do not auto-wrap long lyric lines")
    p.add_argument("--profile-dir", default=None, help="Persistent Chrome profile directory for Smule login")
    p.add_argument("--channel", default="chrome", help="Playwright browser channel (default: chrome)")
    p.add_argument("--headless", action="store_true", help="Run Smule browser headless (login still needs one headed run)")
    p.add_argument("--login-timeout", type=int, default=600, help="Manual login timeout in seconds (default: 600)")
    p.add_argument("--save-timeout", type=int, default=900, help="Human Save wait timeout in seconds (default: 900)")
    p.add_argument("--copy-inputs", action="store_true", help="Copy input files into <job>/inputs/ and store relative paths")
    p.add_argument("--force", action="store_true", help="Overwrite existing job.json")

    # prep
    p = sub.add_parser("prep", parents=[job_parent], help="Encode upload MP3, prepare vocals WAV, cover, and metadata")
    # transcribe
    p = sub.add_parser("transcribe", parents=[job_parent], help="Transcribe vocal stem with Whisper word timestamps")
    # align
    p = sub.add_parser("align", parents=[job_parent], help="Align lyrics to vocal words and create final Smule timing")
    p.add_argument("--no-split", action="store_true", help="Do not wrap/split lines (diagnostic only)")
    p.add_argument("--p-min", type=float, default=None, help="Override job options.p_min for this run")
    p.add_argument("--match-threshold", type=float, default=None, help="Override job options.match_threshold for this run")
    # split
    p = sub.add_parser("split", parents=[job_parent], help="Re-apply splits/overrides from alignment.json without re-running ASR")
    # structure
    p = sub.add_parser("structure", parents=[job_parent], help="Validate sections.json and build Smule structure segments")
    p.add_argument("--sections", type=Path, default=None, help="Optional sections JSON file (overrides <job>/sections.json)")
    p.add_argument("--group-size", type=int, default=None, help="Heuristic auto-group size (default: 4)")
    p.add_argument("--intro-min-start", type=float, default=None, help="Auto-intro threshold in seconds (default: 6)")
    # review
    p = sub.add_parser("review", parents=[job_parent], help="Generate work/review.html for timing/structure review")
    p.add_argument("--open", action="store_true", help="Open the review page in the default browser")
    p.add_argument(
        "--embed-audio",
        action="store_true",
        help="Embed the upload audio as a data URI (larger HTML, works in sandboxed preview panes)",
    )
    # login
    p = sub.add_parser(
        "login",
        parents=[job_parent],
        help="Open a normal Chrome window to log in to Smule, then close it to save the session",
    )
    p.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="Seconds to wait for the normal Chrome window to close (default: smule.login_timeout_sec)",
    )
    # stage
    p = sub.add_parser("stage", parents=[job_parent], help="Fill Smule upload UI and wait for a human Save (never clicks Save)")
    p.add_argument("--headless", action="store_true", default=None, help="Run browser headless (requires existing logged-in profile)")
    p.add_argument("--login-timeout", type=float, default=None, help="Override manual login timeout in seconds")
    p.add_argument("--save-timeout", type=float, default=None, help="Override human Save wait timeout in seconds")
    p.add_argument("--dry-run", action="store_true", help="Validate payload and print summary without launching a browser")
    # verify
    p = sub.add_parser("verify", parents=[job_parent], help="Verify the saved arrangement on Smule's edit page")
    p.add_argument("--headless", action="store_true", default=None, help="Run browser headless")
    # run
    p = sub.add_parser("run", parents=[job_parent], help="Run prep -> transcribe -> align -> structure -> review -> stage -> verify")
    p.add_argument("--offline", action="store_true", help="Stop after review; do not open Smule")
    p.add_argument("--no-open", action="store_true", help="Do not open review.html automatically")
    p.add_argument(
        "--embed-audio",
        action="store_true",
        help="Embed the upload audio in review.html for sandboxed preview panes",
    )
    p.add_argument("--skip-verify", action="store_true", help="Skip verification after staging/save")
    p.add_argument("--headless", action="store_true", default=None, help="Run Smule browser headless")
    p.add_argument("--login-timeout", type=float, default=None, help="Override manual login timeout in seconds")
    p.add_argument("--save-timeout", type=float, default=None, help="Override human Save wait timeout in seconds")

    return parser


def _check_python() -> tuple[bool, str]:
    v = sys.version_info
    return (v >= (3, 10), f"{v.major}.{v.minor}.{v.micro} (need >=3.10)")


def _check_module(name: str, label: str | None = None) -> tuple[bool, str]:
    spec = importlib.util.find_spec(name)
    return (spec is not None, "installed" if spec is not None else "not installed")


def _check_exe(name: str) -> tuple[bool, str]:
    path = shutil.which(name)
    if not path:
        return False, "not found on PATH"
    detail = path
    try:
        proc = subprocess.run([name, "-version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        first = ((proc.stdout or proc.stderr or "").splitlines() or [""])[0].strip()
        if first:
            detail = f"{path} ({first[:60]})"
    except Exception:
        pass
    return True, detail


def _find_chrome() -> str | None:
    for name in ("chrome", "chrome.exe", "google-chrome", "google-chrome-stable"):
        path = shutil.which(name)
        if path:
            return path
    candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/usr/bin/google-chrome"),
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    return None


def _cmd_doctor(args: argparse.Namespace) -> int:
    checks: list[tuple[bool, str, str, bool]] = []  # ok, name, detail, required

    def add(ok: bool, name: str, detail: str, required: bool = True) -> None:
        checks.append((bool(ok), name, detail, required))

    ok, detail = _check_python()
    add(ok, "python>=3.10", detail)
    ok, detail = _check_exe("ffmpeg")
    add(ok, "ffmpeg", detail)
    ok, detail = _check_exe("ffprobe")
    add(ok, "ffprobe", detail)
    for module, label, required in [
        ("numpy", "numpy", True),
        ("mutagen", "mutagen", True),
        ("playwright", "playwright", True),
        ("faster_whisper", "faster-whisper", True),
    ]:
        ok, detail = _check_module(module)
        add(ok, label, detail, required)
    chrome = _find_chrome()
    add(bool(chrome), "chrome", chrome or "not found (Playwright channel 'chrome' will fail; install Chrome or use channel 'chromium')", False)

    if args.job:
        try:
            job = load_job(args.job)
            add(True, "job.json", str(job.job_file))
            for key in ("instrumental", "vocals", "lyrics", "original", "cover"):
                value = job.input_path(key)
                if key in ("instrumental", "vocals"):
                    add(bool(value and value.exists()), f"input:{key}", str(value) if value else "missing")
                elif value is not None:
                    add(value.exists(), f"input:{key}", str(value))
            work = job.work_dir
            for name in ("metadata.json", "words.json", "alignment.json", "timing.json", "structure.json", "review.html", "save_response.json", "verify.json"):
                path = work / name
                add(path.exists(), f"work:{name}", str(path) if path.exists() else "not yet created", False)
        except Exception as exc:
            add(False, "job", str(exc))

    rows = []
    failed_required = False
    for ok, name, detail, required in checks:
        status = "PASS" if ok else ("FAIL" if required else "WARN")
        if not ok and required:
            failed_required = True
        rows.append([status, name, detail])
    print_rows(["", "check", "detail"], rows)
    if failed_required:
        info("Doctor found missing required dependencies.")
        return 1
    info("Doctor: all required checks passed.")
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    job = init_job(
        args.job,
        title=args.title,
        artist=args.artist,
        instrumental=args.instrumental,
        vocals=args.vocals,
        lyrics=args.lyrics,
        original=args.original,
        cover=args.cover,
        language=args.language,
        language_name=args.language_name,
        genres=args.genre,
        tags=args.tag,
        slug=args.slug,
        model=args.model,
        device=args.device,
        compute_type=args.compute_type,
        model_dir=args.model_dir,
        prompt=args.prompt,
        max_line_chars=args.max_line_chars,
        p_min=args.p_min,
        match_threshold=args.match_threshold,
        upload_bitrate_kbps=args.upload_bitrate,
        max_upload_mb=args.max_upload_mb,
        max_audio_duration_sec=args.max_audio_duration,
        auto_split=not args.no_auto_split,
        profile_dir=args.profile_dir,
        channel=args.channel,
        headless=args.headless,
        login_timeout_sec=args.login_timeout,
        save_timeout_sec=args.save_timeout,
        copy_inputs=args.copy_inputs,
        force=args.force,
    )
    info(f"Created job: {job.job_file}")
    info(f"  title={job.title!r} artist={job.artist!r} language={job.language!r}")
    if not job.data.get("genres"):
        info("  WARNING: no genre set. Add one before staging, e.g. --genre \"Malay Pop=632\".")
    info(f"Next: smule-auto prep --job \"{job.dir}\"")
    return 0


def _cmd_prep(args: argparse.Namespace) -> int:
    from .audio import prepare_audio

    prepare_audio(load_job(args.job), info)
    return 0


def _cmd_transcribe(args: argparse.Namespace) -> int:
    from .transcribe import transcribe_job

    transcribe_job(load_job(args.job), info)
    return 0


def _cmd_align(args: argparse.Namespace) -> int:
    from .alignment import align_job

    align_job(
        load_job(args.job),
        info,
        no_split=args.no_split,
        p_min=args.p_min,
        match_threshold=args.match_threshold,
    )
    return 0


def _cmd_split(args: argparse.Namespace) -> int:
    from .alignment import split_job

    split_job(load_job(args.job), info)
    return 0


def _cmd_structure(args: argparse.Namespace) -> int:
    from .structure import generate_structure

    generate_structure(
        load_job(args.job),
        info,
        sections_path=args.sections,
        group_size=args.group_size,
        intro_min_start=args.intro_min_start,
    )
    return 0


def _cmd_review(args: argparse.Namespace) -> int:
    from .review import generate_review

    generate_review(
        load_job(args.job),
        info,
        open_browser=args.open,
        embed_audio=args.embed_audio,
    )
    return 0


def _cmd_login(args: argparse.Namespace) -> int:
    from .smule import login_with_normal_chrome

    login_with_normal_chrome(load_job(args.job), info, timeout_sec=args.timeout)
    return 0


def _cmd_stage(args: argparse.Namespace) -> int:
    from .smule import stage_upload

    stage_upload(
        load_job(args.job),
        info,
        headless=args.headless,
        login_timeout_sec=args.login_timeout,
        save_timeout_sec=args.save_timeout,
        dry_run=args.dry_run,
    )
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    from .smule import verify_arrangement

    result = verify_arrangement(load_job(args.job), info, headless=args.headless)
    if not result.get("ok"):
        info("Verification did not fully pass; see work/verify.json")
        return 1
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    from .alignment import align_job
    from .audio import prepare_audio
    from .review import generate_review
    from .smule import stage_upload, verify_arrangement
    from .structure import generate_structure
    from .transcribe import transcribe_job

    job = load_job(args.job)
    info("=" * 72)
    info(f"smule-auto run: {job.title} - {job.artist}")
    info("=" * 72)
    info("[1/7] prep")
    prepare_audio(job, info)
    info("[2/7] transcribe")
    transcribe_job(job, info)
    info("[3/7] align")
    align_job(job, info)
    info("[4/7] structure")
    generate_structure(job, info)
    info("[5/7] review")
    generate_review(
        job,
        info,
        open_browser=not args.no_open,
        embed_audio=args.embed_audio,
    )
    if args.offline:
        info("Offline run stopped after review. Run stage when ready: smule-auto stage --job <job>")
        return 0
    info("[6/7] stage (human Save required; automation will not click Save)")
    stage_upload(
        job,
        info,
        headless=args.headless,
        login_timeout_sec=args.login_timeout,
        save_timeout_sec=args.save_timeout,
    )
    if args.skip_verify:
        info("Skipping verify as requested.")
        return 0
    info("[7/7] verify")
    result = verify_arrangement(job, info, headless=args.headless)
    if not result.get("ok"):
        info("Verification did not fully pass; see work/verify.json")
        return 1
    return 0


_COMMANDS = {
    "doctor": _cmd_doctor,
    "init": _cmd_init,
    "prep": _cmd_prep,
    "transcribe": _cmd_transcribe,
    "align": _cmd_align,
    "split": _cmd_split,
    "structure": _cmd_structure,
    "review": _cmd_review,
    "login": _cmd_login,
    "stage": _cmd_stage,
    "verify": _cmd_verify,
    "run": _cmd_run,
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = _COMMANDS.get(args.command)
    if handler is None:
        parser.print_help()
        return 2
    try:
        return int(handler(args) or 0)
    except SmuleAutoError as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return 1
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr, flush=True)
        return 130
    except Exception as exc:
        if os.environ.get("SMULE_AUTO_DEBUG"):
            raise
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        print("Set SMULE_AUTO_DEBUG=1 for a traceback.", file=sys.stderr, flush=True)
        return 1
