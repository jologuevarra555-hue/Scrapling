"""python -m jobs read ADDRESS     read one page and save it in the output folder
python -m jobs check            read five real job sites, to see that everything works on this computer"""

import argparse
import logging
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from .reader import NotRead, Unsafe, read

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


def check() -> int:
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
    return 0 if good == len(SITES) else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="scraper", description="Reads official job sites.")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("read", help="read one page and save it in the output folder")
    one.add_argument("address")
    commands.add_parser("check", help="read five real job sites, to see that everything works")
    args = parser.parse_args(argv)
    import scrapling.core.utils  # noqa: F401  (it sets up its own log first)

    logging.getLogger("scrapling").setLevel(logging.CRITICAL)
    return read_one(args.address) if args.command == "read" else check()


if __name__ == "__main__":
    sys.exit(main())
