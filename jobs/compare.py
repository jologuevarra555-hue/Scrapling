"""python -m jobs compare: read 50 employers from the beginning with Job Finder's own readers and this scraper, and hold the
result against what Job Finder has today. Nothing is published or saved in Job Finder.

The 50 are employers with 4 to 30 jobs that cover 47 different kinds of job site (chosen 2026-12-24)."""

import json
import os
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .safety import GATEWAY

EMPLOYERS = """osc northumberland legalaidab ganong foundever fresche travelbrands maplereinders acebeverage edwardjones
gehealthcare yorkvilleu oiglass fourquest bgckawarthas vaughan parexel procurify kelowna stcatharines goodshepherdhamilton cronos
peelpolice duca uvic ericsson usg mpasociety barkman trevi jazz rosewood reena wholefoods caasask saanich blainville calgary
bissell strathcona grandeprairie sprucegrove apple hm halifax conestoga ywcalgary niagarafalls fwsgroup tch""".split()

JOB_FINDER = Path(os.environ.get("JOB_FINDER", "/job-finder"))
TODAY = "https://raw.githubusercontent.com/jologuevarra555-hue/Job-board/main/data/raw/{}/postings.json"


def listed(saved: dict) -> dict:
    """{address: has its text} of the jobs on the employer's list."""
    jobs = [p for p in (saved or {}).get("postings", []) if p.get("listed_now", True)]
    return {p.get("canonical_url") or p.get("posting_url"): bool(p.get("document_text")) for p in jobs}


def verdict(ours: dict, today) -> tuple:
    """(word, explanation)."""
    if today is None:
        return "?", "today's jobs could not be looked up"
    if not ours:
        return ("OK", "no jobs in either") if not today else ("FAILED", "nothing read")
    empty = sum(not text for text in ours.values())
    if len(ours) < len(today):
        return "FEWER", f"{len(set(today) - set(ours))} not found (closed since, or missed)"
    if empty > sum(not text for text in today.values()):
        return "NO TEXT", f"{empty} jobs without their text"
    return "OK", ""


def _today(name: str, door):
    try:
        return listed(json.loads(door.fetch(TODAY.format(name)).body))
    except (door.Refused, ValueError):
        return None


def addresses(value):
    """Every web address and host name in sources.json: where employers and hiring systems are known to live."""
    if isinstance(value, dict):
        for key, v in value.items():
            if key in ("host", "domain", "official_domain", "job_host") and isinstance(v, str) and "/" not in v:
                yield f"https://{v}/"
            else:
                yield from addresses(v)
    elif isinstance(value, list):
        for v in value:
            yield from addresses(v)
    elif isinstance(value, str) and value.startswith(("http://", "https://")) and " " not in value:
        yield value


def main(names=None) -> int:
    if not (JOB_FINDER / "sources.json").exists():
        print("Job Finder is not in this box. Run:  scraper setup")
        return 1
    os.environ["JOB_FINDER_SCRAPER"] = "1"
    os.environ.setdefault("JF_PARALLEL", "8")
    os.environ.setdefault("JF_FETCH_BUDGET", str(40 * 60))
    if GATEWAY:  # the few downloads that readers make by themselves
        os.environ.update({k: GATEWAY for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")})
    sys.path.insert(0, str(JOB_FINDER))
    from pipeline import cli, scrapling_fetch

    from . import door

    scrapling_fetch.turn_on_backup()
    every = json.loads((JOB_FINDER / "sources.json").read_text(encoding="utf-8"))["sources"]
    door.know(addresses(every))
    door.know(["https://raw.githubusercontent.com/"])
    names = names or EMPLOYERS
    # Some employers are read a few pages per run and fill in over several runs. Here everything is read at once.
    chosen = [
        {k: v for k, v in s.items() if k != "max_pages_per_run"}
        for s in every
        if s["id"] in names and s.get("enabled", True)
    ]
    print(
        f"Reading {len(chosen)} employers from the beginning. This takes a while; leave the window open.\n", flush=True
    )

    start, done, lock = time.monotonic(), [0], threading.Lock()

    def say(line, **_):
        with lock:
            done[0] += 1
            print(f"  {done[0]:>2} of {len(chosen)}  {line[:150]}", flush=True)

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "sources.json").write_text(json.dumps({"sources": chosen}), encoding="utf-8")
        rows, _, _ = cli.fetch_enabled(root, say=say)
        messages = {row[0]: row[3] for row in rows}
        ours = {}
        for s in chosen:
            try:
                saved = json.loads((root / "data" / "raw" / s["id"] / "postings.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                saved = {}
            ours[s["id"]] = listed(saved)
    with ThreadPoolExecutor(4) as pool:
        today = dict(zip([s["id"] for s in chosen], pool.map(lambda s: _today(s["id"], door), chosen)))

    lines = [f"{'':8} {'ours':>5} {'today':>5}  employer"]
    good = 0
    for s in chosen:
        name = s["id"]
        word, why = verdict(ours[name], today[name])
        good += word == "OK"
        why = messages.get(name, why)[:220] if word == "FAILED" else why
        count = "?" if today[name] is None else len(today[name])
        lines.append(
            f"{word:8} {len(ours[name]):>5} {count:>5}  {s.get('company') or name}" + (f": {why}" if why else "")
        )
    minutes = (time.monotonic() - start) / 60
    lines += ["", door.report.text(), "", f"{good} of {len(chosen)} employers give at least as many jobs as today."]
    lines += [f"It took {minutes:.0f} minutes."]
    text = "\n".join(lines)
    print("\n" + text)
    output = os.environ.get("JOBS_OUTPUT")
    if output:
        (Path(output) / "compare.txt").write_text(text + "\n", encoding="utf-8")
        print("Saved as compare.txt in the output folder.")
    return 0 if good == len(chosen) else 1
