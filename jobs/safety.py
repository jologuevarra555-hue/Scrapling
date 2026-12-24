"""Is this address safe to open? Asked before every page, and by the gateway for every connection a page makes."""

import ipaddress
import json
import os
import socket
import time
from http.client import HTTPConnection, HTTPException
from urllib.parse import quote, urlsplit

# In the Docker box this is the only way out (see gateway.py and compose.yaml). Empty when the code runs outside it.
GATEWAY = os.environ.get("JOBS_GATEWAY", "")
WAIT = 15  # seconds the gateway gets to start

KNOWN_BAD = "is on the list of known dangerous sites"
# These wrap an IPv4 address inside an IPv6 one, which could hide an address of the home network
WRAPPED = tuple(ipaddress.ip_network(n) for n in ("64:ff9b::/96", "2002::/16", "2001::/32"))


class Unsafe(Exception):
    """The address may not be opened at all."""


def check_shape(url: str) -> tuple:
    """(host, port) of an ordinary web address. Raises Unsafe otherwise."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise Unsafe("this is not a valid web address") from None
    if parts.scheme not in ("http", "https") or not host:
        raise Unsafe("only http:// and https:// addresses are read")
    if "@" in parts.netloc:
        raise Unsafe("an address with a user name or password is not read")
    port = port or (443 if parts.scheme == "https" else 80)
    check_port(port)
    return host, port


def check_port(port: int) -> None:
    if port not in (80, 443):
        raise Unsafe("only the standard web ports are read")


def public_ips(host: str, port: int, resolver=socket.getaddrinfo) -> list:
    """Where host leads. Raises Unsafe when any of it is not on the public internet."""
    try:
        answers = resolver(host, port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        raise Unsafe(f"the site name {host} could not be found") from None
    found = []
    for answer in answers:
        ip = ipaddress.ip_address(answer[4][0].split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if ip.is_unspecified:  # what the filtering name service answers for a dangerous site (see compose.yaml)
            raise Unsafe(f"{host} {KNOWN_BAD}")
        if not ip.is_global or ip.is_multicast or any(ip in n for n in WRAPPED if n.version == ip.version):
            raise Unsafe(f"{host} points inside a private network ({ip})")
        found.append(str(ip))
    if not found:
        raise Unsafe(f"the site name {host} could not be found")
    return found


def _ask_gateway(host: str, port: int) -> None:
    where = urlsplit(GATEWAY)
    end = time.monotonic() + WAIT
    while True:
        connection = HTTPConnection(where.hostname, where.port, timeout=20)
        try:
            connection.request("GET", f"/check?host={quote(host, safe='')}&port={port}")
            refused = json.loads(connection.getresponse().read())["refused"]
            break
        except (OSError, HTTPException, ValueError, KeyError):
            if time.monotonic() > end:
                raise Unsafe("the safety gateway does not answer, so nothing is opened") from None
            time.sleep(0.5)
        finally:
            connection.close()
    if refused:
        raise Unsafe(refused)


def check_address(url: str, resolver=None) -> None:
    """Only ordinary public web addresses. Raises Unsafe otherwise."""
    host, port = check_shape(url)
    if GATEWAY and resolver is None:
        _ask_gateway(host, port)  # the box itself cannot look up names
    else:
        public_ips(host, port, resolver or socket.getaddrinfo)
