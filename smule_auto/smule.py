"""Smule browser staging and verification.

The staging flow deliberately stops before Save. It fills the Smule upload
screens by dispatching the same Redux actions the UI dispatches, then waits for
a human to review in the browser and click Save. It captures the save response
and can verify the saved arrangement on the edit page.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .audio import cover_data_url
from .config import Job
from .constants import (
    DETAILS_PATH,
    EDIT_URL_TEMPLATE,
    GENRE_AUTOCOMPLETE_URL,
    LYRICS_PATH,
    MAX_ARTIST_LENGTH,
    MAX_LYRIC_LINE,
    MAX_TAG_CSV_LENGTH,
    MAX_TAG_LENGTH,
    MAX_TITLE_LENGTH,
    NULL_HUMAN_TS,
    SAVE_PATH,
    SMULE_BASE,
    STRUCTURE_PATH,
    TIMING_PATH,
    UPLOAD_URL,
)
from .text import line_fits_smule
from .util import (
    SmuleAutoError,
    default_profile_dir,
    ensure_dir,
    fmt_time,
    human_ts,
    info,
    now_iso,
    print_rows,
    read_json,
    read_lines,
    smule_len,
    warn,
    write_json,
    write_text,
)

# ---------------------------------------------------------------------------
# In-page helpers
# ---------------------------------------------------------------------------

HELPERS_JS = r"""
(() => {
  function isStore(o) {
    return !!o && typeof o.getState === 'function' && typeof o.dispatch === 'function' && typeof o.subscribe === 'function';
  }
  function findStore() {
    const seen = new Set();
    function walk(f, depth) {
      if (!f || seen.has(f) || depth > 500) return null;
      seen.add(f);
      const cands = [
        f.stateNode,
        f.memoizedProps,
        f.memoizedProps && f.memoizedProps.store,
        f.memoizedProps && f.memoizedProps.value,
        f.memoizedProps && f.memoizedProps.value && f.memoizedProps.value.store,
      ];
      for (const c of cands) {
        if (!c) continue;
        if (isStore(c)) return c;
        if (isStore(c.store)) return c.store;
        if (c._store && isStore(c._store)) return c._store;
      }
      const r = walk(f.child, depth + 1);
      if (r) return r;
      return walk(f.sibling, depth + 1);
    }
    const roots = [];
    const all = document.querySelectorAll('*');
    for (const el of all) {
      if (el._reactRootContainer) roots.push(el._reactRootContainer._internalRoot || el._reactRootContainer);
      for (const k of Object.keys(el)) {
        if (k.startsWith('__reactContainer$')) roots.push(el[k]);
      }
      if (roots.length) break;
    }
    if (!roots.length) {
      for (const el of all) {
        for (const k of Object.keys(el)) {
          if (k.startsWith('__reactFiber$')) { roots.push(el[k]); break; }
        }
        if (roots.length) break;
      }
    }
    for (const root of roots) {
      const r = walk(root.current || root, 0);
      if (r) return r;
    }
    return null;
  }
  const auto = {
    store: null,
    getStore() {
      if (this.store && isStore(this.store)) {
        try { this.store.getState(); return this.store; } catch (e) {}
      }
      this.store = findStore();
      return this.store;
    },
    getState() {
      const s = this.getStore();
      if (!s) throw new Error('Redux store not found');
      return s.getState();
    },
    uploadState() {
      const root = this.getState() || {};
      const nested = root.UPLOAD_SONG_PAGE;
      const sliceKeys = ['main', 'song', 'upload', 'lyrics', 'structure', 'edit'];
      function hasUploadSlices(obj) {
        return !!obj && typeof obj === 'object' && sliceKeys.some(function (k) { return obj[k] !== undefined; });
      }
      if (hasUploadSlices(nested)) return nested;
      if (hasUploadSlices(root)) return root;
      return nested && typeof nested === 'object' ? nested : root;
    },
    dispatch(action) {
      const s = this.getStore();
      if (!s) throw new Error('Redux store not found');
      return s.dispatch(action);
    },
    navigate(pathname) {
      this.dispatch({ type: 'ROUTER_PUSH', payload: { pathname: pathname, options: {} } });
      return pathname;
    },
    changeStep(step) {
      this.dispatch({ type: 'UPLOAD_SONG/UPLOAD/CHANGE_STEP', payload: { step: step } });
      return step;
    },
    snapshot() {
      const st = this.uploadState();
      const song = st.song || {};
      const arr = song.arrangement || {};
      const lyrics = st.lyrics || {};
      const upload = st.upload || {};
      const structure = st.structure || {};
      const text = lyrics.text || '';
      return {
        path: window.location.pathname,
        stateKeys: Object.keys(st),
        upload: {
          currentStep: upload.currentStep || null,
          isAudioUploaded: !!upload.isAudioUploaded,
          isAudioUploading: !!upload.isAudioUploading,
          audioUploadError: upload.audioUploadError || null,
          coverUploadError: upload.coverUploadError || null,
          invalidTitle: upload.invalidTitle || null,
          invalidArtist: upload.invalidArtist || null,
          invalidCover: upload.invalidCover || null,
          invalidGenres: upload.invalidGenres || null,
          invalidTags: upload.invalidTags || null,
          validationError: upload.validationError || null,
        },
        song: {
          duration: song.duration,
          arrKey: song.arrKey || null,
          uploadId: song.uploadId || null,
          webUrl: song.webUrl || null,
          hasAudioData: !!arr.audioData,
          audioData: arr.audioData || null,
          title: arr.title || null,
          artist: arr.artist || null,
          languageId: arr.language ? arr.language.id : null,
          languageName: arr.language ? (arr.language.enName || arr.language.nativeName) : null,
          coverUrl: arr.coverUrl && arr.coverUrl.url ? String(arr.coverUrl.url).slice(0, 100) : null,
          genres: (arr.genres || []).map(function (g) { return g && (g.label || g.name || g.text) || g; }),
          tags: (arr.tags || []).map(function (t) { return t && (t.text || t.id) || t; }),
          segmentsCount: (arr.segments || []).length,
        },
        lyrics: {
          textLen: text.length,
          textLines: text.split('\n').length,
          timestamps: (lyrics.timestamps || []).length,
          segProcessVer: lyrics.segProcessVer || null,
        },
        structure: {
          segments: structure.segments || [],
          segmentStatusMap: structure.segmentStatusMap || {},
          haveGeneratedSegments: !!structure.haveGeneratedSegments,
          shouldResyncSegments: !!structure.shouldResyncSegments,
          generatingSegmentsModal: !!structure.generatingSegmentsModal,
        },
        main: {
          languageListCount: ((st.main && st.main.languageList) || []).length,
          isConfigLoaded: !!(st.main && st.main.isConfigLoaded),
        },
      };
    },
    buttons() {
      const els = Array.from(document.querySelectorAll('button, a[role="button"], [role="button"], input[type="submit"], input[type="button"]'));
      return els.map(function (el, i) {
        const text = String(el.innerText || el.value || '').trim();
        const r = el.getBoundingClientRect();
        const style = window.getComputedStyle(el);
        return {
          i: i,
          tag: el.tagName,
          text: text.slice(0, 80),
          disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
          visible: r.width > 0 && r.height > 0 && style.visibility !== 'hidden' && style.display !== 'none',
        };
      }).filter(function (x) { return x.text; });
    },
  };
  window.__smuleAuto = auto;
  return true;
})()
"""

SESSION_INFO_JS = r"""
() => {
  const info = {
    ok: true,
    url: location.href,
    path: location.pathname,
    title: document.title,
    loginRoute: /(?:^|\/)(?:login|signin)(?:\/|$)/i.test(location.pathname),
    storeFound: false,
    loginState: null,
    handle: null,
    accountId: null,
    uploadStateFound: false,
    hasSongResourceUrl: false,
  };
  try {
    const a = window.__smuleAuto;
    if (a) {
      try {
        const root = a.getState();
        if (root) {
          info.storeFound = true;
          const login = root.login || null;
          const ls = login && login.loginState;
          if (ls && typeof ls.isLoggedIn === 'boolean') info.loginState = ls.isLoggedIn;
          if (ls) {
            info.handle = ls.handle || null;
            info.accountId = ls.accountId != null ? String(ls.accountId) : null;
          }
          try {
            const st = a.uploadState ? a.uploadState() : root;
            info.uploadStateFound = !!(st && (st.upload || st.main || st.song));
          } catch (e) {}
        }
      } catch (e) {}
    }
    const ds = window.DataStore;
    const sc = ds && ds.Pages && ds.Pages.Upload && ds.Pages.Upload.songConfig;
    if (sc && sc.main && sc.main.songResourceUrl) info.hasSongResourceUrl = true;
  } catch (e) {}
  return info;
}
"""

DETAILS_JS = r"""
(payload) => {
  const a = window.__smuleAuto;
  const st = a.uploadState();
  const langs = (st.main && st.main.languageList) || [];
  const norm = (x) => String(x == null ? '' : x).trim().toLowerCase();
  const want = norm(payload.language);
  const wantBase = want.replace(/_/g, '-').split('-')[0];
  const wantName = norm(payload.languageName || '');
  const match = langs.find(function (l) { return norm(l.id) === want; }) ||
    langs.find(function (l) { return wantBase && norm(l.id) === wantBase; }) ||
    (wantName ? langs.find(function (l) { return norm(l.enName) === wantName || norm(l.nativeName) === wantName; }) : null) ||
    langs.find(function (l) { return norm(l.enName) === want || norm(l.nativeName) === want || norm(l.enName) === wantBase || norm(l.nativeName) === wantBase; }) ||
    langs.find(function (l) { return want && (norm(l.enName).includes(want) || norm(l.nativeName).includes(want)); });
  if (!match) {
    return {
      ok: false,
      error: 'language_not_found',
      wanted: payload.language,
      languageName: payload.languageName || '',
      available: langs.map(function (l) { return { id: l.id, enName: l.enName, nativeName: l.nativeName }; }),
    };
  }
  const d = a.dispatch.bind(a);
  d({ type: 'UPLOAD_SONG/SONG/SET_TITLE', payload: { title: payload.title } });
  d({ type: 'UPLOAD_SONG/SONG/SET_ARTIST', payload: { artist: payload.artist } });
  d({ type: 'UPLOAD_SONG/SONG/SET_COVERART_URL', payload: { coverArtUrl: payload.coverDataUrl } });
  d({ type: 'UPLOAD_SONG/SONG/SET_LANGUAGE', payload: { language: match } });
  d({ type: 'UPLOAD_SONG/SONG/SET_GENRES', payload: { genres: payload.genres } });
  d({ type: 'UPLOAD_SONG/SONG/SET_TAGS', payload: { tags: payload.tags } });
  const cur = a.uploadState();
  const curDur = cur.song && cur.song.duration;
  if (!(typeof curDur === 'number' && isFinite(curDur) && curDur > 0)) {
    d({ type: 'UPLOAD_SONG/SONG/SET_DURATION', payload: { duration: payload.duration } });
  }
  return {
    ok: true,
    language: { id: match.id, enName: match.enName, nativeName: match.nativeName },
    snapshot: a.snapshot(),
  };
}
"""

LYRICS_JS = r"""
(payload) => {
  const a = window.__smuleAuto;
  const d = a.dispatch.bind(a);
  d({ type: 'UPLOAD_SONG/LYRICS/SET_TEXT', payload: { text: payload.text } });
  d({
    type: 'UPLOAD_SONG/LYRICS/SET_TIMESTAMPS_PARTS',
    payload: {
      timestamps: payload.timestamps,
      duetParts: payload.duetParts,
      groupParts: payload.groupParts,
    },
  });
  d({ type: 'UPLOAD_SONG/LYRICS/SET_GROUP_PART_NAMES', payload: { groupPartNames: payload.groupPartNames } });
  return { ok: true, snapshot: a.snapshot() };
}
"""

STRUCTURE_JS = r"""
(payload) => {
  const a = window.__smuleAuto;
  const d = a.dispatch.bind(a);
  // Clear any pending resync flag first. initializeStructure() regenerates
  // segments when shouldResyncSegments is true, so it must be false before we
  // pre-seed custom segments and let the Structure page mount.
  d({
    type: 'UPLOAD_SONG/STRUCTURE/SET_SHOULD_RESYNC_SEGMENTS',
    payload: { shouldResyncSegments: false },
  });
  d({ type: 'UPLOAD_SONG/STRUCTURE/SET_SEGMENTS', payload: { segments: payload.segments } });
  d({
    type: 'UPLOAD_SONG/STRUCTURE/CREATE_SEGMENT_STATUS_MAP',
    payload: { segments: payload.segments, segmentStatus: 'Selected' },
  });
  d({ type: 'UPLOAD_SONG/SONG/SET_SEGMENTS', payload: { segments: payload.segments } });
  return { ok: true, snapshot: a.snapshot() };
}
"""

VERIFY_JS = r"""
() => {
  try {
    const ds = window.DataStore;
    const sc = ds && ds.Pages && ds.Pages.Upload && ds.Pages.Upload.songConfig;
    const song = sc && sc.song;
    const arr = song && song.arrangement;
    if (!arr) {
      return {
        ok: false,
        url: location.href,
        hasDataStore: !!ds,
        pages: ds && ds.Pages ? Object.keys(ds.Pages) : [],
      };
    }
    const lyrics = arr.lyrics || song.lyrics || {};
    return {
      ok: true,
      url: location.href,
      uploadId: song.uploadId || null,
      webUrl: song.webUrl || null,
      arrangement: {
        title: arr.title || null,
        artist: arr.artist || null,
        language: arr.language || null,
        genres: arr.genres || [],
        tags: arr.tags || [],
        coverUrl: arr.coverUrl || null,
        audioData: arr.audioData || null,
        duration: arr.duration,
        segments: arr.segments || [],
        segProcessVer: arr.segProcessVer || null,
      },
      lyrics: {
        duration: lyrics.duration,
        lines: lyrics.lines || [],
        group_parts_names: lyrics.group_parts_names || [],
      },
    };
  } catch (e) {
    return { ok: false, error: String(e), url: location.href };
  }
}
"""


# ---------------------------------------------------------------------------
# Browser lifecycle
# ---------------------------------------------------------------------------


def _chromium_sandbox_enabled(job: Job, *, platform_name: str | None = None) -> bool:
    """Return whether Chrome's renderer sandbox should be enabled.

    Playwright disables Chromium's sandbox by default and passes
    ``--no-sandbox``. On Windows that shows Chrome's "unsupported command-line
    flag" infobar and can interfere with login pages, so enable the sandbox by
    default there. It can still be overridden explicitly via
    ``smule.chromium_sandbox`` for unusual environments (for example running as
    root in a Linux container).
    """

    value = job.smule_opt("chromium_sandbox", None)
    if value is None:
        return (platform_name or os.name) == "nt"
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


class LoginRequiredError(SmuleAutoError):
    """Raised when the persistent Smule profile has no logged-in session."""


class SessionLostError(SmuleAutoError):
    """Raised when Smule logs out or replaces the session during staging."""


_PROFILE_LOCK_NAMES = ("lockfile", "SingletonLock", "SingletonSocket", "SingletonCookie")


def _profile_dir(job: Job) -> Path:
    profile = Path(str(job.smule_opt("profile_dir") or default_profile_dir())).expanduser().resolve()
    ensure_dir(profile)
    return profile


def _profile_lock_files(profile: Path) -> list[Path]:
    return [profile / name for name in _PROFILE_LOCK_NAMES if (profile / name).exists()]


def _profile_in_use(profile: Path) -> bool:
    return bool(_profile_lock_files(profile))


def _ensure_profile_available(profile: Path) -> None:
    if not _profile_in_use(profile):
        return
    raise SmuleAutoError(
        f"The persistent Smule Chrome profile is already in use: {profile}\n"
        "Close every Chrome window using that profile, then run the command again.\n"
        "Only one Chrome process can use the persistent profile at a time. Do not try "
        "to log in from a different browser or a different Chrome profile while a staged "
        "upload is open: those cookies cannot attach to the staged upload and logging in "
        "elsewhere can replace its session."
    )


def find_normal_chrome() -> str | None:
    """Find a real Google Chrome executable for a non-automated login window."""

    env_path = os.environ.get("SMULE_AUTO_CHROME")
    if env_path and Path(env_path).exists():
        return env_path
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
        Path("/usr/bin/google-chrome-stable"),
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    return None


def _reset_smule_zoom(profile: Path) -> bool:
    """Clear saved smule.com host zoom so staged pages open at 100%.

    A zoomed-out persistent profile makes Smule render tiny and can make longer
    pages fit without a vertical scrollbar. Only Smule's saved zoom entries are
    removed; other sites and all other Chrome preferences are left untouched.
    """
    prefs_path = profile / "Default" / "Preferences"
    if not prefs_path.is_file():
        return False
    try:
        prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(prefs, dict):
        return False
    partition = prefs.get("partition")
    per_host_map = partition.get("per_host_zoom_levels") if isinstance(partition, dict) else None
    hosts = per_host_map.get("x") if isinstance(per_host_map, dict) else None
    if not isinstance(hosts, dict):
        return False
    removed = False
    for host in list(hosts):
        name = str(host).lower()
        if name == "smule.com" or name.endswith(".smule.com"):
            hosts.pop(host, None)
            removed = True
    if not removed:
        return False
    tmp_path = prefs_path.with_name(prefs_path.name + ".smule-auto.tmp")
    try:
        tmp_path.write_text(
            json.dumps(prefs, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(tmp_path, prefs_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        return False
    return True


def login_with_normal_chrome(
    job: Job,
    log=info,
    *,
    timeout_sec: float | None = None,
    profile: Path | None = None,
) -> None:
    """Open Smule in an ordinary Chrome window and wait for the user to close it.

    Google rejects its OAuth flow inside Playwright/automation windows with
    "This browser or app may not be secure". A normal Chrome launch with the
    same persistent ``--user-data-dir`` lets the user sign in with Google,
    Facebook, Apple, or Email; closing that window saves the cookies for the
    Playwright staging run that follows.

    ``profile`` is an optional override used for the temporary in-place
    session recovery profile. Normal logins and the ``login`` command always
    use the job's persistent profile.
    """

    exe = find_normal_chrome()
    if not exe:
        raise SmuleAutoError(
            "A normal Google Chrome window is needed for Smule login, but Chrome was not found. "
            "Install Google Chrome or set SMULE_AUTO_CHROME to chrome.exe, then retry."
        )
    if profile is None:
        profile = _profile_dir(job)
    else:
        profile = Path(profile).expanduser().resolve()
        ensure_dir(profile)
    _ensure_profile_available(profile)
    _reset_smule_zoom(profile)
    timeout = float(
        timeout_sec
        if timeout_sec is not None
        else job.smule_opt("login_timeout_sec", 600)
    )
    args = [
        exe,
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-mode",
        "--new-window",
        UPLOAD_URL,
    ]
    log("=" * 72)
    log("OPENING NORMAL CHROME FOR SMULE LOGIN")
    log("This window is not automated by Playwright, so Google sign-in should work.")
    log("Log in with Google, Facebook, Apple, or Sign in with Email.")
    log("Google 400 at accounts.google.com/gis_transform? Sign in at https://accounts.google.com")
    log("in a new tab of this window first, then retry Smule's Google button, or use email.")
    log("When you are logged in, CLOSE the Chrome window completely to continue.")
    log(f"Profile: {profile}")
    log(f"Waiting up to {int(timeout)} seconds for the normal Chrome window to close...")
    log("=" * 72)
    try:
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except FileNotFoundError as exc:
        raise SmuleAutoError(f"Could not start normal Chrome ({exe}): {exc}") from exc
    except Exception as exc:
        raise SmuleAutoError(f"Could not start normal Chrome ({exe}): {exc}") from exc

    deadline = time.time() + timeout
    while proc.poll() is None:
        if time.time() >= deadline:
            raise SmuleAutoError(
                f"Timed out after {int(timeout)}s waiting for the normal Chrome login window to close. "
                "Finish logging in, close that Chrome window, then run stage again "
                "(or run: smule-auto login --job <job>)."
            )
        time.sleep(0.5)
    release_deadline = time.time() + 15.0
    while _profile_in_use(profile) and time.time() < release_deadline:
        time.sleep(0.25)
    if _profile_in_use(profile):
        raise SmuleAutoError(
            f"Chrome closed, but profile {profile} is still locked by another Chrome process. "
            "Close every Chrome window using this profile, then retry."
        )
    log("Normal Chrome login window closed. Reusing the saved profile with Playwright...")


@contextmanager
def browser_context(job: Job, *, headless: bool | None = None) -> Iterator[Any]:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        raise SmuleAutoError(
            "Playwright is not installed. Install dependencies with: pip install -r requirements.txt"
        ) from exc

    profile = _profile_dir(job)
    _ensure_profile_available(profile)
    _reset_smule_zoom(profile)
    channel = str(job.smule_opt("channel", "chrome") or "chrome")
    headless_value = bool(job.smule_opt("headless", False) if headless is None else headless)

    p = sync_playwright().start()
    ctx = None
    try:
        try:
            ctx = p.chromium.launch_persistent_context(
                str(profile),
                channel=channel,
                headless=headless_value,
                viewport={"width": 1440, "height": 1000},
                chromium_sandbox=_chromium_sandbox_enabled(job),
            )
        except Exception as exc:
            message = str(exc)
            if channel and ("Executable doesn't exist" in message or "chrome" in message.lower()):
                raise SmuleAutoError(
                    f"Could not launch Chrome (channel={channel!r}) with profile {profile}: {exc}\n"
                    "Install Google Chrome or run: playwright install chromium, then set smule.channel to 'chromium' in job.json."
                ) from exc
            raise SmuleAutoError(f"Could not launch browser with profile {profile}: {exc}") from exc
        ctx.set_default_timeout(30000)
        ctx.set_default_navigation_timeout(60000)
        yield ctx
    finally:
        if ctx is not None:
            try:
                ctx.close()
            except Exception:
                pass
        try:
            p.stop()
        except Exception:
            pass


def _new_page(ctx: Any) -> Any:
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    try:
        page.bring_to_front()
    except Exception:
        pass
    return page


def _install_helpers(page: Any) -> bool:
    try:
        page.evaluate(HELPERS_JS)
        return True
    except Exception:
        return False


def _wait_for_store(page: Any, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            ok = page.evaluate(
                "() => { try { return !!(window.__smuleAuto && window.__smuleAuto.getStore()); } catch (e) { return false; } }"
            )
            if ok:
                return
        except Exception:
            pass
        _install_helpers(page)
        try:
            page.wait_for_timeout(700)
        except Exception as exc:
            raise SmuleAutoError(f"Browser page closed while waiting for Smule app state: {exc}") from exc
    raise SmuleAutoError(
        "Could not find Smule's Redux store. The upload page may still be loading, or Smule changed its UI. "
        "Wait for the page to finish loading and try again."
    )


def _snapshot(page: Any) -> dict[str, Any]:
    try:
        return page.evaluate("() => window.__smuleAuto.snapshot()")
    except Exception:
        _install_helpers(page)
        return page.evaluate("() => window.__smuleAuto.snapshot()")


def _session_info(page: Any) -> dict[str, Any]:
    """Return a normalized snapshot of Smule's logged-in state.

    ``ok`` is false when the page is not a Smule app page or has not rendered
    its Redux store yet; callers distinguish that "unknown" state from an
    explicit logout instead of treating a transient navigation as a logout.
    """

    try:
        raw = page.evaluate(SESSION_INFO_JS)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if not isinstance(raw, dict):
        return {"ok": False, "error": "session info was not a JSON object"}
    info = dict(raw)
    info["ok"] = True
    return info


def _session_health(info: dict[str, Any] | Any) -> bool | None:
    """Classify a session snapshot as logged in, logged out, or unknown."""

    if not isinstance(info, dict) or not info.get("ok"):
        return None
    if info.get("loginRoute"):
        return False
    state = info.get("loginState")
    if state is True:
        return True
    if state is False:
        return False
    if info.get("hasSongResourceUrl") or info.get("uploadStateFound"):
        return True
    return None


def _session_label(info: dict[str, Any]) -> str:
    handle = str(info.get("handle") or "").strip()
    account_id = str(info.get("accountId") or "").strip()
    if handle and account_id:
        return f"@{handle.lstrip('@')} (account {account_id})"
    if handle:
        return f"@{handle.lstrip('@')}"
    if account_id:
        return f"account {account_id}"
    return "unknown Smule account"


def _is_logged_in(page: Any) -> bool:
    return _session_health(_session_info(page)) is True


def _require_session_active(
    page: Any,
    log=info,
    *,
    when: str = "staging",
    exc_type: type[SmuleAutoError] = SessionLostError,
) -> dict[str, Any]:
    """Fail if the page explicitly says the Smule session is logged out.

    Unknown states (for example a page that is still mounting) are returned to
    the caller unchanged. Exact login-route checks and the Redux
    ``loginState.isLoggedIn`` flag are treated as authoritative.
    """

    info = _session_info(page)
    if _session_health(info) is False:
        label = info.get("path") or info.get("url") or "Smule login"
        raise exc_type(
            f"Smule session is logged out {when} (current page: {label}). "
            "The upload is tied to this browser profile's session; use the "
            "normal Chrome login flow opened by this tool instead of another browser."
        )
    return info


_LOCALE_PREFIX_RE = re.compile(r"^/[a-z]{2}(?:[-_][a-z]{2})?(?=/)")


def _normalized_path(path: str) -> str:
    """Return a route without Smule's optional locale prefix (for example /en)."""
    pathname = str(path or "").split("?", 1)[0].split("#", 1)[0].strip()
    pathname = "/" + pathname.strip("/") if pathname.strip("/") else "/"
    pathname = _LOCALE_PREFIX_RE.sub("", pathname, count=1)
    return pathname.rstrip("/") or "/"


def _path_matches(path: str, expected: str) -> bool:
    return _normalized_path(path) == _normalized_path(expected)


def _wait_for_path(page: Any, path: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    current = ""
    while time.time() < deadline:
        try:
            current = str(page.evaluate("() => window.location.pathname"))
        except Exception:
            current = ""
        if _path_matches(current, path):
            return
        try:
            page.wait_for_timeout(400)
        except Exception as exc:
            raise SmuleAutoError(f"Browser page closed while waiting for {path}: {exc}") from exc
    raise SmuleAutoError(f"Expected Smule route {path}, but browser is at {current!r} ({page.url})")


def ensure_upload_page(
    page: Any,
    job: Job,
    log=info,
    *,
    login_timeout_sec: float | None = None,
    headless: bool | None = None,
) -> None:
    log(f"Opening {UPLOAD_URL} ...")
    try:
        page.goto(UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
    except Exception as exc:
        raise SmuleAutoError(f"Could not open Smule upload page: {exc}") from exc
    page.wait_for_timeout(2500)
    _install_helpers(page)
    _wait_for_store(page, timeout=30.0)

    session = _session_info(page)
    if _session_health(session) is not True:
        effective_headless = bool(job.smule_opt("headless", False) if headless is None else headless)
        if effective_headless:
            raise SmuleAutoError(
                "Smule session is not logged in, and the browser is headless. "
                "Run once with a headed browser (omit --headless and keep smule.headless=false), "
                "or run 'smule-auto login --job <job>' to log in with normal Chrome, then retry."
            )
        raise LoginRequiredError(
            "Smule session is not logged in. Opening a normal Chrome window for manual login "
            "so Google/social sign-in works."
        )

    try:
        page.wait_for_selector("input[type=file]", state="attached", timeout=60000)
    except Exception as exc:
        raise SmuleAutoError(
            "Upload page loaded, but no file input appeared. Smule may have changed its upload page."
        ) from exc
    log("Upload page ready (logged in).")
    if session.get("handle") or session.get("accountId"):
        log(f"Signed in to Smule as {_session_label(session)}.")


def _choose_audio_input(page: Any) -> int:
    infos = page.evaluate(
        """() => Array.from(document.querySelectorAll('input[type=file]')).map(function (el, i) {
          return { i: i, accept: el.accept || '', disabled: !!el.disabled, multiple: !!el.multiple };
        })"""
    )
    if not infos:
        raise SmuleAutoError("No input[type=file] found on the Smule upload page.")
    for info_item in infos:
        accept = str(info_item.get("accept") or "").lower()
        if "image" in accept:
            continue
        if any(token in accept for token in ("audio", "mp3", "m4a", "mpeg")) or accept.strip() == "":
            if not info_item.get("disabled"):
                return int(info_item["i"])
    for info_item in infos:
        accept = str(info_item.get("accept") or "").lower()
        if "image" not in accept and not info_item.get("disabled"):
            return int(info_item["i"])
    return int(infos[0]["i"])


def upload_audio(page: Any, upload_path: Path, log=info) -> None:
    if not upload_path.exists():
        raise SmuleAutoError(f"Prepared upload audio not found: {upload_path}")
    idx = _choose_audio_input(page)
    log(f"Uploading instrumental only: {upload_path.name} ({upload_path.stat().st_size / 1048576:.2f} MiB)")
    try:
        page.locator("input[type=file]").nth(idx).set_input_files(str(upload_path))
    except Exception as exc:
        raise SmuleAutoError(f"Could not set the upload file input: {exc}") from exc

    deadline = time.time() + 240.0
    fallback_clicked = False
    started = time.time()
    snap: dict[str, Any] = {}
    while time.time() < deadline:
        try:
            snap = _snapshot(page)
        except Exception as exc:
            raise SmuleAutoError(f"Browser closed while uploading audio: {exc}") from exc
        err = (snap.get("upload") or {}).get("audioUploadError")
        if err:
            raise SmuleAutoError(f"Smule reported an audio upload error: {err}")
        snap_path = str(snap.get("path") or "")
        upload_state = snap.get("upload") or {}
        current_step = str(upload_state.get("currentStep") or "")
        if _path_matches(snap_path, DETAILS_PATH) or current_step == "DETAILS":
            log("Audio upload completed; Smule advanced to the Details screen.")
            break
        if upload_state.get("isAudioUploaded"):
            break
        if (snap.get("song") or {}).get("hasAudioData"):
            break
        if not fallback_clicked and time.time() - started > 20:
            # Some versions of the upload page require pressing Next after a
            # file is selected. Only click a clearly non-Save navigation button.
            try:
                clicked = page.evaluate(
                    """() => {
                      const buttons = Array.from(document.querySelectorAll('button, [role="button"], input[type="submit"]'));
                      for (const b of buttons) {
                        const text = String(b.innerText || b.value || '').trim().toLowerCase();
                        const r = b.getBoundingClientRect();
                        const visible = r.width > 0 && r.height > 0;
                        if (visible && !b.disabled && ['next', 'continue', 'upload'].includes(text)) {
                          b.click();
                          return text;
                        }
                      }
                      return null;
                    }"""
                )
                if clicked:
                    log(f"Clicked upload page button: {clicked}")
            except Exception:
                pass
            fallback_clicked = True
        try:
            page.wait_for_timeout(2000)
        except Exception as exc:
            raise SmuleAutoError(f"Browser closed while uploading audio: {exc}") from exc
    else:
        body_preview = ""
        try:
            body_preview = str(page.locator("body").inner_text(timeout=2000))[:600]
        except Exception:
            pass
        raise SmuleAutoError(
            "Timed out waiting for Smule to finish uploading the audio. "
            f"Page: {page.url}\nVisible text: {body_preview!r}\n"
            "Check the browser for an upload error or Smule's file limits."
        )

    log("Audio uploaded; waiting for details screen...")
    try:
        page.wait_for_timeout(800)
        current_path = str(page.evaluate("() => window.location.pathname"))
        if not _path_matches(current_path, DETAILS_PATH):
            page.evaluate(
                "(p) => { window.__smuleAuto.navigate(p); window.__smuleAuto.changeStep('DETAILS'); }",
                DETAILS_PATH,
            )
        _wait_for_path(page, DETAILS_PATH, timeout=30.0)
        page.wait_for_timeout(800)
        snap = _snapshot(page)
        audio_data = (snap.get("song") or {}).get("audioData") or {}
        log(f"Details screen ready (duration={snap.get('song', {}).get('duration')}, audioData={audio_data if isinstance(audio_data, dict) else bool(audio_data)}).")
    except SmuleAutoError:
        raise
    except Exception as exc:
        raise SmuleAutoError(f"Could not reach the details screen after upload: {exc}") from exc


def _navigate_step(page: Any, path: str, step: str, log=info) -> None:
    for attempt in range(2):
        try:
            page.evaluate(
                """({ path, step }) => {
                  const a = window.__smuleAuto;
                  a.navigate(path);
                  a.changeStep(step);
                }""",
                {"path": path, "step": step},
            )
        except Exception as exc:
            raise SmuleAutoError(f"Could not navigate to {path}: {exc}") from exc
        try:
            _wait_for_path(page, path, timeout=20.0)
            page.wait_for_timeout(700)
            snap = _snapshot(page)
            if (snap.get("upload") or {}).get("currentStep") == step or attempt == 1:
                return
        except SmuleAutoError:
            if attempt == 1:
                raise
            page.wait_for_timeout(800)
    _wait_for_path(page, path, timeout=5.0)


def apply_details(page: Any, payload: dict[str, Any], log=info) -> None:
    # Wait for languageList to be populated by the app's config fetch.
    deadline = time.time() + 30.0
    while time.time() < deadline:
        try:
            snap = _snapshot(page)
            if int((snap.get("main") or {}).get("languageListCount") or 0) > 0:
                break
        except Exception:
            pass
        try:
            page.wait_for_timeout(700)
        except Exception as exc:
            raise SmuleAutoError(f"Browser closed while loading song details: {exc}") from exc
    try:
        result = page.evaluate(DETAILS_JS, payload)
    except Exception as exc:
        raise SmuleAutoError(f"Could not fill Smule details: {exc}") from exc
    if not result.get("ok"):
        if result.get("error") == "language_not_found":
            avail = result.get("available") or []
            ids = ", ".join(str(x.get("id")) for x in avail[:40])
            names = "; ".join(
                f"{x.get('id')}={x.get('enName') or x.get('nativeName')}" for x in avail[:20]
            )
            raise SmuleAutoError(
                f"Smule language {payload.get('language')!r} ({payload.get('languageName')!r}) was not found in "
                f"the upload language list.\nAvailable ids: {ids}\nExamples: {names}\n"
                "Set smule.language in job.json to a Smule language id or name from the list."
            )
        raise SmuleAutoError(f"Could not fill Smule details: {result}")
    page.wait_for_timeout(500)
    snap = _snapshot(page)
    song = snap.get("song") or {}
    log(
        f"Details filled: title={song.get('title')!r}, artist={song.get('artist')!r}, "
        f"language={song.get('languageId')!r}, genres={song.get('genres')}, tags={song.get('tags')}"
    )


def inject_lyrics(page: Any, payload: dict[str, Any], log=info) -> None:
    _navigate_step(page, LYRICS_PATH, "LYRICS", log)
    try:
        result = page.evaluate(LYRICS_JS, payload)
    except Exception as exc:
        raise SmuleAutoError(f"Could not fill Smule lyrics: {exc}") from exc
    page.wait_for_timeout(700)
    snap = _snapshot(page)
    lyric_state = snap.get("lyrics") or {}
    expected = len(payload["timestamps"])
    if int(lyric_state.get("timestamps") or 0) != expected or int(lyric_state.get("textLines") or 0) != expected:
        raise SmuleAutoError(
            "Smule lyric state did not accept the injected text/timestamps "
            f"(text lines={lyric_state.get('textLines')}, timestamps={lyric_state.get('timestamps')}, expected={expected})."
        )
    text_lines = str(payload.get("text") or "").split("\n")
    gap_count = sum(1 for line in text_lines if not line)
    if gap_count:
        real_count = expected - gap_count
        log(
            f"Lyrics filled: {expected} rows ({real_count} lyrics + {gap_count} section gaps) "
            "with timestamps, duet/group parts initialized."
        )
    else:
        log(f"Lyrics filled: {expected} lines with timestamps, duet/group parts initialized.")
    _navigate_step(page, TIMING_PATH, "TIMING", log)
    log("Timing screen ready.")


def _segments_match(snapshot_segments: list[dict[str, Any]], expected: list[dict[str, Any]]) -> bool:
    if len(snapshot_segments) != len(expected):
        return False
    for got, want in zip(snapshot_segments, expected):
        try:
            if int(got.get("id")) != int(want["id"]):
                return False
            if str(got.get("type")) != str(want["type"]):
                return False
            if abs(float(got.get("start")) - float(want["start"])) > 0.02:
                return False
            if abs(float(got.get("end")) - float(want["end"])) > 0.02:
                return False
        except Exception:
            return False
    return True


def inject_structure(page: Any, segments: list[dict[str, Any]], log=info) -> None:
    def _structure_ok(snap: dict[str, Any]) -> bool:
        structure = snap.get("structure") or {}
        got_segments = structure.get("segments") or []
        status_map = structure.get("segmentStatusMap") or {}
        return bool(
            not structure.get("shouldResyncSegments")
            and not structure.get("generatingSegmentsModal")
            and _segments_match(got_segments, segments)
            and all(
                status_map.get(str(seg["id"]), status_map.get(seg["id"])) == "Selected"
                for seg in segments
            )
        )

    # Pre-seed the structure state while still on the timing page. When the
    # Structure page mounts, initializeStructure() sees non-empty segments and
    # skips its asynchronous generateSegments() call, so our custom segments
    # are not overwritten later by an in-flight API response.
    try:
        page.evaluate(STRUCTURE_JS, {"segments": segments})
    except Exception as exc:
        raise SmuleAutoError(f"Could not pre-seed Smule structure: {exc}") from exc
    pre_snap = _snapshot(page)
    if not _structure_ok(pre_snap):
        pre_structure = pre_snap.get("structure") or {}
        raise SmuleAutoError(
            "Smule did not retain the pre-seeded structure segments before navigation.\n"
            f"Expected {len(segments)} segments; got {len((pre_structure.get('segments') or []))}; "
            f"statuses={pre_structure.get('segmentStatusMap')}; "
            f"shouldResync={pre_structure.get('shouldResyncSegments')}."
        )

    _navigate_step(page, STRUCTURE_PATH, "STRUCTURE", log)

    # Wait for the Structure page mount to settle. With pre-seeded segments
    # initializeStructure() should only dispatch structureInitialized(), but
    # tolerate a slow mount or an unexpected generation attempt.
    deadline = time.time() + 20.0
    last_snap: dict[str, Any] = {}
    applied_after_mount = False
    while time.time() < deadline:
        try:
            last_snap = _snapshot(page)
        except Exception:
            last_snap = {}
        structure = last_snap.get("structure") or {}
        generating = bool(structure.get("generatingSegmentsModal"))
        if _structure_ok(last_snap):
            # Give React one extra beat to process any queued initializeStructure.
            page.wait_for_timeout(700)
            last_snap = _snapshot(page)
            if _structure_ok(last_snap):
                break
        if not generating and not applied_after_mount:
            # The mount reset or changed our segments without a pending
            # generation request. Apply them once more after mount.
            log("Structure state changed during page mount; re-applying custom segments...")
            try:
                page.evaluate(STRUCTURE_JS, {"segments": segments})
            except Exception as exc:
                raise SmuleAutoError(f"Could not fill Smule structure: {exc}") from exc
            applied_after_mount = True
            page.wait_for_timeout(1000)
            continue
        page.wait_for_timeout(500)
    else:
        structure = last_snap.get("structure") or {}
        got_segments = structure.get("segments") or []
        status_map = structure.get("segmentStatusMap") or {}
        raise SmuleAutoError(
            "Smule structure state did not retain the injected segments after initialization.\n"
            f"Expected {len(segments)} segments; got {len(got_segments)}; statuses={status_map}; "
            f"shouldResync={structure.get('shouldResyncSegments')}; "
            f"generating={structure.get('generatingSegmentsModal')}.\n"
            "Smule may have changed initializeStructure/save behavior; inspect the browser and stage_error.png."
        )

    # Confirm the Save button exists and is enabled; never click it.
    deadline = time.time() + 15.0
    enabled_save: list[dict[str, Any]] = []
    all_buttons: list[dict[str, Any]] = []
    while time.time() < deadline:
        try:
            all_buttons = page.evaluate("() => window.__smuleAuto.buttons()")
        except Exception:
            all_buttons = []
        enabled_save = [
            b
            for b in all_buttons
            if b.get("visible")
            and not b.get("disabled")
            and re.search(r"\b(save|publish)\b", str(b.get("text") or ""), re.IGNORECASE)
        ]
        if enabled_save:
            break
        page.wait_for_timeout(700)
    if enabled_save:
        log(f"Save button is visible/enabled ({enabled_save[0].get('text')!r}); leaving it for the human.")
    else:
        visible_texts = [b.get("text") for b in all_buttons if b.get("visible")][:20]
        warn(
            "Could not find an enabled Save/Publish button automatically. "
            f"Visible buttons: {visible_texts}. Review the Structure screen in the browser."
        )


def _capture_failure(page: Any, job: Job, log=info) -> None:
    if page is None:
        return
    try:
        ensure_dir(job.work_dir)
        page.screenshot(path=str(job.work_dir / "stage_error.png"), full_page=True, timeout=10000)
        details = {
            "captured_at": now_iso(),
            "url": page.url,
            "title": page.title(),
            "body_text": page.locator("body").inner_text(timeout=3000)[:5000],
        }
        write_json(job.work_dir / "stage_error.json", details)
        log(f"Saved failure screenshot/state to {job.work_dir / 'stage_error.png'} and stage_error.json")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Payload preparation
# ---------------------------------------------------------------------------


def lookup_genre(term: str) -> tuple[int, str]:
    url = GENRE_AUTOCOMPLETE_URL.format(term=urllib.parse.quote(term))
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        raise SmuleAutoError(
            f"Could not look up Smule genre {term!r}: {exc}\n"
            "Set the genre id explicitly in job.json as {\"label\": \"...\", \"id\": 632} or --genre \"Malay Pop=632\"."
        ) from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SmuleAutoError(f"Unexpected genre lookup response for {term!r}: {raw[:300]!r}") from exc
    items = data if isinstance(data, list) else (data.get("results") or data.get("data") or [])
    candidates: list[tuple[int, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        value = item.get("value") if isinstance(item.get("value"), dict) else item
        gid = value.get("topicId", value.get("id", value.get("value")))
        name = value.get("name", value.get("label", value.get("text")))
        if gid is None or not name:
            continue
        try:
            candidates.append((int(gid), str(name)))
        except (TypeError, ValueError):
            continue
    if not candidates:
        raise SmuleAutoError(
            f"No Smule genre matched {term!r}. Response: {raw[:300]!r}\n"
            "Set the genre id explicitly in job.json (e.g. Malay Pop = 632)."
        )
    exact = next((c for c in candidates if c[1].lower() == term.strip().lower()), None)
    return exact or candidates[0]


def _resolve_genres(job: Job, log=info) -> list[dict[str, Any]]:
    raw = job.data.get("genres") or []
    if isinstance(raw, str):
        raw = [raw]
    result: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in raw:
        if isinstance(item, dict):
            label = str(item.get("label") or item.get("name") or item.get("text") or "").strip()
            gid = item.get("id", item.get("topicId", item.get("value")))
            if isinstance(gid, dict):
                gid = gid.get("topicId", gid.get("id"))
        else:
            label = str(item).strip()
            gid = None
        if not label and gid is None:
            continue
        if gid is None:
            gid, canonical = lookup_genre(label)
            log(f"Resolved genre {label!r} -> id {gid} ({canonical})")
            label = canonical
        else:
            try:
                gid = int(gid)
            except (TypeError, ValueError) as exc:
                raise SmuleAutoError(f"Invalid genre id for {label!r}: {gid!r}") from exc
            if not label:
                # Best effort: fetch the canonical name if only an id was supplied.
                try:
                    _, label = lookup_genre(str(gid))
                except Exception:
                    label = str(gid)
        if gid in seen:
            continue
        seen.add(gid)
        result.append({"value": gid, "label": label})
    if not result:
        raise SmuleAutoError(
            "At least one genre is required for Smule upload. "
            "Add --genre \"Malay Pop\" (or another genre) at init, or edit job.json."
        )
    return result


def _resolve_tags(job: Job) -> list[dict[str, str]]:
    raw = job.data.get("tags") or []
    if isinstance(raw, str):
        raw = [raw]
    tags: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            text = str(item.get("text") or item.get("id") or "").strip()
        else:
            text = str(item).strip()
        if text and text not in tags:
            tags.append(text)
    for tag in tags:
        if smule_len(tag) > MAX_TAG_LENGTH:
            raise SmuleAutoError(f"Tag {tag!r} is {smule_len(tag)} chars; Smule max is {MAX_TAG_LENGTH}.")
    if smule_len(",".join(tags)) > MAX_TAG_CSV_LENGTH:
        raise SmuleAutoError(
            f"Tags CSV is {smule_len(','.join(tags))} chars; Smule max is {MAX_TAG_CSV_LENGTH}."
        )
    return [{"id": tag, "text": tag} for tag in tags]


def _resolve_language(job: Job) -> tuple[str, str]:
    raw = str(job.smule_opt("language") or job.language or "ms").strip()
    language_name = str(job.data.get("language_name") or "").strip()
    if raw.lower() in ("auto", "none", ""):
        detected = None
        for filename in ("transcribe.json", "alignment.json"):
            data = read_json(job.work_dir / filename, {}) or {}
            detected = data.get("detected_language")
            if detected:
                break
        if not detected:
            raise SmuleAutoError(
                "Language is set to auto, but no detected language was found. "
                "Set job.json language to an explicit Whisper/Smule code (e.g. ms, id, en)."
            )
        raw = str(detected)
        language_name = ""
    # Normalize locale variants such as ms-MY / en_US to the base code that
    # Whisper, the alias maps, and Smule's language list use.
    if re.fullmatch(r"[A-Za-z]{2,3}(?:[_-][A-Za-z0-9]+)*", raw):
        raw = raw.replace("_", "-").split("-")[0].lower()
    job_lang = str(job.language).strip().lower().replace("_", "-")
    job_lang_base = job_lang.split("-")[0]
    if raw.lower() != job_lang and raw.lower() != job_lang_base:
        language_name = ""
    return raw, language_name


def _find_cover(job: Job, metadata: dict[str, Any]) -> Path:
    cover_info = metadata.get("cover") or {}
    candidates: list[Path] = []
    if cover_info.get("path"):
        candidates.append(Path(str(cover_info["path"])))
    if cover_info.get("file"):
        candidates.append(job.work_dir / str(cover_info["file"]))
    candidates.extend(job.work_dir / f"cover{ext}" for ext in (".jpg", ".jpeg", ".png", ".webp"))
    for path in candidates:
        if path.exists() and path.is_file():
            return path
    raise SmuleAutoError(
        "No cover image is prepared. Smule requires cover art. Provide one at init with --cover <image> "
        "(or put embedded art in the original/instrumental and re-run prep)."
    )


def build_smule_lyrics(
    lines: list[dict[str, Any]],
    segments: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build Smule lyric rows with one blank gap row between sections.

    Smule indexes text lines, timestamps, duet parts, and group parts by the
    same row number. Section-gap rows therefore get placeholder timing and null
    parts so every real line keeps its original timestamp and part alignment.
    Smule's timing UI ignores blank rows and its upload serializer copies the
    previous real line's timestamp onto interior blank rows.
    """
    spacer_after: set[int] = set()
    nonempty_segments = [
        seg for seg in segments if isinstance(seg, dict) and seg.get("lines")
    ]
    for seg in nonempty_segments[:-1]:
        last_line = max(int(x) for x in (seg.get("lines") or []))
        if 0 <= last_line < len(lines) - 1:
            spacer_after.add(last_line)

    texts: list[str] = []
    timestamps: list[dict[str, Any]] = []
    duet_parts: list[list[Any]] = []
    group_parts: list[list[Any]] = []
    spacer_indices: list[int] = []
    real_line_to_row: list[int] = []

    for index, line in enumerate(lines):
        raw_ts = float(line["ts"])
        real_line_to_row.append(len(texts))
        texts.append(str(line["text"]))
        timestamps.append({"ts": round(raw_ts, 2), "humanTs": human_ts(raw_ts)})
        duet_parts.append([None, None])
        group_parts.append([None, None, None, None])

        if index in spacer_after:
            spacer_indices.append(len(texts))
            texts.append("")
            timestamps.append({"ts": None, "humanTs": NULL_HUMAN_TS})
            duet_parts.append([None, None])
            group_parts.append([None, None, None, None])

    return {
        "text": "\n".join(texts),
        "text_lines": texts,
        "timestamps": timestamps,
        "duetParts": duet_parts,
        "groupParts": group_parts,
        "spacer_indices": spacer_indices,
        "real_line_to_row": real_line_to_row,
    }


def expected_saved_lyric_lines(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the lyric rows Smule's serializer should save for this payload.

    Mirrors Smule's getArrangementForUpload trimming: leading/consecutive/trailing
    blank rows are dropped, and each surviving interior blank row inherits the
    previous real line's timestamp.
    """
    texts = str(payload.get("text") or "").split("\n")
    stamps = payload.get("timestamps") or []
    # First filter: keep a row if it has text or the raw previous row has text.
    # This drops leading and consecutive blank rows.
    candidates: list[tuple[int, str]] = [
        (i, text)
        for i, text in enumerate(texts)
        if text or (i > 0 and texts[i - 1])
    ]
    # Second filter: drop a blank row at the first or last position.
    filtered = [
        (i, text)
        for j, (i, text) in enumerate(candidates)
        if text or (j != 0 and j != len(candidates) - 1)
    ]

    rows: list[dict[str, Any]] = []
    previous_ts: float | None = None
    for i, text in filtered:
        if text:
            stamp = stamps[i] if i < len(stamps) and isinstance(stamps[i], dict) else {}
            raw_ts = stamp.get("ts")
            if raw_ts is None:
                raise SmuleAutoError(f"Lyric row {i + 1} is missing its timestamp in the payload.")
            previous_ts = float(raw_ts)
            rows.append({"text": text, "ts": previous_ts})
        else:
            if previous_ts is None:
                raise SmuleAutoError(
                    f"Blank lyric row {i + 1} has no preceding real timestamp in the payload."
                )
            rows.append({"text": "", "ts": previous_ts})
    return rows


def prepare_stage_payload(job: Job, log=info) -> dict[str, Any]:
    """Validate work files and build the exact payload injected into Smule."""
    work_dir = job.work_dir
    metadata = read_json(work_dir / "metadata.json")
    if not metadata:
        raise SmuleAutoError("work/metadata.json not found. Run: smule-auto prep --job <job>")
    timing = read_json(work_dir / "timing.json")
    if not timing or not timing.get("lines"):
        raise SmuleAutoError("work/timing.json not found or empty. Run: smule-auto align --job <job>")
    structure = read_json(work_dir / "structure.json")
    if not structure or not structure.get("segments"):
        raise SmuleAutoError("work/structure.json not found or empty. Run: smule-auto structure --job <job>")

    title = job.title.strip()
    artist = job.artist.strip()
    if not title or not artist:
        raise SmuleAutoError("job.json title and artist must not be empty.")
    if smule_len(title) > MAX_TITLE_LENGTH:
        raise SmuleAutoError(f"Title is {smule_len(title)} chars; Smule max is {MAX_TITLE_LENGTH}.")
    if smule_len(artist) > MAX_ARTIST_LENGTH:
        raise SmuleAutoError(f"Artist is {smule_len(artist)} chars; Smule max is {MAX_ARTIST_LENGTH}.")

    upload_info = metadata.get("upload") or {}
    upload_path = Path(str(upload_info.get("path") or (work_dir / "instrumental_upload.mp3")))
    if not upload_path.exists():
        upload_path = work_dir / "instrumental_upload.mp3"
    if not upload_path.exists():
        raise SmuleAutoError("Prepared upload MP3 not found. Run: smule-auto prep --job <job>")
    max_bytes = int(float(job.option("max_upload_mb", 5.0)) * 1024 * 1024)
    if upload_path.stat().st_size > max_bytes:
        raise SmuleAutoError(
            f"Upload audio is {upload_path.stat().st_size / 1048576:.2f} MiB, above {max_bytes / 1048576:.2f} MiB. "
            "Re-run prep with a lower upload_bitrate_kbps or higher max_upload_mb if Smule permits."
        )
    duration = float(timing.get("duration") or upload_info.get("duration") or metadata.get("duration") or 0.0)
    if duration <= 0:
        raise SmuleAutoError("Could not determine duration for staging.")
    if abs(float(upload_info.get("duration") or duration) - duration) > 0.25:
        warn(
            f"timing.json duration {duration:.2f}s differs from upload duration "
            f"{float(upload_info.get('duration') or 0):.2f}s; using timing duration."
        )

    cover_path = _find_cover(job, metadata)
    cover_url = cover_data_url(cover_path)

    lines = timing["lines"]
    final_path = work_dir / "lyrics.final.txt"
    if final_path.exists():
        final_texts = read_lines(final_path)
        timing_texts = [str(l.get("text") or "") for l in lines]
        if final_texts != timing_texts:
            raise SmuleAutoError(
                "work/lyrics.final.txt does not match work/timing.json. "
                "Re-run align/split so they are generated together."
            )
    if not lines:
        raise SmuleAutoError("timing.json has no lyric lines.")

    prev_ts = -1.0
    for i, line in enumerate(lines):
        text = str(line.get("text") or "")
        if not text.strip():
            raise SmuleAutoError(f"Final lyric line {i + 1} is empty.")
        if not line_fits_smule(text, MAX_LYRIC_LINE):
            raise SmuleAutoError(
                f"Final lyric line {i + 1} is {smule_len(text)} characters; Smule's max is {MAX_LYRIC_LINE}.\n"
                f"Line: {text!r}\n"
                "Add a split in splits.json or re-run align/split to wrap it."
            )
        ts = float(line.get("ts"))
        if ts < 0 or ts >= duration:
            raise SmuleAutoError(f"Final lyric line {i + 1} starts at {ts:.2f}s, outside audio duration {duration:.2f}s.")
        if ts <= prev_ts + 0.001:
            raise SmuleAutoError(
                f"Final lyric timings are not strictly increasing at line {i + 1} ({prev_ts:.2f}s -> {ts:.2f}s). "
                "Re-run align/split."
            )
        prev_ts = ts

    segments = structure.get("segments") or []
    flat_lines: list[int] = []
    smule_segments: list[dict[str, Any]] = []
    for i, seg in enumerate(segments):
        stype = str(seg.get("type") or "")
        start = round(float(seg.get("start")), 2)
        end = round(float(seg.get("end")), 2)
        if start >= end:
            raise SmuleAutoError(f"Structure segment {i} has start {start:.2f} >= end {end:.2f}. Re-run structure.")
        if end - start < 1.0 - 1e-6:
            raise SmuleAutoError(
                f"Structure segment {i} ({seg.get('label') or stype}) is {end - start:.2f}s; Smule minimum is 1s. "
                "Edit sections.json and re-run structure."
            )
        ids = seg.get("lines") or []
        flat_lines.extend(int(x) for x in ids)
        smule_segments.append(
            {
                "id": int(seg.get("id", i)),
                "start": start,
                "end": end,
                "type": stype,
                "climax": bool(seg.get("climax", False)),
                "tags": seg.get("tags") or [],
            }
        )
    if flat_lines != list(range(len(lines))):
        raise SmuleAutoError(
            "structure.json segments do not cover final lyric lines in order. Re-run structure --job <job>."
        )
    if abs(smule_segments[0]["start"] - 0.0) > 0.02:
        raise SmuleAutoError("The first structure segment must start at 0.0s. Re-run structure.")
    if abs(smule_segments[-1]["end"] - round(duration, 2)) > 0.05:
        raise SmuleAutoError(
            f"Last structure segment ends at {smule_segments[-1]['end']:.2f}s but audio duration is {round(duration, 2):.2f}s. "
            "Re-run structure."
        )

    genres = _resolve_genres(job, log)
    tags = _resolve_tags(job)
    language, language_name = _resolve_language(job)

    lyric_rows = build_smule_lyrics(lines, segments)
    group_part_names = [None, None, None, None]

    payload: dict[str, Any] = {
        "title": title,
        "artist": artist,
        "language": language,
        "languageName": language_name,
        "genres": genres,
        "tags": tags,
        "coverDataUrl": cover_url,
        "duration": round(duration, 3),
        "text": lyric_rows["text"],
        "timestamps": lyric_rows["timestamps"],
        "duetParts": lyric_rows["duetParts"],
        "groupParts": lyric_rows["groupParts"],
        "groupPartNames": group_part_names,
        "segments": smule_segments,
        # Non-payload metadata used locally:
        "_upload_path": str(upload_path),
        "_upload_size": upload_path.stat().st_size,
        "_cover_path": str(cover_path),
        "_cover_size": cover_path.stat().st_size,
        "_duration": round(duration, 2),
        "_line_count": len(lines),
        "_section_gap_count": len(lyric_rows["spacer_indices"]),
        "_smule_line_count": len(lyric_rows["text_lines"]),
        "_spacer_indices": list(lyric_rows["spacer_indices"]),
        "_real_line_to_row": list(lyric_rows["real_line_to_row"]),
        "_segment_count": len(smule_segments),
        "_max_line_len": max(smule_len(str(l["text"])) for l in lines),
    }
    return payload


def payload_summary(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": payload["title"],
        "artist": payload["artist"],
        "language": payload["language"],
        "languageName": payload.get("languageName") or "",
        "genres": [g.get("label") for g in payload["genres"]],
        "genre_ids": [g.get("value") for g in payload["genres"]],
        "tags": [t.get("text") for t in payload["tags"]],
        "upload": {
            "path": payload["_upload_path"],
            "size": payload["_upload_size"],
            "size_mib": round(payload["_upload_size"] / 1048576, 2),
        },
        "cover": {
            "path": payload["_cover_path"],
            "size": payload["_cover_size"],
        },
        "duration": payload["_duration"],
        "line_count": payload["_line_count"],
        "section_gap_count": int(payload.get("_section_gap_count") or 0),
        "smule_line_count": int(
            payload.get("_smule_line_count")
            or len(str(payload.get("text") or "").split("\n"))
        ),
        "segment_count": payload["_segment_count"],
        "max_line_length": payload["_max_line_len"],
    }


# ---------------------------------------------------------------------------
# Session recovery
# ---------------------------------------------------------------------------

_SMULE_AUTH_COOKIE_NAMES = (
    "_smule_session",
    "_smule_web_session",
    "smule_id_production",
    "smule_production_refresh",
)
_COOKIE_TRANSFER_KEYS = (
    "name",
    "value",
    "domain",
    "path",
    "expires",
    "httpOnly",
    "secure",
    "sameSite",
)


def _is_smule_cookie(cookie: Any) -> bool:
    if not isinstance(cookie, dict):
        return False
    domain = str(cookie.get("domain") or "").strip().lower().lstrip(".")
    return domain == "smule.com" or domain.endswith(".smule.com")


def _smule_cookies_for_transfer(cookies: Any) -> list[dict[str, Any]]:
    """Copy only Smule cookies into a format accepted by ``add_cookies``."""

    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for cookie in cookies or []:
        if not _is_smule_cookie(cookie):
            continue
        item = {key: cookie[key] for key in _COOKIE_TRANSFER_KEYS if key in cookie and cookie[key] is not None}
        name = str(item.get("name") or "")
        value = item.get("value")
        if not name or not isinstance(value, str):
            continue
        domain = str(item.get("domain") or "").lstrip(".").lower()
        path = str(item.get("path") or "/")
        key = (name, domain, path)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _has_smule_auth_cookie(cookies: Any) -> bool:
    names = {str(c.get("name") or "") for c in cookies or [] if _is_smule_cookie(c)}
    return bool(names.intersection(_SMULE_AUTH_COOKIE_NAMES))


def _read_profile_cookies(
    profile: Path,
    *,
    channel: str = "chrome",
    sandbox: bool | None = None,
) -> list[dict[str, Any]]:
    """Read decrypted cookies from a closed Chrome profile.

    The staging browser already owns its own Playwright driver, so this runs a
    short-lived headless persistent context in a worker thread to let Chrome
    decrypt the temporary login profile's cookies. Only Smule's cookies are
    copied back into the running staging browser afterwards.
    """

    result: dict[str, Any] = {}

    def worker() -> None:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                kwargs: dict[str, Any] = {"headless": True}
                if channel:
                    kwargs["channel"] = channel
                if sandbox is not None:
                    kwargs["chromium_sandbox"] = bool(sandbox)
                ctx = p.chromium.launch_persistent_context(str(profile), **kwargs)
                try:
                    result["cookies"] = list(ctx.cookies())
                finally:
                    ctx.close()
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"

    thread = threading.Thread(target=worker, name="smule-cookie-transfer", daemon=True)
    thread.start()
    thread.join(timeout=90.0)
    if thread.is_alive():
        raise SmuleAutoError(
            "Timed out reading the Smule login cookies from the temporary Chrome profile."
        )
    if "error" in result:
        raise SmuleAutoError(
            "Could not read the Smule login cookies after the normal Chrome window closed: "
            f"{result['error']}"
        )
    return list(result.get("cookies") or [])


def _recover_session_in_place(
    page: Any,
    job: Job,
    log=info,
    *,
    login_timeout_sec: float | None = None,
) -> dict[str, Any]:
    """Re-authenticate without closing the staged upload.

    The upload lives in this browser page's Redux state. Opening a second
    browser/profile does not attach that state to the new session, so the
    recovery opens normal Chrome with a throwaway profile (allowing Google
    sign-in), reads its Smule cookies, and adds them to the *running* staging
    browser context. The original page and its staged upload stay open.
    """

    ctx = getattr(page, "context", None)
    if ctx is None or not hasattr(ctx, "add_cookies"):
        raise SessionLostError(
            "The Smule session was lost, and this page has no browser context for "
            "in-place session recovery."
        )

    log("=" * 72)
    log("SMULE SESSION LOST - PRESERVING THE STAGED UPLOAD")
    log("The staged upload remains open in the original staging browser window.")
    log("Do NOT log in from another browser or another Chrome profile: Smule will not")
    log("attach that session to this staged upload and may replace the old session.")
    log("A normal Chrome window with a temporary login profile will open instead.")
    log("Log in to the Smule account that should own this upload, then CLOSE that window.")
    log("The finished login cookies will be copied into the staging browser automatically.")
    log("=" * 72)

    temp_profile = Path(tempfile.mkdtemp(prefix="smule-auto-relogin-"))
    try:
        login_with_normal_chrome(
            job,
            log,
            timeout_sec=login_timeout_sec,
            profile=temp_profile,
        )
        channel = str(job.smule_opt("channel", "chrome") or "chrome")
        cookies = _read_profile_cookies(
            temp_profile,
            channel=channel,
            sandbox=_chromium_sandbox_enabled(job),
        )
        smule_cookies = _smule_cookies_for_transfer(cookies)
        if not _has_smule_auth_cookie(smule_cookies):
            raise SessionLostError(
                "The normal Chrome login window closed without saving a Smule login session. "
                "The staged upload is still open; log in fully before closing the next login window."
            )
        ctx.add_cookies(smule_cookies)
        try:
            current = ctx.cookies([SMULE_BASE])
            if not _has_smule_auth_cookie(current):
                raise SessionLostError(
                    "The new Smule session cookies did not appear in the staging browser."
                )
        except SessionLostError:
            raise
        except Exception:
            # Some test doubles do not implement reading cookies back. Cookie
            # injection is the operation that matters for the live browser.
            pass
        auth_names = sorted(
            {
                str(c.get("name"))
                for c in smule_cookies
                if str(c.get("name") or "") in _SMULE_AUTH_COOKIE_NAMES
            }
        )
        log(
            f"Imported {len(smule_cookies)} Smule cookies ({', '.join(auth_names)}) "
            "into the running staging browser."
        )
        log("Staged upload preserved. The refreshed session is now active in this window.")
        return {"cookie_count": len(smule_cookies), "auth_cookie_names": auth_names}
    finally:
        for attempt in range(5):
            try:
                shutil.rmtree(temp_profile)
                break
            except FileNotFoundError:
                break
            except OSError:
                if attempt == 4:
                    break
                time.sleep(0.3)


def _is_login_route_url(url: Any) -> bool:
    path = urllib.parse.urlsplit(str(url or "")).path or ""
    return bool(re.search(r"(?:^|/)(?:login|signin)(?:/|$)", path, re.IGNORECASE))


def _save_response_looks_logged_out(
    status: int,
    body: Any,
    text: str,
    response_url: str = "",
) -> bool:
    if int(status) in (401, 403):
        return True
    if _is_login_route_url(response_url):
        return True
    if isinstance(body, dict):
        code = body.get("code") or body.get("statusCode") or body.get("status")
        if str(code).strip() in {"401", "403"}:
            return True
        for key in ("error", "errorMessage", "message", "detail", "reason"):
            value = body.get(key)
            if not isinstance(value, str):
                continue
            lowered = value.lower()
            if any(
                phrase in lowered
                for phrase in (
                    "not logged in",
                    "logged out",
                    "login required",
                    "login_required",
                    "unauthorized",
                    "unauthenticated",
                    "session expired",
                    "invalid session",
                    "session invalid",
                    "sign in required",
                )
            ):
                return True
    return False


def _is_timeout_exception(exc: BaseException) -> bool:
    return isinstance(exc, TimeoutError) or type(exc).__name__ == "TimeoutError"


# ---------------------------------------------------------------------------
# Staging
# ---------------------------------------------------------------------------


def _wait_for_save(
    page: Any,
    job: Job,
    log=info,
    *,
    timeout_sec: float | None = None,
    allow_relogin: bool | None = None,
) -> dict[str, Any]:
    timeout = float(timeout_sec if timeout_sec is not None else job.smule_opt("save_timeout_sec", 900))
    if allow_relogin is None:
        allow_relogin = not bool(job.smule_opt("headless", False))
    login_timeout = job.smule_opt("login_timeout_sec", 600)
    max_recoveries = 2
    recoveries = 0
    needs_healthy_observation = False

    def recover_session(reason: str) -> bool:
        nonlocal recoveries, deadline, needs_healthy_observation
        if not allow_relogin or recoveries >= max_recoveries:
            return False
        recoveries += 1
        log(reason)
        log("The staged upload is preserved in this browser; login will be refreshed in place.")
        _recover_session_in_place(page, job, log, login_timeout_sec=login_timeout)
        try:
            page.bring_to_front()
        except Exception:
            pass
        # Injecting cookies may leave the already-rendered Redux login state
        # stale for a moment. Do not immediately start a second login from that
        # same stale state; wait until we observe a healthy session (or a Save
        # response rejects the restored cookies).
        needs_healthy_observation = True
        # A manual login can take several minutes. Give the human the full Save
        # wait again once the session is usable, rather than expiring while
        # they were logging in.
        deadline = time.time() + timeout
        return True

    log("")
    log("=" * 72)
    log("READY FOR HUMAN REVIEW - AUTOMATION WILL NOT CLICK SAVE")
    log("Review title, artist, cover, lyrics, timing, and structure in the open browser.")
    log("When everything looks right, click Save in Smule yourself.")
    log("Do not sign in to Smule in another browser or Chrome profile while this window is open.")
    log(f"Waiting up to {int(timeout)}s for POST {SAVE_PATH} ...")
    log("=" * 72)
    try:
        page.bring_to_front()
    except Exception:
        pass

    initial_session = _session_info(page)
    initial_health = _session_health(initial_session)
    if initial_health is True:
        log(f"Smule session verified before Save wait: {_session_label(initial_session)}.")
    elif initial_health is False:
        if not recover_session("Smule session is already logged out before the Save wait."):
            raise SessionLostError(
                "Smule session is logged out before the Save wait. The staged upload cannot "
                "be saved until the session is refreshed; re-run stage or log in with normal Chrome."
            )

    def is_save_response(response: Any) -> bool:
        request = getattr(response, "request", None)
        request_url = str(
            getattr(request, "url", None) or getattr(response, "url", "") or ""
        )
        method = str(getattr(request, "method", "POST") or "POST").upper()
        return SAVE_PATH in request_url and method == "POST"

    deadline = time.time() + timeout
    last_session_check = 0.0
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            raise SmuleAutoError(
                f"Timed out after {int(timeout)}s waiting for Smule Save (POST {SAVE_PATH}). "
                "No save request was observed. Check the browser for validation errors; "
                "re-run stage when ready, or raise smule.save_timeout_sec in job.json."
            )
        slice_timeout = min(2.0, max(0.05, remaining))
        try:
            with page.expect_response(is_save_response, timeout=slice_timeout * 1000) as resp_info:
                pass
            response = resp_info.value
        except Exception as exc:
            if not _is_timeout_exception(exc):
                raise SmuleAutoError(
                    f"Browser closed or failed while waiting for human Save: {exc}"
                ) from exc
            now = time.time()
            if now - last_session_check >= 1.0 or now >= deadline:
                last_session_check = now
                health = _session_health(_session_info(page))
                if health is True:
                    needs_healthy_observation = False
                elif health is False and not needs_healthy_observation:
                    if not recover_session(
                        "Smule session was logged out or replaced while waiting for Save."
                    ):
                        raise SessionLostError(
                            "Smule session was logged out or replaced while the staged upload "
                            "was waiting for Save. The upload is tied to this browser profile's "
                            "session; log in with the tool's normal Chrome flow instead of a "
                            "different browser, then run stage again."
                        )
                    last_session_check = time.time()
            continue

        status = int(response.status)
        text = ""
        try:
            text = response.text()
        except Exception:
            pass
        body: Any = None
        if text:
            try:
                body = json.loads(text)
            except Exception:
                body = None
        arr_key = None
        web_url = None
        if isinstance(body, dict):
            arr_key = body.get("arr_key") or body.get("arrKey")
            web_url = body.get("webUrl") or body.get("web_url") or body.get("url")
            if isinstance(web_url, str) and web_url.startswith("/"):
                web_url = SMULE_BASE + web_url
        response_url = str(getattr(response, "url", "") or "")
        request = getattr(response, "request", None)
        response_request_url = str(getattr(request, "url", None) or response_url)
        save_info: dict[str, Any] = {
            "captured_at": now_iso(),
            "status": status,
            "url": response_url or response_request_url,
            "method": "POST",
            "arr_key": arr_key,
            "web_url": web_url,
            "body": body,
            "body_text": None if body is not None else text[:10000],
        }

        if _save_response_looks_logged_out(status, body, text, response_url):
            write_json(
                job.work_dir / "save_auth_error.json",
                {
                    **save_info,
                    "request_url": response_request_url,
                    "response_url": response_url,
                },
            )
            # Keep the rejected response on disk even if the login recovery
            # window times out; a successful retry later overwrites this file.
            write_json(job.work_dir / "save_response.json", save_info)
            if recover_session(
                f"Smule rejected Save with HTTP {status} because the login session is no longer valid."
            ):
                log("Click Save again in the original staging window to retry with the refreshed session.")
                last_session_check = time.time()
                continue
            raise SessionLostError(
                f"Smule Save was rejected with HTTP {status} because the Smule session is "
                "no longer logged in. The upload was not saved to the account. Log in to Smule "
                "with normal Chrome, then run stage again; do not log in from another browser "
                "while a staged upload is open."
            )

        write_json(job.work_dir / "save_response.json", save_info)

        if not (200 <= status < 300):
            preview = (text or "")[:1000]
            raise SmuleAutoError(
                f"Smule Save failed with HTTP {status}. Response preview: {preview}\n"
                f"Saved response details to {job.work_dir / 'save_response.json'}."
            )
        log(f"Save response captured: HTTP {status}, arr_key={arr_key}, web_url={web_url}")
        if isinstance(body, dict):
            if body.get("arrUpdated") is False:
                warn("Save response has arrUpdated=false; verify the arrangement before relying on it.")
            if body.get("hasLyrics") is False:
                warn("Save response has hasLyrics=false; verify lyrics in the edit page.")
        if not arr_key and not web_url:
            warn("Save response did not contain arr_key or webUrl; run verify after checking the edit page.")
        log(f"Wrote {job.work_dir / 'save_response.json'}")
        return save_info


def stage_upload(
    job: Job,
    log=info,
    *,
    headless: bool | None = None,
    login_timeout_sec: float | None = None,
    save_timeout_sec: float | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    payload = prepare_stage_payload(job, log)
    summary = payload_summary(payload)
    if dry_run:
        log("Dry run: payload validated; browser not launched.")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return summary

    log("Stage summary:")
    log(
        f"  title={summary['title']!r} artist={summary['artist']!r} language={summary['language']!r} "
        f"genres={summary['genres']} tags={summary['tags']}"
    )
    lyrics_label = f"{summary['line_count']} lines"
    gap_count = int(summary.get("section_gap_count") or 0)
    if gap_count:
        lyrics_label += (
            f" (+{gap_count} section gaps; "
            f"{summary.get('smule_line_count', summary['line_count'] + gap_count)} Smule rows)"
        )
    log(
        f"  audio={summary['upload']['size_mib']} MiB ({summary['duration']:.2f}s), "
        f"cover={summary['cover']['path']}, lyrics={lyrics_label}, "
        f"segments={summary['segment_count']}, max line={summary['max_line_length']} chars"
    )

    effective_headless = bool(job.smule_opt("headless", False) if headless is None else headless)
    save_info: dict[str, Any] | None = None
    try:
        for attempt in range(2):
            login_required = False
            with browser_context(job, headless=headless) as ctx:
                page = _new_page(ctx)
                try:
                    ensure_upload_page(
                        page,
                        job,
                        log,
                        login_timeout_sec=login_timeout_sec,
                        headless=headless,
                    )
                    # Re-check immediately before uploading: never upload audio
                    # under a profile that has already been logged out or
                    # replaced by another browser session.
                    _require_session_active(
                        page,
                        log,
                        when="before upload",
                        exc_type=LoginRequiredError,
                    )
                    upload_audio(page, Path(payload["_upload_path"]), log)
                    apply_details(page, payload, log)
                    inject_lyrics(page, payload, log)
                    inject_structure(page, payload["segments"], log)
                    save_info = _wait_for_save(
                        page,
                        job,
                        log,
                        timeout_sec=save_timeout_sec,
                        allow_relogin=not effective_headless,
                    )
                except LoginRequiredError:
                    login_required = True
                except Exception:
                    _capture_failure(page, job, log)
                    raise
            if not login_required:
                break
            if effective_headless:
                raise SmuleAutoError(
                    "Smule session is not logged in, and the browser is headless. "
                    "Run once with a headed browser or 'smule-auto login --job <job>', then retry."
                )
            if attempt == 0:
                log("No saved Smule login was found. Switching to a normal Chrome window for login...")
                login_with_normal_chrome(job, log, timeout_sec=login_timeout_sec)
                continue
            raise SmuleAutoError(
                "Still not logged in after the normal Chrome login window closed. "
                "Run 'smule-auto login --job <job>', log in with Google/Email, close that Chrome window, "
                "then run stage again."
            )
    except SmuleAutoError:
        raise
    except Exception as exc:
        raise SmuleAutoError(f"Staging failed: {exc}") from exc

    assert save_info is not None
    log("")
    log("Done staging. The human Save was captured; browser closed.")
    if save_info.get("web_url"):
        log(f"Live URL: {save_info['web_url']}")
    log(f"Next: smule-auto verify --job \"{job.dir}\"")
    return save_info


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def _first_value(data: Any, keys: list[str]) -> Any:
    if not isinstance(data, dict):
        return None
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return None


def _text_list(items: Any) -> list[str]:
    result: list[str] = []
    if not isinstance(items, list):
        return result
    for item in items:
        if isinstance(item, dict):
            text = item.get("text") or item.get("label") or item.get("name") or item.get("id")
        else:
            text = item
        if text is not None:
            result.append(str(text))
    return result


def _extract_arr_key(save_info: dict[str, Any], page_data: dict[str, Any] | None = None) -> str | None:
    for candidate in (
        save_info.get("arr_key"),
        (save_info.get("body") or {}).get("arr_key") if isinstance(save_info.get("body"), dict) else None,
        (save_info.get("body") or {}).get("arrKey") if isinstance(save_info.get("body"), dict) else None,
    ):
        if candidate:
            return str(candidate)
    if page_data:
        arrangement = page_data.get("arrangement") or {}
        if arrangement.get("arrKey"):
            return str(arrangement["arrKey"])
    url = str(save_info.get("web_url") or "")
    match = re.search(r"/song/[^/]+/(\d+_\d+)/arrangement", url)
    if match:
        return match.group(1)
    return None


def verify_arrangement(job: Job, log=info, *, headless: bool | None = None) -> dict[str, Any]:
    save_info = read_json(job.work_dir / "save_response.json")
    if not save_info:
        raise SmuleAutoError("work/save_response.json not found. Run stage and have a human Save first.")
    payload = prepare_stage_payload(job, log)
    expected = payload_summary(payload)
    arr_key = _extract_arr_key(save_info)
    if not arr_key:
        raise SmuleAutoError(
            "Could not determine the saved arrangement key from save_response.json. "
            "Open the saved arrangement URL and inspect work/save_response.json."
        )

    edit_url = EDIT_URL_TEMPLATE.format(arr_key=arr_key)
    page_data: dict[str, Any] | None = None
    public_status: int | None = None
    public_body_ok: bool | None = None
    public_url = save_info.get("web_url")
    try:
        with browser_context(job, headless=headless) as ctx:
            page = _new_page(ctx)
            log(f"Opening saved arrangement edit page: {edit_url}")
            page.goto(edit_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(1500)
            deadline = time.time() + 60.0
            while time.time() < deadline:
                try:
                    data = page.evaluate(VERIFY_JS)
                except Exception as exc:
                    raise SmuleAutoError(f"Browser error while verifying: {exc}") from exc
                if data.get("ok"):
                    page_data = data
                    break
                current_url = str(page.url)
                if "/login" in current_url or "/user/login" in current_url:
                    raise SmuleAutoError(
                        "Smule redirected to login while verifying. Re-run verify in a headed browser and log in."
                    )
                page.wait_for_timeout(1000)
            if page_data is None:
                raise SmuleAutoError(
                    f"Timed out waiting for saved arrangement data on {edit_url} (current URL {page.url}). "
                    "Check login state or run verify --headless false."
                )
            if not public_url:
                public_url = page_data.get("webUrl")
                if isinstance(public_url, str) and public_url.startswith("/"):
                    public_url = SMULE_BASE + public_url
            if public_url:
                try:
                    resp = page.request.get(str(public_url), timeout=30000)
                    public_status = int(resp.status)
                    text = resp.text()
                    public_body_ok = expected["title"].casefold() in text.casefold()
                except Exception as exc:
                    warn(f"Could not fetch public page {public_url}: {exc}")
    except SmuleAutoError:
        raise
    except Exception as exc:
        raise SmuleAutoError(f"Verification browser failed: {exc}") from exc

    assert page_data is not None
    arr = page_data.get("arrangement") or {}
    lyrics = page_data.get("lyrics") or {}
    checks: list[dict[str, Any]] = []

    def add_check(name: str, ok: bool, detail: str, *, optional: bool = False) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "optional": bool(optional)})

    save_status = int(save_info.get("status") or 0)
    add_check("save_http_ok", 200 <= save_status < 300, f"HTTP {save_status}")
    body = save_info.get("body") if isinstance(save_info.get("body"), dict) else {}
    if "hasLyrics" in body:
        add_check("save_hasLyrics", bool(body.get("hasLyrics")), f"hasLyrics={body.get('hasLyrics')}")
    if "arrUpdated" in body:
        add_check("save_arrUpdated", bool(body.get("arrUpdated")), f"arrUpdated={body.get('arrUpdated')}")

    add_check("title", str(arr.get("title") or "") == expected["title"], f"saved={arr.get('title')!r} expected={expected['title']!r}")
    add_check("artist", str(arr.get("artist") or "") == expected["artist"], f"saved={arr.get('artist')!r} expected={expected['artist']!r}")

    lang = arr.get("language") or {}
    saved_lang_id = str(lang.get("id") if isinstance(lang, dict) else lang or "").strip().lower()
    expected_lang_id = str(expected["language"]).strip().lower()
    add_check(
        "language",
        saved_lang_id == expected_lang_id,
        f"saved={saved_lang_id!r} expected={expected_lang_id!r}",
    )

    saved_genres = _text_list(arr.get("genres"))
    add_check(
        "genres",
        sorted(g.casefold() for g in saved_genres) == sorted(g.casefold() for g in expected["genres"]),
        f"saved={saved_genres} expected={expected['genres']}",
    )

    saved_tags = _text_list(arr.get("tags"))
    add_check(
        "tags",
        sorted(t.casefold() for t in saved_tags) == sorted(t.casefold() for t in expected["tags"]),
        f"saved={saved_tags} expected={expected['tags']}",
    )

    cover = arr.get("coverUrl") or {}
    cover_url = cover.get("url") if isinstance(cover, dict) else str(cover or "")
    add_check("cover", bool(cover_url), f"coverUrl={'present' if cover_url else 'missing'}")

    audio = arr.get("audioData") or {}
    saved_audio_size = _first_value(audio, ["size", "fileSize", "bytes", "contentLength"]) if isinstance(audio, dict) else None
    if saved_audio_size is None:
        add_check("audio_size", False, "saved audioData had no size field", optional=True)
    else:
        try:
            ok = int(saved_audio_size) == int(expected["upload"]["size"])
        except (TypeError, ValueError):
            ok = False
        add_check("audio_size", ok, f"saved={saved_audio_size} expected={expected['upload']['size']}")

    saved_lines = lyrics.get("lines") or []
    expected_saved_rows = expected_saved_lyric_lines(payload)
    expected_row_count = len(expected_saved_rows)
    gap_count = int(expected.get("section_gap_count") or 0)
    count_detail = f"saved={len(saved_lines)} expected={expected_row_count}"
    if gap_count:
        count_detail += f" ({expected['line_count']} lyrics + {gap_count} section gaps)"
    add_check(
        "lyrics_count",
        len(saved_lines) == expected_row_count,
        count_detail,
    )
    line_mismatches: list[str] = []
    for i, (got, want) in enumerate(zip(saved_lines, expected_saved_rows)):
        got_text = str(got.get("text") or "")
        want_text = str(want["text"])
        try:
            got_ts = float(got.get("ts") if got.get("ts") is not None else -1.0)
        except (TypeError, ValueError):
            got_ts = -1.0
        want_ts = float(want["ts"])
        row_label = "section-gap row" if not want_text else "line"
        if got_text != want_text:
            line_mismatches.append(
                f"row {i + 1} ({row_label}) text: saved={got_text!r} expected={want_text!r}"
            )
        elif abs(got_ts - want_ts) > 0.02:
            line_mismatches.append(
                f"row {i + 1} ({row_label}) ts: saved={got_ts:.2f} expected={want_ts:.2f}"
            )
    add_check(
        "lyrics_lines",
        len(saved_lines) == expected_row_count and not line_mismatches,
        (
            "all text/timestamps match, including blank section-gap rows"
            if not line_mismatches and gap_count
            else ("all text/timestamps match" if not line_mismatches else "; ".join(line_mismatches[:5]))
        ),
    )

    saved_duration = lyrics.get("duration")
    try:
        duration_ok = saved_duration is not None and abs(float(saved_duration) - float(expected["duration"])) <= 0.15
    except (TypeError, ValueError):
        duration_ok = False
    add_check(
        "lyrics_duration",
        duration_ok,
        f"saved={saved_duration} expected~{expected['duration']:.2f}",
    )

    saved_segments = arr.get("segments") or []
    add_check(
        "structure_count",
        len(saved_segments) == expected["segment_count"],
        f"saved={len(saved_segments)} expected={expected['segment_count']}",
    )
    seg_mismatches: list[str] = []
    for i, (got, want) in enumerate(zip(saved_segments, payload["segments"])):
        try:
            got_type = str(got.get("type"))
            got_start = float(got.get("start"))
            got_end = float(got.get("end"))
            if got_type != want["type"]:
                seg_mismatches.append(f"seg {i}: type saved={got_type!r} expected={want['type']!r}")
            elif abs(got_start - float(want["start"])) > 0.02 or abs(got_end - float(want["end"])) > 0.02:
                seg_mismatches.append(
                    f"seg {i}: bounds saved={got_start:.2f}-{got_end:.2f} "
                    f"expected={want['start']:.2f}-{want['end']:.2f}"
                )
            elif bool(got.get("climax", False)) != bool(want.get("climax", False)):
                seg_mismatches.append(f"seg {i}: climax mismatch")
        except Exception:
            seg_mismatches.append(f"seg {i}: unreadable saved segment")
    add_check(
        "structure_segments",
        len(saved_segments) == expected["segment_count"] and not seg_mismatches,
        "all segment types/bounds match" if not seg_mismatches else "; ".join(seg_mismatches[:5]),
    )

    if public_url:
        add_check(
            "public_page",
            public_status == 200 and public_body_ok is not False,
            f"GET {public_url} -> HTTP {public_status}, title_in_html={public_body_ok}",
            optional=True,
        )
    else:
        add_check("public_page", False, "no public URL available", optional=True)

    required_ok = all(c["ok"] for c in checks if not c.get("optional"))
    optional_ok = all(c["ok"] for c in checks if c.get("optional"))
    result: dict[str, Any] = {
        "checked_at": now_iso(),
        # Optional checks (public page fetch, audioData.size when Smule omits
        # it) are reported as warnings and do not fail verification.
        "ok": required_ok,
        "required_ok": required_ok,
        "optional_ok": optional_ok,
        "arr_key": arr_key,
        "edit_url": edit_url,
        "public_url": public_url,
        "expected": expected,
        "saved": {
            "title": arr.get("title"),
            "artist": arr.get("artist"),
            "language": lang,
            "genres": saved_genres,
            "tags": saved_tags,
            "coverUrl": cover,
            "audioData": audio if isinstance(audio, dict) else audio,
            "lyrics_duration": saved_duration,
            "lyrics_line_count": len(saved_lines),
            "segments": saved_segments,
        },
        "checks": checks,
        "mismatches": [c for c in checks if not c["ok"]],
    }
    write_json(job.work_dir / "verify.json", result)

    rows = []
    for c in checks:
        mark = "PASS" if c["ok"] else ("WARN" if c.get("optional") else "FAIL")
        rows.append([mark, c["name"], c["detail"][:120]])
    print_rows(["", "check", "detail"], rows)
    if result["ok"]:
        if result["optional_ok"]:
            log(f"Verification passed. Live URL: {public_url or '(not available)'}")
        else:
            log(
                "Verification passed required checks, with optional warnings. "
                f"Live URL: {public_url or '(not available)'}"
            )
    else:
        failed = [c["name"] for c in result["mismatches"] if not c.get("optional")]
        log(f"Verification found mismatches: {', '.join(failed)}. See {job.work_dir / 'verify.json'}")
    return result
