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
CONTACTS = practice.WORK / "contacts"  # private: the courier takes them to the owner's dashboard, never to GitHub
HOURS = 3  # one turn; then the newest lists and programs are fetched
CONTACT_HOURS = 1  # of those, at most this long for the contacts of employers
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
    end, how = (
        time.monotonic() + HOURS * 3600,
        {"parallel": int(os.environ.get("JF_PARALLEL") or 8), "say": lambda s: print(s, flush=True)},
    )
    done = contacts(how)
    done += look_up.run(finder.JOB_FINDER, FOUND, max(0.1, (end - time.monotonic()) / 3600), **how)
    return 0 if done else 4


def contacts(how: dict) -> int:
    """The published e-mail addresses and telephone numbers of employers (Job Finder's scripts/find_contacts.py): new job sites first."""
    try:
        from scripts import find_contacts

        return find_contacts.run(finder.JOB_FINDER, CONTACTS, CONTACT_HOURS, found=FOUND, **how)
    except Exception as e:  # finding job sites goes on without it
        print(f"The contacts were not looked up this time: {type(e).__name__}", flush=True)
        return 0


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


def _again(recheck: dict) -> str:
    """How far the second look at employers without a result is ("" when there is none)."""
    rows = [n for became in (recheck.get("now") or {}).values() for n in became.items()]
    every, left = sum(n for _, n in rows), sum(n for what, n in rows if what == "not yet")
    good = sum(n for what, n in rows if what in ("ready", "empty", "read"))
    return (
        f"Second look at employers that failed: {every - left} of {every} done; {good} of them can be collected after all."
        if every
        else ""
    )


def _learned(found: dict) -> str:
    """What the Improvement Manager remembers ("" before it has begun)."""
    learned, tests = found.get("learned"), found.get("experiments")
    parts = []
    if isinstance(learned, dict):
        tries = learned.get("attempts")
        tries = sum(n for n in tries.values() if isinstance(n, int)) if isinstance(tries, dict) else 0
        version = learned.get("version")
        parts += [f"version {version} is in use" if version else "nothing in use yet", f"{tries:,} attempts remembered"]
    if isinstance(tests, dict):
        why = " ".join(str(tests.get("paused") or "").split())[:150]
        parts.append(f"experiments PAUSED ({why})" if why else "experiments not paused")
    return f"Learned: {'; '.join(parts)}." if parts else ""


def status() -> None:
    found = collect._read(FOUND / "found.json")
    turn, counts = collect._read(STATE), found.get("counts") or {}
    looked = collect._read(CONTACTS / "contacts.json").get("counts") or {}
    if looked:
        print(
            f"Contacts: {looked.get('employers', 0) - looked.get('not looked at yet', 0)} of {looked.get('employers', 0)} employers looked up;"
            f" {looked.get('legal', 0)} have a copyright or legal address, {looked.get('general', 0)} a general one."
        )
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
        if line := _again(found.get("recheck") or {}):
            print(line)
    if line := _learned(found):
        print(line)
    if turn.get("code") == 4:
        print("Nobody is due right now. It looks again by itself.")
