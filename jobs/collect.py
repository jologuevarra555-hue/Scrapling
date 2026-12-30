"""python -m jobs collect: the real collection, round after round, for as long as this box is on.

Each round: get the newest Job Finder (its readers, its list of employers and its saved jobs), read every employer, and put what
changed in the outbox (/work/outbox). The courier (courier.py), a box of its own, brings it to GitHub: this one reads web pages and
never holds a key. GitHub checks the delivery and takes it in (scripts/take_in.py there); only then does a round begin afresh.
Until it does, the next rounds go on with the jobs as they are here, so nothing that was read gets lost."""

import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import finder, practice

WORK = practice.WORK
LIVE = WORK / "live"
OUTBOX = WORK / "outbox"
STATE = WORK / "collect.json"
CODE = ("pipeline", "scripts", "sources.json")
SENT = ("data/last_tried.json", "data/unsafe_sites.json", "data/empty_lists.json")  # besides data/raw
DATA = ("data/raw", "data/delivery.json", *SENT)
EVERY = (
    float(os.environ.get("JOBS_EVERY_HOURS") or "3") * 3600
)  # from the beginning of one round to the next; 0: always, with only the short rest
REST = 10 * 60  # at least this long between two rounds
OLD_READERS = 3  # exit code of a round whose new readers do not start in this box


def _read(path: Path) -> dict:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, value: dict) -> None:
    new = path.with_name(path.name + ".new")
    new.write_text(json.dumps(value), encoding="utf-8")
    new.replace(path)


def newest(live: Path = LIVE, project: str = finder.PROJECT) -> bool:
    """Brings the folder up to date. True when it begins afresh from the jobs on GitHub, False when a delivery still waits there."""
    git = lambda *args, **how: finder.git(live, *args, **how)  # noqa: E731
    finder.through_gateway()
    first = not (live / ".git").exists() or not (live / "data" / "raw").exists()
    if first:
        shutil.rmtree(live, ignore_errors=True)
        live.mkdir(parents=True)
        git("init", "-q", ".")
        git("remote", "add", "origin", project)
    parts = (
        live / ".git" / "info" / "sparse-checkout",
        ["/pipeline/", "/scripts/", "/sources.json", *(f"/{d}" for d in DATA)],
    )
    if not parts[0].exists() or parts[0].read_text().split() != parts[1]:  # new, or from an older version of this box
        git("sparse-checkout", "set", "--no-cone", *parts[1])
    git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", "main")
    shown = subprocess.run(
        ["git", "-C", str(live), "show", "FETCH_HEAD:data/delivery.json"], capture_output=True, text=True, timeout=300
    )
    try:
        taken = json.loads(shown.stdout) if shown.returncode == 0 else {}
    except ValueError:
        taken = {}
    _write(WORK / "taken.json", taken)
    mine = _read(OUTBOX / "delivery.json").get("id")
    if first or not mine or taken.get("id") == mine:
        git("checkout", "-q", "-f", "--detach", "FETCH_HEAD")
        git("clean", "-fdq")
        return True
    git("checkout", "-q", "-f", "FETCH_HEAD", "--", *CODE)
    return False


def pack(live: Path, outbox: Path, numbers: dict) -> int:
    """Everything that really changed since the jobs were taken from GitHub, with the version each file was made from."""
    from scripts import save_data

    before = save_data.files_in(live, "HEAD")
    real, _ = save_data.changes(live, before)
    files = [p for p in real if p.startswith("data/raw/") or p in SENT]
    new = outbox.with_name(outbox.name + ".new")
    shutil.rmtree(new, ignore_errors=True)
    for path in files:
        (new / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(live / path, new / path)
    new.mkdir(parents=True, exist_ok=True)
    made = datetime.now(timezone.utc)
    delivery = {
        "id": made.strftime("%Y%m%dT%H%M%S"),
        "made": made.isoformat(timespec="seconds"),
        "files": {path: before.get(path) for path in files},
        **numbers,
    }
    _write(new / "delivery.json", delivery)
    shutil.rmtree(outbox, ignore_errors=True)
    new.replace(outbox)
    return len({p.split("/")[2] for p in files if p.startswith("data/raw/")})


def one_round() -> int:
    """In a program of its own, so every round begins with the newest readers and a clean memory."""
    holds = _read(WORK / "taken.json").get("holds")
    if isinstance(holds, list):
        os.environ["JF_SOURCE_HOLDS"] = json.dumps(holds)  # employers the owner paused
    try:
        ready = finder.start(practice.HOURS)
        if not ready:
            return OLD_READERS
        cli, employers = ready
        from pipeline import run, sources  # noqa: F401
    except ImportError as e:
        print(f"The newest readers need something this box does not have ({e}). Run:  scraper setup", flush=True)
        return OLD_READERS
    held = {k for k, s in cli.collection_sources(finder.JOB_FINDER).items() if s.get("owner_hold")}
    employers = [s for s in employers if s["id"] not in held]
    progress = practice.Progress(WORK / "round.json")
    if not progress.going:
        progress.begin(len(employers))
    print(
        practice.run_all(cli, employers, LIVE, progress, "collect.txt", "scraper start", "Collection", ""), flush=True
    )
    report = Path(os.environ.get("JOBS_OUTPUT", "output")) / "collect.txt"
    if report.exists():
        shutil.copyfile(report, report.with_name("last-round.txt"))  # collect.txt begins anew with the next round
    done = progress.data["done"].values()
    changed = pack(LIVE, OUTBOX, {"employers": len(done), "failed": sum(not d["good"] for d in done)})
    print(f"Ready to send: {changed} employers with changes.", flush=True)
    return 0


def main(sleep=time.sleep) -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    lock = open(WORK / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("Another run is going (maybe a practice run). Trying again in ten minutes.", flush=True)
        sleep(REST)
        return 1  # Docker starts it again
    while True:
        begun = time.time()
        going = practice.Progress(WORK / "round.json").going and (LIVE / "data" / "raw").exists()
        try:
            if not going:
                print("Getting the newest Job Finder...", flush=True)
                _write(STATE, {"begun": begun, "getting": True})
                if not newest():
                    print("GitHub has not taken in the last delivery yet. Going on with the jobs here.", flush=True)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"GitHub cannot be reached ({e}). Trying again in two minutes.", flush=True)
            _write(STATE, {"begun": begun, "problem": "GitHub cannot be reached. It tries again every two minutes."})
            sleep(120)
            continue
        _write(STATE, {"begun": begun, "reading": True})
        code = _round(str(LIVE))
        if code == OLD_READERS:
            code = _round(os.environ.get("JOB_FINDER", "/job-finder"))
        wait = REST if code else max(REST, begun + EVERY - time.time())
        _write(
            STATE, {"begun": begun, "ended": time.time(), "code": code, "reading": False, "next": time.time() + wait}
        )
        print(f"The next round begins in {wait / 60:.0f} minutes.", flush=True)
        sleep(wait)


def _round(readers: str) -> int:
    return subprocess.run([sys.executable, "-m", "jobs", "round"], env={**os.environ, "JOB_FINDER": readers}).returncode


def status(now=None) -> int:
    state, sent, taken = _read(STATE), _read(OUTBOX / "delivery.json"), _read(WORK / "taken.json")
    now = now or time.time()
    if not state:
        print("It has not collected yet. If you did not start it yet:  scraper start")
        return 0
    if state.get("problem"):
        print(f"PROBLEM: {state['problem']}")
    elif state.get("getting"):
        print("Getting the newest jobs from GitHub. The first time this takes some minutes.")
    elif state.get("reading"):
        data = practice.Progress(WORK / "round.json").data
        print(f"Reading: {len(data.get('done', {}))} of {data.get('employers', '?')} employers done.")
    else:
        due = timedelta(seconds=round(max(0, state.get("next", now) - now)))
        print(f"Resting. The next round begins in {due}.")
    if sent:
        files = sum(p.startswith("data/raw/") for p in sent.get("files", {}))
        print(f"Last delivery: {sent['made']} (UTC), {files} files, {sent.get('failed', 0)} employers failed.")
    if taken.get("id"):
        print(f"Last one GitHub took in, as seen when this round began: {taken.get('made', taken['id'])}.")
    from . import discover

    discover.status()
    return 0
