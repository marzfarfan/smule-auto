from __future__ import annotations

import copy
import unittest
from pathlib import Path
from typing import Any

from smule_auto.config import Job
from smule_auto.constants import STRUCTURE_PATH
from smule_auto.smule import (
    HELPERS_JS,
    STRUCTURE_JS,
    _chromium_sandbox_enabled,
    _resolve_language,
    ensure_upload_page,
    inject_structure,
)
from smule_auto.util import SmuleAutoError


def noop_log(*_args: Any, **_kwargs: Any) -> None:
    return None


class FakeStructurePage:
    """Small Playwright stand-in for the Structure page Redux flow."""

    def __init__(self, *, auto_generate_on_mount: bool = False) -> None:
        self.path = "/s/upload/arrangement/lyrics/sync"
        self.step = "TIMING"
        self.auto_generate = auto_generate_on_mount
        self.calls: list[tuple[str, Any]] = []
        self.waits = 0
        self.structure: dict[str, Any] = {
            "segments": [],
            "segmentStatusMap": {},
            "haveGeneratedSegments": False,
            "shouldResyncSegments": False,
            "generatingSegmentsModal": False,
        }
        self.song_segments: list[dict[str, Any]] = []

    def snapshot(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "upload": {"currentStep": self.step},
            "structure": copy.deepcopy(self.structure),
            "lyrics": {"textLines": 0, "timestamps": 0},
        }

    def wait_for_timeout(self, _ms: int) -> None:
        self.waits += 1
        if self.auto_generate and self.structure["generatingSegmentsModal"] and self.waits >= 3:
            # Simulate the async generateSegments() response arriving late.
            self.structure["generatingSegmentsModal"] = False
            self.structure["haveGeneratedSegments"] = True
            self.structure["segments"] = [
                {"id": 99, "type": "Chorus", "start": 0.0, "end": 10.0}
            ]
            self.structure["segmentStatusMap"] = {"99": "Generated"}

    def evaluate(self, script: str, arg: Any = None) -> Any:
        self.calls.append((script, arg))
        if script == STRUCTURE_JS:
            segments = copy.deepcopy(arg["segments"])
            self.structure["shouldResyncSegments"] = False
            self.structure["segments"] = segments
            self.structure["segmentStatusMap"] = {seg["id"]: "Selected" for seg in segments}
            self.song_segments = copy.deepcopy(segments)
            return {"ok": True, "snapshot": self.snapshot()}
        if "a.navigate(path)" in script:
            self.path = arg["path"]
            self.step = arg["step"]
            if self.path == STRUCTURE_PATH and self.auto_generate:
                # Simulate a page mount that unexpectedly starts generation.
                self.structure["segments"] = []
                self.structure["segmentStatusMap"] = {}
                self.structure["generatingSegmentsModal"] = True
            return None
        if script == "() => window.location.pathname":
            return self.path
        if script == "() => window.__smuleAuto.snapshot()":
            return self.snapshot()
        if script == "() => window.__smuleAuto.buttons()":
            return [{"text": "Save", "visible": True, "disabled": False}]
        raise AssertionError(f"Unexpected evaluate call: {script!r}")


class FakeLoginPage:
    def __init__(self) -> None:
        self.url = "https://www.smule.com/s/upload"

    def goto(self, url: str, **_kwargs: Any) -> None:
        self.url = url

    def wait_for_timeout(self, _ms: int) -> None:
        return None

    def evaluate(self, script: str, _arg: Any = None) -> Any:
        if script == HELPERS_JS:
            return True
        if "getStore" in script:
            return True
        if "songResourceUrl" in script:
            return False
        raise AssertionError(f"Unexpected evaluate call: {script!r}")


class SmuleStagingLogicTests(unittest.TestCase):
    def make_segments(self) -> list[dict[str, Any]]:
        return [
            {"id": 0, "start": 0.0, "end": 10.0, "type": "Intro", "climax": False, "tags": []},
            {"id": 1, "start": 10.0, "end": 20.0, "type": "Verse", "climax": False, "tags": []},
        ]

    def assert_custom_segments(self, page: FakeStructurePage, segments: list[dict[str, Any]]) -> None:
        self.assertEqual(page.path, STRUCTURE_PATH)
        self.assertEqual(page.step, "STRUCTURE")
        self.assertEqual(page.structure["segments"], segments)
        self.assertEqual(page.song_segments, segments)
        self.assertFalse(page.structure["shouldResyncSegments"])
        self.assertFalse(page.structure["generatingSegmentsModal"])
        self.assertEqual(
            page.structure["segmentStatusMap"],
            {seg["id"]: "Selected" for seg in segments},
        )

    def test_structure_is_pre_seeded_before_navigation(self) -> None:
        page = FakeStructurePage()
        segments = self.make_segments()
        inject_structure(page, segments, log=noop_log)
        self.assert_custom_segments(page, segments)
        # The first evaluate call must be the pre-seed, before any navigation.
        first_script, first_arg = page.calls[0]
        self.assertEqual(first_script, STRUCTURE_JS)
        self.assertEqual(first_arg, {"segments": segments})
        nav_index = next(
            i
            for i, (_script, arg) in enumerate(page.calls)
            if arg == {"path": STRUCTURE_PATH, "step": "STRUCTURE"}
        )
        self.assertEqual(nav_index, 2)
        # Call 1 is the pre-seed verification snapshot, still before navigation.
        self.assertEqual(page.calls[1][0], "() => window.__smuleAuto.snapshot()")

    def test_late_generation_does_not_overwrite_custom_segments(self) -> None:
        page = FakeStructurePage(auto_generate_on_mount=True)
        segments = self.make_segments()
        inject_structure(page, segments, log=noop_log)
        # The late Generated response must have been waited out, then replaced.
        self.assertTrue(page.structure["haveGeneratedSegments"])
        self.assert_custom_segments(page, segments)

    def test_headless_without_login_fails_immediately(self) -> None:
        page = FakeLoginPage()
        job = Job(dir=Path("."), data={})
        with self.assertRaises(SmuleAutoError) as ctx:
            ensure_upload_page(page, job, log=noop_log, headless=True)
        self.assertIn("headless", str(ctx.exception))
        self.assertIn("not logged in", str(ctx.exception))

    def test_chromium_sandbox_defaults_on_windows(self) -> None:
        job = Job(dir=Path("."), data={})
        self.assertTrue(_chromium_sandbox_enabled(job, platform_name="nt"))
        self.assertFalse(_chromium_sandbox_enabled(job, platform_name="posix"))
        override_off = Job(dir=Path("."), data={"smule": {"chromium_sandbox": False}})
        self.assertFalse(_chromium_sandbox_enabled(override_off, platform_name="nt"))
        override_on = Job(dir=Path("."), data={"smule": {"chromium_sandbox": "true"}})
        self.assertTrue(_chromium_sandbox_enabled(override_on, platform_name="posix"))

    def test_resolve_language_normalizes_locale_codes(self) -> None:
        job = Job(
            dir=Path("."),
            data={"language": "ms-MY", "language_name": "Bahasa Melayu"},
        )
        self.assertEqual(_resolve_language(job), ("ms", "Bahasa Melayu"))
        job_override = Job(
            dir=Path("."),
            data={"language": "ms", "smule": {"language": "en_US"}},
        )
        self.assertEqual(_resolve_language(job_override), ("en", ""))
        job_name = Job(
            dir=Path("."),
            data={
                "language": "ms",
                "language_name": "Bahasa Melayu",
                "smule": {"language": None},
            },
        )
        self.assertEqual(_resolve_language(job_name), ("ms", "Bahasa Melayu"))


if __name__ == "__main__":
    unittest.main()
