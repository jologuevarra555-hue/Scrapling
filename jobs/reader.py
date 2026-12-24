"""Read one public page, trying each way in turn: a plain download that looks like Chrome, a hidden browser, and a hidden
browser that solves Cloudflare's check. The first page with real content wins.

An address that is not safe, a broken security certificate, a page that is gone and "too many requests" end the attempt:
another way in would not help, or would make things worse."""

import ipaddress
import re
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

TIMEOUT = 30  # seconds, plain download
BROWSER_TIMEOUT = 60_000  # milliseconds
SETTLE = 1_000  # milliseconds a page gets to finish after its text is there
PATIENCE = 15  # seconds a page drawn by scripts gets to show its text
LITTLE_TEXT = 200  # characters: less than this and the page is probably drawn by a script

# Chrome as Scrapling starts it has no sandbox and accepts broken certificates. Ours has the first and refuses the second.
SAFE_BROWSER = {
    "chromium_sandbox": True,
    "ignore_https_errors": False,
    "accept_downloads": False,
    "permissions": [],
}

CLOUDFLARE = re.compile(r"cType: '|challenges\.cloudflare\.com/turnstile/v|<title>Just a moment", re.I)
ROBOT_CHECK = re.compile(
    r"<title>(?:Just a moment|One moment, please|Attention Required!|Access denied|Pardon Our Interruption)"
    r"|/\.well-known/sgcaptcha|cType: '|_Incapsula_Resource|geo\.captcha-delivery\.com",
    re.I,
)
CERTIFICATE = re.compile(r"certificate|ERR_CERT|ERR_SSL|SSL routines", re.I)


class Unsafe(Exception):
    """The address may not be opened at all."""


class NotRead(Exception):
    """No way of reading worked. `tried` says what happened at each."""

    def __init__(self, message: str, tried: list):
        super().__init__(message)
        self.tried = tried


@dataclass
class Page:
    url: str
    final_url: str
    status: int
    how: str  # "download", "browser" or "solver"
    body: bytes
    text: str
    markdown: str
    seconds: float
    tried: list = field(default_factory=list)  # what went wrong before it worked

    @property
    def nearly_empty(self) -> bool:
        return len(self.text) < LITTLE_TEXT


def check_address(url: str, resolver=socket.getaddrinfo) -> None:
    """Only ordinary public web addresses. Raises Unsafe otherwise."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise Unsafe("this is not a valid web address") from None
    if parts.scheme not in ("http", "https") or not host:
        raise Unsafe("only http:// and https:// addresses are read")
    if "@" in parts.netloc:
        raise Unsafe("an address with a user name or password is not read")
    if port not in (None, 80, 443):
        raise Unsafe("only the standard web ports are read")
    try:
        answers = resolver(host, port or 443, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        raise Unsafe(f"the site name {host} could not be found") from None
    for answer in answers:
        ip = ipaddress.ip_address(answer[4][0].split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast:
            raise Unsafe(f"{host} points inside a private network ({ip})")


def _download(url: str):
    from scrapling.fetchers import Fetcher

    return Fetcher.get(url, impersonate="chrome", timeout=TIMEOUT, retries=1, follow_redirects="safe", verify=True)


def _wait_for_text(page) -> None:
    """Some job sites go quiet first and draw their list seconds later (PeopleSoft: City of Winnipeg)."""
    end = time.monotonic() + PATIENCE
    while time.monotonic() < end:
        try:
            if len(page.locator("body").first.inner_text(timeout=2_000).strip()) >= LITTLE_TEXT:
                return
        except Exception:  # the page is moving on to its next address: look again
            pass
        page.wait_for_timeout(500)


def _browse(url: str, solve: bool = False):
    from scrapling.fetchers import StealthyFetcher

    return StealthyFetcher.fetch(
        url,
        headless=True,
        network_idle=True,
        page_action=_wait_for_text,
        wait=SETTLE,
        timeout=BROWSER_TIMEOUT,
        retries=1,
        solve_cloudflare=solve,
        additional_args=SAFE_BROWSER,
    )


def _solve(url: str):
    return _browse(url, solve=True)


WAYS = (("download", _download), ("browser", _browse), ("solver", _solve))


def _text(page) -> str:
    return re.sub(r"\s+", " ", str(page.get_all_text(ignore_tags=("script", "style", "noscript")) or "")).strip()


def read(url: str, *, ways=WAYS, check=check_address) -> Page:
    """The page at url. Unsafe when it may not be opened; NotRead when no way worked."""
    check(url)
    tried: list = []
    start = time.monotonic()
    cloudflare = False
    thin = None  # a page that opened but had almost no text: better than nothing if the browser fails

    for how, way in ways:
        if how == "solver" and not cloudflare:
            continue  # nothing there for it to solve
        try:
            page = way(url)
        except Exception as e:  # each way has its own kinds of error; all mean "try the next one"
            reason = f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else 'no details'}"
            tried.append(f"{how}: {reason}")
            if CERTIFICATE.search(str(e)):
                raise NotRead("the site's security certificate is not in order", tried) from e
            continue

        if page.url != url:
            check(page.url)
        body = page.body if isinstance(page.body, bytes) else str(page.body).encode("utf-8")
        source = body.decode("utf-8", errors="replace")
        cloudflare = cloudflare or bool(CLOUDFLARE.search(source))
        if page.status in (404, 410):
            tried.append(f"{how}: HTTP {page.status}")
            raise NotRead("the page is gone", tried)
        if page.status == 429:
            tried.append(f"{how}: HTTP 429")
            raise NotRead("the site says there were too many requests: wait before trying again", tried)
        if ROBOT_CHECK.search(source):
            tried.append(f"{how}: a robot check")
            continue
        if page.status >= 400:
            tried.append(f"{how}: HTTP {page.status}")
            continue

        text = _text(page)
        result = Page(url, page.url, page.status, how, body, text, page.markdown(), 0.0, tried)
        if not result.nearly_empty:
            break
        tried.append(f"{how}: only {len(text)} characters of text")
        if thin is None or len(text) > len(thin.text):
            thin = result
    else:
        if thin is None or not thin.text:
            raise NotRead("no way of reading it worked", tried)
        result = thin

    result.seconds = round(time.monotonic() - start, 1)
    return result
