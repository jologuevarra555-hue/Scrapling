"""Read one public page, trying each way in turn: a plain download that looks like Chrome, a hidden browser, and a hidden
browser that solves Cloudflare's check. The first page with real content wins.

An address that is not safe, a broken security certificate, a page that is gone and "too many requests" end the attempt:
another way in would not help, or would make things worse."""

import re
import time
from dataclasses import dataclass, field

from .safety import GATEWAY, Unsafe, check_address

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
# Words only a robot check has. The page's title is the surest sign; "cType" is in Cloudflare's own check.
ROBOT_CHECK = re.compile(
    r"<title>(?:Just a moment|One moment, please|Attention Required!|Access denied|Pardon Our Interruption|Client Challenge"
    r"|Access to this page has been denied|Un instant|Vérification de sécurité)|cType: '",
    re.I,
)
# Names of protection companies. Their script is also on every ordinary page of a site they guard (Boehringer, Rexall), so
# they mean a robot check only on a page with next to nothing on it.
GUARD = re.compile(
    r"/\.well-known/sgcaptcha|_Incapsula_Resource|captcha-delivery\.com|awsWafCookieDomainList|request is being verified",
    re.I,
)
SMALL = 10_000  # characters of HTML
CERTIFICATE = re.compile(r"certificate|ERR_CERT|ERR_SSL|SSL routines", re.I)
# Which fault it is: (words of the error, what to tell). The first that fits.
CERTIFICATE_FAULTS = (
    (re.compile(r"expired|not yet valid|ERR_CERT_DATE_INVALID", re.I), "it has expired"),
    (
        re.compile(r"subject name|hostname mismatch|not valid for|ERR_CERT_COMMON_NAME_INVALID", re.I),
        "it belongs to another website",
    ),
    (re.compile(r"self[- ]signed", re.I), "the site made it itself"),
    (re.compile(r"local issuer|ERR_CERT_AUTHORITY_INVALID", re.I), "nobody known vouches for it"),
)
# A site that forgot to send the middle part of its certificate. A download cannot look that part up, Chrome can: it decides,
# as strictly as for any visitor.
HALF_SENT = re.compile(r"unable to get (?:local )?issuer", re.I)
ABOUT_CERTIFICATE = re.compile(r"certificate|ERR_CERT", re.I)
REFUSED = re.compile(
    r"CONNECT\b.*\b403|Tunnel connection failed: 403|\b403\b.*CONNECT", re.I
)  # the gateway said no, usually after a redirect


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


def certificate_fault(error: str) -> str:
    """What is wrong with the site's certificate, in a few words. "" when the error is about something else, also when the two
    sides found no common way to talk ("SSL routines", ERR_SSL): then no certificate was looked at, so none is broken."""
    error = re.sub(r"https?://\S+", "", error)
    if not ABOUT_CERTIFICATE.search(error):
        return ""
    return next((said for words, said in CERTIFICATE_FAULTS if words.search(error)), "it could not be checked")


def robot_check(page: str) -> bool:
    """page: its HTML, whole."""
    return bool(ROBOT_CHECK.search(page[:200_000]) or (len(page) < SMALL and GUARD.search(page)))


def _download(url: str):
    from scrapling.fetchers import Fetcher

    # Behind the gateway every redirect is checked there. Scrapling's own check would only see the gateway's address.
    way_out = {"proxy": GATEWAY, "follow_redirects": True} if GATEWAY else {"follow_redirects": "safe"}
    return Fetcher.get(url, impersonate="chrome", timeout=TIMEOUT, retries=1, verify=True, **way_out)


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
        proxy=GATEWAY or None,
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
            if GATEWAY and REFUSED.search(str(e)):
                raise Unsafe("it leads to an address that is not safe") from e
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
        if robot_check(source):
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
