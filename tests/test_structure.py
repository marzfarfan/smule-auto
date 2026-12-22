from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from smule_auto.config import Job
from smule_auto.structure import (
    _auto_sections,
    _merge_short_auto_sections,
    build_segments,
    generate_structure,
    normalize_segment_type,
    parse_sections,
    validate_section_coverage,
)
from smule_auto.util import SmuleAutoError, write_json


def make_lines(count: int, start: float = 10.0, step: float = 4.0) -> list[dict]:
    return [
        {"i": i, "ts": round(start + i * step, 2), "text": f"line {i}"}
        for i in range(count)
    ]


class StructureTests(unittest.TestCase):
    def test_normalize_segment_type_aliases(self) -> None:
        self.assertEqual(normalize_segment_type("pre-chorus"), "PreChorus")
        self.assertEqual(normalize_segment_type("Pre_Chorus"), "PreChorus")
        self.assertEqual(normalize_segment_type("interlude"), "Miscellaneous")
        self.assertEqual(normalize_segment_type("Chorus"), "Chorus")
        with self.assertRaises(SmuleAutoError):
            normalize_segment_type("unknown-type")

    def test_parse_sections_shapes(self) -> None:
        raw = {
            "sections": [
                {"type": "intro", "lines": [0]},
                {"type": "verse", "name": "My Verse", "start_line": 1, "end_line": 2},
                {"type": "post-chorus", "lines": [3]},
            ]
        }
        sections = parse_sections(raw)
        self.assertEqual([s["type"] for s in sections], ["Intro", "Verse", "Chorus"])
        self.assertEqual(sections[0]["label"], "Intro")
        self.assertEqual(sections[1]["label"], "My Verse")
        self.assertEqual(sections[1]["lines"], [1, 2])
        self.assertEqual(sections[2]["lines"], [3])

    def test_parse_sections_errors(self) -> None:
        with self.assertRaises(SmuleAutoError):
            parse_sections([])
        with self.assertRaises(SmuleAutoError):
            parse_sections([{"type": "Verse", "lines": []}])
        with self.assertRaises(SmuleAutoError):
            parse_sections([{"type": "Verse", "start_line": 3}])
        with self.assertRaises(SmuleAutoError):
            parse_sections([{"type": "Verse", "lines": ["x"]}])

    def test_validate_section_coverage(self) -> None:
        sections = [
            {"type": "Intro", "label": "Intro", "lines": [0]},
            {"type": "Verse", "label": "V", "lines": [1, 2]},
        ]
        validate_section_coverage(sections, 3)
        with self.assertRaises(SmuleAutoError):
            validate_section_coverage(sections, 4)  # missing line 3
        with self.assertRaises(SmuleAutoError):
            validate_section_coverage(
                [{"type": "Verse", "label": "V", "lines": [0, 0]}], 1
            )
        with self.assertRaises(SmuleAutoError):
            validate_section_coverage(
                [
                    {"type": "Verse", "label": "A", "lines": [1]},
                    {"type": "Verse", "label": "B", "lines": [0]},
                ],
                2,
            )
        with self.assertRaises(SmuleAutoError):
            validate_section_coverage(
                [{"type": "Verse", "label": "A", "lines": [0, 2]}], 2
            )

    def test_build_segments_boundaries_and_min_duration(self) -> None:
        lines = make_lines(4, start=5.0, step=10.0)
        # lines: 5, 15, 25, 35; duration 50
        sections = parse_sections(
            [
                {"type": "Intro", "lines": [0]},
                {"type": "Verse", "lines": [1, 2]},
                {"type": "Chorus", "lines": [3]},
            ]
        )
        segments = build_segments(sections, lines, 50.0)
        self.assertEqual([s["id"] for s in segments], [0, 1, 2])
        self.assertEqual(segments[0]["start"], 0.0)
        self.assertEqual(segments[0]["end"], 15.0)
        self.assertEqual(segments[1]["start"], 15.0)
        self.assertEqual(segments[1]["end"], 35.0)
        self.assertEqual(segments[2]["end"], 50.0)
        self.assertEqual(segments[1]["text"], ["line 1", "line 2"])

        short_lines = make_lines(4, start=5.0, step=5.0)
        # short_lines: 5, 10, 15, 20; duration 15.5 gives segments
        # 0..10, 10..15, 15..15.5 (last segment is below 1s).
        short = parse_sections(
            [
                {"type": "Intro", "lines": [0]},
                {"type": "Verse", "lines": [1]},
                {"type": "Chorus", "lines": [2, 3]},
            ]
        )
        with self.assertRaises(SmuleAutoError):
            build_segments(short, short_lines, 15.5)

    def test_auto_sections_intro_and_grouping(self) -> None:
        lines = make_lines(9, start=8.0, step=5.0)
        sections = _auto_sections(lines, intro_min_start=6.0, group_size=4)
        self.assertEqual(sections[0]["type"], "Intro")
        self.assertEqual(sections[0]["lines"], [0])
        self.assertEqual(sections[1]["type"], "Verse")
        self.assertEqual(sections[1]["lines"], [1, 2, 3, 4])
        self.assertEqual(sections[2]["type"], "Chorus")
        self.assertEqual(sections[2]["lines"], [5, 6, 7, 8])

        no_intro = _auto_sections(lines, intro_min_start=20.0, group_size=3)
        self.assertEqual(no_intro[0]["type"], "Verse")
        self.assertEqual(no_intro[0]["lines"], [0, 1, 2])

    def test_merge_short_auto_sections(self) -> None:
        lines = [
            {"i": 0, "ts": 0.0, "text": "a"},
            {"i": 1, "ts": 5.0, "text": "b"},
            {"i": 2, "ts": 10.0, "text": "c"},
        ]
        sections = [
            {"type": "Verse", "label": "Verse 1", "lines": [0, 1]},
            {"type": "Chorus", "label": "Chorus 1", "lines": [2]},
        ]
        merged = _merge_short_auto_sections(sections, lines, 10.5, 1.0)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["lines"], [0, 1, 2])

    def test_generate_structure_with_sections_and_auto(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job_dir = Path(td)
            work = job_dir / "work"
            work.mkdir(parents=True)
            lines = make_lines(4, start=7.0, step=5.0)
            write_json(work / "timing.json", {"duration": 30.0, "lines": lines})
            write_json(work / "metadata.json", {"duration": 30.0})
            job = Job(dir=job_dir, data={"title": "T", "artist": "A", "language": "ms"})

            # No sections.json -> heuristic sections + suggested file.
            structure = generate_structure(job, log=lambda *a, **k: None)
            self.assertEqual(structure["source"], "auto")
            self.assertTrue((work / "sections.suggested.json").exists())
            self.assertEqual(structure["segments"][0]["start"], 0.0)
            self.assertEqual(structure["segments"][-1]["end"], 30.0)

            # User sections.json wins; include a UTF-8 BOM to exercise reading.
            sections = [
                {"type": "Intro", "label": "Intro", "lines": [0]},
                {"type": "Verse", "label": "Verse", "lines": [1, 2]},
                {"type": "Chorus", "label": "Chorus", "lines": [3]},
            ]
            (job_dir / "sections.json").write_text(
                json.dumps({"sections": sections}), encoding="utf-8-sig"
            )
            structure = generate_structure(job, log=lambda *a, **k: None)
            self.assertEqual(structure["source"], "sections.json")
            self.assertEqual(structure["segment_count"], 3)
            self.assertEqual(structure["segments"][0]["end"], 12.0)
            self.assertEqual(structure["segments"][1]["end"], 22.0)
            self.assertEqual(structure["segments"][2]["end"], 30.0)


if __name__ == "__main__":
    unittest.main()
