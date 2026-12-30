from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from smule_auto.config import Job
from smule_auto.constants import NULL_HUMAN_TS, SMULE_BASE, STRUCTURE_PATH, UPLOAD_URL
from smule_auto.smule import (
    DETAILS_JS,
    HELPERS_JS,
    SESSION_INFO_JS,
    STRUCTURE_JS,
    LoginRequiredError,
    SessionLostError,
    _chromium_sandbox_enabled,
    _ensure_profile_available,
    _has_smule_auth_cookie,
    _is_logged_in,
    _profile_in_use,
    _read_profile_cookies,
    _recover_session_in_place,
    _require_session_active,
    _reset_smule_zoom,
    _resolve_language,
    _save_response_looks_logged_out,
    _session_health,
    _session_info,
    _smule_cookies_for_transfer,
    _wait_for_save,
    build_smule_lyrics,
    ensure_upload_page,
    expected_saved_lyric_lines,
    inject_structure,
    login_with_normal_chrome,
    stage_upload,
    upload_audio,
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


class FakeUploadLocator:
    def __init__(self, page: "FakeUploadPage") -> None:
        self.page = page
        self.index = 0

    def nth(self, index: int) -> "FakeUploadLocator":
        self.index = index
        return self

    def set_input_files(self, path: str) -> None:
        self.page.files.append((self.index, path))


class FakeUploadPage:
    """Playwright stand-in for the upload -> Details transition."""

    def __init__(self) -> None:
        self.path = "/s/upload"
        self.url = "https://www.smule.com/s/upload"
        self.snapshots = 0
        self.waits = 0
        self.files: list[tuple[int, str]] = []
        self.navigations: list[tuple[str, Any]] = []
        self.evaluate_calls: list[tuple[str, Any]] = []

    def locator(self, selector: str) -> Any:
        if selector == "input[type=file]":
            return FakeUploadLocator(self)
        if selector == "body":
            return mock.Mock()
        raise AssertionError(f"Unexpected locator: {selector!r}")

    def wait_for_timeout(self, _ms: int) -> None:
        self.waits += 1
        if self.waits == 1:
            # Smule redirects to the localized Details route after audio upload.
            self.path = "/en/s/upload/arrangement"

    def evaluate(self, script: str, arg: Any = None) -> Any:
        self.evaluate_calls.append((script, arg))
        if "Array.from(document.querySelectorAll('input[type=file]'))" in script:
            return [{"i": 0, "accept": "audio/mpeg", "disabled": False, "multiple": False}]
        if script == "() => window.__smuleAuto.snapshot()":
            self.snapshots += 1
            if self.snapshots == 1:
                return {
                    "path": "/s/upload",
                    "upload": {"currentStep": "AUDIO", "audioUploadError": None},
                    "song": {"hasAudioData": False, "audioData": None, "duration": None},
                }
            return {
                "path": self.path,
                "upload": {"currentStep": "DETAILS", "audioUploadError": None},
                "song": {
                    "hasAudioData": False,
                    "audioData": None,
                    "duration": 203.31,
                },
            }
        if script == "() => window.location.pathname":
            return self.path
        if "window.__smuleAuto.navigate" in script:
            self.navigations.append((script, arg))
            self.path = str(arg)
            return None
        raise AssertionError(f"Unexpected evaluate call: {script!r}")


class FakeSaveResponse:
    def __init__(
        self,
        status: int,
        body: Any = None,
        *,
        url: str = SMULE_BASE + "/s/upload/arr/save",
        request_url: str | None = None,
    ) -> None:
        self.status = status
        self.url = url
        self.request_url = request_url or url
        self._text = json.dumps(body) if isinstance(body, (dict, list)) else str(body or "")
        self.request = SimpleNamespace(url=self.request_url, method="POST")

    def text(self) -> str:
        return self._text


class FakeExpectResponse:
    def __init__(self, page: "FakeSavePage") -> None:
        self.page = page
        self.value: Any = None

    def __enter__(self) -> "FakeExpectResponse":
        return self

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> bool:
        if exc_type is not None:
            return False
        self.value = self.page.next_wait_result()
        return False


class FakeSavePage:
    """Playwright stand-in for the Save wait and session watcher."""

    def __init__(
        self,
        session: dict[str, Any] | None = None,
        responses: list[Any] | None = None,
    ) -> None:
        self.session = dict(
            session
            if session is not None
            else {
                "ok": True,
                "url": UPLOAD_URL,
                "path": "/s/upload/arrangement/lyrics/clip",
                "loginRoute": False,
                "loginState": True,
                "handle": "singer",
                "accountId": "123",
            }
        )
        self.responses = list(responses or [])
        self.wait_actions: list[str] = []
        self.front_calls = 0

    def bring_to_front(self) -> None:
        self.front_calls += 1

    def evaluate(self, script: str, _arg: Any = None) -> Any:
        if script == SESSION_INFO_JS:
            return copy.deepcopy(self.session)
        raise AssertionError(f"Unexpected evaluate call: {script!r}")

    def expect_response(self, _predicate: Any, *, timeout: float) -> FakeExpectResponse:
        return FakeExpectResponse(self)

    def next_wait_result(self) -> Any:
        if not self.wait_actions:
            raise TimeoutError("no scripted save response")
        action = self.wait_actions.pop(0)
        if action == "timeout":
            raise TimeoutError("timed out waiting for Save")
        if action == "logout":
            self.session["loginState"] = False
            self.session["path"] = "/user/login"
            raise TimeoutError("timed out waiting for Save")
        if action == "login_route":
            self.session["loginRoute"] = True
            self.session["path"] = "/user/login"
            raise TimeoutError("timed out waiting for Save")
        if action == "response":
            if not self.responses:
                raise AssertionError("No scripted FakeSaveResponse left")
            return self.responses.pop(0)
        raise AssertionError(f"Unknown wait action: {action!r}")


class FakeContext:
    def __init__(self) -> None:
        self.added: list[dict[str, Any]] = []
        self.cookies_to_return: list[dict[str, Any]] = []

    def add_cookies(self, cookies: list[dict[str, Any]]) -> None:
        self.added.extend(copy.deepcopy(cookies))
        self.cookies_to_return = copy.deepcopy(cookies)

    def cookies(self, _urls: Any = None) -> list[dict[str, Any]]:
        return copy.deepcopy(self.cookies_to_return)


class FakeRecoverPage:
    def __init__(self) -> None:
        self.context = FakeContext()
        self.front_calls = 0

    def bring_to_front(self) -> None:
        self.front_calls += 1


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

    def test_js_helpers_support_nested_upload_song_page_state(self) -> None:
        self.assertIn("UPLOAD_SONG_PAGE", HELPERS_JS)
        self.assertIn("uploadState()", HELPERS_JS)
        self.assertIn("isAudioUploaded", HELPERS_JS)
        self.assertIn("a.uploadState()", DETAILS_JS)
        self.assertNotIn("a.getState()", DETAILS_JS)

    def test_upload_audio_accepts_localized_details_route_without_audio_data(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            upload_path = Path(td) / "instrumental.mp3"
            upload_path.write_bytes(b"ID3")
            page = FakeUploadPage()
            logs: list[str] = []
            upload_audio(page, upload_path, logs.append)
        self.assertEqual(page.files, [(0, str(upload_path))])
        self.assertEqual(page.path, "/en/s/upload/arrangement")
        self.assertEqual(page.navigations, [])
        self.assertTrue(any("advanced to the Details screen" in line for line in logs))
        self.assertTrue(any("Details screen ready" in line for line in logs))

    def test_headless_without_login_fails_immediately(self) -> None:
        page = FakeLoginPage()
        job = Job(dir=Path("."), data={})
        with self.assertRaises(SmuleAutoError) as ctx:
            ensure_upload_page(page, job, log=noop_log, headless=True)
        self.assertIn("headless", str(ctx.exception))
        self.assertIn("not logged in", str(ctx.exception))

    def test_non_headless_without_login_requires_normal_chrome(self) -> None:
        page = FakeLoginPage()
        job = Job(dir=Path("."), data={})
        with self.assertRaises(LoginRequiredError):
            ensure_upload_page(page, job, log=noop_log, headless=False)

    def test_normal_chrome_login_uses_clean_flags_and_waits(self) -> None:
        class FakeProc:
            def __init__(self) -> None:
                self.polls = [None, None, 0]

            def poll(self) -> int | None:
                return self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]

        with tempfile.TemporaryDirectory() as td:
            job_dir = Path(td) / "job"
            job_dir.mkdir()
            profile = (Path(td) / "profile").resolve()
            job = Job(dir=job_dir, data={"smule": {"profile_dir": str(profile)}})
            logs: list[str] = []
            exe = str(Path(td) / "chrome.exe")
            with (
                mock.patch("smule_auto.smule.find_normal_chrome", return_value=exe),
                mock.patch("smule_auto.smule.subprocess.Popen", return_value=FakeProc()) as popen,
                mock.patch("smule_auto.smule.time.sleep", return_value=None),
            ):
                login_with_normal_chrome(job, logs.append, timeout_sec=30)
            self.assertTrue(profile.is_dir())
            args = popen.call_args.args[0]
            self.assertEqual(args[0], exe)
            self.assertIn(f"--user-data-dir={profile}", args)
            self.assertIn("--new-window", args)
            self.assertIn("--disable-background-mode", args)
            self.assertEqual(args[-1], UPLOAD_URL)
            for forbidden in (
                "--no-sandbox",
                "--headless",
                "--enable-automation",
                "--remote-debugging-port",
                "--remote-debugging-pipe",
            ):
                self.assertNotIn(forbidden, args)
            self.assertTrue(any("Normal Chrome login window closed" in line for line in logs))
            self.assertTrue(any("gis_transform" in line for line in logs))

    def test_normal_chrome_login_times_out_with_guidance(self) -> None:
        class StuckProc:
            def poll(self) -> None:
                return None

        job = Job(dir=Path("."), data={})
        with (
            mock.patch("smule_auto.smule.find_normal_chrome", return_value="chrome.exe"),
            mock.patch("smule_auto.smule.subprocess.Popen", return_value=StuckProc()),
            mock.patch("smule_auto.smule.time.time", side_effect=[0.0, 10.0]),
            mock.patch("smule_auto.smule.time.sleep", return_value=None),
        ):
            with self.assertRaises(SmuleAutoError) as ctx:
                login_with_normal_chrome(job, noop_log, timeout_sec=5)
        self.assertIn("Timed out after 5s", str(ctx.exception))
        self.assertIn("normal Chrome login window", str(ctx.exception))

    def test_normal_chrome_login_reports_missing_chrome(self) -> None:
        job = Job(dir=Path("."), data={})
        with mock.patch("smule_auto.smule.find_normal_chrome", return_value=None):
            with self.assertRaises(SmuleAutoError) as ctx:
                login_with_normal_chrome(job, noop_log, timeout_sec=5)
        self.assertIn("Chrome was not found", str(ctx.exception))

    def test_stage_upload_switches_to_normal_chrome_and_retries(self) -> None:
        class FakeContext:
            def __enter__(self) -> object:
                return object()

            def __exit__(self, *_exc: object) -> bool:
                return False

        job = Job(dir=Path("."), data={})
        payload = {"_upload_path": "upload.mp3", "segments": []}
        summary = {
            "title": "T",
            "artist": "A",
            "language": "en",
            "genres": [],
            "tags": [],
            "upload": {"size_mib": 0.1},
            "cover": {"path": "cover.jpg"},
            "duration": 1.0,
            "line_count": 1,
            "segment_count": 0,
            "max_line_length": 5,
        }
        ensure_calls = 0

        def fake_ensure(*_args: Any, **_kwargs: Any) -> None:
            nonlocal ensure_calls
            ensure_calls += 1
            if ensure_calls == 1:
                raise LoginRequiredError("not logged in")

        save_info = {"web_url": "https://www.smule.com/song/x/1_2/arrangement"}
        with (
            mock.patch("smule_auto.smule.prepare_stage_payload", return_value=payload),
            mock.patch("smule_auto.smule.payload_summary", return_value=summary),
            mock.patch("smule_auto.smule.browser_context", return_value=FakeContext()),
            mock.patch("smule_auto.smule._new_page", return_value=object()),
            mock.patch("smule_auto.smule.ensure_upload_page", side_effect=fake_ensure),
            mock.patch("smule_auto.smule.upload_audio") as upload,
            mock.patch("smule_auto.smule.apply_details"),
            mock.patch("smule_auto.smule.inject_lyrics"),
            mock.patch("smule_auto.smule.inject_structure"),
            mock.patch("smule_auto.smule._wait_for_save", return_value=save_info),
            mock.patch("smule_auto.smule.login_with_normal_chrome") as normal_login,
        ):
            result = stage_upload(job, noop_log)

        self.assertEqual(result, save_info)
        self.assertEqual(ensure_calls, 2)
        upload.assert_called_once()
        normal_login.assert_called_once_with(job, noop_log, timeout_sec=None)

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

    def test_build_smule_lyrics_inserts_one_blank_row_between_sections(self) -> None:
        lines = [
            {"i": 0, "ts": 1.0, "text": "line one"},
            {"i": 1, "ts": 2.25, "text": "line two"},
            {"i": 2, "ts": 3.5, "text": "line three"},
            {"i": 3, "ts": 4.75, "text": "line four"},
            {"i": 4, "ts": 6.0, "text": "line five"},
        ]
        segments = [
            {"id": 0, "lines": [0, 1]},
            {"id": 1, "lines": [2]},
            {"id": 2, "lines": [3, 4]},
        ]

        built = build_smule_lyrics(lines, segments)

        self.assertEqual(
            built["text_lines"],
            ["line one", "line two", "", "line three", "", "line four", "line five"],
        )
        self.assertEqual(built["text"], "line one\nline two\n\nline three\n\nline four\nline five")
        self.assertEqual(built["spacer_indices"], [2, 4])
        self.assertEqual(built["real_line_to_row"], [0, 1, 3, 5, 6])
        self.assertEqual(len(built["timestamps"]), 7)
        self.assertEqual(len(built["duetParts"]), 7)
        self.assertEqual(len(built["groupParts"]), 7)

        # Real lines keep their exact timestamps and null initialized parts.
        for real_index, row_index in enumerate(built["real_line_to_row"]):
            line = lines[real_index]
            self.assertEqual(built["text_lines"][row_index], line["text"])
            self.assertEqual(built["timestamps"][row_index]["ts"], round(float(line["ts"]), 2))
            self.assertEqual(built["duetParts"][row_index], [None, None])
            self.assertEqual(built["groupParts"][row_index], [None, None, None, None])

        # Spacer rows use Smule's ADD_LINE placeholder timestamp and null parts.
        for spacer_index in built["spacer_indices"]:
            self.assertEqual(built["text_lines"][spacer_index], "")
            self.assertEqual(
                built["timestamps"][spacer_index],
                {"ts": None, "humanTs": NULL_HUMAN_TS},
            )
            self.assertEqual(built["duetParts"][spacer_index], [None, None])
            self.assertEqual(built["groupParts"][spacer_index], [None, None, None, None])

        # No leading/trailing blanks or consecutive blanks.
        self.assertTrue(built["text_lines"][0])
        self.assertTrue(built["text_lines"][-1])
        self.assertFalse(
            any(a == "" and b == "" for a, b in zip(built["text_lines"], built["text_lines"][1:]))
        )

    def test_build_smule_lyrics_no_gaps_for_single_section(self) -> None:
        lines = [
            {"i": 0, "ts": 1.0, "text": "one"},
            {"i": 1, "ts": 2.0, "text": "two"},
        ]
        built = build_smule_lyrics(lines, [{"id": 0, "lines": [0, 1]}])
        self.assertEqual(built["text_lines"], ["one", "two"])
        self.assertEqual(built["spacer_indices"], [])
        self.assertEqual(built["timestamps"][0], {"ts": 1.0, "humanTs": "00:01"})
        self.assertEqual(built["timestamps"][1], {"ts": 2.0, "humanTs": "00:02"})

    def test_expected_saved_lyric_lines_copy_previous_timestamp_to_gap_rows(self) -> None:
        lines = [
            {"i": 0, "ts": 1.0, "text": "one"},
            {"i": 1, "ts": 2.0, "text": "two"},
            {"i": 2, "ts": 3.0, "text": "three"},
        ]
        segments = [
            {"id": 0, "lines": [0]},
            {"id": 1, "lines": [1]},
            {"id": 2, "lines": [2]},
        ]
        built = build_smule_lyrics(lines, segments)
        payload = {"text": built["text"], "timestamps": built["timestamps"]}

        rows = expected_saved_lyric_lines(payload)

        self.assertEqual(
            rows,
            [
                {"text": "one", "ts": 1.0},
                {"text": "", "ts": 1.0},
                {"text": "two", "ts": 2.0},
                {"text": "", "ts": 2.0},
                {"text": "three", "ts": 3.0},
            ],
        )

    def test_expected_saved_lyric_lines_drops_outer_extra_blanks_like_smule(self) -> None:
        payload = {
            "text": "\nfirst\n\n\nsecond\n\n",
            "timestamps": [
                {"ts": None, "humanTs": NULL_HUMAN_TS},
                {"ts": 1.0, "humanTs": "00:01"},
                {"ts": None, "humanTs": NULL_HUMAN_TS},
                {"ts": None, "humanTs": NULL_HUMAN_TS},
                {"ts": 2.0, "humanTs": "00:02"},
                {"ts": None, "humanTs": NULL_HUMAN_TS},
            ],
        }
        self.assertEqual(
            expected_saved_lyric_lines(payload),
            [
                {"text": "first", "ts": 1.0},
                {"text": "", "ts": 1.0},
                {"text": "second", "ts": 2.0},
            ],
        )

    def test_reset_smule_zoom_only_removes_smule_host_entries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "profile"
            prefs_path = profile / "Default" / "Preferences"
            prefs_path.parent.mkdir(parents=True)
            original = {
                "partition": {
                    "per_host_zoom_levels": {
                        "x": {
                            "www.smule.com": {"zoom_level": -6.0},
                            "smule.com": {"zoom_level": -1.0},
                            "example.com": {"zoom_level": 1.5},
                            "notsmule.com": {"zoom_level": 0.5},
                        }
                    }
                },
                "browser": {"keep": True},
            }
            prefs_path.write_text(json.dumps(original), encoding="utf-8")

            self.assertTrue(_reset_smule_zoom(profile))

            updated = json.loads(prefs_path.read_text(encoding="utf-8"))
            hosts = updated["partition"]["per_host_zoom_levels"]["x"]
            self.assertEqual(hosts["example.com"], {"zoom_level": 1.5})
            self.assertEqual(hosts["notsmule.com"], {"zoom_level": 0.5})
            self.assertNotIn("www.smule.com", hosts)
            self.assertNotIn("smule.com", hosts)
            self.assertEqual(updated["browser"], {"keep": True})
            # No temporary file is left behind.
            self.assertFalse((prefs_path.parent / "Preferences.smule-auto.tmp").exists())

    def test_reset_smule_zoom_handles_missing_and_malformed_preferences(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "profile"
            self.assertFalse(_reset_smule_zoom(profile))
            prefs_path = profile / "Default" / "Preferences"
            prefs_path.parent.mkdir(parents=True)
            prefs_path.write_text("{not valid json", encoding="utf-8")
            self.assertFalse(_reset_smule_zoom(profile))

    def test_session_health_trusts_explicit_login_state_and_login_route(self) -> None:
        self.assertTrue(_session_health({"ok": True, "loginState": True}))
        self.assertTrue(_session_health({"ok": True, "loginState": None, "hasSongResourceUrl": True}))
        self.assertFalse(
            _session_health(
                {
                    "ok": True,
                    "loginState": False,
                    "hasSongResourceUrl": True,
                    "uploadStateFound": True,
                }
            )
        )
        self.assertFalse(_session_health({"ok": True, "loginRoute": True, "loginState": True}))
        self.assertIsNone(_session_health({"ok": False}))
        self.assertIsNone(_session_health({"ok": True, "loginState": None}))
        self.assertIsNone(_session_health(None))

    def test_is_logged_in_uses_page_session_snapshot(self) -> None:
        class SnapshotPage:
            def __init__(self, payload: Any) -> None:
                self.payload = payload

            def evaluate(self, script: str, _arg: Any = None) -> Any:
                if script != SESSION_INFO_JS:
                    raise AssertionError(f"Unexpected evaluate call: {script!r}")
                return self.payload

        logged_in = {
            "ok": True,
            "loginRoute": False,
            "loginState": True,
            "handle": "singer",
            "accountId": "123",
        }
        self.assertTrue(_is_logged_in(SnapshotPage(logged_in)))
        self.assertFalse(_is_logged_in(SnapshotPage({**logged_in, "loginState": False})))
        self.assertFalse(_is_logged_in(SnapshotPage({**logged_in, "loginRoute": True})))
        self.assertFalse(_is_logged_in(SnapshotPage(False)))

    def test_require_session_active_raises_for_explicit_logout_only(self) -> None:
        page = FakeSavePage(session={"ok": True, "loginRoute": True, "loginState": None})
        with self.assertRaises(SessionLostError):
            _require_session_active(page, noop_log, when="before Save")
        with self.assertRaises(LoginRequiredError):
            _require_session_active(
                page,
                noop_log,
                when="before upload",
                exc_type=LoginRequiredError,
            )
        # An object without an evaluate method is an unknown state, not a logout.
        unknown = _require_session_active(object(), noop_log)
        self.assertFalse(unknown["ok"])

    def test_profile_in_use_detects_chrome_lock_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "profile"
            profile.mkdir()
            self.assertFalse(_profile_in_use(profile))
            _ensure_profile_available(profile)
            (profile / "lockfile").write_text("", encoding="utf-8")
            self.assertTrue(_profile_in_use(profile))
            with self.assertRaises(SmuleAutoError) as ctx:
                _ensure_profile_available(profile)
            self.assertIn("already in use", str(ctx.exception))
            self.assertIn("different browser", str(ctx.exception))

    def test_normal_chrome_login_can_use_temporary_override_profile(self) -> None:
        class FakeProc:
            def poll(self) -> int:
                return 0

        with tempfile.TemporaryDirectory() as td:
            job = Job(dir=Path(td) / "job", data={})
            default_profile = (Path(td) / "default-profile").resolve()
            override = (Path(td) / "relogin-profile").resolve()
            with (
                mock.patch("smule_auto.smule.find_normal_chrome", return_value="chrome.exe"),
                mock.patch("smule_auto.smule.subprocess.Popen", return_value=FakeProc()) as popen,
                mock.patch("smule_auto.smule.time.sleep", return_value=None),
            ):
                login_with_normal_chrome(job, noop_log, timeout_sec=30, profile=override)
            args = popen.call_args.args[0]
            self.assertIn(f"--user-data-dir={override}", args)
            self.assertNotIn(f"--user-data-dir={default_profile}", args)
            self.assertTrue(override.is_dir())

    def test_smule_cookie_transfer_filters_other_domains_and_tracks_auth(self) -> None:
        cookies = [
            {
                "name": "_smule_session",
                "value": "s",
                "domain": ".smule.com",
                "path": "/",
                "expires": 2000000000,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
                "extra": "drop-me",
            },
            {
                "name": "smule_production_refresh",
                "value": "r",
                "domain": "www.smule.com",
                "path": "/",
                "expires": 2000000000,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            },
            {
                "name": "SID",
                "value": "google",
                "domain": ".google.com",
                "path": "/",
                "expires": 2000000000,
            },
        ]
        transferred = _smule_cookies_for_transfer(cookies)
        self.assertEqual(
            [c["name"] for c in transferred],
            ["_smule_session", "smule_production_refresh"],
        )
        self.assertNotIn("extra", transferred[0])
        self.assertTrue(_has_smule_auth_cookie(transferred))
        self.assertFalse(_has_smule_auth_cookie([c for c in cookies if c["domain"] == ".google.com"]))
        self.assertEqual(_smule_cookies_for_transfer(transferred), transferred)

    def test_save_response_login_detection(self) -> None:
        self.assertTrue(_save_response_looks_logged_out(401, None, "", SMULE_BASE + "/s/upload/arr/save"))
        self.assertTrue(_save_response_looks_logged_out(403, None, "", SMULE_BASE + "/s/upload/arr/save"))
        self.assertTrue(
            _save_response_looks_logged_out(
                200,
                {"error": "Session expired, please log in"},
                "",
                SMULE_BASE + "/s/upload/arr/save",
            )
        )
        self.assertTrue(
            _save_response_looks_logged_out(200, None, "<html></html>", SMULE_BASE + "/user/login")
        )
        self.assertFalse(
            _save_response_looks_logged_out(
                200,
                {"arr_key": "abc", "arrUpdated": True},
                "",
                SMULE_BASE + "/s/upload/arr/save",
            )
        )
        self.assertFalse(_save_response_looks_logged_out(500, None, "server error", SMULE_BASE + "/s/upload/arr/save"))

    def test_wait_for_save_recovers_from_logout_during_wait(self) -> None:
        page = FakeSavePage()
        page.wait_actions = ["logout", "response"]
        page.responses = [FakeSaveResponse(200, {"arr_key": "arr-1", "webUrl": "/song/x"})]
        logs: list[str] = []
        with tempfile.TemporaryDirectory() as td:
            job = Job(dir=Path(td), data={})
            recovery_calls: list[tuple[Any, Any, Any]] = []

            def fake_recover(page_arg: Any, job_arg: Any, log_arg: Any, *, login_timeout_sec: Any = None) -> dict[str, Any]:
                recovery_calls.append((page_arg, job_arg, log_arg))
                log_arg("fake recovery completed")
                page_arg.session.update(
                    loginState=True,
                    loginRoute=False,
                    path="/s/upload/arrangement/lyrics/clip",
                )
                return {"cookie_count": 4}

            with mock.patch("smule_auto.smule._recover_session_in_place", side_effect=fake_recover):
                result = _wait_for_save(page, job, logs.append, timeout_sec=5)

            self.assertEqual(result["status"], 200)
            self.assertEqual(result["arr_key"], "arr-1")
            self.assertEqual(len(recovery_calls), 1)
            self.assertTrue((job.work_dir / "save_response.json").exists())
            self.assertFalse((job.work_dir / "save_auth_error.json").exists())
            self.assertTrue(any("logged out or replaced" in line for line in logs))
            self.assertTrue(any("fake recovery completed" in line for line in logs))

    def test_wait_for_save_does_not_retrigger_login_for_stale_redux_state(self) -> None:
        page = FakeSavePage()
        page.wait_actions = ["logout", "logout", "response"]
        page.responses = [FakeSaveResponse(200, {"arr_key": "arr-stale", "webUrl": "/song/z"})]
        logs: list[str] = []
        with tempfile.TemporaryDirectory() as td:
            job = Job(dir=Path(td), data={})
            with mock.patch("smule_auto.smule._recover_session_in_place") as recovery:
                # Recovery injects cookies but does not rewrite the already-rendered
                # Redux login state; the page can still report logged-out until reload.
                result = _wait_for_save(page, job, logs.append, timeout_sec=5)

            recovery.assert_called_once()
            self.assertEqual(result["arr_key"], "arr-stale")

    def test_wait_for_save_recovers_from_rejected_save_and_waits_for_retry(self) -> None:
        page = FakeSavePage()
        page.wait_actions = ["response", "response"]
        page.responses = [
            FakeSaveResponse(401, {"error": "not logged in"}),
            FakeSaveResponse(200, {"arr_key": "arr-2", "webUrl": "/song/y"}),
        ]
        logs: list[str] = []
        with tempfile.TemporaryDirectory() as td:
            job = Job(dir=Path(td), data={})
            with mock.patch("smule_auto.smule._recover_session_in_place") as recovery:
                result = _wait_for_save(page, job, logs.append, timeout_sec=5)

            recovery.assert_called_once()
            self.assertEqual(result["status"], 200)
            self.assertEqual(result["arr_key"], "arr-2")
            auth_error = json.loads((job.work_dir / "save_auth_error.json").read_text(encoding="utf-8"))
            self.assertEqual(auth_error["status"], 401)
            final_save = json.loads((job.work_dir / "save_response.json").read_text(encoding="utf-8"))
            self.assertEqual(final_save["status"], 200)
            self.assertTrue(any("rejected Save with HTTP 401" in line for line in logs))
            self.assertGreaterEqual(page.front_calls, 2)

    def test_wait_for_save_headless_auth_failure_does_not_open_login(self) -> None:
        page = FakeSavePage()
        page.wait_actions = ["response"]
        page.responses = [FakeSaveResponse(401, {"error": "unauthorized"})]
        with tempfile.TemporaryDirectory() as td:
            job = Job(dir=Path(td), data={"smule": {"headless": True}})
            with mock.patch("smule_auto.smule._recover_session_in_place") as recovery:
                with self.assertRaises(SessionLostError) as ctx:
                    _wait_for_save(page, job, noop_log, timeout_sec=5)
            recovery.assert_not_called()
            self.assertIn("not saved to the account", str(ctx.exception))
            saved = json.loads((job.work_dir / "save_response.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], 401)
            self.assertTrue((job.work_dir / "save_auth_error.json").exists())

    def test_recover_session_in_place_imports_cookies_without_closing_upload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            stage_profile = (Path(td) / "profile").resolve()
            stage_profile.mkdir()
            job = Job(dir=Path(td) / "job", data={"smule": {"profile_dir": str(stage_profile)}})
            page = FakeRecoverPage()
            logs: list[str] = []
            seen: dict[str, Any] = {}
            cookies = [
                {
                    "name": "_smule_session",
                    "value": "session-value",
                    "domain": ".smule.com",
                    "path": "/",
                    "expires": 2000000000,
                    "httpOnly": True,
                    "secure": True,
                    "sameSite": "Lax",
                },
                {
                    "name": "_smule_web_session",
                    "value": "web-value",
                    "domain": ".smule.com",
                    "path": "/",
                    "expires": 2000000000,
                    "httpOnly": True,
                    "secure": True,
                    "sameSite": "Lax",
                },
                {
                    "name": "SID",
                    "value": "google",
                    "domain": ".google.com",
                    "path": "/",
                    "expires": 2000000000,
                },
            ]

            def fake_login(job_arg: Any, log_arg: Any, *, timeout_sec: Any = None, profile: Any = None) -> None:
                seen["login_profile"] = Path(profile).resolve()
                seen["login_timeout"] = timeout_sec
                self.assertTrue(seen["login_profile"].is_dir())
                self.assertNotEqual(seen["login_profile"], stage_profile)

            def fake_read(profile_arg: Path, *, channel: str = "chrome", sandbox: Any = None) -> list[dict[str, Any]]:
                seen["read_profile"] = Path(profile_arg).resolve()
                seen["read_channel"] = channel
                return cookies

            with (
                mock.patch("smule_auto.smule.login_with_normal_chrome", side_effect=fake_login),
                mock.patch("smule_auto.smule._read_profile_cookies", side_effect=fake_read),
            ):
                result = _recover_session_in_place(page, job, logs.append, login_timeout_sec=42)

            self.assertEqual(seen["login_profile"], seen["read_profile"])
            self.assertEqual(seen["login_timeout"], 42)
            self.assertFalse(seen["login_profile"].exists())
            self.assertEqual(
                [c["name"] for c in page.context.added],
                ["_smule_session", "_smule_web_session"],
            )
            self.assertEqual(result["cookie_count"], 2)
            self.assertEqual(result["auth_cookie_names"], ["_smule_session", "_smule_web_session"])
            self.assertTrue(any("SMULE SESSION LOST" in line for line in logs))
            self.assertTrue(any("Staged upload preserved" in line for line in logs))

    def test_recover_session_in_place_rejects_login_without_smule_cookies(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            job = Job(dir=Path(td) / "job", data={})
            page = FakeRecoverPage()
            with (
                mock.patch("smule_auto.smule.login_with_normal_chrome"),
                mock.patch(
                    "smule_auto.smule._read_profile_cookies",
                    return_value=[
                        {
                            "name": "SID",
                            "value": "google",
                            "domain": ".google.com",
                            "path": "/",
                        }
                    ],
                ),
            ):
                with self.assertRaises(SessionLostError) as ctx:
                    _recover_session_in_place(page, job, noop_log, login_timeout_sec=10)
            self.assertIn("without saving a Smule login session", str(ctx.exception))
            self.assertEqual(page.context.added, [])


if __name__ == "__main__":
    unittest.main()
