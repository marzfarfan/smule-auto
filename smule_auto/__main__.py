"""Allow `python -m smule_auto ...`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
