"""python -m jobs.gateway: the only way from the scraper's box to the internet.

The scraper and its browser sit on a Docker network without a way out. Everything they open, including what a page opens
by itself, comes through here. Each connection is checked and then made to the very address that was checked, so a name
cannot change its answer in between. The home network, other ports and known dangerous sites are refused.

It never looks inside https: certificates are still checked by the scraper and its browser."""

import asyncio
import json
import socket
import time
from urllib.parse import parse_qs, urlsplit

from .safety import NoSuchName, NotLookedUp, Unsafe, check_port, public_ips

PORT = 3128
MAX_BYTES = 100_000_000  # from one connection
MORE_BYTES = {
    "github.com": 1_000_000_000
}  # Job Finder's saved jobs come from there in one go (100 MB in December 2026)
QUIET = 120  # seconds without any data before a connection is closed
CONNECT_TIMEOUT = 10
AGAIN = 1  # second before a name is asked for once more, when the name service gave no answer


async def allowed(host: str, port: int) -> list:
    check_port(port)
    try:
        return await asyncio.to_thread(public_ips, host, port, socket.getaddrinfo)
    except NotLookedUp:
        await asyncio.sleep(AGAIN)
        return await asyncio.to_thread(public_ips, host, port, socket.getaddrinfo)


async def connect(ips: list, host: str, port: int):
    """To a checked address, never to the name: looking it up again could give another answer."""
    error = OSError("no address")
    for ip in ips:
        try:
            return await asyncio.wait_for(asyncio.open_connection(ip, port), CONNECT_TIMEOUT)
        except (OSError, asyncio.TimeoutError) as e:
            error = e
    raise OSError(f"{host} does not answer") from error


async def pipe(source, target, last: list, limit=None) -> None:
    """last: [when anything passed, in either direction]. During a long download the other direction is silent, and that is fine."""
    passed = 0
    while True:
        try:
            data = await asyncio.wait_for(source.read(65_536), QUIET)
        except asyncio.TimeoutError:
            if time.monotonic() - last[0] < QUIET:
                continue
            raise
        if not data:
            return
        last[0] = time.monotonic()
        passed += len(data)
        if limit and passed > limit:
            print("CUT OFF: too much data from one site", flush=True)
            return
        target.write(data)
        await target.drain()


def answer(writer, status: str, body: str, kind: str = "text/plain") -> None:
    data = body.encode()
    head = f"HTTP/1.1 {status}\r\nContent-Type: {kind}; charset=utf-8\r\nContent-Length: {len(data)}\r\n"
    writer.write(f"{head}Connection: close\r\n\r\n".encode() + data)


def plain_request(method: str, target: str, version: str, lines: list) -> bytes:
    """An http:// request as the site itself expects it. One request per connection, so the next one is checked too."""
    parts = urlsplit(target)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    drop = ("proxy-", "connection:", "keep-alive:", "upgrade:")
    kept = [line for line in lines if line and not line.lower().startswith(drop)]
    return "\r\n".join([f"{method} {path} {version}", *kept, "Connection: close", "", ""]).encode("latin-1")


async def serve(reader, writer) -> None:
    host = "?"
    remote = None
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 20)
        first, *lines = head.decode("latin-1").split("\r\n")
        method, target, version = first.split(" ")

        if method == "GET" and target.startswith("/check?"):
            asked = parse_qs(urlsplit(target).query)
            refused = kind = None
            try:
                await allowed(asked["host"][0], int(asked["port"][0]))
            except Unsafe as e:
                refused, kind = str(e), type(e).__name__
            answer(writer, "200 OK", json.dumps({"refused": refused, "kind": kind}), "application/json")
            return

        tunnel = method == "CONNECT"
        parts = urlsplit(f"//{target}" if tunnel else target)
        if not parts.hostname or (not tunnel and parts.scheme != "http"):
            raise ValueError("not a web address")
        host, port = parts.hostname, parts.port or (443 if tunnel else 80)
        far_reader, remote = await connect(await allowed(host, port), host, port)
        if tunnel:
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        else:
            remote.write(plain_request(method, target, version, lines))
        last = [time.monotonic()]
        both = [
            asyncio.create_task(pipe(reader, remote, last)),
            asyncio.create_task(pipe(far_reader, writer, last, MORE_BYTES.get(host.lower(), MAX_BYTES))),
        ]
        try:
            await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in both:
                task.cancel()
            await asyncio.gather(*both, return_exceptions=True)
    except (NoSuchName, NotLookedUp) as e:  # there is nothing to open. Not a danger, so not the answer for one (403)
        answer(writer, "502 Bad Gateway" if isinstance(e, NoSuchName) else "503 Service Unavailable", str(e))
    except Unsafe as e:
        print(f"REFUSED {host}: {e}", flush=True)
        answer(writer, "403 Forbidden", str(e))
    except (ValueError, KeyError, asyncio.LimitOverrunError):
        answer(writer, "400 Bad Request", "not understood")
    except (OSError, asyncio.IncompleteReadError, asyncio.TimeoutError):
        if remote is None and not writer.is_closing():
            answer(writer, "502 Bad Gateway", "the site does not answer")
    finally:
        for end in (remote, writer):
            if end is not None:
                try:
                    end.close()
                    await end.wait_closed()
                except OSError:
                    pass


async def main(address: str = "0.0.0.0") -> None:
    server = await asyncio.start_server(serve, address, PORT)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
