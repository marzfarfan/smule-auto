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
- Google Chrome (used for the normal login window and the default Playwright channel; Chromium can be used for staging after login)
- Python packages from `requirements.txt`:
  - `numpy`
  - `mutagen`
  - `playwright`
  - `faster-whisper`
- Internet access on the first `transcribe` run to download the Whisper model
  (default `medium`, CPU `int8`).
- A Smule account and a browser session. No Smule credentials are stored by
  this tool; login happens manually in an ordinary (non-automated) Chrome
  window and the session lives in a persistent browser profile. That lets
  Google, Facebook, Apple, and email sign-in all work.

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

# 8. Optional: log in once in an ordinary Chrome window and close it.
#    If skipped, stage opens this window automatically when needed.
smule-auto login --job jobs/my-song

# 9. Fill everything in Smule, stop at Structure, and wait for your Save
smule-auto stage --job jobs/my-song

#    >>> Review the open Chrome window. When satisfied, click Save in Smule. <<<
#    The tool waits for POST /s/upload/arr/save and then closes the browser.

# 10. Verify the saved arrangement against the server
smule-auto verify --job jobs/my-song
```

### What happens during `stage`

1. The staging browser (Playwright) opens with a persistent profile (default
   `~/.smule-auto/chrome-profile`). Any saved `smule.com` page zoom in the
   profile is cleared before launch, so the window opens at 100% zoom with
   normal scrollbars.
2. If that profile has no logged-in Smule session, `stage` closes the staging
   browser and opens a **normal, non-automated Chrome window** using the same
   profile. Log in there with Google, Facebook, Apple, or email, then **close
   that normal Chrome window**. `stage` relaunches the staging browser, sees
   `Upload page ready (logged in).`, and continues. The login window wait uses
   `login_timeout_sec` (default 600 seconds), and the session is reused on
   later runs.
3. It uploads **only** `work/instrumental_upload.mp3`.
4. It fills title, artist, cover, language, genres, and tags.
5. It injects the final lyric text, timestamps, and default duet/group parts.
   One blank row is added between each consecutive `structure.json` section in
   the Smule payload, with aligned placeholder timestamp/part entries so the
   real lyric lines keep their exact timing and structure indices.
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

### `login`

```bash
smule-auto login --job jobs/my-song
smule-auto login --job jobs/my-song --timeout 1200
```

Opens an ordinary, non-automated Chrome window with the job's persistent
profile at Smule's upload page. Log in with Google, Facebook, Apple, or
**Sign in with Email**, then close that Chrome window completely. The cookies
are saved in the profile and the next `stage` or `verify` reuses them.

- You normally do not need to run this command: `stage` opens the same normal
  Chrome login window automatically when it finds no saved session.
- `--timeout` overrides `smule.login_timeout_sec` (default 600 seconds). If the
  window is still open at the deadline, finish logging in, close it, and run
  `stage` again.
- This command requires Google Chrome (or `SMULE_AUTO_CHROME` pointing to
  `chrome.exe`). It launches Chrome directly, without Playwright automation
  flags, so Google no longer rejects sign-in with *"This browser or app may not
  be secure."*

### `stage`

```bash
smule-auto stage --job jobs/my-song --dry-run
smule-auto stage --job jobs/my-song
smule-auto stage --job jobs/my-song --login-timeout 600 --save-timeout 900
smule-auto stage --job jobs/my-song --headless   # only with an already logged-in profile
```

- `--dry-run` validates all work files, limits, structure, cover, lyrics, and
  prints a JSON summary without launching a browser. The summary reports real
  lyric `line_count`, `section_gap_count`, and total `smule_line_count`. It may
  perform an online genre lookup if a genre id is missing.
- Do not insert blank lines manually into `work/lyrics.txt`, `lyrics.final.txt`,
  or `timing.json`; those files describe real lyric lines only. Section spacing
  is generated automatically in the Smule lyrics payload from
  `structure.json`, keeping blank rows, timestamps, and duet/group parts
  index-aligned.
- `--login-timeout` overrides `smule.login_timeout_sec`, including how long
  `stage` waits for you to close the normal Chrome login window.
- `--save-timeout` overrides `smule.save_timeout_sec` (how long the tool waits
  for the human to click Save; default 900 seconds).
- `--headless` launches the staging browser headless. A headless run fails
  immediately if the persistent profile is not logged in; run `stage` headed
  once, or run `smule-auto login`, to log in first.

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
- lyric row count (including blank section-gap rows), text, timestamps,
  duration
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
9. **Run `stage` (headed).** Optionally run `smule-auto login --job <job>`
   first.
   - First run only: if there is no saved Smule session, `stage` opens a normal
     Chrome window. Log in with Google, Facebook, Apple, or email, then close
     that window. `stage` relaunches its browser and prints
     `Upload page ready (logged in).`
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
   - While the staging window is waiting, **do not log in to Smule in another
     browser profile or another Chrome window**. That session is not attached
     to the staged upload and can replace the staging session. If Smule logs
     out or rejects Save, the tool keeps the staged upload open and refreshes
     the session in place through a temporary normal Chrome login window; log
     in there, close it, then click Save again in the original staging window
     if the Save was already rejected. Details are below.
10. **Run `verify`.** Check `work/verify.json`. Optional warnings are fine if
    the required checks pass. Do a quick playback spot-check in Smule or the app.

### First-time login and session reuse

`login`, `stage`, and `verify` use the same persistent Chrome profile:

- Default: `~/.smule-auto/chrome-profile`
  (on Windows, `C:\Users\<you>\.smule-auto\chrome-profile`)
- Override with `--profile-dir <dir>` at `init`, `smule.profile_dir` in
  `job.json`, or environment variable `SMULE_AUTO_PROFILE_DIR`
- Staging browser channel: `smule.channel` (`chrome` by default)
- Chrome sandbox for staging: enabled by default on Windows
  (`smule.chromium_sandbox` defaults to `null`, which means auto: `true` on
  Windows, `false` on POSIX/root-container setups). This avoids Playwright's
  `--no-sandbox` flag and Chrome's "unsupported command-line flag" infobar in
  the staging browser. Set `"chromium_sandbox": true` or `false` in `job.json`
  under `smule` to force it.

Protect this profile directory: it contains your Smule session. Do not commit
it or share it. No passwords are stored in `job.json` or work files.

#### Why login uses a normal Chrome window

Google rejects OAuth sign-in started inside Playwright/automation browsers with:

```text
Couldn't sign you in
This browser or app may not be secure.
```

Smule's **Sign in with Google** option therefore does not work reliably in the
browser Playwright launches for staging. The pipeline handles login in two
separate steps:

1. The staging browser (Playwright) checks the persistent profile. If it is
   already logged in, staging continues immediately.
2. If it is not logged in, `stage` closes the staging browser and launches
   **ordinary Google Chrome** with the same `--user-data-dir` profile. This
   window has no Playwright automation flags or connection, so Google,
   Facebook, Apple, and email sign-in all work normally.

The normal Chrome window is opened with `--user-data-dir=<profile>`,
`--new-window`, and Smule's upload URL. It does not use `--no-sandbox`,
`--headless`, `--enable-automation`, or remote debugging. You can run that step
by itself with `smule-auto login --job <job>` before running `stage`.

#### What a successful login looks like

Run `stage` headed (omit `--headless`) and keep the terminal and normal Chrome
window open while logging in. You may briefly see the automated staging window
open first; it closes automatically and then the normal Chrome window opens:

```text
Opening https://www.smule.com/s/upload ...
No saved Smule login was found. Switching to a normal Chrome window for login...
========================================================================
OPENING NORMAL CHROME FOR SMULE LOGIN
This window is not automated by Playwright, so Google sign-in should work.
Log in with Google, Facebook, Apple, or Sign in with Email.
Google 400 at accounts.google.com/gis_transform? Sign in at https://accounts.google.com
in a new tab of this window first, then retry Smule's Google button, or use email.
When you are logged in, CLOSE the Chrome window completely to continue.
Profile: C:\Users\you\.smule-auto\chrome-profile
Waiting up to 600 seconds for the normal Chrome window to close...
========================================================================
```

Log in in that normal Chrome window, wait until Smule shows you as logged in,
then **close the Chrome window completely**. The terminal continues:

```text
Normal Chrome login window closed. Reusing the saved profile with Playwright...
Opening https://www.smule.com/s/upload ...
Upload page ready (logged in).
```

`stage` then uploads the instrumental and fills the upload through the
Structure screen. Do not click Save until it prints `READY FOR HUMAN REVIEW`
and you have checked the Smule page yourself.

Note: closing the normal Chrome window before you finish logging in is
detected. `stage` relaunches its browser, still finds no session, and exits
with `Still not logged in after the normal Chrome login window closed.` Run
`stage` again (or `smule-auto login --job <job>` first) and close Chrome only
after login succeeds.

#### Keeping the session attached to the staged upload

Smule ties the staged upload page to the browser session in the persistent
profile. Logging in to Smule in a different browser, a different Chrome
profile, or another Chrome window does **not** move the upload to that session.
Worse, a new login can replace the old session, so clicking Save in the
staging window produces no saved arrangement or saves nothing to any account.

The staging flow guards against this in four places:

1. **Profile exclusivity.** Before launching Playwright or the normal login
   window, the tool refuses to run if another Chrome process already holds the
   persistent profile. The error names the profile path and tells you to close
   every Chrome window using that profile. Only one Chrome process can use the
   persistent profile at a time.
2. **Check at upload preparation.** `stage` verifies the Redux
   `loginState.isLoggedIn` flag (not just the upload page being present) when
   the upload page opens and again immediately before uploading the
   instrumental. A logged-out or login-route page is never uploaded.
3. **Check before and during the Save wait.** The login state is verified
   before the `READY FOR HUMAN REVIEW` wait starts and periodically while
   waiting. The staged browser prints the signed-in Smule handle when known
   (`Signed in to Smule as @handle ...`). The wait log also warns not to sign in
   from another browser while the window is open.
4. **In-place recovery after logout or a rejected Save.** If Smule logs out,
   redirects to `/user/login`, or rejects Save with HTTP 401/403 (or a
   login/session error body), the tool leaves the original staging page open
   and starts a temporary normal Chrome window with a throwaway profile. Log in
   to the Smule account that should own the upload there, using Google,
   Facebook, Apple, or email, and close that Chrome window. The tool reads the
   decrypted Smule cookies from the closed temporary profile, injects only
   Smule's cookies into the running staging browser, deletes the temporary
   profile, and resets the Save wait timer. The original upload page is never
   closed or reloaded.

```text
========================================================================
SMULE SESSION LOST - PRESERVING THE STAGED UPLOAD
The staged upload remains open in the original staging browser window.
Do NOT log in from another browser or another Chrome profile: Smule will not
attach that session to this staged upload and may replace the old session.
A normal Chrome window with a temporary login profile will open instead.
Log in to the Smule account that should own this upload, then CLOSE that window.
The finished login cookies will be copied into the staging browser automatically.
========================================================================
```

If the rejected Save happened after you clicked Save, the original staging
window is brought back to the front after recovery; click **Save** there again.
Only Smule's cookies are transferred; the temporary login profile is removed
afterwards. If you prefer to log in before starting, run `smule-auto login
--job <job>` first and close its normal Chrome window.

Recovery diagnostics:

- `work/save_auth_error.json` is written when a Save response looks like a
  logged-out/auth failure. It records the HTTP status, request URL, response
  URL, and body preview for troubleshooting.
- `work/save_response.json` is the final captured Save response. If recovery
  succeeds after a rejected Save, it is overwritten by the successful retry.
  If recovery fails, it holds the rejected response and `stage` exits with
  `Smule Save was rejected with HTTP ... because the Smule session is no
  longer logged in`.
- `work/stage_error.png` and `work/stage_error.json` capture the browser page
  if staging stops for any other reason.
- In-place recovery is skipped for headless runs because there is no visible
  window to log in to.

#### If the login window looks blank or sign-in fails

1. **Wait a few seconds.** Smule's login screen is a JavaScript app and can
   take several seconds to render on a slow connection. The normal Chrome
   window is a real Chrome window, so it does not show the Playwright infobar.
2. **If Google still says "This browser or app may not be secure",** you are
   probably still on an older checkout that logs in inside the Playwright
   window, or a stale automated Chrome window is open. Update and reinstall:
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
   Close any leftover Smule/automation Chrome windows, then run
   `smule-auto login --job <job>` or `stage` again. The login window should be
   a normal Chrome window whose title bar does not say it is being controlled
   by automated software.
3. **If Google shows `Error 400` at `accounts.google.com/gis_transform`,**
   Smule's Google Identity Services popup is failing because this dedicated
   Chrome profile has no Google session yet. You have two options:
   - **Google:** In the same normal Chrome window, open a new tab, go to
     `https://accounts.google.com`, and sign in to Google there. Return to the
     Smule tab, refresh, and click **Sign in with Google** again.
   - **Email:** Close the error popup and choose **Sign in with Email**. Enter
     your Smule email and password, or use **Forgot password** to set one if
     the account was originally created with Google.
4. **If a social-login popup is blank or blocked,** allow popups for
   `smule.com` in normal Chrome or choose **Sign in with Email** in the normal
   Chrome window. Enter your Smule email and password; the session saves to the
   same persistent profile.
5. **Do not close the terminal while the normal Chrome login window is open.**
   Closing the terminal cancels `stage`. Close only the Chrome window, after
   you finish logging in.
6. **If the profile is locked or a stale Chrome window is open,** close every
   Chrome window using the Smule profile and run `stage` again. Only one Chrome
   process can use the persistent profile at a time.
7. **If Chrome is installed in a custom location,** set
   `SMULE_AUTO_CHROME` to the full path of `chrome.exe` before running `login`
   or `stage`.
8. **If the session is logged out or replaced while a staged upload is open,**
   keep the original staging window open and use the temporary normal Chrome
   login window that the tool opens. Log in there and close it; the session is
   copied into the staging browser and the upload is preserved. Do not try to
   rescue the upload by logging in with another browser, another Chrome
   profile, or the default Chrome window. If the Save click was already
   rejected, click Save again in the original staging window after recovery.

#### If login times out or still fails

- Check the terminal for
  `Timed out after ... waiting for the normal Chrome login window to close`.
- Increase the login wait:
  ```bash
  smule-auto login --job jobs/my-song --timeout 1200
  # or
  smule-auto stage --job jobs/my-song --login-timeout 1200
  ```
  If the deadline passes, the normal Chrome window stays open; finish logging
  in, close it, then run `stage` again.
- `work/stage_error.png` and `work/stage_error.json` are saved when a staging
  page error occurs after login; they are not created when the normal Chrome
  login window merely times out. They show the page URL, visible text, and a
  screenshot.
- If Save is rejected because the Smule session was replaced or logged out,
  also inspect `work/save_auth_error.json`; `work/save_response.json` contains
  the final Save attempt. The terminal log shows whether in-place recovery ran
  and whether the temporary login profile produced Smule session cookies.
- To start with a clean Smule session, close normal Chrome and rename or remove
  the profile directory, then run `smule-auto login` or `stage` again and log in
  in the normal Chrome window:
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
- `stage --headless` and `verify --headless` cannot perform first-time login.
  Run `smule-auto login --job <job>` (or headed `stage`) once, then later
  headless runs can reuse the saved profile.
- Never share your Smule password or the persistent profile directory with
  anyone; the profile contains your session cookies.

#### PowerShell and Command Prompt examples

PowerShell:

```powershell
cd 'C:\path\to\smule-auto'
& 'C:\path\to\venv\Scripts\python.exe' -m smule_auto login --job 'D:\jobs\my-song'
& 'C:\path\to\venv\Scripts\python.exe' -m smule_auto stage --job 'D:\jobs\my-song'
```

Command Prompt:

```bat
cd /d "C:\path\to\smule-auto"
"C:\path\to\venv\Scripts\python.exe" -m smule_auto login --job "D:\jobs\my-song"
"C:\path\to\venv\Scripts\python.exe" -m smule_auto stage --job "D:\jobs\my-song"
```

Once the package is installed, `smule-auto login --job "D:\jobs\my-song"` and
`smule-auto stage --job "D:\jobs\my-song"` also work identically in both shells
after activating the virtual environment.

If you ever see a Chrome `--no-sandbox` warning during staging (not in the
normal login window), update to the latest version as above. On Linux/root you
can override the staging sandbox setting in `job.json`:

```json
"smule": {
  "chromium_sandbox": true
}
```

Use `false` only if the staging browser cannot start with the sandbox in your
environment.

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
| `Smule session is not logged in, and the browser is headless` | Run `smule-auto login --job <job>` (or headed `stage` once), log in and close the normal Chrome window. The persistent profile is reused afterwards. |
| Login times out | Increase `--timeout` for `login` or `--login-timeout` for `stage` / `smule.login_timeout_sec`, finish login in the normal Chrome window, close it, and rerun `stage`. |
| Google shows `Couldn't sign you in` / `This browser or app may not be secure` | Log in only in the normal Chrome window opened by `login` or `stage`, not in the Playwright staging window. Update to the latest checkout if you still see the old in-browser waiting flow. Fallback: **Sign in with Email**. |
| Normal Chrome login window does not open | Install Google Chrome or set `SMULE_AUTO_CHROME` to `chrome.exe`. Ensure no other Chrome process is using the same persistent profile. |
| Staging Chrome shows `unsupported command-line flag: --no-sandbox` | Update to the latest version; Windows enables the staging sandbox by default, which removes the infobar. On Linux/root, set `smule.chromium_sandbox` explicitly in `job.json`. The normal Chrome login window never uses Playwright's flags. |
| Staging Chrome looks tiny or has no vertical scrollbar | The tool now clears saved `smule.com` zoom from the persistent profile so the browser opens at 100% and shows normal scrollbars. If you change zoom manually in the staging browser, press `Ctrl+0` to return to 100%, then re-run `stage`. A page that fits the window has no scrollbar until its content is taller than the viewport. |
| Normal Chrome login page looks blank | Wait a few seconds for Smule's JavaScript login screen to render. If a Google/Facebook/Apple popup is blocked or blank, allow popups for `smule.com` or choose **Sign in with Email**. |
| Google popup shows `Error 400` at `accounts.google.com/gis_transform` | The dedicated Smule Chrome profile has no Google session. In the same normal Chrome window open a new tab, sign in at `https://accounts.google.com`, return to Smule, refresh, and retry Google. Or click the error popup's X and use **Sign in with Email** / **Forgot password**. |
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
| `verify` redirects to login | Run `smule-auto login --job <job>`, log in in normal Chrome, close it, then retry `verify`. |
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
files, fake-page staging logic (pre-seed order, late generation, headless
login), and the normal-Chrome login flow (clean Chrome flags, close/timeout
handling, and automatic stage retry). They do not require a Smule login and do
not perform live uploads.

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
