"""python -m jobs practice: one whole collection of every employer, exactly as the real one will be, but nothing is published.

It begins with the jobs Job Finder has saved today (from GitHub, read only), so like a real run it opens mostly new jobs.
Everything stays in a Docker volume (/work); only the report goes to the output folder. When it is stopped, the same command
goes on where it was. Employers that failed get one more try at the end."""

import fcntl
import json
import os
import shutil
import signal
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import finder

WORK = Path(os.environ.get("JOBS_WORK", "/work"))
HOURS = 20  # the longest one sitting may take
TRIES = 2
ROUNDS = 4  # employers skipped because their server was busy come back in the next round


class Progress:
    """What is done so far, saved after every employer."""

    def __init__(self, path: Path):
        self.path, self.lock = path, threading.Lock()
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    @property
    def going(self) -> bool:
        return bool(self.data) and not self.data.get("finished")

    def begin(self, employers: int) -> None:
        self.data = {
            "started": datetime.now(timezone.utc).isoformat(timespec="minutes"),
            "employers": employers,
            "seconds": 0,
            "done": {},
            "warnings": [],
            "pages": {},
        }
        self.save()

    def save(self) -> None:
        with self.lock:
            self._write()

    def _write(self) -> None:
        new = self.path.with_suffix(".new")
        new.write_text(json.dumps(self.data), encoding="utf-8")
        new.replace(self.path)

    def add(self, name: str, row: dict) -> None:
        with self.lock:
            row["tries"] = self.data["done"].get(name, {}).get("tries", 0) + 1
            self.data["done"][name] = row
            self._write()

    def left(self, employers: list) -> list:
        """Not read yet, or failed and not tried again yet. The new ones go first."""
        done = self.data["done"]
        new = [s for s in employers if s["id"] not in done]
        return new or [s for s in employers if not done[s["id"]]["good"] and done[s["id"]]["tries"] < TRIES]


def _git(*args) -> None:
    finder.git(WORK / "jobs", *args)


def saved_jobs_of_today() -> None:
    """Job Finder's saved jobs, read only: this box has no key, so it cannot send anything back."""
    folder = WORK / "jobs"
    if not (folder / ".git").exists():
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        _git("init", "-q", ".")
        _git("remote", "add", "origin", finder.PROJECT)
        _git("sparse-checkout", "set", "--no-cone", "/data/raw/", "/data/last_tried.json")
    _git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", "main")
    _git("checkout", "-q", "-f", "--detach", "FETCH_HEAD")
    _git("clean", "-fdq")  # what the last practice run added


def reader(run_source, root: Path, progress: Progress, clock=time.monotonic):
    """run_source, with a note of how it went."""

    def run(source, out, **how):
        name, start = source["id"], clock()
        before = finder.saved_jobs(root, name)
        status, message = "crashed", "stopped by a fault in its reader"
        try:
            result = run_source(source, out, **how)
            status, message = result.status, result.message
            return result
        except (Exception, SystemExit) as e:
            message = f"{type(e).__name__}: {e}"
            raise
        finally:
            after = finder.saved_jobs(root, name)
            row = {
                "good": status == "ok" or (status == "no_postings_found" and not before),
                "status": status,
                "message": message[:400],
                "seconds": round(clock() - start),
                "before": len(before),
                "after": len(after),
                "new": len(set(after) - set(before)),
                "no_text": sum(not text for text in after.values()),
            }
            progress.add(name, row)

    return run


def report(
    progress: Progress, employers: list, dangerous: dict, title="Practice run", end=" Nothing was published."
) -> str:
    data = progress.data
    names = {s["id"]: s.get("company") or s["id"] for s in employers}
    done = {k: v for k, v in data["done"].items() if k in names}
    good = {k: v for k, v in done.items() if v["good"]}
    empty = {k: v for k, v in done.items() if not v["good"] and v["status"] == "no_postings_found"}
    bad = {k: v for k, v in done.items() if not v["good"] and k not in empty}
    unread = [k for k in names if k not in done]

    def total(field):
        return sum(v[field] for v in done.values())

    lines = [
        f"{title} begun {data['started']} (UTC).{end}",
        "",
        f"Employers read:    {len(good)} of {len(names)}",
        f"Empty list today:  {len(empty)}",
        f"Failed:            {len(bad)}",
        f"Not reached:       {len(unread)}",
        f"Jobs on the lists: {total('after')} (before: {total('before')})",
        f"New jobs found:    {total('new')}",
        f"Jobs without text: {total('no_text')}",
        f"Time:              {data['seconds'] // 3600} hours {data['seconds'] % 3600 // 60} minutes",
        "Pages:             " + (", ".join(f"{n} {how}" for how, n in data["pages"].items()) or "none"),
    ]
    warnings = sorted({*data["warnings"], *(f"{names.get(k, k)}: {v}" for k, v in dangerous.items())})
    if warnings:
        lines += ["", "STOPPED FOR SAFETY:"] + [f"  {w}" for w in warnings]
    if bad:
        lines += ["", "FAILED (their saved jobs are kept):"]
        lines += [f"  {k}: [{v['status']}] {' '.join(v['message'].split())[:260]}" for k, v in sorted(bad.items())]
    if empty:
        lines += ["", "EMPTY LIST TODAY (had jobs before; those are kept until the next look):"]
        lines += [f"  {k}: {' '.join(v['message'].split())[:160]}" for k, v in sorted(empty.items())]
    short = {k: v for k, v in good.items() if v["before"] >= 4 and v["after"] < v["before"] / 2}
    if short:
        lines += ["", "MUCH SHORTER LISTS (closed, or missed?):"]
        lines += [f"  {k}: {v['before']} jobs before, {v['after']} now" for k, v in sorted(short.items())]
    if unread:
        lines += ["", "NOT REACHED:", "  " + ", ".join(sorted(unread))]
    slow = sorted(done.items(), key=lambda item: -item[1]["seconds"])[:15]
    lines += ["", "SLOWEST:"] + [f"  {k}: {v['seconds'] / 60:.0f} minutes" for k, v in slow]
    return "\n".join(lines) + "\n"


def _dangerous(root: Path) -> dict:
    try:
        found = json.loads((root / "data" / "unsafe_sites.json").read_text(encoding="utf-8"))
        return {k: v["why"] for k, v in found.items()}
    except (OSError, ValueError, KeyError):
        return {}


def run_all(cli, employers: list, root: Path, progress: Progress, file: str, again: str, *wording, wrap=None) -> str:
    """Reads every employer that is not done yet into root, and gives back the short report. file: where the whole one goes.
    wrap: put around each reading (sensor.py)."""
    from pipeline import site_check
    from pipeline.run import run_source

    from . import door

    read = wrap(run_source) if wrap else run_source
    output = Path(os.environ.get("JOBS_OUTPUT", "output")) / file
    start, before = time.monotonic(), progress.data["seconds"]
    earlier_pages = dict(progress.data["pages"])

    def note() -> None:
        """Bring the time, the pages and the report up to date."""
        with progress.lock:
            data = progress.data
            data["seconds"] = before + round(time.monotonic() - start)
            pages = door.report.pages()
            data["pages"] = {k: earlier_pages.get(k, 0) + pages.get(k, 0) for k in {*earlier_pages, *pages}}
            data["warnings"] = sorted({*data["warnings"], *door.report.warnings})
            progress._write()
            text = report(progress, employers, _dangerous(root), *wording)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")

    def stop(*_):
        # Waiting for the readers to finish could take hours. Every file is saved in one step, so nothing is left half written.
        print("\nStopped. This goes on from here:  " + again, flush=True)
        os._exit(130)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    printing, spoken = threading.Lock(), [0]

    def say(line, **_):
        with printing:
            spoken[0] += 1
            print(f"{len(progress.data['done']):>5} of {len(employers)}  {line[:150]}", flush=True)
            if spoken[0] % 5 == 0:
                note()

    for turn in range(ROUNDS):
        todo = progress.left(employers)
        if not todo:
            break
        if turn:
            print(f"\nOnce more for {len(todo)} employers that were skipped or failed.\n", flush=True)
            door.second_try()
        turn_root = finder.only(root, todo)
        rows, _, _ = cli.fetch_enabled(turn_root, run=reader(read, root, progress), say=say)
        site_check.note(root, [(sid, outcome in ("success", "empty"), message) for sid, _, outcome, message in rows])
        note()
    progress.data["finished"] = True
    note()
    text = output.read_text(encoding="utf-8")
    return "\n" + text.split("\n\nFAILED")[0].split("\n\nSLOWEST")[0].split("\n\nEMPTY LIST")[0]


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    progress = Progress(WORK / "practice.json")
    lock = open(WORK / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        done, every = len(progress.data.get("done", {})), progress.data.get("employers", "?")
        print(
            "Another run is already going, maybe in a window you closed, or the real collection (scraper stop ends that)."
        )
        if progress.going:
            print(f"Practice run: {done} of {every} employers done.")
        return 1
    ready = finder.start(HOURS)
    if not ready:
        return 1
    cli, employers = ready
    root = WORK / "jobs"
    if progress.going and (root / "data" / "raw").exists():
        print(
            f"Going on where it stopped: {len(progress.data['done'])} of {len(employers)} employers done.\n", flush=True
        )
    else:
        print("Getting Job Finder's saved jobs of today (about 100 MB)...", flush=True)
        try:
            saved_jobs_of_today()
        except (OSError, subprocess.SubprocessError) as e:
            print(f"They could not be downloaded ({e}). Try again in a few minutes.")
            return 1
        progress.begin(len(employers))
        print(f"Reading all {len(employers)} employers. Nothing is published.\n", flush=True)

    print(run_all(cli, employers, root, progress, "practice.txt", "scraper practice"))
    print("\nThe whole report is practice.txt in the output folder.")
    return 0
