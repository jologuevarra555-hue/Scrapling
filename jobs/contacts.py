"""Brings the contacts of employers to the owner's private dashboard. Runs in the courier's box, which opens no web page.

The searcher's box writes them to /work/contacts (Job Finder's scripts/find_contacts.py). They never go to GitHub. From here they go, over
https and signed, to one address: the dashboard's own letter box at Google. The code (scraper contacts CODE) holds that address and the
signing key. With it, contacts can be put in; nothing can be read. What the dashboard already got is remembered, so only news is sent."""

import base64
import hashlib
import hmac
import json
import os
import re
import time
import urllib.request
from pathlib import Path

from .courier import POST, WORK, plain_file

LINK = "contacts-code"
SENT = "contacts-sent.json"
FOUND = WORK / "contacts"
CODE = re.compile(r"([A-Za-z0-9_-]{20,200})\.([A-Za-z0-9_-]{40,100})")
FIELDS = ("id", "status", "legal", "legalAt", "email", "emailAt", "kind", "phone", "address", "contact", "why")
MOST = 30_000  # letters in one message (a cell of the spreadsheet holds 50,000)
ROWS = 100
MESSAGES = 60  # in one go; the rest follows an hour later
ALIVE = 12 * 3600  # with nothing new, it still reports now and then


def _write(path: Path, text: str) -> None:
    new = path.with_name(path.name + ".new")
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(text)
    new.replace(path)


def _sent(post: Path) -> dict:
    try:
        return json.loads((post / SENT).read_text())
    except (OSError, ValueError):
        return {}


def connect(code: str, post: Path = POST) -> int:
    if not CODE.fullmatch(code.strip()):
        print(
            "That is not the whole code. Copy the line from your private dashboard again: Job sources, Contact finder."
        )
        return 1
    _write(post / LINK, code.strip())
    (post / SENT).unlink(missing_ok=True)  # a new code: the dashboard gets everything once more
    print(
        "Connected. Contacts go to your private dashboard once an hour while the scraper is on. Now run:  scraper start"
    )
    return 0


def give(address: str, body: bytes) -> bool:
    ask = urllib.request.Request(address, body, {"Content-Type": "text/plain;charset=utf-8"})
    gateway = os.environ.get("JOBS_GATEWAY")
    way = urllib.request.build_opener(urllib.request.ProxyHandler({"https": gateway} if gateway else None))
    with way.open(ask, timeout=90) as answer:  # Google answers through a second address of its own
        return json.loads(answer.read(10_000)).get("received") is True


def _rows(said: dict) -> dict:
    """{id: row}, only the fields we know: the box that reads web pages is not trusted."""
    out = {}
    for row in said["rows"]:
        kept = {k: row[k][:600] for k in FIELDS if isinstance(row.get(k), str)}
        if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,80}", kept.get("id", "")):
            out[kept["id"]] = kept
    return out


def _parts(rows: list):
    part, size = [], 0
    for row in rows:
        more = len(json.dumps(row))
        if part and (size + more > MOST or len(part) == ROWS):
            yield part
            part, size = [], 0
        part.append(row)
        size += more
    if part:
        yield part


def send(found: Path = FOUND, post: Path = POST, give=give, sleep=time.sleep, now=time.time) -> int:
    """Sends what is new. Returns how many employers were in it."""
    link = post / LINK
    if not link.exists():
        return 0
    deployment, key = CODE.fullmatch(link.read_text().strip()).groups()
    address = f"https://script.google.com/macros/s/{deployment}/exec"
    said = json.loads(plain_file(found, "contacts.json"))
    sent = _sent(post)
    marks = sent.get("marks") or {}
    rows = _rows(said)
    fresh = {
        k: mark
        for k, row in rows.items()
        if marks.get(k) != (mark := hashlib.sha256(json.dumps(row).encode()).hexdigest()[:16])
    }
    counts = {str(k): v for k, v in said["counts"].items() if isinstance(v, int)}
    parts = list(_parts([rows[k] for k in fresh]))[:MESSAGES]
    if not parts and now() - sent.get("at", 0) > ALIVE:
        parts = [[]]
    done = 0
    for part in parts:
        message = json.dumps({"made": str(said["made"])[:40], "counts": counts, "rows": part})
        sign = base64.urlsafe_b64encode(hmac.new(key.encode(), message.encode(), hashlib.sha256).digest()).decode()
        if not give(address, json.dumps({"contacts": message, "sign": sign}, separators=(",", ":")).encode()):
            raise ValueError("the dashboard did not take them")
        marks |= {row["id"]: fresh[row["id"]] for row in part}
        _write(post / SENT, json.dumps({"at": now(), "marks": marks}))
        done += len(part)
        sleep(2)
    return done
