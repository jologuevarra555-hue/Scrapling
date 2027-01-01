"""The door Job Finder's readers fetch through (its pipeline/own_scraper.py). Unlike reader.read(), which wants a page a person can read,
this gives back exactly what the site sent: a page, data or a PDF. The reader of that site decides what it means.

    fetch(url)      a plain download that looks like Chrome, then the browser, then the browser that solves Cloudflare's check
    render(url)     the page as the browser shows it, for pages drawn by scripts
    session()       keeps the cookies of one visit (pass it to fetch)
    launch(p)       a browser with our safe settings, for readers that press "next page" themselves

Everything raises Refused with a plain reason when a page is not read."""

import html
import json
import os
import re
import threading
import time
import zlib
from dataclasses import dataclass
from http.cookiejar import CookieJar
from pathlib import Path
from urllib import request
from urllib.error import HTTPError
from urllib.parse import quote

from . import reader
from .memory import Memory
from .pace import Pace, server
from .report import Report
from .safety import GATEWAY, NoSuchName, NotLookedUp, Unsafe, check_address

GIVE_UP = 3  # failed browser visits in a row before the rest of a site waits for the next run
LATER = (500, 502, 503, 504)
GONE = (404, 410)

pace = Pace()
memory = Memory(Path(os.environ["JOBS_OUTPUT"]) / "memory.json" if os.environ.get("JOBS_OUTPUT") else None)
report = Report()
_browser = threading.Lock()  # one browser at a time
_broken: dict = {}
AGENT = "job-pipeline/0.1"  # the plain way: a simple program that says what it is
_way = {"plain": False}
UNKNOWN = "application/octet-stream"
MOST = 50_000_000  # bytes; each reader has its own, lower limit


class Refused(Exception):
    def __init__(self, message: str, status=None):
        super().__init__(message)
        self.status = status


@dataclass
class Got:
    url: str
    final_url: str
    status: int
    content_type: str
    body: bytes
    how: str


def second_try() -> None:
    """For employers that failed: the browser gets another chance, and downloads no longer look like Chrome. Some sites give a
    browser an empty page that its scripts fill in, and a simple program the whole list (Dropbox)."""
    _broken.clear()
    _way["plain"] = True


def _stop(url: str, reason: str):
    report.unsafe(url, reason)
    raise Refused(f"{url}: stopped for safety: {reason}")


def _check(url: str) -> None:
    try:
        check_address(url)
    except (NoSuchName, NotLookedUp) as e:  # an ordinary fault (or a site that closed), not a danger
        report.failed(url, str(e))
        raise Refused(f"{url}: {e}") from None
    except Unsafe as e:
        _stop(url, str(e))


def _check_move(url: str, final: str) -> None:
    """Where a site sent us must be a safe address too. Whether it still belongs to the employer is for Job Finder to say: it
    knows each employer's addresses (its pipeline/site_check.py), and refuses the page when it does not."""
    if server(final) != server(url):
        _check(final)


def session():
    if _way["plain"]:
        return _opener(request.HTTPCookieProcessor(CookieJar()))
    from scrapling.fetchers import FetcherSession

    way_out = {"proxy": GATEWAY, "follow_redirects": True} if GATEWAY else {"follow_redirects": "safe"}
    return FetcherSession(impersonate="chrome", timeout=reader.TIMEOUT, retries=1, verify=True, **way_out).__enter__()


def _opener(*handlers):
    """Python's own downloader, through the gateway. It checks certificates; the gateway checks where a redirect goes."""
    way_out = [request.ProxyHandler({"http": GATEWAY, "https": GATEWAY})] if GATEWAY else []
    return request.build_opener(*way_out, *handlers)


def _kind(named: str, body: bytes) -> str:
    """What the site says it sent. When it does not say, a browser looks at the content, and so do we."""
    kind = named.split(";")[0].strip().lower()
    if kind:
        return kind
    begin = body[:1000].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return (
        "text/html" if re.match(rb"<!doctype html|<html|<!--.*?-->\s*(<!doctype html|<html)", begin, re.S) else UNKNOWN
    )


def _plain(url: str, payload, visit):
    data, headers = None, {"User-Agent": AGENT, "Accept": "*/*"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers |= {"Accept": "application/json", "Content-Type": "application/json"}
    asked = request.Request(quote(url, safe="%/:=&?~#+!$,;'@()*[]"), data=data, headers=headers)
    try:
        answer = (visit or _opener()).open(asked, timeout=reader.TIMEOUT)
    except HTTPError as e:  # an answer too: 404, 429, ...
        answer = e
    with answer:
        body = answer.read(MOST + 1)
        packed = (answer.headers.get("content-encoding") or "").lower()
        if packed in ("gzip", "x-gzip"):  # not asked for, but some send it anyway
            unpack = zlib.decompressobj(31)
            body = unpack.decompress(body, MOST + 1)
        kind = _kind(answer.headers.get("content-type") or "", body)
        return Got(url, answer.geturl() or url, answer.status, kind, body, "download"), answer.headers.get(
            "retry-after"
        )


def _download(url: str, expect, payload, visit):
    if _way["plain"]:
        return _plain(url, payload, visit)
    from scrapling.fetchers import Fetcher

    # A page is asked for as a visitor's browser does. For data "anything" is the honest answer to what we accept: some
    # sites give a page instead when they are asked the way a visitor would.
    extra = {} if expect == "html" else {"headers": {"Accept": "*/*"}, "stealthy_headers": False}
    if payload is not None:
        extra = {"headers": {"Accept": "application/json"}, "stealthy_headers": False, "json": payload}
    if visit is not None:
        page = (visit.get if payload is None else visit.post)(url, **extra)
    else:
        way_out = {"proxy": GATEWAY, "follow_redirects": True} if GATEWAY else {"follow_redirects": "safe"}
        ask = Fetcher.get if payload is None else Fetcher.post
        page = ask(
            url,
            impersonate="chrome",
            timeout=reader.TIMEOUT,
            retries=1,
            verify=True,
            **way_out,
            **extra,
        )
    headers = {str(k).lower(): str(v) for k, v in dict(page.headers or {}).items()}
    body = page.body if isinstance(page.body, bytes) else str(page.body).encode("utf-8")
    kind = _kind(headers.get("content-type", ""), body)
    return Got(url, page.url or url, page.status, kind, body, "download"), headers.get("retry-after")


def as_sent(body: bytes) -> tuple:
    """(content type, body). Chrome wraps data in a little page of its own: take it out again."""
    text = body.decode("utf-8", errors="replace")
    data = re.search(r"<body[^>]*>\s*<pre[^>]*>\s*([\[{].*?)</pre>", text, re.S)
    if data and len(data[1]) > len(text) * 0.5:
        return "application/json", html.unescape(data[1]).encode("utf-8")
    xml = re.search(r'<div id="webkit-xml-viewer-source-xml">(.*?)</div>\s*(?:<div|</body)', text, re.S)
    return ("application/xml", xml[1].encode("utf-8")) if xml else ("text/html", body)


def _visit(url: str, solve: bool, selector=None) -> Got:
    from scrapling.fetchers import StealthyFetcher

    more = {"wait_selector": selector, "wait_selector_state": "attached"} if selector else {}
    with _browser:
        page = StealthyFetcher.fetch(
            url,
            headless=True,
            network_idle=True,
            page_action=reader._wait_for_text,
            wait=reader.SETTLE,
            timeout=reader.BROWSER_TIMEOUT,
            retries=1,
            solve_cloudflare=solve,
            proxy=GATEWAY or None,
            additional_args=reader.SAFE_BROWSER,
            **more,
        )
    body = page.body if isinstance(page.body, bytes) else str(page.html_content).encode("utf-8")
    kind, body = as_sent(body)
    return Got(url, page.url or url, page.status, kind, body, "solver" if solve else "browser")


def _reason(e: Exception) -> str:
    return f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else 'no details'}"


def _raise_when_unsafe(url: str, e: Exception, browser_decides: bool = False) -> None:
    """browser_decides: a browser comes next, and it refuses a broken certificate too (reader.SAFE_BROWSER)."""
    if fault := reader.certificate_fault(str(e)):
        if not (browser_decides and reader.HALF_SENT.search(str(e))):
            _stop(url, f"its security certificate is not in order ({fault})")
    if GATEWAY and reader.REFUSED.search(str(e)):
        _stop(url, "it leads to an address that is not safe")


def _give(url: str, got: Got, expect, max_bytes: int) -> Got:
    if len(got.body) > max_bytes:
        raise Refused(f"{url}: response larger than {max_bytes} bytes")
    if expect == "pdf" and not got.body.startswith(b"%PDF-"):
        raise Refused(f"{url}: expected a PDF but got {got.content_type}")
    if expect == "html" and "html" not in got.content_type:
        raise Refused(f"{url}: expected HTML but got {got.content_type}")
    report.read(url, got.how)
    return got


def fetch(url: str, *, expect=None, max_bytes=15_000_000, retries=2, backoff=2.0, payload=None, visit=None) -> Got:
    """expect: None, "html" or "pdf". payload: data to send (a POST). visit: a session(). Refused when it is not read."""
    _check(url)
    browser = expect != "pdf" and payload is None and visit is None
    problem, status, cloudflare = "", None, False

    if not (browser and memory.needs_browser(url)):
        for attempt in range(retries + 1):
            pace.wait(url)
            try:
                got, retry_after = _download(url, expect, payload, visit)
            except Exception as e:  # curl has many kinds of error; all mean that nothing came
                _raise_when_unsafe(url, e, browser and _broken.get(server(url), 0) < GIVE_UP)
                problem, status = _reason(e), None
                if attempt < retries and not reader.HALF_SENT.search(str(e)):
                    pace.sleep(backoff * (attempt + 1))
                    continue
                break
            _check_move(url, got.final_url)
            problem, status = f"HTTP {got.status}", got.status
            page = got.body.decode("utf-8", errors="replace")
            cloudflare = bool(reader.CLOUDFLARE.search(page[:200_000]))
            if got.status in GONE:
                report.failed(url, problem)
                raise Refused(f"{url}: {problem}", got.status)
            if got.status == 429:
                pace.too_many(url, retry_after)
                if attempt < retries:
                    continue
                report.failed(url, problem)  # a matter of speed: another way in would only make it worse
                raise Refused(f"{url}: {problem}", 429)
            if "html" in got.content_type and reader.robot_check(page):
                problem, status = "a robot check", got.status if got.status >= 400 else 403
                break
            if got.status in LATER and attempt < retries:
                pace.sleep(backoff * (attempt + 1))
                continue
            if got.status >= 400:
                break
            if expect == "html" and not got.body.strip():
                problem = f"HTTP {got.status} with an empty page"
                if attempt < retries:
                    pace.sleep(backoff * (attempt + 1))
                    continue
                break
            pace.fine(url)
            if browser:
                memory.download_worked(url)
            return _give(url, got, expect, max_bytes)

    tried = [f"download: {problem}"] if problem else []
    host = server(url)
    if browser and _broken.get(host, 0) < GIVE_UP:
        for solve in (False, True):
            if solve and not cloudflare:
                break
            pace.wait(url)
            how = "solver" if solve else "browser"
            try:
                got = _visit(url, solve)
            except Exception as e:
                _raise_when_unsafe(url, e)
                tried.append(f"{how}: {_reason(e)}")
                continue
            _check_move(url, got.final_url)
            page = got.body.decode("utf-8", errors="replace")
            cloudflare = cloudflare or bool(reader.CLOUDFLARE.search(page[:200_000]))
            if got.status in GONE:
                report.failed(url, f"HTTP {got.status}")
                raise Refused(f"{url}: HTTP {got.status}", got.status)
            if got.status >= 400 or reader.robot_check(page):
                status = got.status if got.status >= 400 else 403
                tried.append(f"{how}: {'a robot check' if reader.robot_check(page) else f'HTTP {got.status}'}")
                continue
            _broken[host] = 0
            memory.browser_worked(url)
            return _give(url, got, expect, max_bytes)
        _broken[host] = _broken.get(host, 0) + 1
    reasons = "; ".join(tried) or "the browser failed on this site too often in this run"
    report.failed(url, reasons)
    raise Refused(f"{url}: {f'HTTP {status} ' if status else ''}({reasons})", status)


def render(url: str, *, selector=None, max_bytes=15_000_000) -> Got:
    """The finished page. selector: an element it has when it is ready."""
    _check(url)
    pace.wait(url)
    try:
        got = _visit(url, False, selector)
    except Exception as e:
        _raise_when_unsafe(url, e)
        report.failed(url, _reason(e))
        raise Refused(f"{url}: the browser could not load it ({_reason(e)})") from e
    _check_move(url, got.final_url)
    if got.status >= 400:
        report.failed(url, f"HTTP {got.status}")
        raise Refused(f"{url}: HTTP {got.status}", got.status)
    return _give(url, got, None, max_bytes)


def launch(p):
    """p: patchright's sync_playwright(). Open pages with new_context(p_browser)."""
    way_out = {"proxy": {"server": GATEWAY}} if GATEWAY else {}
    return p.chromium.launch(channel="chromium", headless=True, chromium_sandbox=True, **way_out)


def new_context(browser):
    return browser.new_context(ignore_https_errors=False, accept_downloads=False, permissions=[])
