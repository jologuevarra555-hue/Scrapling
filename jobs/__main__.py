"""python -m jobs read ADDRESS     read one page and save it in the output folder
python -m jobs check            test the protections and read five real job sites
python -m jobs compare          read 50 employers and hold the result against Job Finder's jobs of today
python -m jobs practice         read every employer once, as the real collection will, without publishing anything
python -m jobs collect          the real collection, round after round (collect.py; courier.py brings it to GitHub)
python -m jobs discover         find the job sites of employers that are not collected yet (discover.py)
python -m jobs learned          what it has learned by itself (learned.py)
python -m jobs undo [NUMBER]    go back to what it had learned before"""

import argparse
import logging
import os
import re
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

from . import reader
from .reader import NotRead, read
from .safety import GATEWAY, KNOWN_BAD, Unsafe, check_address

OUTPUT = Path(os.environ.get("JOBS_OUTPUT", "output"))
SITES = (
    ("City of Winnipeg", "https://careers.winnipeg.ca/"),
    ("Canada Life", "https://jobs.dayforcehcm.com/en-US/canadalife/CANDIDATEPORTAL"),
    ("Legislative Assembly of Alberta", "https://www.assembly.ab.ca/"),
    ("Walmart Canada", "https://careers.walmart.ca/"),
    ("Air Canada", "https://careers.aircanada.com/"),
)


def save(page) -> Path:
    """The page as text a person can open. The site's own file is not kept: nothing it sends is ever run or opened."""
    parts = urlsplit(page.final_url)
    name = re.sub(r"[^A-Za-z0-9.-]+", "_", f"{parts.hostname}{parts.path}").strip("_.")[:100]
    OUTPUT.mkdir(parents=True, exist_ok=True)
    path = OUTPUT / f"{name}.md"
    path.write_text(f"Source: {page.final_url}\n\n{page.markdown}\n", encoding="utf-8")
    return path


def read_one(url: str) -> int:
    try:
        page = read(url)
    except Unsafe as e:
        print(f"NOT SAFE, not opened: {e}")
        return 2
    except NotRead as e:
        print(f"NOT READ: {e}")
        for step in e.tried:
            print(f"  - {step}")
        return 1
    path = save(page)
    print(
        f"{'NEARLY EMPTY' if page.nearly_empty else 'READ'} with the {page.how} in {page.seconds} seconds: {page.final_url}"
    )
    for step in page.tried:
        print(f"  - {step}")
    print(f"  {len(page.text)} characters of text, saved as {path}")
    print(f"  It begins: {page.text[:200]}")
    return 1 if page.nearly_empty else 0


def _refused(url: str, because: str) -> bool:
    try:
        check_address(url)
    except Unsafe as e:
        return because in str(e)
    return False


def _no_way_around() -> bool:
    """A program that ignores the gateway must not reach the internet."""
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=4).close()
    except OSError:
        return True
    return False


def _certificate_refused(way) -> bool:
    try:
        way("https://self-signed.badssl.com/")
    except Exception as e:  # each way has its own kinds of error
        return bool(reader.CERTIFICATE.search(str(e)))
    return False


# Harmless test sites: badssl.com is the Chromium project's, testcategory.com is Cloudflare's
PROTECTIONS = (
    ("the home network is closed", lambda: _refused("http://192.168.1.1/", "private network")),
    ("known dangerous sites are refused", lambda: _refused("https://malware.testcategory.com/", KNOWN_BAD)),
    ("there is no way around the gateway", _no_way_around),
    ("the download refuses a broken certificate", lambda: _certificate_refused(reader._download)),
    ("the browser refuses a broken certificate", lambda: _certificate_refused(reader._browse)),
)


def check_protections() -> bool:
    good = 0
    for name, works in PROTECTIONS:
        fine = works()
        good += fine
        print(f"{'OK    ' if fine else 'FAILED'}  {name}", flush=True)
    print(f"{good} of {len(PROTECTIONS)} protections work.\n", flush=True)
    return good == len(PROTECTIONS)


def check() -> int:
    if not GATEWAY:
        print("Not in the Docker box: the protections are not tested.\n")
    safe = check_protections() if GATEWAY else True
    good = 0
    for name, url in SITES:
        try:
            page = read(url)
        except (Unsafe, NotRead) as e:
            steps = "; ".join(getattr(e, "tried", []))
            print(f"FAILED  {name}: {e}" + (f" ({steps})" if steps else ""), flush=True)
            continue
        if page.nearly_empty:
            print(f"FAILED  {name}: the page came back nearly empty ({'; '.join(page.tried)})", flush=True)
            continue
        good += 1
        print(f"OK      {name}: {len(page.text)} characters with the {page.how}, {page.seconds} s", flush=True)
    print(f"\n{good} of {len(SITES)} job sites were read.")
    return 0 if safe and good == len(SITES) else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="scraper", description="Reads official job sites.")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("read", help="read one page and save it in the output folder")
    one.add_argument("address")
    commands.add_parser("check", help="test the protections and read five real job sites")
    some = commands.add_parser("compare", help="read 50 employers and compare with Job Finder's jobs of today")
    some.add_argument("employers", nargs="*", help="only these (their id in Job Finder's sources.json)")
    commands.add_parser("practice", help="read every employer once without publishing anything (takes hours)")
    commands.add_parser("collect", help="the real collection, round after round (scraper start)")
    commands.add_parser("round", help="one round of it (used by collect)")
    quick = commands.add_parser("quick", help="only the busiest employers, between two rounds (used by collect)")
    quick.add_argument("seconds", type=int)
    commands.add_parser("discover", help="find the job sites of new employers (used by scraper start)")
    commands.add_parser("turn", help="one turn of it (used by discover)")
    commands.add_parser("status", help="how the collection is doing")
    lessons = commands.add_parser("learned", help="what it has learned by itself")
    lessons.add_argument("what", nargs="?", choices=("show", "versions"), default="show")
    back = commands.add_parser("undo", help="go back to what it had learned before")
    back.add_argument("number", nargs="?", type=int, help="the version to go to (0: nothing learned)")
    commands.add_parser("key", help="make and show the key for GitHub")
    commands.add_parser("courier", help="bring the jobs to GitHub (used by scraper start)")
    link = commands.add_parser("contacts", help="connect your private dashboard, so it gets employers' contacts")
    link.add_argument("code", help="from the dashboard: Job sources, Contact finder, Connect my computer")
    args = parser.parse_args(argv)
    if args.command == "contacts":
        from . import contacts

        return contacts.connect(args.code)
    if args.command in ("key", "courier"):  # before anything of the web reader is loaded
        from . import courier

        return courier.make_key() if args.command == "key" else courier.main()
    if args.command in ("learned", "undo"):
        from . import learned

        if args.command == "learned":
            return learned.command(args.what)
        return learned.command("undo", *([] if args.number is None else [args.number]))
    import scrapling.core.utils  # noqa: F401  (it sets up its own log first)

    logging.getLogger("scrapling").setLevel(logging.CRITICAL)
    if args.command == "compare":
        from .compare import main as compare

        return compare(args.employers)
    if args.command in ("collect", "round", "quick", "status"):
        from . import collect

        if args.command == "quick":
            return collect.quick_look(args.seconds)

        return {"collect": collect.main, "round": collect.one_round, "status": collect.status}[args.command]()
    if args.command in ("discover", "turn"):
        from . import discover

        return discover.main() if args.command == "discover" else discover.one_turn()
    if args.command == "practice":
        from .practice import main as practice

        return practice()
    return read_one(args.address) if args.command == "read" else check()


if __name__ == "__main__":
    sys.exit(main())
