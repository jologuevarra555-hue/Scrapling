import socket

import pytest

from jobs import reader
from jobs.reader import NotRead, Unsafe, check_address, read

URL = "https://jobs.example.com/list"
LONG = "Water operator, City of Example. " * 20


class FakePage:
    def __init__(self, text=LONG, status=200, url=URL, html=None):
        self.text, self.status, self.url = text, status, url
        self.body = (html or f"<html><body>{text}</body></html>").encode()

    def get_all_text(self, **_):
        return self.text

    def markdown(self):
        return self.text


def ways(**answers):
    """Stand-ins for the three ways of reading. An exception is raised, a page is returned; `asked` keeps the order."""
    asked = []

    def way(name):
        def go(url):
            asked.append(name)
            answer = answers[name]
            if isinstance(answer, Exception):
                raise answer
            return answer

        return go

    return tuple((n, way(n)) for n in ("download", "browser", "solver")), asked


def resolves_to(*ips):
    return lambda host, port, **_: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips]


def ok(url):
    return None


def test_the_download_is_enough_when_it_works():
    w, asked = ways(download=FakePage())
    page = read(URL, ways=w, check=ok)
    assert (page.how, asked) == ("download", ["download"])


@pytest.mark.parametrize("first", [FakePage(status=403), FakePage(text="Loading..."), ConnectionError("reset")])
def test_the_browser_is_next_after_a_refusal_an_empty_page_or_an_error(first):
    w, asked = ways(download=first, browser=FakePage())
    page = read(URL, ways=w, check=ok)
    assert page.how == "browser" and asked == ["download", "browser"] and page.tried


def test_the_solver_is_used_only_for_a_cloudflare_check():
    check = FakePage(status=403, html="<title>Just a moment...</title>cType: 'managed'")
    w, asked = ways(download=check, browser=check, solver=FakePage())
    assert read(URL, ways=w, check=ok).how == "solver"

    w, asked = ways(download=FakePage(status=403), browser=FakePage(status=403), solver=FakePage())
    with pytest.raises(NotRead):
        read(URL, ways=w, check=ok)
    assert asked == ["download", "browser"]


def test_a_robot_check_answered_with_200_is_not_taken_for_the_page():
    check = FakePage(html="<title>One moment, please...</title>" + LONG)
    w, _ = ways(download=check, browser=check)
    with pytest.raises(NotRead) as e:
        read(URL, ways=w, check=ok)
    assert "a robot check" in e.value.tried[0]


@pytest.mark.parametrize("status, word", [(404, "gone"), (410, "gone"), (429, "too many")])
def test_a_page_that_is_gone_or_a_busy_site_is_not_asked_again(status, word):
    w, asked = ways(download=FakePage(status=status), browser=FakePage())
    with pytest.raises(NotRead, match=word):
        read(URL, ways=w, check=ok)
    assert asked == ["download"]


def test_a_broken_certificate_stops_everything():
    w, asked = ways(download=Exception("SSL certificate problem: self-signed certificate"), browser=FakePage())
    with pytest.raises(NotRead, match="certificate"):
        read(URL, ways=w, check=ok)
    assert asked == ["download"]


def test_a_short_page_is_kept_when_nothing_better_comes():
    w, _ = ways(download=FakePage(text="No jobs today."), browser=ConnectionError("no browser"))
    page = read(URL, ways=w, check=ok)
    assert (page.how, page.text) == ("download", "No jobs today.") and page.nearly_empty


def test_a_redirect_into_the_home_network_is_refused():
    w, _ = ways(download=FakePage(url="http://192.168.0.1/"))
    with pytest.raises(Unsafe):
        read(URL, ways=w, check=lambda u: check_address(u, resolves_to("192.168.0.1" if "192" in u else "8.8.8.8")))


@pytest.mark.parametrize(
    "url",
    ["file:///etc/passwd", "ftp://example.com/", "https://me:secret@example.com/", "https://example.com:8443/", "nonsense"],
)
def test_strange_addresses_are_refused(url):
    with pytest.raises(Unsafe):
        check_address(url, resolves_to("8.8.8.8"))


@pytest.mark.parametrize("ip", ["127.0.0.1", "192.168.1.1", "10.0.0.5", "169.254.169.254", "100.64.0.1", "0.0.0.0"])
def test_a_name_that_leads_inside_the_network_is_refused(ip):
    with pytest.raises(Unsafe):
        check_address(URL, resolves_to("8.8.8.8", ip))


def test_an_ordinary_public_address_is_fine():
    check_address(URL, resolves_to("8.8.8.8"))


def test_scrapling_itself_also_refuses_the_home_network():
    from scrapling.engines.toolbelt.navigation import _INTERNAL_REQUESTS

    assert _INTERNAL_REQUESTS == "0"


class SlowPage:
    """A page that shows its text at the third look. The first look fails, as when it moves to another address."""

    looks = 0

    def locator(self, _):
        return self

    @property
    def first(self):
        return self

    def inner_text(self, timeout):
        self.looks += 1
        if self.looks == 1:
            raise RuntimeError("navigating")
        return LONG if self.looks == 3 else "Careers"

    def wait_for_timeout(self, _):
        pass


def test_a_page_that_draws_itself_late_is_waited_for():
    page = SlowPage()
    reader._wait_for_text(page)
    assert page.looks == 3


def test_the_check_does_not_count_a_nearly_empty_page(monkeypatch, capsys):
    from jobs import __main__ as command

    page = reader.Page(URL, URL, 200, "browser", b"", "Careers", "Careers", 1.0, [])
    monkeypatch.setattr(command, "read", lambda url: page)
    assert command.check() == 1
    assert "0 of 5" in capsys.readouterr().out


def test_the_browser_starts_with_the_safe_settings(monkeypatch):
    from scrapling.fetchers import StealthyFetcher

    seen = {}
    monkeypatch.setattr(StealthyFetcher, "fetch", lambda url, **kw: seen.update(kw))
    reader._browse(URL)
    args = seen["additional_args"]
    assert args["chromium_sandbox"] is True and args["ignore_https_errors"] is False
    assert args["accept_downloads"] is False


def test_the_safe_settings_reach_chrome():
    """An update of Scrapling that stops passing them on would quietly switch the protection off."""
    from scrapling.engines._browsers._stealth import StealthySession

    session = StealthySession(additional_args=reader.SAFE_BROWSER)
    given = session._browser_options | session._context_options
    assert {k: given[k] for k in reader.SAFE_BROWSER} == reader.SAFE_BROWSER
    assert "--no-sandbox" not in given["args"]


def test_a_guarded_site_is_not_a_robot_check_until_the_page_is_nearly_empty():
    guard = '<script src="/_Incapsula_Resource?SWJ=1"></script>'
    assert not reader.robot_check(f"<title>Jobs</title>{guard}" + "<li>Water operator</li>" * 1000)
    assert reader.robot_check(f"<html><head>{guard}</head><body></body></html>")
    assert reader.robot_check("<title>Client Challenge</title>") and reader.robot_check("<title>Un instant...</title>")
