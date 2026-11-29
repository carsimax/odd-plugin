"""Bench tests import `bench.odd_bench` from the repository root (the bench is not part of the installed package); this directory is
deliberately not a package (a `tests/bench` package would shadow the real `bench`), so every test module here has a unique basename."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
