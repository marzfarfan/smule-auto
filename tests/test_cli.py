from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from smule_auto.cli import build_parser, main
from smule_auto.util import write_json


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def make_fake_job(td: str) -> Path:
    job_dir = Path(td) / "job"
    job_dir.mkdir()
    inputs = Path(td) / "inputs"
    inputs.mkdir()
    (inputs / "instrumental.mp3").write_bytes(b"fake audio")
    (inputs / "vocals.wav").write_bytes(b"fake vocals")
    (inputs / "lyrics.txt").write_text("hello world\nsecond line\n", encoding="utf-8")
    (inputs / "cover.png").write_bytes(b"fake cover bytes")
    code, _out, err = run_cli(
        [
            "init",
            "--job",
            str(job_dir),
            "--title",
            "Test Song",
            "--artist",
            "Test Artist",
            "--instrumental",
            str(inputs / "instrumental.mp3"),
            "--vocals",
            str(inputs / "vocals.wav"),
            "--lyrics",
            str(inputs / "lyrics.txt"),
            "--cover",
            str(inputs / "cover.png"),
            "--language",
            "en",
            "--genre",
            "Test Genre=123",
            "--tag",
            "test",
        ]
    )
    if code != 0:
        raise AssertionError(f"init failed: {err}")
    work = job_dir / "work"
    upload = work / "instrumental_upload.mp3"
    upload.write_bytes(b"abcd")
    cover = work / "cover.png"
    cover.write_bytes(b"fake cover bytes")
    write_json(
        work / "metadata.json",
        {
            "duration": 10.0,
            "upload": {"path": str(upload), "duration": 10.0, "size": 4},
            "cover": {"path": str(cover)},
        },
    )
    write_json(
        work / "timing.json",
        {
            "duration": 10.0,
            "lines": [
                {"i": 0, "ts": 1.0, "text": "hello world"},
                {"i": 1, "ts": 5.0, "text": "second line"},
            ],
        },
    )
    write_json(
        work / "structure.json",
        {
            "duration": 10.0,
            "segments": [
                {
                    "id": 0,
                    "type": "Verse",
                    "label": "Verse",
                    "start": 0.0,
                    "end": 10.0,
                    "lines": [0, 1],
                    "climax": False,
                    "tags": [],
                }
            ],
        },
    )
    return job_dir


class CliTests(unittest.TestCase):
    def test_parser_has_all_commands(self) -> None:
        parser = build_parser()
        help_text = parser.format_help()
        for cmd in (
            "doctor",
            "init",
            "prep",
            "transcribe",
            "align",
            "split",
            "structure",
            "review",
            "login",
            "stage",
            "verify",
            "run",
        ):
            self.assertIn(cmd, help_text)
        # Parse representative invocations (without executing them).
        parsed = parser.parse_args(["stage", "--job", "x", "--dry-run"])
        self.assertEqual(parsed.command, "stage")
        self.assertTrue(parsed.dry_run)
        parsed = parser.parse_args(["run", "--job", "x", "--offline", "--no-open"])
        self.assertEqual(parsed.command, "run")
        self.assertTrue(parsed.offline)
        parsed = parser.parse_args(["review", "--job", "x", "--embed-audio"])
        self.assertTrue(parsed.embed_audio)
        parsed = parser.parse_args(["run", "--job", "x", "--embed-audio"])
        self.assertTrue(parsed.embed_audio)
        parsed = parser.parse_args(["login", "--job", "x", "--timeout", "30"])
        self.assertEqual(parsed.command, "login")
        self.assertEqual(parsed.timeout, 30.0)

    def test_login_command_calls_normal_chrome(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job_dir = make_fake_job(td)
            with mock.patch("smule_auto.smule.login_with_normal_chrome") as normal_login:
                code, _out, err = run_cli(["login", "--job", str(job_dir), "--timeout", "42"])
            self.assertEqual(code, 0, err)
            normal_login.assert_called_once()
            args, kwargs = normal_login.call_args
            self.assertEqual(args[0].dir, job_dir.resolve())
            self.assertEqual(kwargs["timeout_sec"], 42.0)

    def test_init_and_duplicate_protection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job_dir = make_fake_job(td)
            data = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(data["title"], "Test Song")
            self.assertEqual(data["language"], "en")
            self.assertEqual(data["genres"], [{"id": 123, "label": "Test Genre"}])
            self.assertEqual(data["tags"], ["test"])
            code, _out, err = run_cli(
                [
                    "init",
                    "--job",
                    str(job_dir),
                    "--title",
                    "Test Song",
                    "--artist",
                    "Test Artist",
                    "--instrumental",
                    str(Path(td) / "inputs" / "instrumental.mp3"),
                    "--vocals",
                    str(Path(td) / "inputs" / "vocals.wav"),
                ]
            )
            self.assertEqual(code, 1)
            self.assertIn("already exists", err)

    def test_stage_dry_run_and_review(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job_dir = make_fake_job(td)
            code, out, err = run_cli(["stage", "--job", str(job_dir), "--dry-run"])
            self.assertEqual(code, 0, err)
            summary = json.loads(out[out.index("{") :])
            self.assertEqual(summary["title"], "Test Song")
            self.assertEqual(summary["line_count"], 2)
            self.assertEqual(summary["segment_count"], 1)
            self.assertEqual(summary["genres"], ["Test Genre"])
            self.assertEqual(summary["genre_ids"], [123])
            self.assertEqual(summary["tags"], ["test"])
            self.assertEqual(summary["language"], "en")

            code, out, err = run_cli(["review", "--job", str(job_dir)])
            self.assertEqual(code, 0, err)
            html = (job_dir / "work" / "review.html").read_text(encoding="utf-8")
            self.assertIn("hello world", html)
            self.assertIn("Verse", html)
            self.assertIn("Test Song", html)
            self.assertNotIn("__DATA__", html)
            self.assertIn('src="instrumental_upload.mp3"', html)

            code, out, err = run_cli(["review", "--job", str(job_dir), "--embed-audio"])
            self.assertEqual(code, 0, err)
            html = (job_dir / "work" / "review.html").read_text(encoding="utf-8")
            self.assertIn("data:audio/mpeg;base64,YWJjZA==", html)
            self.assertIn("Embedding", out)

    def test_stage_dry_run_summary_includes_section_gaps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job_dir = make_fake_job(td)
            structure = json.loads((job_dir / "work" / "structure.json").read_text(encoding="utf-8"))
            structure["segments"] = [
                {
                    "id": 0,
                    "type": "Verse",
                    "label": "Verse",
                    "start": 0.0,
                    "end": 4.0,
                    "lines": [0],
                    "climax": False,
                    "tags": [],
                },
                {
                    "id": 1,
                    "type": "Chorus",
                    "label": "Chorus",
                    "start": 4.0,
                    "end": 10.0,
                    "lines": [1],
                    "climax": False,
                    "tags": [],
                },
            ]
            write_json(job_dir / "work" / "structure.json", structure)
            code, out, err = run_cli(["stage", "--job", str(job_dir), "--dry-run"])
            self.assertEqual(code, 0, err)
            summary = json.loads(out[out.index("{") :])
            self.assertEqual(summary["line_count"], 2)
            self.assertEqual(summary["section_gap_count"], 1)
            self.assertEqual(summary["smule_line_count"], 3)
            self.assertEqual(summary["segment_count"], 2)

    def test_stage_dry_run_rejects_long_line(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job_dir = make_fake_job(td)
            timing = json.loads((job_dir / "work" / "timing.json").read_text(encoding="utf-8"))
            timing["lines"][0]["text"] = "x" * 41
            write_json(job_dir / "work" / "timing.json", timing)
            code, _out, err = run_cli(["stage", "--job", str(job_dir), "--dry-run"])
            self.assertEqual(code, 1)
            self.assertIn("Smule's max is 40", err)

    def test_stage_dry_run_rejects_bad_structure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job_dir = make_fake_job(td)
            structure = json.loads((job_dir / "work" / "structure.json").read_text(encoding="utf-8"))
            structure["segments"][0]["end"] = 8.0
            write_json(job_dir / "work" / "structure.json", structure)
            code, _out, err = run_cli(["stage", "--job", str(job_dir), "--dry-run"])
            self.assertEqual(code, 1)
            self.assertIn("Last structure segment", err)

    def test_doctor_returns_status(self) -> None:
        code, out, _err = run_cli(["doctor"])
        self.assertIn(code, (0, 1))
        self.assertIn("python>=3.10", out)
        self.assertIn("ffmpeg", out)


if __name__ == "__main__":
    unittest.main()
