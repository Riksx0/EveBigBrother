#!/usr/bin/env python3
"""Lanzador compatible con el nombre antiguo. Usa `python -m evebb`."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evebb.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
