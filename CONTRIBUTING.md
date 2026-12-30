# Contributing

Thanks for improving `smule-auto`.

## Safety and scope

- This project is intentionally **semi-automatic**. Do not add code that clicks
  Smule's final Save button, bypasses review, or uploads a vocal stem.
- The instrumental is the only audio uploaded. The vocal stem is alignment-only.
- Never commit Smule credentials, cookies, browser profiles, downloaded media,
  job folders, work artifacts, or lyrics you do not have rights to publish.
- Keep browser automation changes defensive: Smule's UI and private Redux state
  can change without notice. Fail clearly and preserve `stage_error.png/json`.

## Development setup

```bash
git clone <your-fork>
cd smule-auto
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
smule-auto doctor
```

`ffmpeg` and `ffprobe` must be on `PATH` for real audio preparation. The unit
tests do not need a browser, ffmpeg, Whisper model, or Smule login.

## Tests

```bash
python -m unittest discover -s tests -v
python -m compileall -q smule_auto tests
```

CI runs the same checks on Python 3.10, 3.11, and 3.12. Add tests for new
behavior, especially:

- language normalization/aliases and locale codes
- timing overrides, forced splits, and section validation
- CLI validation and dry-run behavior
- fake-page staging logic (pre-seed order, late generation, headless login)
- normal-Chrome login flow (Chrome launch flags, close/timeout handling, stage retry)
- session guards and Save-wait recovery (profile lock detection, login checks
  before upload and during Save wait, cookie filtering/injection, auth-rejected
  Save retries, headless no-recovery behavior)

Live staging/verification cannot run in CI because it needs a real Smule
session. If you test it manually, use a throwaway job and do not attach account
data, cookies, or private media to an issue or pull request.

## Style

- Python 3.10+ with type hints where practical.
- Keep CLI/log output ASCII-friendly; HTML review output may use Unicode.
- Preserve the existing module boundaries:
  `text` for matching, `alignment` for timing, `structure` for segments,
  `smule` for browser staging.
- Prefer clear errors with a suggested next command over silent fallbacks.

## Pull requests

1. Keep changes focused and explain the user-visible effect.
2. Update `README.md` or examples when behavior changes.
3. Run the tests and compile check.
4. Confirm `git status` contains no jobs, media, profiles, credentials, or
   lyrics.
5. Describe how you tested browser changes and what could not be tested live.
