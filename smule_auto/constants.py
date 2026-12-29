"""Shared constants and defaults."""

from __future__ import annotations

APP_NAME = "smule-auto"
SMULE_BASE = "https://www.smule.com"

UPLOAD_URL = f"{SMULE_BASE}/s/upload"
DETAILS_PATH = "/s/upload/arrangement"
LYRICS_PATH = "/s/upload/arrangement/lyrics/add"
TIMING_PATH = "/s/upload/arrangement/lyrics/sync"
STRUCTURE_PATH = "/s/upload/arrangement/lyrics/clip"
EDIT_URL_TEMPLATE = SMULE_BASE + "/en/s/upload/arr/{arr_key}/arrangement/edit"
GENRE_AUTOCOMPLETE_URL = SMULE_BASE + "/api/upload/autocomplete/genre?term={term}&appFamily=SING"
SAVE_PATH = "/s/upload/arr/save"

# Mirrors the constants in Smule's upload bundle.
MAX_LYRIC_LINE = 40
MIN_SEGMENT_DURATION = 1.0
MAX_TITLE_LENGTH = 45
MAX_ARTIST_LENGTH = 70
MAX_TAG_LENGTH = 25
MAX_TAG_CSV_LENGTH = 255
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
DEFAULT_GROUP_PARTS_LENGTH = 4
# Smule's placeholder timestamp label for inserted rows (ADD_LINE and blank
# section-gap rows before timing is assigned).
NULL_HUMAN_TS = "--:--"

SEGMENT_TYPES = [
    "Intro",
    "Verse",
    "PreChorus",
    "Chorus",
    "Bridge",
    "Outro",
    "Miscellaneous",
    "None",
]

SEGMENT_TYPE_ALIASES = {
    "intro": "Intro",
    "verse": "Verse",
    "prechorus": "PreChorus",
    "pre-chorus": "PreChorus",
    "pre chorus": "PreChorus",
    "pre_chorus": "PreChorus",
    "chorus": "Chorus",
    "bridge": "Bridge",
    "outro": "Outro",
    "misc": "Miscellaneous",
    "miscellaneous": "Miscellaneous",
    "interlude": "Miscellaneous",
    "hook": "Miscellaneous",
    "break": "Miscellaneous",
    "post-chorus": "Chorus",
    "postchorus": "Chorus",
    "none": "None",
}

LANGUAGE_NAMES = {
    "ms": "Bahasa Melayu",
    "id": "Bahasa Indonesia",
    "en": "English",
    "auto": "Auto-detect",
}

DEFAULT_OPTIONS = {
    "model": "medium",
    "device": "cpu",
    "compute_type": "int8",
    "model_dir": None,
    "prompt": None,
    "max_line_chars": MAX_LYRIC_LINE,
    "p_min": 0.35,
    "match_threshold": 0.66,
    "min_gap": 0.5,
    "conf_min": 0.75,
    "min_hits": 2,
    "auto_split": True,
    "upload_bitrate_kbps": 160,
    "max_upload_mb": 5.0,
    "max_audio_duration_sec": 600.0,
    "intro_min_start": 6.0,
    "group_size": 4,
}

DEFAULT_SMULE = {
    "profile_dir": None,
    "channel": "chrome",
    "headless": False,
    "login_timeout_sec": 600,
    "save_timeout_sec": 900,
    "language": None,
    "chromium_sandbox": None,
}
