# smule-auto

[![CI](https://github.com/marzfarfan/smule-auto/actions/workflows/ci.yml/badge.svg)](https://github.com/marzfarfan/smule-auto/actions/workflows/ci.yml)

Semi-automated Smule karaoke arrangement preparation and upload staging.

`smule-auto` takes an instrumental (minus-one), a vocals-only stem, optional
original audio, optional cover art, and optional plain lyrics. It:

1. Encodes the instrumental to a Smule-sized MP3.
2. Transcribes the **vocals stem only** with faster-whisper to get word timestamps.
3. Aligns your supplied plain lyrics (canonical text) against those word timestamps.
4. Wraps/splits long lines to Smule's 40-character limit and exports timing.
5. Builds reviewable song-structure segments.
6. Fills Smule's upload UI through the Structure screen in a real Chrome window.
7. **Stops and waits for you to click Save.** The automation never clicks Save.
8. Captures the Save response and verifies the saved arrangement.

It is designed primarily for **Malay/Indonesian** songs, works for **English**,
and is configurable for other languages where Whisper and Smule support them.

> **Safety contract:** only the instrumental is uploaded. The vocal stem is used
> locally for alignment and is never uploaded. A human must review the staged
> upload in Smule and click the final Save button manually.

---

## Requirements

- Python **3.10+**
- **ffmpeg** and **ffprobe** on `PATH`
- Google Chrome (default Playwright channel `chrome`) or Chromium
- Python packages from `requirements.txt`:
  - `numpy`
  - `mutagen`
  - `playwright`
  - `faster-whisper`
- Internet access on the first `transcribe` run to download the Whisper model
  (default `medium`, CPU `int8`).
- A Smule account and a browser session. No Smule credentials are stored by
  this tool; login happens manually in Chrome and the session lives in a
  persistent browser profile.

Install ffmpeg if needed:

- Windows: `winget install Gyan.FFmpeg` (or download from ffmpeg.org)
- macOS: `brew install ffmpeg`
- Debian/Ubuntu: `sudo apt install ffmpeg`

---

## Installation

```powershell
# From the repository root (the folder containing pyproject.toml)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .

smule-auto doctor
```

macOS/Linux activation:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
smule-auto doctor
```

You can also run without installing the entry point:

```bash
python -m smule_auto doctor
```

If Chrome is not installed, install Playwright Chromium and set the browser
channel to `chromium` in `job.json`:

```bash
playwright install chromium
```

### Windows: PowerShell and Command Prompt

Both shells are supported. Once the package is installed with
`pip install -e .`, the `smule-auto ...` commands are identical in PowerShell
and Command Prompt. The differences are activating the virtual environment and
invoking Python by path.

**PowerShell**

```powershell
# From the repository root
python -m venv .venv
.\.venv\Scripts\Activate.ps1
# If script execution is blocked for this session only:
# Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
smule-auto doctor
```

Without activating the environment:

```powershell
& '.\.venv\Scripts\python.exe' -m smule_auto doctor
& '.\.venv\Scripts\python.exe' -m smule_auto review --job 'jobs\my-song' --embed-audio
```

**Command Prompt (`cmd.exe`)**

```bat
REM From the repository root
python -m venv .venv
.venv\Scripts\activate.bat

python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
smule-auto doctor
```

Without activating the environment:

```bat
".venv\Scripts\python.exe" -m smule_auto doctor
".venv\Scripts\python.exe" -m smule_auto review --job "jobs\my-song" --embed-audio
```

Key quoting differences:

- **PowerShell:** use `&` before a quoted executable path; single quotes work
  literally: `& 'C:\path with spaces\python.exe' -m smule_auto ...`
- **Command Prompt:** do not use `&`; put the executable path in double quotes
  directly: `"C:\path with spaces\python.exe" -m smule_auto ...`
- **Command Prompt does not treat single quotes as quotes.** Use double quotes
  around paths containing spaces.
- For multi-line commands, PowerShell uses a backtick (`` ` ``) and Command
  Prompt uses `^`; the simplest cross-shell approach is to keep each command on
  one line or activate the venv and use the `smule-auto` entry point. The
  multi-line examples elsewhere in this README use bash-style `\`; on Windows,
  put those options on one line or use the appropriate shell continuation.

Example using an absolute Python path and a job outside the repo:

```powershell
# PowerShell
cd 'C:\path\to\smule-auto'
& 'C:\path\to\venv\Scripts\python.exe' -m smule_auto review --job 'D:\jobs\my-song' --embed-audio
```

```bat
REM Command Prompt
cd /d "C:\path\to\smule-auto"
"C:\path\to\venv\Scripts\python.exe" -m smule_auto review --job "D:\jobs\my-song" --embed-audio
```

---

## Quick start: semi-automatic flow

The default flow is **lyrics-first**: your supplied lyrics are canonical and
Whisper is used to obtain word timestamps and verify the alignment. If you do
not supply lyrics, Whisper creates an ASR draft that you should review before
alignment.

```bash
# 0. Check tools
smule-auto doctor

# 1. Create a job
smule-auto init --job jobs/my-song \
  --title "My Song" \
  --artist "My Artist" \
  --instrumental "C:\music\my-song-instrumental.wav" \
  --vocals "C:\music\my-song-vocals.wav" \
  --lyrics "C:\music\my-song-lyrics.txt" \
  --cover "C:\music\my-song-cover.jpg" \
  --language ms \
  --genre "Malay Pop=632" \
  --tag malay

# 2. Prepare audio/cover/metadata
smule-auto prep --job jobs/my-song

# 3. Transcribe the vocal stem (word timestamps)
smule-auto transcribe --job jobs/my-song

# 4. Align lyrics and produce timing.json
smule-auto align --job jobs/my-song

# 5. Build structure segments
smule-auto structure --job jobs/my-song

# 6. Optional local review page
smule-auto review --job jobs/my-song --open

# 7. Validate the staging payload without opening a browser
smule-auto stage --job jobs/my-song --dry-run

# 8. Open Smule in Chrome, log in if needed, fill everything, stop at Structure
smule-auto stage --job jobs/my-song

#    >>> Review the open Chrome window. When satisfied, click Save in Smule. <<<
#    The tool waits for POST /s/upload/arr/save and then closes the browser.

# 9. Verify the saved arrangement against the server
smule-auto verify --job jobs/my-song
```

### What happens during `stage`

1. Chrome opens with a persistent profile (default
   `~/.smule-auto/chrome-profile`).
2. If you are not logged in, `stage` waits for Smule's login screen to finish
   rendering, then prints a manual-login prompt and waits (`login_timeout_sec`,
   default 600 seconds). Log in to Smule in that Chrome window. You should see
   `Login detected.` and `Upload page ready (logged in).` before the upload
   starts. The session is reused on later runs.
3. It uploads **only** `work/instrumental_upload.mp3`.
4. It fills title, artist, cover, language, genres, and tags.
5. It injects the final lyric text, timestamps, and default duet/group parts.
6. It pre-seeds structure segments and opens the Structure screen. It verifies
   the custom segments and `Selected` statuses are retained and does not let
   Smule's asynchronous auto-segmentation overwrite them.
7. It checks that a Save/Publish button is visible and enabled, prints
   `READY FOR HUMAN REVIEW`, and waits for **you** to click Save.
8. It captures `POST https://www.smule.com/s/upload/arr/save` and writes
   `work/save_response.json`.
9. It closes the browser and tells you to run `verify`.

`stage` never clicks Save. If the Save button is missing/disabled or the
structure state is overwritten, it stops with an error and saves
`work/stage_error.png` and `work/stage_error.json` for diagnosis.

### One-command flow

`run` performs the whole pipeline:

```bash
# Stop after review; do not open Smule
smule-auto run --job jobs/my-song --offline --no-open

# Self-contained review page for sandboxed HTML preview panes
smule-auto run --job jobs/my-song --offline --embed-audio

# Full flow: prep -> transcribe -> align -> structure -> review -> stage -> verify
smule-auto run --job jobs/my-song
```

`run` opens `review.html` before staging unless `--no-open` is passed. It then
stages, waits for your manual Save, and verifies. `--embed-audio` embeds the
instrumental in `review.html` so the audio player also works in preview panes
that cannot load sibling files. Use individual commands when iterating on
timing, splits, or sections so you do not repeat ASR.

---

## Step-by-step commands

Every command except `doctor` and `init` takes `--job <job-dir>`. The job
directory contains `job.json`; if you pass the path to `job.json` directly it is
also accepted.

### `doctor`

```bash
smule-auto doctor
smule-auto doctor --job jobs/my-song
```

Checks Python, ffmpeg/ffprobe, Python packages, Chrome, and optionally a job's
inputs and work artifacts. Missing required dependencies exit non-zero; missing
Chrome and not-yet-created work files are warnings.

### `init`

```bash
smule-auto init --job jobs/my-song \
  --title "My Song" \
  --artist "My Artist" \
  --instrumental "path/to/instrumental.wav" \
  --vocals "path/to/vocals.wav" \
  [--lyrics "path/to/lyrics.txt"] \
  [--original "path/to/original-song.flac"] \
  [--cover "path/to/cover.jpg"] \
  --language ms \
  --genre "Malay Pop=632" \
  --tag malay \
  [--copy-inputs] \
  [--force]
```

- `--instrumental` and `--vocals` are required.
- `--lyrics` is optional. Plain text, one lyric line per line.
- `--original` is optional and can supply embedded cover art if `--cover` is
  omitted.
- `--cover` is optional if the original or another input has embedded art.
- `--language`: Whisper/Smule language code (`ms`, `id`, `en`, `auto`, or
  another code). Default `ms`.
- `--genre`: repeatable; `"Label=ID"` avoids an online lookup. If you omit the
  ID, `stage`/`--dry-run` queries Smule's genre autocomplete endpoint.
- `--tag`: repeatable or comma-separated; each tag max 25 chars, CSV max 255.
- `--copy-inputs`: copies inputs into `<job>/inputs/` and stores relative paths.
- `--profile-dir`, `--channel`, `--headless`, `--login-timeout`,
  `--save-timeout`: browser/staging options saved into `job.json`.
- `--model`, `--device`, `--compute-type`, `--model-dir`, `--prompt`:
  Whisper options.
- `--upload-bitrate`, `--max-upload-mb`, `--max-audio-duration`,
  `--no-auto-split`, `--max-line-chars`, `--p-min`, `--match-threshold`:
  preparation/alignment options.

The manifest is written to `<job>/job.json`. See
`examples/job.example.json` for the full schema.

### `prep`

```bash
smule-auto prep --job jobs/my-song
```

- Encodes the instrumental to `work/instrumental_upload.mp3` at the configured
  bitrate (default 160 kbps), automatically lowering the bitrate down to 64 kbps
  if needed to stay under 5 MiB. An already-small MP3 at or below the target
  bitrate is copied unchanged.
- Converts the vocal stem to `work/vocals16k.wav` (16 kHz mono) for alignment
  only. It is never uploaded.
- Extracts/provides `work/cover.jpg` or similar.
- Copies supplied lyrics to `work/lyrics.source.txt` and `work/lyrics.txt`.
- Writes `work/metadata.json`.

### `transcribe`

```bash
smule-auto transcribe --job jobs/my-song
```

Runs faster-whisper on `work/vocals16k.wav` with word timestamps.

- If lyrics were supplied, they are used as the Whisper initial prompt (first
  900 characters) and remain canonical in `work/lyrics.txt`. The ASR draft is
  saved separately as `work/lyrics.draft.txt`.
- If no lyrics were supplied, the ASR draft is written to
  `work/lyrics.draft.txt` and `work/lyrics.txt`. Review/edit
  `work/lyrics.txt` before running `align`.
- Outputs: `work/words.json`, `work/asr_segments.json`, `work/transcript.txt`,
  `work/lyrics.draft.txt`, `work/transcribe.json`.

### `align`

```bash
smule-auto align --job jobs/my-song
smule-auto align --job jobs/my-song --p-min 0.30 --match-threshold 0.60
```

Aligns source lines in `work/lyrics.txt` against ASR words using dynamic
programming, computes confidence/voiced flags, applies source overrides and
splits, and writes final Smule timing.

Outputs:

- `work/alignment.json` — source-line alignment, tokens, and match details
- `work/timing.source.json` — source timing before final wrapping
- `work/timing.json` — final Smule lines with timestamps and review flags
- `work/lyrics.final.txt` — final line texts (one per Smule lyric line)
- `work/lyrics_check.json` — coverage, review flags, warnings
- `work/timing.lrc`, `work/timing.srt` — optional exports
- `work/splits.applied.json` — applied splits and timing adjustments

`--no-split` is diagnostic: it disables wrapping/splitting. Use normal `align`
or `split` for staging.

### `split`

```bash
smule-auto split --job jobs/my-song
```

Re-applies `splits.json`, auto-wrapping, and `final_overrides.json` using the
existing `work/alignment.json` and `work/metadata.json` without rerunning ASR.
Use this after editing `splits.json` or `final_overrides.json`.

`split` does **not** re-read `overrides.json`; source overrides are applied by
`align`, so re-run `align` after changing `overrides.json`.

### `structure`

```bash
smule-auto structure --job jobs/my-song
smule-auto structure --job jobs/my-song --sections examples/pasti/sections.json
smule-auto structure --job jobs/my-song --group-size 4 --intro-min-start 6
```

Builds `work/structure.json` from `work/timing.json`.

- If `<job>/sections.json` exists, it is used. Otherwise `--sections <file>`
  can supply one. Otherwise `job.json`'s `sections` field can be used.
- If none is supplied, heuristic sections are generated and written to
  `work/sections.suggested.json`. Copy/edit it to `<job>/sections.json` for
  better labels and re-run `structure`.
- Every final lyric line must be covered exactly once, in ascending order.
- Every segment must be at least 1 second long. The first segment starts at
  `0.0`; the last ends at the audio duration.

### `review`

```bash
smule-auto review --job jobs/my-song
smule-auto review --job jobs/my-song --open
smule-auto review --job jobs/my-song --embed-audio
```

Generates a local review page at `work/review.html` with the upload audio,
line-by-line timing, confidence/flags, and structure chips. Use it to spot
timing problems before staging. The Smule UI is still the final source of truth
before Save.

By default the page links to the sibling `instrumental_upload.mp3`; that works
when opened directly in Chrome or another browser, but sandboxed HTML preview
panes may not resolve sibling files. Pass `--embed-audio` to embed the MP3 as a
base64 data URI so `review.html` is fully self-contained (larger file, plays in
preview panes too). `run` accepts the same `--embed-audio` flag.

### `stage`

```bash
smule-auto stage --job jobs/my-song --dry-run
smule-auto stage --job jobs/my-song
smule-auto stage --job jobs/my-song --login-timeout 600 --save-timeout 900
smule-auto stage --job jobs/my-song --headless   # only with an already logged-in profile
```

- `--dry-run` validates all work files, limits, structure, cover, lyrics, and
  prints a JSON summary without launching a browser. It may perform an online
  genre lookup if a genre id is missing.
- `--login-timeout` overrides `smule.login_timeout_sec`.
- `--save-timeout` overrides `smule.save_timeout_sec` (how long the tool waits
  for the human to click Save; default 900 seconds).
- `--headless` launches Chrome headless. A headless run fails immediately if the
  persistent profile is not logged in; run headed once to log in.

### `verify`

```bash
smule-auto verify --job jobs/my-song
smule-auto verify --job jobs/my-song --headless
```

Reads `work/save_response.json`, opens the saved arrangement edit page in the
persistent browser profile, and compares the server-side arrangement against
your local payload:

- title, artist, language id, genres, tags
- cover URL present
- audio size (optional if Smule omits the size field)
- lyric count, text, timestamps, duration
- segment count, types, bounds, climax flags

It also performs an optional public-page fetch check. Optional checks are
reported as warnings and do not fail verification. Results are written to
`work/verify.json`; required mismatches exit with code 1.

---

## End-to-end semi-automatic workflow

1. **Prepare inputs.** You need the instrumental and vocals stem; lyrics and
   cover are optional if cover art is embedded. Keep source lyrics as plain text
   with one line per lyric line.
2. **Create the job** with `smule-auto init ...`. Set the right language and at
   least one genre. Use `--genre "Label=ID"` if you already know the id.
3. **Run `prep`.** Confirm the encoded upload is under 5 MiB and the cover was
   found.
4. **Run `transcribe`.** If you did not supply lyrics, edit `work/lyrics.txt`
   now (fix spelling/line breaks); that edited text becomes canonical for
   alignment. If you supplied lyrics and want to correct them, edit
   `work/lyrics.txt` before `align`.
5. **Run `align`.** Read the printed table and `work/lyrics_check.json`.
   Fix flagged lines with `overrides.json`, `final_overrides.json`, or
   `splits.json`, then re-run `align`/`split` as appropriate.
6. **Run `structure`.** For best results, supply `<job>/sections.json` (or use
   the PASTI example as a reference) so sections match the song. Confirm the
   segment table has sensible boundaries.
7. **Run `review --open`.** Listen and scan for mis-timed lines or awkward
   splits. Fix locally and re-run `split`/`structure`/`review`.
8. **Run `stage --dry-run`.** This catches payload problems before touching
   Smule.
9. **Run `stage` (headed).**
   - First run only: log in manually in the opened Chrome window. Wait for
     `Login detected.` / `Upload page ready`.
   - The tool uploads the instrumental and fills the details, lyrics, timing,
     and structure.
   - When it prints `READY FOR HUMAN REVIEW`, inspect the open Chrome window:
     title, artist, cover, language, genre, tags, lyrics text, timing, and
     structure segments.
   - If anything is wrong, **do not click Save**. Fix locally and re-run. You
     can also inspect `work/stage_error.png`/`stage_error.json` if the tool
     stopped early.
   - If everything is right, **click Save in Smule yourself**. The tool waits
     for the Save response, writes `work/save_response.json`, and closes the
     browser.
10. **Run `verify`.** Check `work/verify.json`. Optional warnings are fine if
    the required checks pass. Do a quick playback spot-check in Smule or the app.

### First-time login and session reuse

`stage` and `verify` use a persistent Chrome profile:

- Default: `~/.smule-auto/chrome-profile`
- Override with `--profile-dir <dir>` at `init`, `smule.profile_dir` in
  `job.json`, or environment variable `SMULE_AUTO_PROFILE_DIR`
- Browser channel: `smule.channel` (`chrome` by default)
- Chrome sandbox: enabled by default on Windows (`smule.chromium_sandbox`
  defaults to `null`, which means auto: `true` on Windows, `false` on
  POSIX/root-container setups). This avoids Playwright's `--no-sandbox` flag
  and Chrome's "unsupported command-line flag" infobar. Set
  `"chromium_sandbox": true` or `false` in `job.json` under `smule` to force it.

Protect this profile directory: it contains your Smule session. Do not commit
it or share it. No passwords are stored in `job.json` or work files.

#### What a successful login looks like

Run `stage` headed (omit `--headless`) and keep the terminal and Chrome window
open while logging in. The terminal should print, in order:

```text
Opening https://www.smule.com/s/upload ...
Waiting for Smule's login screen to finish rendering...
====================================================================
MANUAL LOGIN REQUIRED
A Chrome window is open on Smule. Log in to your Smule account there.
If Google/Facebook/Apple sign-in opens a blank popup, try 'Sign in with Email' instead.
...
Waiting up to 600 seconds for login to complete...
====================================================================
```

Then, after you log in in Chrome:

```text
Login detected.
Upload page ready (logged in).
...
```

The tool now uploads the instrumental and fills the upload through the
Structure screen. Do not click Save until it prints `READY FOR HUMAN REVIEW`
and you have checked the Smule page yourself.

#### If the login page looks blank or shows a Chrome warning

1. **Wait a few seconds.** Smule's login screen is a JavaScript app and can take
   several seconds to render on a slow connection. `stage` now waits for the
   login screen text before prompting, but Chrome may still be painting the
   page for a moment.
2. **Make sure the `--no-sandbox` warning is gone.** On Windows the tool now
   enables Chrome's sandbox by default, so Chrome should not show
   `You are using an unsupported command-line flag: --no-sandbox`.
   If you still see it, update your checkout and reinstall the editable package:
   - PowerShell:
     ```powershell
     git pull
     & 'C:\path\to\venv\Scripts\python.exe' -m pip install -e .
     ```
   - Command Prompt:
     ```bat
     git pull
     "C:\path\to\venv\Scripts\python.exe" -m pip install -e .
     ```
   Then re-run `stage`. If you are on Linux/root and need to override the
   setting, edit `job.json`:
   ```json
   "smule": {
     "chromium_sandbox": true
   }
   ```
   Use `false` only if Chrome cannot start with the sandbox in your environment.
3. **Try email login.** If clicking **Sign in with Google**, **Log in with
   Facebook**, or **Sign in with Apple** opens a blank popup or does nothing,
   close the popup and choose **Sign in with Email** in the same Chrome window.
   Enter your Smule email and password there; the session still saves to the
   persistent profile.
4. **Do not close the terminal.** Closing the terminal or Chrome cancels the
   waiting `stage` process. Re-run `stage` and log in again; the profile is
   reused, so you usually only need to log in once.
5. **If the browser window is stuck or was opened by an earlier run**, close
   that Chrome window and re-run `stage`. Only one process can use the
   persistent profile at a time.

#### If login times out or still fails

- Check the terminal for `Timed out after ... waiting for Smule login`.
- Increase the login wait:
  ```bash
  smule-auto stage --job jobs/my-song --login-timeout 1200
  ```
- Inspect `work/stage_error.png` and `work/stage_error.json` (saved when
  staging fails). They show the page URL, visible text, and a screenshot.
- To start with a clean Smule session, close Chrome and rename or remove the
  profile directory, then run `stage` again and log in manually:
  - PowerShell:
    ```powershell
    Rename-Item "$HOME\.smule-auto\chrome-profile" "chrome-profile.bak"
    ```
  - Command Prompt:
    ```bat
    ren "%USERPROFILE%\.smule-auto\chrome-profile" "chrome-profile.bak"
    ```
  Only do this if the profile is corrupted or you want to sign out; it
  removes the saved Smule session.
- `stage --headless` cannot perform first-time login. Run headed once, finish
  login, then later headless runs can reuse the saved profile.
- Never share your Smule password or the persistent profile directory with
  anyone; the profile contains your session cookies.

#### PowerShell and Command Prompt examples

PowerShell:

```powershell
cd 'C:\path\to\smule-auto'
& 'C:\path\to\venv\Scripts\python.exe' -m smule_auto stage --job 'D:\jobs\my-song'
```

Command Prompt:

```bat
cd /d "C:\path\to\smule-auto"
"C:\path\to\venv\Scripts\python.exe" -m smule_auto stage --job "D:\jobs\my-song"
```

Once the package is installed, `smule-auto stage --job "D:\jobs\my-song"` also
works identically in both shells after activating the virtual environment.

---

## Language guide

Language affects three parts of the pipeline: Whisper's language setting (for
word timestamps), matching normalization/aliases, and the Smule language
metadata. Audio preparation, Smule line wrapping, timing, and structure work
the same way for every language.

### Malay / Indonesian (primary target)

```bash
smule-auto init ... --language ms     # Malay
smule-auto init ... --language id     # Indonesian
smule-auto init ... --language auto   # let Whisper detect
```

Normalization is language-aware but only affects matching, never displayed
lyrics. It applies Unicode NFKD/casefold, Latin accent folding, punctuation
stripping, repeated-character collapse, and built-in alias maps. Examples:

- Malay/Indonesian: `tak`/`tidak`/`gak`/`nggak`, `yg` → `yang`,
  `dgn` → `dengan`, `tuk` → `untuk`, `karna` → `karena`,
  `gimana` → `bagaimana`, `namunku` → `namun`, `relaku` → `rela`, etc.
- English: `gonna` → `going`, `wanna` → `want`, contractions and accents.
- Other Latin-script languages fall back to accent folding and basic
  normalization.

Custom aliases: create `<job>/aliases.json`, either flat or language-scoped:

```json
{
  "ms": {
    "xde": "tidak",
    "akuu": "aku"
  },
  "en": {
    "gonna": "going"
  }
}
```

Custom alias values are passed through the built-in language alias map, so
`"xde": "tidak"` canonicalizes to `tak` for Malay. See
`examples/aliases.example.json`.

### English

```bash
smule-auto init ... --language en
```

Works with the same flow. Smule language selection uses `en` (or set
`smule.language` explicitly if the list differs).

### Other languages

- `--language` accepts Whisper language codes; `auto` lets Whisper detect.
  Locale variants such as `ms-MY` or `en_US` are normalized to their base code
  (`ms`, `en`) for Whisper, alias maps, and Smule language matching.
- Whisper coverage and Smule's language list are both constraints. If Whisper
  detects a code that Smule does not list, set `smule.language` in `job.json`
  to a Smule-supported id or name, or pass `--language-name` as a hint.
- CJK text is tokenized into characters as a fallback, so alignment can still
  work without spaces. Other scripts use word-level tokens.
- Without a built-in alias map, matching relies on accent folding and
  similarity. Add custom aliases for slang/spelling variants.
- Verify your target language with a short test job before uploading a full
  song; Smule's UI and language list may change.

`smule.language` in `job.json` can override the Smule language independently
from the Whisper language. If `language` is `auto`, `stage` uses the language
detected in `work/transcribe.json` or `work/alignment.json`.

---

## Timing and alignment fixes

Review `work/timing.json` (0-based line indices), `work/lyrics_check.json`,
`work/lyrics.final.txt`, and the review page. A line is flagged for review when
it has no ASR match, confidence below `conf_min`, fewer than `min_hits` matched
words, or no vocal energy at its timestamp (`voiced=false`).

All override/split/alias files live at the **job root** (`<job>/...`), not in
`work/`.

### `overrides.json` — source-line start times

Fixes the start time of a **source** lyric line before splitting. Applied by
`align`.

```json
{
  "0": 13.6,
  "12": {"ts": 45.2}
}
```

- Keys are 0-based source line indices (lines in `work/lyrics.txt`).
- Values are seconds or `{"ts": seconds}` / `{"time": seconds}`.
- Also accepts a list: `[{"line": 0, "ts": 13.6}]`.
- Re-run `align` after editing (then `split`/`structure` as needed).

### `splits.json` — force line breaks

Forces how a source line is split into Smule lines. Applied by `align` and
`split`.

```json
{
  "8": ["first half of the source line", "second half of the source line"]
}
```

Accepted shapes:

```json
{"8": ["part one", "part two"]}
{"exact source line text": ["part one", "part two"]}
[{"line": 8, "parts": ["part one", "part two"]}]
[{"text": "exact source line text", "parts": ["part one", "part two"]}]
{"splits": [{"line": 8, "parts": ["part one", "part two"]}]}
```

Rules:

- Integer indices are 0-based source lines.
- Text keys match exact source line text and apply to every occurrence.
- Parts must preserve the same words in the same order, only changing line
  breaks. Each part must fit Smule's limit (40 UTF-16 code units by default).
- Auto-splitting uses Smule's optimal word-wrap algorithm when a line is over
  the limit.
- Re-run `split` after editing; ASR is not rerun.

### `final_overrides.json` — final Smule-line start times

Fixes the start time of a **final/Smule** line after splitting. Applied by
`align` and `split`.

```json
{
  "4": 41.46,
  "5": 48.22,
  "35": 195.19
}
```

- Keys are 0-based final line indices (`work/timing.json` / `lyrics.final.txt`).
- Values are seconds or `{"ts": seconds}`; list form is also accepted.
- Re-run `split` after editing.
- The tool enforces strictly increasing timestamps with `min_gap` (default
  0.5s). If an override conflicts with a neighboring line, later lines may be
  pushed forward; check `work/splits.applied.json` and `work/lyrics_check.json`.

### `sections.json` — song structure

```json
{
  "sections": [
    {"type": "Intro", "label": "Intro", "lines": [0]},
    {"type": "Verse", "label": "Verse 1", "lines": [1, 2, 3, 4]},
    {"type": "Chorus", "label": "Chorus 1", "start_line": 5, "end_line": 10}
  ]
}
```

- Allowed types: `Intro`, `Verse`, `PreChorus`, `Chorus`, `Bridge`, `Outro`,
  `Miscellaneous`, `None`. Common aliases such as `pre-chorus`, `interlude`,
  `hook`, and `post-chorus` are normalized.
- Use `lines` (0-based final-line indices) or `start_line`/`end_line`
  (inclusive).
- Every final line must appear exactly once, in ascending order.
- Each segment must be at least 1 second. A segment ends at the next segment's
  first line timestamp; the final segment ends at the audio duration.
- `label` is local metadata only; Smule receives segment type, start, end,
  climax, and tags.
- See `examples/pasti/sections.json` for the verified 11-segment structure of
  the PASTI reference (45 final lines).

Without `sections.json`, `structure` uses a simple heuristic (optional Intro
when the first line starts at/after `intro_min_start`, then groups of
`group_size` lines alternating Verse/Chorus/Bridge) and writes
`work/sections.suggested.json`.

### PASTI reference example

`examples/pasti/` contains only non-lyric metadata for the validated PASTI
reference case:

- `sections.json` — 11 segments over 45 final lines
- `final_overrides.json` — final-line timing fixes `{"4": 41.46, "5": 48.22,
  "35": 195.19}` for the 45-line output

`examples/overrides.example.json` shows the source-line intro fix
(`{"0": 13.6}`). To reproduce the reference timing, copy
`examples/overrides.example.json` to `<job>/overrides.json` before `align`,
copy `examples/pasti/final_overrides.json` to `<job>/final_overrides.json`
and `examples/pasti/sections.json` to `<job>/sections.json` after `align`,
then re-run `split` and `structure`. These files contain no lyrics.

---

## Job directory layout

```text
<job>/
  job.json                  # manifest: metadata, inputs, options, browser settings
  sections.json             # optional: your structure definition
  overrides.json            # optional: source-line start overrides
  splits.json               # optional: forced line splits
  final_overrides.json      # optional: final-line start overrides
  aliases.json              # optional: custom matching aliases
  inputs/                   # optional: copied inputs (--copy-inputs)
  work/
    metadata.json
    instrumental_upload.mp3 # the ONLY audio uploaded to Smule
    vocals16k.wav           # alignment only, never uploaded
    cover.jpg / cover.png
    lyrics.source.txt       # supplied lyrics copy (if any)
    lyrics.txt              # canonical alignment input (editable before align)
    lyrics.draft.txt        # ASR draft
    words.json              # Whisper word timestamps
    asr_segments.json
    transcript.txt
    transcribe.json
    alignment.json
    timing.source.json
    timing.json             # final Smule timing
    lyrics.final.txt
    lyrics_check.json
    timing.lrc
    timing.srt
    splits.applied.json
    sections.suggested.json # when structure used heuristics
    structure.json
    review.html             # local review page
    save_response.json      # captured human Save response
    verify.json             # verification results
    stage_error.png/json    # only if staging failed
  logs/
```

Generated work files, media, local jobs, and browser profiles are ignored by
`.gitignore`. Do not commit them.

---

## Troubleshooting

| Problem | What to check / do |
| --- | --- |
| `doctor` fails on ffmpeg/ffprobe | Install ffmpeg and ensure both executables are on `PATH`. |
| `Could not launch Chrome` | Install Google Chrome, or run `playwright install chromium` and set `smule.channel` to `chromium` in `job.json`. |
| `Smule session is not logged in, and the browser is headless` | Run `stage` headed once and log in manually. The persistent profile is reused afterwards. |
| Login times out | Increase `--login-timeout` / `smule.login_timeout_sec`, or finish login in the open Chrome window. |
| Chrome shows `unsupported command-line flag: --no-sandbox` or the login page looks blank | Update to the latest version and retry; Windows now enables Chrome's sandbox by default, which removes the `--no-sandbox` infobar. If you are on Linux/root, set `smule.chromium_sandbox` explicitly in `job.json`. Wait a few seconds for the login screen to render, and if a social-login popup is blank, use **Sign in with Email** instead. |
| `Could not find Smule's Redux store` | Smule may still be loading or changed its frontend. Wait, retry, and inspect `work/stage_error.png/json`. |
| `Smule language ... was not found` | Set `smule.language` in `job.json` to an id/name printed in the error (the error lists available ids/examples). |
| Genre lookup fails or wrong genre | Set the id explicitly: `--genre "Malay Pop=632"` or edit `job.json` `genres` to `{"id": 632, "label": "Malay Pop"}`. |
| Upload too large | `prep` lowers MP3 bitrate automatically to 64 kbps; if still too large, shorten the instrumental or reduce `options.upload_bitrate_kbps`. Smule's configured cap is 5 MiB. |
| `Final lyric line ... Smule's max is 40` | Add a split in `splits.json` or re-run `split`/`align`; check `options.max_line_chars`. |
| Structure error: lines missing/duplicated/out of order | Make `sections.json` cover every final line exactly once in order. |
| Structure error: segment below 1s | Merge short sections or move boundaries; Smule requires at least 1s per segment. |
| Structure state did not retain injected segments | Smule changed `initializeStructure` behavior or an async regeneration won. Inspect `stage_error.png/json`; check the browser console. |
| Save button not found/enabled | Review the Structure screen; ensure no generated segments remain and the page finished loading. The tool never clicks Save; fix and retry. |
| `verify` reports optional warnings | Optional checks (public page fetch, missing audio size) do not fail `ok`; inspect `work/verify.json`. Required mismatches exit 1. |
| `verify` redirects to login | Log in with a headed run, or run `verify` without `--headless`. |
| Review audio will not play in an HTML preview pane | The default page links to sibling `instrumental_upload.mp3`, which sandboxed preview panes may not resolve. Run `review --embed-audio` (or `run --embed-audio`) to make `review.html` self-contained, or open `review.html` directly in Chrome. |
| Need a traceback | Set `SMULE_AUTO_DEBUG=1` before running the command. |

If staging fails after creating a partial Smule upload, the tool does not delete
anything on Smule. Re-running `stage` uploads again; review the browser and your
Smule drafts before saving.

---

## Tests

```bash
python -m unittest discover -s tests -v
python -m compileall -q smule_auto tests
```

Tests cover language normalization/aliases/wrapping, structure validation and
auto sections, alignment/overrides/splits, CLI payload dry-runs, example JSON
files, and fake-page staging logic (pre-seed order, late generation, headless
login). They do not require a Smule login and do not perform live uploads.

CI runs the same checks on Ubuntu with Python 3.10, 3.11, and 3.12 via
`.github/workflows/ci.yml`. See `CONTRIBUTING.md` for development setup and PR
guidelines.

---

## Publishing to a repository

The reference repository is published at
<https://github.com/marzfarfan/smule-auto>. To publish your own copy or fork:

1. **Check for private/generated files before committing.**

   Start from a clone of your target repository, or from a downloaded copy of
   this folder with `git init -b main`. Then inspect:

   ```bash
   git status --ignored
   ```

   Ensure `jobs/`, `work/`, `*.mp3`, `*.wav`, `review.html`,
   `save_response.json`, `verify.json`, browser profiles, and any lyric files or
   credentials are not staged. `.gitignore` already excludes these patterns.
   `examples/` contains only JSON templates/metadata and no lyrics or audio.

2. **Update project metadata if desired.**

   - `pyproject.toml`: package name, authors, description, and `[project.urls]`
     (currently pointing to the reference repository)
   - `LICENSE`: copyright holder/year (MIT is included as a default)
   - `README.md`: repository/contact details and CI badge URL
   - `CONTRIBUTING.md`: project-specific contribution notes if desired

3. **Commit locally.**

   ```bash
   git add .
   git status
   git commit -m "Initial commit: smule-auto semi-automated upload pipeline"
   ```

4. **Create an empty repository and push.**

   With GitHub CLI:

   ```bash
   gh repo create <your-user>/smule-auto --public --source . --remote origin --push
   ```

   Or manually:

   ```bash
   # Create an empty repo on GitHub/GitLab first, then:
   git remote add origin https://github.com/<your-user>/smule-auto.git
   git push -u origin main
   ```

5. **Verify the published repo.** Clone it into a fresh directory and run:

   ```bash
   python -m venv .venv
   # activate venv
   pip install -r requirements.txt
   pip install -e .
   smule-auto doctor
   python -m unittest discover -s tests -v
   ```

   On GitHub, the `CI` workflow should run the same tests automatically after
   the first push; a red CI run usually means a packaging or dependency issue.

Do not commit the local `jobs/` folder, Smule browser profile, cookies, API
tokens, or downloaded Whisper models. If you keep a handoff/upload record,
remove personal or account-specific details before publishing it.

---

## Project layout

```text
smule-auto/
  .github/
    workflows/
      ci.yml          # unit tests + compile check on Python 3.10-3.12
  smule_auto/
    __init__.py
    __main__.py
    cli.py            # argparse commands and run orchestration
    config.py         # job manifest creation/loading
    constants.py      # Smule limits, routes, defaults
    util.py           # JSON/BOM-safe helpers, logging, formatting
    text.py           # normalization, aliases, tokenization, Smule wrap
    audio.py          # ffprobe/ffmpeg prep, cover extraction, metadata
    transcribe.py     # faster-whisper word timestamps
    alignment.py      # DP alignment, splits, overrides, exports
    structure.py      # sections validation, auto sections, segments
    review.py         # local review.html generator
    smule.py          # Playwright staging, Save capture, verification
  tests/              # unit tests (offline, no Smule login)
    test_examples.py  # validates example JSON and PASTI sections
    test_smule.py     # fake-page pre-seed/race/headless tests
  examples/
    job.example.json
    overrides.example.json
    splits.example.json
    final_overrides.example.json
    aliases.example.json
    pasti/
      sections.json
      final_overrides.json
  pyproject.toml
  requirements.txt
  .gitignore
  .editorconfig
  CONTRIBUTING.md
  LICENSE
  README.md
```

---

## Limitations and notes

- Smule has no public upload API. Staging and verification rely on Smule's web
  UI/private Redux state and may break if Smule changes its frontend. Errors
  include `work/stage_error.png/json` to help diagnose changes.
- `stage` requires a real Chrome/Chromium session and a manual Save; it is not a
  headless unattended uploader.
- ASR quality depends on the vocal stem, language, and Whisper model. Always
  review flagged lines and the final Smule screens before saving.
- You are responsible for having the rights to upload the instrumental, cover
  art, and lyrics, and for following Smule's terms of service.
