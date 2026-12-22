from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from smule_auto.alignment import (
    align_dp,
    apply_splits,
    load_overrides,
    parse_forced_splits,
)
from smule_auto.config import Job
from smule_auto.text import norm_word
from smule_auto.util import SmuleAutoError, write_json


def make_alignment() -> dict:
    source_specs = [
        (
            "one two three four five six seven eight nine ten eleven",
            1.0,
            [1.0 + 0.6 * i for i in range(11)],
        ),
        ("short final line", 20.0, [20.0, 20.4, 20.8]),
    ]
    lines = []
    for li, (text, ts, word_ts) in enumerate(source_specs):
        words = text.split()
        tokens = []
        for i, (word, wt) in enumerate(zip(words, word_ts)):
            tokens.append(
                {
                    "w": word,
                    "norm": norm_word(word, "en"),
                    "match": {"s": wt, "e": wt + 0.3, "sim": 1.0, "asr": word},
                }
            )
        lines.append(
            {
                "i": li,
                "ts": ts,
                "text": text,
                "conf": 1.0,
                "hits": len(words),
                "anchor": None,
                "voiced": None,
                "needs_review": False,
                "tokens": tokens,
            }
        )
    return {
        "track": "instrumental_upload.mp3",
        "model": "medium",
        "language": "en",
        "alignment_language": "en",
        "detected_language": None,
        "params": {
            "p_min": 0.35,
            "match_threshold": 0.66,
            "min_gap": 0.5,
            "conf_min": 0.75,
            "min_hits": 2,
            "gap": -0.7,
        },
        "lines": lines,
    }


def make_job(td: str, duration: float = 60.0) -> Job:
    job_dir = Path(td)
    work = job_dir / "work"
    work.mkdir(parents=True)
    write_json(
        work / "metadata.json",
        {
            "duration": duration,
            "upload": {"duration": duration, "file": "instrumental_upload.mp3"},
        },
    )
    return Job(dir=job_dir, data={"title": "Test", "artist": "Tester", "language": "en"})


class AlignmentTests(unittest.TestCase):
    def test_align_dp_exact_words(self) -> None:
        lyr = ["hello", "world", "again"]
        asr = ["hello", "world", "again"]
        pairs = align_dp(lyr, asr)
        self.assertEqual(pairs, {0: 0, 1: 1, 2: 2})
        # One extra ASR word in the middle should not break later matches.
        asr2 = ["hello", "noise", "world", "again"]
        pairs2 = align_dp(lyr, asr2)
        self.assertEqual(pairs2.get(0), 0)
        self.assertEqual(pairs2.get(1), 2)
        self.assertEqual(pairs2.get(2), 3)
        self.assertEqual(align_dp([], ["a"]), {})

    def test_load_overrides_shapes_and_bom(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "ov.json"
            p.write_text(
                json.dumps({"0": 1.5, "2": {"ts": 4.25}, "bad": 9}),
                encoding="utf-8-sig",
            )
            self.assertEqual(load_overrides(p), {0: 1.5, 2: 4.25})
            p.write_text(
                json.dumps([{"line": 1, "ts": 2.0}, {"index": 3, "time": 5.5}]),
                encoding="utf-8",
            )
            self.assertEqual(load_overrides(p), {1: 2.0, 3: 5.5})
            self.assertEqual(load_overrides(Path(td) / "missing.json"), {})

    def test_parse_forced_splits_shapes(self) -> None:
        source = [
            {"text": "alpha beta gamma"},
            {"text": "delta epsilon"},
            {"text": "alpha beta gamma"},
        ]
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "splits.json"
            p.write_text(json.dumps({"0": ["alpha", "beta gamma"]}), encoding="utf-8")
            self.assertEqual(parse_forced_splits(p, source), {0: ["alpha", "beta gamma"]})

            p.write_text(json.dumps({"alpha beta gamma": ["alpha beta", "gamma"]}), encoding="utf-8")
            self.assertEqual(
                parse_forced_splits(p, source),
                {0: ["alpha beta", "gamma"], 2: ["alpha beta", "gamma"]},
            )

            p.write_text(
                json.dumps([{"line": 1, "parts": ["delta", "epsilon"]}]), encoding="utf-8"
            )
            self.assertEqual(parse_forced_splits(p, source), {1: ["delta", "epsilon"]})

            p.write_text(
                json.dumps([{"text": "delta epsilon", "parts": ["delta", "epsilon"]}]),
                encoding="utf-8",
            )
            self.assertEqual(parse_forced_splits(p, source), {1: ["delta", "epsilon"]})

            p.write_text(json.dumps({"missing line": ["a"]}), encoding="utf-8")
            with self.assertRaises(SmuleAutoError):
                parse_forced_splits(p, source)

    def test_apply_splits_auto_wrap_and_final_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job = make_job(td)
            write_json(job.dir / "final_overrides.json", {"0": 0.5, "1": 2.0})
            alignment = make_alignment()
            timing, _check = apply_splits(job, alignment, log=lambda *a, **k: None)
            lines = timing["lines"]
            self.assertGreater(len(lines), 2)
            self.assertEqual(lines[0]["ts"], 0.5)
            self.assertEqual(lines[0]["text"].split()[0], "one")
            self.assertEqual(lines[-1]["text"], "short final line")
            self.assertEqual(lines[-1]["ts"], 20.0)
            # All final lines must fit Smule's limit and be monotonic.
            self.assertTrue(all(len(line["text"]) <= 40 for line in lines))
            self.assertTrue(all(lines[i]["ts"] > lines[i - 1]["ts"] for i in range(1, len(lines))))
            self.assertTrue((job.work_dir / "timing.json").exists())
            self.assertTrue((job.work_dir / "lyrics.final.txt").exists())
            self.assertTrue((job.work_dir / "timing.lrc").exists())
            self.assertTrue((job.work_dir / "timing.srt").exists())
            check = json.loads((job.work_dir / "lyrics_check.json").read_text(encoding="utf-8"))
            self.assertEqual(check["final_line_count"], len(lines))
            self.assertEqual(check["source_line_count"], 2)

    def test_apply_splits_forced_splits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job = make_job(td)
            write_json(
                job.dir / "splits.json",
                {"0": ["one two three four five", "six seven eight nine ten eleven"]},
            )
            alignment = make_alignment()
            timing, _check = apply_splits(job, alignment, log=lambda *a, **k: None)
            lines = timing["lines"]
            self.assertEqual(lines[0]["text"], "one two three four five")
            self.assertEqual(lines[1]["text"], "six seven eight nine ten eleven")
            self.assertEqual(lines[0]["parts"], 2)
            self.assertEqual(lines[1]["part"], 2)
            self.assertGreater(lines[1]["ts"], lines[0]["ts"])
            applied = json.loads((job.work_dir / "splits.applied.json").read_text(encoding="utf-8"))
            self.assertEqual(applied["splits"][0]["auto"], False)

    def test_apply_splits_rejects_word_changing_split(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job = make_job(td)
            write_json(job.dir / "splits.json", {"0": ["one two", "different words"]})
            alignment = make_alignment()
            with self.assertRaises(SmuleAutoError):
                apply_splits(job, alignment, log=lambda *a, **k: None)

    def test_apply_splits_requires_alignment_lines(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job = make_job(td)
            with self.assertRaises(SmuleAutoError):
                apply_splits(job, {"lines": []}, log=lambda *a, **k: None)


if __name__ == "__main__":
    unittest.main()
