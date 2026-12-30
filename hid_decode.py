"""Launcher shim for `hid_monitor.cli` (keeps `python3 hid_decode.py` working)."""

from pathlib import Path
import sys

_SRC = str(Path(__file__).resolve().parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from hid_monitor.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
