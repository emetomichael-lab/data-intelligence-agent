"""Entry point that works from any working directory (Task Scheduler, cron, Actions)."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ.setdefault("DIA_ROOT", str(HERE))
sys.path.insert(0, str(HERE))

from dia.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
