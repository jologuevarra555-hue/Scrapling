"""python -m jobs.tunnel HOST PORT: lets ssh go out through the gateway (its ProxyCommand)."""

import os
import socket
import sys
import threading
from urllib.parse import urlsplit

from .safety import GATEWAY


def main(host: str, port: str) -> int:
    way = urlsplit(GATEWAY)
    link = socket.create_connection((way.hostname, way.port), timeout=30)
    link.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode())
    head = b""
    while not head.endswith(b"\r\n\r\n"):
        byte = link.recv(1)
        if not byte or len(head) > 8000:
            break
        head += byte
    if b" 200 " not in head.split(b"\r\n")[0] + b" ":
        print(f"The gateway said no: {head[:200].decode(errors='replace')}", file=sys.stderr)
        return 1
    link.settimeout(None)

    def out():
        while data := os.read(0, 65_536):
            link.sendall(data)
        try:
            link.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    threading.Thread(target=out, daemon=True).start()
    while data := link.recv(65_536):
        while data:
            data = data[os.write(1, data) :]
    return 0


if __name__ == "__main__":
    code = main(*sys.argv[1:3])
    sys.stdout.flush()
    os._exit(code)
