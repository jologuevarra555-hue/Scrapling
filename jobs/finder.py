"""Job Finder inside this box: its readers with the scraper switched on. compare.py and practice.py both start here."""

import json
import os
import subprocess
import sys
from pathlib import Path

from .safety import GATEWAY

PROJECT = "https://github.com/jologuevarra555-hue/Job-board.git"
JOB_FINDER = Path(os.environ.get("JOB_FINDER", "/job-finder"))


def through_gateway() -> None:
    """For git and the few downloads that readers make by themselves."""
    if GATEWAY:
        os.environ.update({k: GATEWAY for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")})


def start(hours: float):
    """Returns Job Finder's cli module and its employers that are switched on, or None when Job Finder is not in the box.
    hours: no new employer is begun after this."""
    if not (JOB_FINDER / "sources.json").exists():
        print("Job Finder is not in this box. Run:  scraper setup")
        return None
    os.environ["JOB_FINDER_SCRAPER"] = "1"
    os.environ.setdefault("JF_PARALLEL", "8")
    os.environ["JF_FETCH_BUDGET"] = str(int(hours * 3600))
    through_gateway()
    if str(JOB_FINDER) not in sys.path:
        sys.path.insert(0, str(JOB_FINDER))
    from pipeline import cli, scrapling_fetch, site_check

    scrapling_fetch.turn_on_backup()
    site_check.turn_on()  # a site that sends us on to somebody else's, or is reported as dangerous, is left out
    every = json.loads((JOB_FINDER / "sources.json").read_text(encoding="utf-8"))["sources"]
    return cli, [s for s in every if s.get("enabled", True)]


def saved_jobs(root: Path, name: str) -> dict:
    """{address: has its text} of the jobs on this employer's list, from its saved file ({} when there is none)."""
    try:
        return listed(json.loads((root / "data" / "raw" / name / "postings.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def listed(saved: dict) -> dict:
    jobs = [p for p in (saved or {}).get("postings", []) if p.get("listed_now", True)]
    return {p.get("canonical_url") or p.get("posting_url"): bool(p.get("document_text")) for p in jobs}


def git(folder: Path, *args, **how):
    return subprocess.run(["git", "-C", str(folder), *args], check=True, timeout=1800, **how)


def only(root: Path, employers: list) -> Path:
    """A folder with these employers as sources.json, and the data folder of root. The project's own sources.json stays whole."""
    view = root.parent / f"{root.name}-turn"
    view.mkdir(exist_ok=True)
    data = view / "data"
    if not data.is_symlink():
        data.symlink_to(root / "data")
    (view / "sources.json").write_text(json.dumps({"sources": employers}), encoding="utf-8")
    return view
