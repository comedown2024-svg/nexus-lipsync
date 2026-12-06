#!/usr/bin/env python3
"""نقطة التشغيل: python3 run.py <command> [options]"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "talabat_leads"))

from cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
