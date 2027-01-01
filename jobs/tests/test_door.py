import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from jobs import compare, door
from jobs.door import Got, Refused
from jobs.memory import TRY_AGAIN, Memory
from jobs.pace import Pace, server
from jobs.report import Report
from jobs.safety import Unsafe

URL = "https://jobs.example.ca/list"
HTML = b"<html><body>" + b"Clerk. " * 100 + b"</body></html>"


class Clock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def site(monkeypatch):
    """A made-up site: `downloads` and `visits` are what it answers, one after the other."""

    class Site:
        downloads, visits, asked = [], [], []

        def answer(self, how, url, queue):
            self.asked.append(how)
            a = queue.pop(0)
            if isinstance(a, Exception):
                raise a
            status, body, *rest = a
            final = rest[0] if rest else url
            kind = "text/html" if body.lstrip().startswith(b"<") else "application/json"
            return Got(url, final, status, kind, body, how)

    s = Site()
    s.downloads, s.visits, s.asked, s.clock = [], [], [], Clock()
    monkeypatch.setattr(door, "_check", lambda url: None)
    monkeypatch.setattr(door, "_download", lambda url, *a: (s.answer("download", url, s.downloads), "7"))
    monkeypatch.setattr(door, "_visit", lambda url, solve, sel=None: s.answer("solver" if solve else "browser", url, s.visits))
    monkeypatch.setattr(door, "pace", Pace(s.clock, s.clock.sleep))
    monkeypatch.setattr(door, "memory", Memory())
    monkeypatch.setattr(door, "report", Report())
    monkeypatch.setattr(door, "_broken", {})
    return s


def test_a_download_that_works_is_given_back_exactly(site):
    site.downloads = [(200, b'{"jobs": []}')]
    got = door.fetch(URL)
    assert (got.body, got.content_type, site.asked) == (b'{"jobs": []}', "application/json", ["download"])


@pytest.mark.parametrize("first", [(403, HTML), (200, b"<title>Pardon Our Interruption</title>")])
def test_a_refusal_goes_to_the_browser_and_is_remembered(site, first):
    site.downloads, site.visits = [first], [(200, HTML), (200, HTML)]
    assert door.fetch(URL).how == "browser"
    assert door.fetch(URL).how == "browser"
    assert site.asked == ["download", "browser", "browser"]


def test_cloudflare_goes_to_the_solver(site):
    check = (403, b"<title>Just a moment...</title>cType: 'managed'")
    site.downloads, site.visits = [check], [check, (200, HTML)]
    assert door.fetch(URL).how == "solver"


def test_too_many_requests_means_waiting_never_another_way_in(site):
    site.downloads = [(429, b"<p>")] * 3
    with pytest.raises(Refused) as e:
        door.fetch(URL)
    assert e.value.status == 429 and "HTTP 429" in str(e.value)
    assert site.asked == ["download"] * 3 and sum(site.clock.slept) >= 14


def test_a_page_that_is_gone_is_an_answer(site):
    site.downloads = [(404, HTML)]
    with pytest.raises(Refused) as e:
        door.fetch(URL)
    assert e.value.status == 404 and site.asked == ["download"]


def test_a_passing_fault_is_tried_again(site):
    site.downloads = [(503, HTML), ConnectionError("reset"), (200, HTML)]
    assert door.fetch(URL).how == "download"


@pytest.mark.parametrize("ask", [{"expect": "pdf"}, {"payload": {"q": 1}}, {"visit": "a visit"}])
def test_the_browser_is_not_used_where_it_cannot_help(site, ask):
    site.downloads = [(403, HTML)]
    with pytest.raises(Refused) as e:
        door.fetch(URL, **ask)
    assert e.value.status == 403 and site.asked == ["download"]


def test_a_site_the_browser_cannot_read_is_left_alone_after_a_while(site):
    site.downloads, site.visits = [(403, HTML)] * 5, [(403, HTML)] * 5
    for _ in range(5):
        with pytest.raises(Refused):
            door.fetch(URL)
    assert site.asked.count("browser") == door.GIVE_UP


def test_a_broken_certificate_stops_the_site_and_is_reported(site):
    site.downloads = [Exception("SSL certificate problem: self-signed certificate")]
    with pytest.raises(Refused, match="safety"):
        door.fetch(URL)
    assert site.asked == ["download"] and "STOPPED FOR SAFETY" in door.report.text()


@pytest.mark.parametrize(
    "error, said",
    [
        ("SSL certificate problem: certificate has expired", "it has expired"),
        ("SSL: no alternative certificate subject name matches target hostname 'www.a.ca'", "it belongs to another website"),
        ("SSL certificate problem: self-signed certificate in certificate chain", "the site made it itself"),
        ("net::ERR_CERT_AUTHORITY_INVALID at https://a.ca/", "nobody known vouches for it"),
        ("error:0A:SSL routines:OPENSSL_internal:CERTIFICATE_VERIFY_FAILED", "it could not be checked"),
        ("TLS connect error: error:10000410:SSL routines:OPENSSL_internal:SSLV3_ALERT_HANDSHAKE_FAILURE", ""),
        ("net::ERR_ABORTED at https://a.ca/certificate-programs", ""),
    ],
)
def test_what_is_wrong_with_a_certificate(error, said):
    assert door.reader.certificate_fault(error) == said


HALF_SENT = Exception("SSL certificate problem: unable to get local issuer certificate")


def test_chrome_decides_about_a_certificate_that_was_half_sent(site):
    site.downloads, site.visits = [HALF_SENT], [(200, HTML)]
    assert door.fetch(URL).how == "browser" and site.asked == ["download", "browser"]


def test_when_chrome_refuses_it_too_the_site_is_stopped(site):
    site.downloads, site.visits = [HALF_SENT], [Exception("net::ERR_CERT_AUTHORITY_INVALID")]
    with pytest.raises(Refused, match="safety.*nobody known"):
        door.fetch(URL)
    assert "STOPPED FOR SAFETY" in door.report.text()


@pytest.mark.parametrize("ask", [{"expect": "pdf"}, {"payload": {"q": 1}}, {"visit": "a visit"}])
def test_without_chrome_a_half_sent_certificate_stops_the_site(site, ask):
    site.downloads = [HALF_SENT]
    with pytest.raises(Refused, match="safety"):
        door.fetch(URL, **ask)


def test_a_site_we_cannot_agree_with_is_a_fault_not_a_danger(site):
    site.downloads = [Exception("TLS connect error: error:10000410:SSL routines:OPENSSL_internal:SSLV3_ALERT_HANDSHAKE_FAILURE")] * 3
    site.visits = [(200, HTML)]
    assert door.fetch(URL).how == "browser"


def test_a_missing_name_after_a_redirect_is_not_a_danger(site, monkeypatch):
    monkeypatch.setattr(door, "GATEWAY", "http://gateway:3128")
    site.downloads = [ConnectionError("curl: (7) CONNECT tunnel failed, response 502")]
    site.visits = [Exception("net::ERR_TUNNEL_CONNECTION_FAILED")]
    with pytest.raises(Refused) as e:
        door.fetch(URL, retries=0)
    assert "safety" not in str(e.value) and "STOPPED" not in door.report.text()


def test_where_a_site_sends_us_is_checked_too(site, monkeypatch):
    def check(url):
        if "strange" in url:
            raise Refused("stopped for safety")

    monkeypatch.setattr(door, "_check", check)
    site.downloads = [(200, HTML, "https://strange.example.net/"), (200, HTML, "https://acme.bamboohr.com/careers")]
    with pytest.raises(Refused, match="safety"):
        door.fetch(URL)
    assert door.fetch(URL).how == "download"


def test_an_unsafe_address_is_never_asked(site, monkeypatch):
    def check(url):
        raise Unsafe("points inside a private network")

    monkeypatch.undo()
    monkeypatch.setattr(door, "check_address", check)
    monkeypatch.setattr(door, "report", Report())
    with pytest.raises(Refused, match="safety"):
        door.fetch(URL)


@pytest.mark.parametrize("expect, body", [("pdf", HTML), ("html", b'{"a": 1}')])
def test_something_else_than_expected_is_an_error(site, expect, body):
    site.downloads = [(200, body)]
    with pytest.raises(Refused, match="expected"):
        door.fetch(URL, expect=expect)


def test_data_shown_by_chrome_is_unwrapped():
    data = json.dumps({"title": "Clerk & Cook <1>", "n": list(range(50))})
    shown = data.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    page = f'<html><head></head><body><pre style="x">{shown}</pre><div class="json-formatter-container"></div></body></html>'
    assert door.as_sent(page.encode()) == ("application/json", data.encode())
    assert door.as_sent(HTML) == ("text/html", HTML)


def test_employers_on_one_server_share_a_queue():
    clock = Clock()
    pace = Pace(clock, clock.sleep)
    for name in ("a", "b", "c"):
        pace.wait(f"https://{name}.bamboohr.com/x")
    assert clock.slept == [0.5, 0.5]
    pace.wait("https://other.ca/")
    assert len(clock.slept) == 2
    assert server("https://a.wd3.myworkdayjobs.com/") != server("https://b.wd5.myworkdayjobs.com/")


def test_after_too_many_requests_everyone_waits_and_goes_slower():
    clock = Clock()
    pace = Pace(clock, clock.sleep)
    assert pace.too_many("https://a.bamboohr.com/", "30") == 30
    assert pace.too_many("https://a.bamboohr.com/", "9999") == 120
    pace.wait("https://b.bamboohr.com/")
    pace.wait("https://b.bamboohr.com/")
    assert clock.slept == [120, 2.0]


def test_the_memory_survives_a_restart_and_a_broken_file(tmp_path):
    now = [1_000_000_000.0]
    path = tmp_path / "memory.json"
    Memory(path, lambda: now[0]).browser_worked(URL)
    assert Memory(path, lambda: now[0]).needs_browser(URL)
    now[0] += TRY_AGAIN
    assert not Memory(path, lambda: now[0]).needs_browser(URL)
    path.write_text("not json")
    assert not Memory(path).needs_browser(URL)


def test_the_comparison_judges_fairly():
    full, half = {"a": True, "b": True}, {"a": True}
    assert compare.verdict(full, half)[0] == "OK"
    assert compare.verdict(half, full)[0] == "FEWER"
    assert compare.verdict({}, full)[0] == "FAILED"
    assert compare.verdict({}, {})[0] == "OK"
    assert compare.verdict({"a": False, "b": True}, full)[0] == "NO TEXT"
    assert compare.verdict(full, None)[0] == "?"
    assert len(set(compare.EMPLOYERS)) == 50


def test_a_slowed_server_gets_faster_again_after_many_good_answers():
    clock = Clock()
    pace = Pace(clock, clock.sleep)
    pace.too_many("https://a.bamboohr.com/", "1")
    pace.too_many("https://a.bamboohr.com/", "1")
    assert pace.gap["bamboohr.com"] == 2.0
    for _ in range(39):
        pace.fine("https://b.bamboohr.com/")
    assert pace.gap["bamboohr.com"] == 2.0
    for _ in range(400):
        pace.fine("https://b.bamboohr.com/")
    assert pace.gap["bamboohr.com"] == 0.5


def test_the_second_try_asks_as_a_simple_program(monkeypatch):
    seen = []

    class Answers(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.headers["User-Agent"], self.headers.get("Cookie")))
            self.send_response(404 if self.path == "/gone" else 200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Set-Cookie", "guest=1")
            self.end_headers()
            self.wfile.write(HTML)

        do_POST = do_GET

        def log_message(self, *_):
            pass

    web = HTTPServer(("127.0.0.1", 0), Answers)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    monkeypatch.setattr(door, "_way", {"plain": False})
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    door.second_try()
    home = f"http://127.0.0.1:{web.server_port}"
    try:
        visit = door.session()
        got, _ = door._download(f"{home}/a b", "html", None, visit)
        assert (got.status, got.content_type, got.body) == (200, "text/html", HTML)
        assert door._download(f"{home}/gone", None, {"page": 1}, visit)[0].status == 404
    finally:
        web.shutdown()
    assert seen == [(door.AGENT, None), (door.AGENT, "guest=1")]


@pytest.mark.parametrize(
    "named, body, kind",
    [
        ("Text/HTML; charset=utf-8", b"", "text/html"),
        ("", b"\xef\xbb\xbf\r\n<!DOCTYPE html><html>", "text/html"),
        ("", b"<!-- made by a program -->\n<html>", "text/html"),
        ("", b"<?xml version='1.0'?><jobs/>", door.UNKNOWN),
        ("", b"MZ\x90 a program", door.UNKNOWN),
        ("application/x-msdownload", b"<html>", "application/x-msdownload"),
        ("", b"", door.UNKNOWN),
    ],
)
def test_a_page_without_a_named_kind_is_known_by_its_content(named, body, kind):
    assert door._kind(named, body) == kind


def test_an_empty_page_is_asked_for_again(site):
    site.downloads = [(200, b""), (200, HTML)]
    assert door.fetch(URL, expect="html", visit=object()).body == HTML
    site.downloads = [(200, b" ")] * 3
    with pytest.raises(Refused, match="an empty page"):
        door.fetch(URL, expect="html", visit=object())
