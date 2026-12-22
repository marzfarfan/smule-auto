from __future__ import annotations

import json
import unittest
from pathlib import Path

from smule_auto.structure import parse_sections, validate_section_coverage

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = REPO_ROOT / "examples"


class ExampleTests(unittest.TestCase):
    def test_example_json_files_parse(self) -> None:
        paths = sorted(EXAMPLES.rglob("*.json"))
        self.assertGreaterEqual(len(paths), 7)
        for path in paths:
            with self.subTest(path=path.relative_to(REPO_ROOT)):
                json.loads(path.read_text(encoding="utf-8-sig"))

    def test_job_example_has_required_fields(self) -> None:
        job = json.loads((EXAMPLES / "job.example.json").read_text(encoding="utf-8-sig"))
        for key in ("title", "artist", "language", "inputs", "options", "smule"):
            self.assertIn(key, job)
        for key in ("instrumental", "vocals", "lyrics", "original", "cover"):
            self.assertIn(key, job["inputs"])

    def test_pasti_sections_cover_45_final_lines(self) -> None:
        raw = json.loads((EXAMPLES / "pasti" / "sections.json").read_text(encoding="utf-8-sig"))
        sections = parse_sections(raw)
        self.assertEqual(len(sections), 11)
        validate_section_coverage(sections, 45)
        self.assertEqual(sections[0]["type"], "Intro")
        self.assertEqual(sections[0]["lines"], [0])
        self.assertEqual(sections[-1]["lines"], [41, 42, 43, 44])

    def test_pasti_final_overrides_are_final_line_indices(self) -> None:
        data = json.loads((EXAMPLES / "pasti" / "final_overrides.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(sorted(int(key) for key in data), [4, 5, 35])
        self.assertTrue(all(isinstance(value, (int, float)) for value in data.values()))


if __name__ == "__main__":
    unittest.main()
