"""Job Finder inside this box: its readers with the scraper switched on. compare.py and practice.py both start here."""

import json
import os
import sys
from pathlib import Path

from .safety import GATEWAY

JOB_FINDER = Path(os.environ.get("JOB_FINDER", "/job-finder"))


def start(hours: float):
    """Returns Job Finder's cli module and its employers that are switched on, or None when Job Finder is not in the box.
    hours: no new employer is begun after this."""
    if not (JOB_FINDER / "sources.json").exists():
        print("Job Finder is not in this box. Run:  scraper setup")
        return None
    os.environ["JOB_FINDER_SCRAPER"] = "1"
    os.environ.setdefault("JF_PARALLEL", "8")
    os.environ["JF_FETCH_BUDGET"] = str(int(hours * 3600))
    if GATEWAY:  # the few downloads that readers make by themselves
        os.environ.update({k: GATEWAY for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")})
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
