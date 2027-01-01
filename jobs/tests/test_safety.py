import asyncio
import json
import re
import socket
import threading
from pathlib import Path

import pytest

from jobs import __main__ as command
from jobs import gateway, reader, safety
from jobs.safety import KNOWN_BAD, NoSuchName, NotLookedUp, Unsafe, check_address, public_ips

PAGE = b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello"


def resolves_to(*ips):
    return lambda host, port, **_: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips]


async def _talk(request: bytes, site=None) -> tuple:
    """What the gateway answers, and what arrived at the site behind it."""
    arrived = []

    async def far_end(r, w):
        arrived.append(await r.read(65_536))
        w.write(site)
        await w.drain()
        w.close()

    async def to_far_end(ips, host, port):
        assert ips == ["8.8.8.8"]  # the checked address, not the name
        return await asyncio.open_connection("127.0.0.1", far.sockets[0].getsockname()[1])

    far = await asyncio.start_server(far_end, "127.0.0.1", 0)
    near = await asyncio.start_server(gateway.serve, "127.0.0.1", 0)
    old, gateway.connect = gateway.connect, to_far_end
    try:
        r, w = await asyncio.open_connection("127.0.0.1", near.sockets[0].getsockname()[1])
        head, _, rest = request.partition(b"\r\n\r\n")
        w.write(head + b"\r\n\r\n")
        got = b""
        if rest:
            got = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
            w.write(rest)
        got += await asyncio.wait_for(r.read(-1), 5)
        w.close()
    finally:
        gateway.connect = old
        near.close()
        far.close()
    return got, arrived


def talk(monkeypatch, request, *ips, site=PAGE):
    monkeypatch.setattr(gateway.socket, "getaddrinfo", GETADDRINFO)
    monkeypatch.setattr(gateway, "public_ips", lambda host, port, _: public_ips(host, port, resolves_to(*ips)))
    return asyncio.run(_talk(request, site))


GETADDRINFO = socket.getaddrinfo


def test_a_public_site_gets_through_untouched(monkeypatch):
    got, arrived = talk(monkeypatch, b"CONNECT jobs.example.com:443 HTTP/1.1\r\n\r\nsecret", "8.8.8.8")
    assert got.startswith(b"HTTP/1.1 200") and got.endswith(b"hello")
    assert arrived == [b"secret"]


@pytest.mark.parametrize("ip", ["192.168.1.1", "10.0.0.5", "172.18.0.1", "127.0.0.1", "169.254.169.254", "0.0.0.0"])
@pytest.mark.parametrize("ask", [b"CONNECT router.example:443 HTTP/1.1", b"GET http://router.example/ HTTP/1.1"])
def test_nothing_in_the_browser_reaches_the_home_network(monkeypatch, ip, ask):
    got, arrived = talk(monkeypatch, ask + b"\r\n\r\n", ip)
    assert got.startswith(b"HTTP/1.1 403") and arrived == []


def test_one_private_answer_among_public_ones_is_enough_to_refuse(monkeypatch):
    got, arrived = talk(monkeypatch, b"CONNECT a.example:443 HTTP/1.1\r\n\r\n", "8.8.8.8", "192.168.1.1")
    assert got.startswith(b"HTTP/1.1 403") and arrived == []


@pytest.mark.parametrize("target", [b"a.example:22", b"a.example:8443", b"a.example:3128"])
def test_other_ports_are_refused(monkeypatch, target):
    got, arrived = talk(monkeypatch, b"CONNECT " + target + b" HTTP/1.1\r\n\r\n", "8.8.8.8")
    assert got.startswith(b"HTTP/1.1 403") and arrived == []


@pytest.mark.parametrize("junk", [b"hello", b"GET / HTTP/1.1", b"GET ftp://a.example/ HTTP/1.1", b"CONNECT :x HTTP/1.1"])
def test_nonsense_is_refused(monkeypatch, junk):
    got, arrived = talk(monkeypatch, junk + b"\r\n\r\n", "8.8.8.8")
    assert got.startswith(b"HTTP/1.1 400") and arrived == []


def test_a_plain_http_page_is_asked_for_the_way_the_site_expects(monkeypatch):
    ask = b"GET http://a.example/jobs?q=1 HTTP/1.1\r\nHost: a.example\r\nProxy-Connection: keep-alive\r\n\r\n"
    got, arrived = talk(monkeypatch, ask, "8.8.8.8")
    assert got.endswith(b"hello")
    assert arrived == [b"GET /jobs?q=1 HTTP/1.1\r\nHost: a.example\r\nConnection: close\r\n\r\n"]


def test_a_flood_of_data_is_cut_off(monkeypatch):
    monkeypatch.setattr(gateway, "MAX_BYTES", 100_000)
    got, _ = talk(monkeypatch, b"CONNECT a.example:443 HTTP/1.1\r\n\r\nx", "8.8.8.8", site=b"x" * 1_000_000)
    assert len(got) <= 100_100


@pytest.mark.parametrize("ip, word", [("192.168.1.1", "private"), ("0.0.0.0", "dangerous"), ("8.8.8.8", None)])
def test_the_gateway_says_whether_and_why(monkeypatch, ip, word):
    got, _ = talk(monkeypatch, b"GET /check?host=a.example&port=443 HTTP/1.1\r\n\r\n", ip)
    refused = json.loads(got.partition(b"\r\n\r\n")[2])["refused"]
    assert word in refused if word else refused is None


def test_a_known_dangerous_site_is_named_as_such():
    with pytest.raises(Unsafe, match=KNOWN_BAD):
        check_address("https://bad.example/", resolves_to("0.0.0.0"))


@pytest.mark.parametrize("ip", ["::1", "fe80::1%eth0", "fd00::1", "::ffff:192.168.1.1", "64:ff9b::c0a8:101", "2002:c0a8:101::1"])
def test_ipv6_does_not_hide_the_home_network(ip):
    with pytest.raises(Unsafe):
        check_address("https://a.example/", resolves_to(ip))


def says(*answers):
    """A name service: each answer is an error code or an address, one after the other (the last one stays)."""
    left = list(answers)

    def ask(host, port, **_):
        answer = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(answer, int):
            raise socket.gaierror(answer, "no")
        return resolves_to(answer)(host, port)

    return ask


@pytest.fixture
def pauses(monkeypatch):
    monkeypatch.setattr(safety, "_silent", {})
    return []


def test_a_name_that_does_not_exist_is_told_at_once(pauses):
    with pytest.raises(NoSuchName, match="could not be found"):
        check_address("https://no.example/", says(socket.EAI_NONAME), sleep=pauses.append)
    with pytest.raises(NoSuchName):
        check_address("https://no.example/", says(socket.EAI_NODATA), sleep=pauses.append)
    assert pauses == []


def test_a_short_failure_of_the_name_service_is_waited_out(pauses):
    check_address("https://a.example/", says(socket.EAI_AGAIN, socket.EAI_AGAIN, "8.8.8.8"), sleep=pauses.append)
    assert pauses == [2, 6]


def test_a_name_that_stays_without_an_answer_is_not_called_missing(pauses):
    for _ in range(3):
        with pytest.raises(NotLookedUp, match="could not be looked up right now"):
            check_address("https://a.example/", says(socket.EAI_AGAIN), sleep=pauses.append)
    assert pauses == [2, 6, 15]  # the next pages of that site do not wait all over again


def test_waiting_never_lets_a_private_address_through(pauses):
    with pytest.raises(Unsafe, match="private network"):
        check_address("https://a.example/", says(socket.EAI_AGAIN, "192.168.1.1"), sleep=pauses.append)


@pytest.mark.parametrize("fault, kind, status", [(socket.EAI_NONAME, "NoSuchName", b"502"), (socket.EAI_AGAIN, "NotLookedUp", b"503")])
def test_the_gateway_tells_a_missing_name_from_a_danger(monkeypatch, fault, kind, status):
    monkeypatch.setattr(gateway, "AGAIN", 0)
    monkeypatch.setattr(gateway, "public_ips", lambda host, port, _: public_ips(host, port, says(fault)))
    got, _ = asyncio.run(_talk(b"GET /check?host=a.example&port=443 HTTP/1.1\r\n\r\n", PAGE))
    assert json.loads(got.partition(b"\r\n\r\n")[2])["kind"] == kind
    got, arrived = asyncio.run(_talk(b"CONNECT a.example:443 HTTP/1.1\r\n\r\n", PAGE))
    assert got.startswith(b"HTTP/1.1 " + status) and arrived == []


def test_the_gateway_asks_a_silent_name_service_once_more(monkeypatch):
    monkeypatch.setattr(gateway, "AGAIN", 0)
    ask = says(socket.EAI_AGAIN, "8.8.8.8")
    monkeypatch.setattr(gateway, "public_ips", lambda host, port, _: public_ips(host, port, ask))
    got, arrived = asyncio.run(_talk(b"CONNECT a.example:443 HTTP/1.1\r\n\r\nsecret", PAGE))
    assert got.startswith(b"HTTP/1.1 200") and arrived == [b"secret"]


def test_the_box_asks_the_gateway(monkeypatch):
    ready = threading.Event()
    where = {}

    async def run():
        server = await asyncio.start_server(gateway.serve, "127.0.0.1", 0)
        where["port"], where["stop"], where["loop"] = server.sockets[0].getsockname()[1], asyncio.Event(), asyncio.get_running_loop()
        ready.set()
        await where["stop"].wait()
        server.close()

    answers = {"home.example": resolves_to("10.0.0.1"), "public.example": resolves_to("8.8.8.8"), "no.example": says(socket.EAI_NONAME)}
    monkeypatch.setattr(gateway, "public_ips", lambda h, p, _: public_ips(h, p, answers[h]))
    thread = threading.Thread(target=lambda: asyncio.run(run()))
    thread.start()
    ready.wait(5)
    monkeypatch.setattr(safety, "GATEWAY", f"http://127.0.0.1:{where['port']}")
    try:
        check_address("https://public.example/")
        with pytest.raises(Unsafe, match="private network"):
            check_address("https://home.example/")
        with pytest.raises(NoSuchName):
            check_address("https://no.example/")
    finally:
        where["loop"].call_soon_threadsafe(where["stop"].set)
        thread.join(5)


def test_nothing_is_opened_when_the_gateway_is_silent(monkeypatch):
    monkeypatch.setattr(safety, "GATEWAY", "http://127.0.0.1:9")
    monkeypatch.setattr(safety, "WAIT", 0)
    with pytest.raises(Unsafe, match="does not answer"):
        check_address("https://public.example/")


def test_a_redirect_the_gateway_refuses_ends_the_attempt(monkeypatch):
    monkeypatch.setattr(reader, "GATEWAY", "http://gateway:3128")

    def download(url):
        raise ConnectionError("Failed to perform, curl: (56) CONNECT tunnel failed, response 403.")

    with pytest.raises(Unsafe):
        reader.read("https://a.example/", ways=(("download", download),), check=lambda u: None)


def test_both_ways_of_reading_go_through_the_gateway(monkeypatch):
    from scrapling.fetchers import Fetcher, StealthyFetcher

    seen = []
    monkeypatch.setattr(reader, "GATEWAY", "http://gateway:3128")
    monkeypatch.setattr(Fetcher, "get", lambda url, **kw: seen.append(kw["proxy"]))
    monkeypatch.setattr(StealthyFetcher, "fetch", lambda url, **kw: seen.append(kw["proxy"]))
    reader._download("https://a.example/")
    reader._browse("https://a.example/")
    assert seen == ["http://gateway:3128"] * 2


def test_the_check_fails_when_a_protection_does_not_work(monkeypatch, capsys):
    page = reader.Page("u", "u", 200, "download", b"", "x" * 500, "", 1.0, [])
    monkeypatch.setattr(command, "GATEWAY", "http://gateway:3128")
    monkeypatch.setattr(command, "read", lambda url: page)
    monkeypatch.setattr(command, "PROTECTIONS", (("one", lambda: True), ("two", lambda: False)))
    assert command.check() == 1
    assert "FAILED  two" in capsys.readouterr().out
    monkeypatch.setattr(command, "PROTECTIONS", (("one", lambda: True),))
    assert command.check() == 0


def test_the_box_keeps_its_locks():
    yaml = pytest.importorskip("yaml")
    setup = yaml.safe_load((Path(__file__).parents[1] / "compose.yaml").read_text())
    boxes = setup["services"]
    assert set(boxes) == {"scraper", "collector", "searcher", "courier", "gateway"}
    assert setup["networks"]["inside"]["internal"] is True
    for name, box in boxes.items():
        assert box["read_only"] is True and box["cap_drop"] == ["ALL"] and "ports" not in box
        assert "no-new-privileges:true" in box["security_opt"]
        assert box["networks"] == (["inside", "outside"] if name == "gateway" else ["inside"])
    for name in ("scraper", "collector", "searcher"):  # they read web pages: one folder of the computer, a volume inside Docker, and no key
        assert boxes[name]["environment"]["JOBS_GATEWAY"]
        assert boxes[name]["volumes"] == ["./output:/output", "work:/work"]
    assert boxes["courier"]["volumes"] == ["work:/work:ro", "key:/key", "post:/post"] and "cap_add" not in boxes["courier"]
    assert boxes["gateway"]["dns"] == ["1.1.1.2", "1.0.0.2"] and "volumes" not in boxes["gateway"]


def test_the_box_holds_one_exact_version_of_job_finder():
    dockerfile = (Path(__file__).parents[1] / "Dockerfile").read_text()
    assert re.search(r"^ARG JOB_FINDER_VERSION=[0-9a-f]{40}$", dockerfile, re.M)
