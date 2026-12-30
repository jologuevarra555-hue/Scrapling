"""python -m jobs discover: finds the job sites of the employers that Job Finder does not collect yet, for as long as this box is on.

The work itself is Job Finder's (its scripts/look_up.py), taken new from GitHub before every turn, so it gets better without a new set-up
here. This only gives it the scraper to read with, a folder to remember things in, and time. What it finds goes to /work/found; the
courier brings that to GitHub, where it waits until it was checked. Nothing here changes what is collected."""

import fcntl
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import collect, finder, practice

HOME = practice.WORK / "find"  # its own folder: the collection is never in its way
CODE = HOME / "jobs"
FOUND = practice.WORK / "found"
STATE = HOME / "turn.json"
HOURS = 3  # one turn; then the newest lists and programs are fetched
REST = 5 * 60
QUIET = 12 * 3600  # when nobody is due
PARTS = ("/pipeline/", "/scripts/", "/discover/", "/sources.json")


def newest(code: Path = CODE, project: str = finder.PROJECT) -> None:
    finder.through_gateway()
    git = lambda *args: finder.git(code, *args)  # noqa: E731
    if not (code / ".git" / "HEAD").exists():
        shutil.rmtree(code, ignore_errors=True)
        code.mkdir(parents=True)
        git("init", "-q", ".")
        git("remote", "add", "origin", project)
        git("sparse-checkout", "set", "--no-cone", *PARTS)
    git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", "main")
    git("checkout", "-q", "-f", "--detach", "FETCH_HEAD")
    git("clean", "-fdq")


def one_turn() -> int:
    """In a program of its own, so each turn begins with the newest readers and a clean memory. 0: more to do, 4: nobody is due."""
    if not finder.start(HOURS):
        return 1
    from . import door
    from .memory import Memory

    door.memory = Memory(HOME / "memory.json")  # the collection has its own
    from scripts import look_up

    FOUND.mkdir(parents=True, exist_ok=True)
    done = look_up.run(
        finder.JOB_FINDER, FOUND, HOURS, parallel=int(os.environ.get("JF_PARALLEL") or 8), say=lambda s: print(s, flush=True)
    )
    return 0 if done else 4


def main(sleep=time.sleep) -> int:
    HOME.mkdir(parents=True, exist_ok=True)
    lock = open(HOME / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("It is already searching in another box.", flush=True)
        sleep(REST)
        return 1
    while True:
        try:
            newest()
        except (OSError, subprocess.SubprocessError) as e:
            print(f"GitHub cannot be reached ({e}). Trying again in five minutes.", flush=True)
            collect._write(STATE, {"problem": "GitHub cannot be reached. It tries again every five minutes."})
            sleep(REST)
            continue
        collect._write(STATE, {"searching": True})
        try:
            code = subprocess.run(
                [sys.executable, "-m", "jobs", "turn"],
                env={**os.environ, "JOB_FINDER": str(CODE)},
                timeout=(HOURS + 1) * 3600,
            ).returncode
        except subprocess.TimeoutExpired:  # a site that never lets go: what was done is saved, the rest comes next turn
            code = 0
        wait = QUIET if code == 4 else REST
        collect._write(STATE, {"searching": False, "code": code, "next": time.time() + wait})
        sleep(wait)


def status() -> None:
    turn, counts = collect._read(STATE), collect._read(FOUND / "found.json").get("counts") or {}
    if not turn and not counts:
        return
    if turn.get("problem"):
        print(f"New employers: PROBLEM: {turn['problem']}")
    if counts:
        every, left = counts.get("employers", 0), counts.get("not looked at yet", 0)
        good = sum(counts.get(k, 0) for k in ("ready", "empty", "read"))
        print(
            f"New employers: {every - left} of {every} looked at; {good} can be collected"
            f" ({counts.get('ready', 0)} have jobs now), {counts.get('watch', 0)} have a careers page and are looked at again every week."
        )
    if turn.get("code") == 4:
        print("Nobody is due right now. It looks again by itself.")
