"""python -m jobs learned, python -m jobs undo: what the Improvement Manager has learned on this computer, and the way back.

The work is Job Finder's (its pipeline/learned.py and scripts/learned.py), in the newest copy that is here. It remembers in /work/learned."""

import subprocess
import sys
from pathlib import Path

from . import collect, discover, finder, practice


def home() -> Path:
    return practice.WORK / "learned"


def command(*args) -> int:
    for code in (discover.CODE, collect.LIVE, finder.JOB_FINDER):  # the first two are fetched new every few hours
        script = code / "scripts" / "learned.py"
        if script.exists():
            return subprocess.run([sys.executable, str(script), "--folder", str(home()), *map(str, args)]).returncode
    print("Job Finder's newest programs are not here yet. Run:  scraper start  and try again in an hour.")
    return 1
