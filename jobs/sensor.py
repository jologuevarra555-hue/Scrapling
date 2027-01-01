"""A signal for every job: is it still on its employer's list? The board hides a job as soon as the answer is no.

A round takes hours, and its jobs only reach the site after it. So whenever an employer was read, by the round or by the quick look below,
this notes at once which jobs left its list. The note (/work/gone/gone.json) is small; the courier brings it to job-inbox (branch "gone"),
and the board asks for it every few minutes (Job Finder's ui/board.js).

  * "gone": jobs that left a list which was read well. A job that comes back is taken off the note.
  * "silent": employers that could not be read for SILENT hours. Their jobs are hidden until one reading works. A single job that a list
    read only in part did not show for that long counts as gone.
The clock behind SILENT only runs while readings work: a night off, or a home without internet, hides nothing.

The quick look: every QUICK minutes the employers on whose lists the most changes are read again: jobs that left lately, and the new jobs they
usually post (learned by Job Finder's pipeline/learned.py). Who they are follows from the saved jobs by itself. It shares the pace (pace.py)
with the round, so no site is read faster than before."""

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import practice

HOME = practice.WORK / "gone"
SILENT = 48 * 3600
STEP = 15 * 60  # the clock moves at most this much from one good reading to the next
KEEP = (
    2 * 3600
)  # a job stays on the note this long after GitHub knows too: the site is built from GitHub's copy a little later
QUICK = float(os.environ.get("JOBS_QUICK_MINUTES") or "30") * 60  # 0: no quick look
EMPLOYERS = int(os.environ.get("JOBS_QUICK_EMPLOYERS") or "300")
AT_ONCE = 4  # employers at the same time, besides those of the round
LONGEST = 5 * 60  # seconds for one employer; who needs longer is left to the round for a day
LATELY = timedelta(days=14)
REST = 5  # seconds between two employers on one server
REFUSED = "HTTP 429"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(path: Path) -> dict:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.name + ".new")
    new.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")
    new.replace(path)


def _jobs(root: Path, name: str) -> list:
    saved = _read(root / "data" / "raw" / name / "postings.json").get("postings")
    return [p for p in saved if isinstance(p, dict) and p.get("canonical_url")] if isinstance(saved, list) else []


def _listed(jobs: list) -> dict:
    return {p["canonical_url"]: p.get("last_seen") or "" for p in jobs if p.get("listed_now", True)}


def _rhythm() -> dict:
    """{employer: new jobs a week}, as far as it was learned. {} when nothing was, or when Job Finder's programs here do not know it yet."""
    try:
        from pipeline import learned

        return learned.load(practice.WORK / "learned")["rhythm"]
    except (ImportError, AttributeError, KeyError, TypeError):
        return {}


class Sensors:
    def __init__(self, root: Path, employers: list, home: Path = HOME, clock=time.monotonic):
        self.root, self.home, self.clock = root, home, clock
        self.names = [s["id"] for s in employers]
        self.lock, self.turns = threading.Lock(), {name: threading.Lock() for name in self.names}
        self.heard = self.saved_at = clock()
        state = _read(home / "state.json")
        known = set(self.names)
        self.time = float(state.get("time") or 0)
        self.good = {k: v for k, v in (state.get("good") or {}).items() if k in known}
        self.gone = {k: v for k, v in (state.get("gone") or {}).items() if k in known}
        self.missed = {
            k: v for k, v in (state.get("missed") or {}).items() if k in known
        }  # not shown by a list read in part
        self.read_at = {k: v for k, v in (state.get("read_at") or {}).items() if k in known}
        self.slow = {k: v for k, v in (state.get("slow") or {}).items() if k in known}
        for name in self.names:
            self.good.setdefault(name, self.time)  # a new employer has its full time

    def published(self) -> None:
        """At the start of a round that begins with GitHub's own copy: what that copy already leaves out need not stay on the note."""
        old = (datetime.now(timezone.utc) - timedelta(seconds=KEEP)).isoformat(timespec="seconds")
        with self.lock:
            for name in list(self.gone):
                shown = _listed(_jobs(self.root, name))
                self.gone[name] = {k: t for k, t in self.gone[name].items() if k in shown or t > old}
                if not self.gone[name]:
                    del self.gone[name]
            self._save()

    def around(self, run_source):
        """run_source, one reading of an employer at a time, with the signals noted."""

        def run(source, out, **how):
            name = source["id"]
            with self.turns.get(name) or threading.Lock():
                before, begun = _listed(_jobs(self.root, name)), _now()
                result = run_source(source, out, **how)
                self.note(name, before, begun, result.status == "ok")
                return result

        return run

    def note(self, name: str, before: dict, begun: str, good: bool) -> None:
        after = _listed(_jobs(self.root, name))
        with self.lock:
            self.read_at[name] = time.time()
            if good:
                now = self.clock()
                self.time += min(max(0, now - self.heard), STEP)
                self.heard = now
                self.good[name] = self.time
                seen = {k for k, when in after.items() if when >= begun}
                missed = self.missed.get(name, {})
                self.missed[name] = {k: missed.get(k, self.time) for k in after if k not in seen}
                if not self.missed[name]:
                    del self.missed[name]
                left = {k: t for k, t in self.gone.get(name, {}).items() if k not in seen}
                left.update({k: begun for k in before if k not in after})
                changed = left.keys() != self.gone.get(name, {}).keys()
                self.gone[name] = left
                if not left:
                    del self.gone[name]
                if changed or self.clock() - self.saved_at > 60:
                    self._save()

    def _save(self) -> None:
        self.saved_at = self.clock()
        _write(
            self.home / "state.json",
            {k: getattr(self, k) for k in ("time", "good", "gone", "missed", "read_at", "slow")},
        )
        late = self.time - SILENT
        gone = {name: set(jobs) for name, jobs in self.gone.items()}
        for name, jobs in self.missed.items():
            if quiet := {k for k, since in jobs.items() if since <= late}:
                gone[name] = gone.get(name, set()) | quiet
        note = {
            "gone": {name: sorted(jobs) for name, jobs in sorted(gone.items())},
            "silent": sorted(name for name, when in self.good.items() if when <= late),
        }
        old = _read(self.home / "gone.json")
        if note != {k: old.get(k) for k in note}:
            _write(self.home / "gone.json", {"made": _now(), **note})

    def save(self) -> None:
        with self.lock:
            self._save()

    def busiest(self, employers: list, most: int = EMPLOYERS) -> list:
        """The employers with the most changes in two weeks: the jobs that left their lists lately, and the new ones they usually post in that time.
        Not those that are read with the one browser ("read_with"): they would use up the time it has for them in a round, and the others wait."""
        since = (datetime.now(timezone.utc) - LATELY).isoformat(timespec="seconds")
        left = {
            s["id"]: sum(
                not p.get("listed_now", True) and (p.get("last_seen") or "") > since for p in _jobs(self.root, s["id"])
            )
            for s in employers
        }
        rhythm = _rhythm()
        busy = {name: n + rhythm.get(name, 0) * LATELY.days / 7 for name, n in left.items()}
        day = time.time() - 86400
        some = [
            s for s in employers if busy[s["id"]] >= 1 and not s.get("read_with") and self.slow.get(s["id"], 0) < day
        ]
        return sorted(some, key=lambda s: -busy[s["id"]])[:most]


class QuickLook:
    """Reads the busiest employers again and again, beside the round or while it rests."""

    def __init__(self, sensors: Sensors, employers: list, run_source, lane, every: float = QUICK):
        self.sensors, self.employers, self.run_source, self.lane, self.every = (
            sensors,
            employers,
            run_source,
            lane,
            every,
        )
        self.ended = threading.Event()
        self.thread = threading.Thread(target=self._go, daemon=True)

    def start(self) -> "QuickLook":
        if self.every > 0:
            self.thread.start()
        return self

    def stop(self) -> None:
        """No new employer is begun; those being read are finished, so that no file changes while a delivery is packed."""
        self.ended.set()
        if self.thread.is_alive():
            self.thread.join()
        self.sensors.save()

    def _go(self) -> None:
        while not self.ended.is_set():
            begun = time.time()
            try:
                self.look()
            except Exception as e:  # the round must never suffer from it
                print(f"The quick look stopped early ({type(e).__name__}: {str(e)[:150]}).", flush=True)
            self.ended.wait(max(60, begun + self.every - time.time()))

    def look(self) -> int:
        begun, lanes = time.time(), {}
        for s in self.sensors.busiest(self.employers):
            if self.sensors.read_at.get(s["id"], 0) < begun - self.every * 0.7:  # else the round was just there
                lanes.setdefault(self.lane(s), []).append(s)
        with ThreadPoolExecutor(AT_ONCE) as pool:
            read = sum(pool.map(self._lane, lanes.values()))
        self.sensors.save()
        _write(
            self.sensors.home / "look.json",
            {"ended": time.time(), "minutes": round((time.time() - begun) / 60), "employers": read},
        )
        return read

    def _lane(self, members: list) -> int:
        """Employers on one server, one after another. When it asks for less, the rest is left alone until the next look."""
        from pipeline.budget import deadline

        read = 0
        for s in members:
            if self.ended.is_set():
                break
            begun = time.monotonic()
            token = deadline.set((time.monotonic, begun + LONGEST))
            try:
                result = self.run_source(s, self.sensors.root / "data", delay=1.0)
                read += result.status == "ok"
                refused = REFUSED in (result.message or "") and result.status != "ok"
            except (Exception, SystemExit):  # the round reads it too, and reports what is wrong
                refused = False
            finally:
                deadline.reset(token)
            if time.monotonic() - begun > LONGEST:
                self.sensors.slow[s["id"]] = time.time()
            if refused:
                break
            self.ended.wait(REST)
        return read
