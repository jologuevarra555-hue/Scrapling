import base64
import hashlib
import json
import os
import socket

import subprocess
import sys
import threading
from pathlib import Path

import pytest

from jobs import collect, courier

SHARED = {"check": True, "capture_output": True, "text": True}


def git(folder, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(["git", "-C", str(folder), *who, *args], **SHARED).stdout.strip()


def put(top, name, value):
    path = top / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


@pytest.fixture
def github(tmp_path, monkeypatch):
    """A stand-in for the project on GitHub, with one employer's jobs."""
    project = tmp_path / "github"
    project.mkdir()
    git(project, "init", "-q", "-b", "main", ".")
    git(project, "config", "uploadpack.allowFilter", "true")
    put(project, "pipeline/x.json", {})
    put(project, "scripts/x.json", {})
    put(project, "sources.json", {"sources": []})
    put(project, "data/raw/acme/postings.json", {"postings": ["old"]})
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "one")
    monkeypatch.setattr(collect, "WORK", tmp_path / "work")
    monkeypatch.setattr(collect, "OUTBOX", tmp_path / "work" / "outbox")
    (tmp_path / "work").mkdir()
    return project


def test_jobs_wait_here_until_github_took_them_in(github, tmp_path):
    live, remote = tmp_path / "work" / "live", f"file://{github}"
    file = live / "data/raw/acme/postings.json"
    assert collect.newest(live, remote) is True and "old" in file.read_text()

    put(live, "data/raw/acme/postings.json", {"postings": ["new"]})
    put(collect.OUTBOX, "delivery.json", {"id": "1"})
    put(github, "sources.json", {"sources": [{"id": "acme"}]})
    git(github, "commit", "-qam", "two")
    assert collect.newest(live, remote) is False
    assert "new" in file.read_text() and "acme" in (live / "sources.json").read_text()  # own jobs, newest list

    put(github, "data/raw/acme/postings.json", {"postings": ["taken"]})
    put(github, "data/delivery.json", {"id": "1", "holds": ["acme"]})
    git(github, "add", "-A")
    git(github, "commit", "-qm", "three")
    git(live, "sparse-checkout", "set", "--no-cone", "/data/raw/")  # as an older version left it
    assert collect.newest(live, remote) is True and "taken" in file.read_text() and (live / "data/delivery.json").exists()
    assert json.loads((collect.WORK / "taken.json").read_text())["holds"] == ["acme"]


@pytest.fixture
def outbox(tmp_path):
    box = tmp_path / "outbox"
    name = "data/raw/acme/postings.json"
    put(box, name, {"postings": []})
    put(box, "delivery.json", {"id": "7", "made": "2026-12-30", "files": {name: None}})
    return box


def test_the_courier_replaces_the_last_delivery(outbox, tmp_path):
    inbox = tmp_path / "inbox.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(inbox)], check=True)
    for _ in range(2):
        assert courier.send(outbox, tmp_path / "parcel", str(inbox)) == "7"
    assert git(inbox, "rev-list", "--count", "main") == "1"
    assert git(inbox, "ls-tree", "-r", "--name-only", "main").split() == ["data/raw/acme/postings.json", "delivery.json"]
    assert not (tmp_path / "parcel").exists()


@pytest.mark.parametrize("name", ["../key/id_ed25519", ".github/workflows/x.yml", "data/raw/../../x/postings.json", "data/raw/a/run.py"])
def test_the_courier_takes_only_expected_names(outbox, tmp_path, name):
    put(outbox, "delivery.json", {"id": "7", "made": "x", "files": {name: None}})
    with pytest.raises(ValueError, match="unexpected"):
        courier.send(outbox, tmp_path / "parcel", "nowhere")


def test_the_courier_follows_no_link_and_takes_only_json(outbox, tmp_path):
    secret = tmp_path / "key" / "postings.json"
    put(tmp_path, "key/postings.json", {"secret": 1})
    file = outbox / "data/raw/acme/postings.json"
    file.unlink()
    file.symlink_to(secret)
    with pytest.raises(OSError):
        courier.plain_file(outbox, "data/raw/acme/postings.json")
    file.unlink()
    file.parent.rmdir()
    file.parent.symlink_to(secret.parent)
    with pytest.raises(OSError):
        courier.plain_file(outbox, "data/raw/acme/postings.json")
    (outbox / "x").write_text("-----BEGIN KEY-----")
    with pytest.raises(ValueError):
        courier.plain_file(outbox, "x")


def test_githubs_own_key_is_the_published_one():
    (line,) = Path(courier.__file__).with_name("known_hosts").read_text().splitlines()
    host, kind, key = line.split()
    mark = base64.b64encode(hashlib.sha256(base64.b64decode(key)).digest()).decode().rstrip("=")
    assert (host, kind) == ("[ssh.github.com]:443", "ssh-ed25519")
    assert mark == "+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU"  # docs.github.com, "GitHub's SSH key fingerprints"


def test_ssh_goes_out_through_the_gateway():
    asked = []

    def gate(listener):
        link, _ = listener.accept()
        with link:
            head = b""
            while not head.endswith(b"\r\n\r\n"):
                head += link.recv(1)
            asked.append(head.split(b"\r\n")[0])
            link.sendall(b"HTTP/1.1 200 Connection established\r\n\r\nHELLO ")
            while data := link.recv(1000):
                link.sendall(data.upper())

    with socket.create_server(("127.0.0.1", 0)) as listener:
        threading.Thread(target=gate, args=(listener,), daemon=True).start()
        way = {**os.environ, "JOBS_GATEWAY": f"http://127.0.0.1:{listener.getsockname()[1]}"}
        ran = subprocess.run(
            [sys.executable, "-m", "jobs.tunnel", "ssh.github.com", "443"],
            input=b"over and out", capture_output=True, env=way, timeout=20, cwd=Path(courier.__file__).parents[1],
        )
    assert ran.stdout == b"HELLO OVER AND OUT" and asked == [b"CONNECT ssh.github.com:443 HTTP/1.1"]


def test_the_status_is_plain(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(collect, "STATE", tmp_path / "s.json")
    monkeypatch.setattr(collect, "OUTBOX", tmp_path / "none")
    collect.status()
    put(tmp_path, "s.json", {"reading": False, "next": 1060})
    collect.status(now=1000)
    out = capsys.readouterr().out
    assert "not collected yet" in out and "begins in 0:01:00" in out


def test_only_one_collection_at_a_time(tmp_path, monkeypatch, capsys):
    import fcntl

    monkeypatch.setattr(collect, "WORK", tmp_path)
    with open(tmp_path / "lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert collect.main(sleep=lambda s: None) == 1
    assert "Another run" in capsys.readouterr().out



def test_rounds_follow_each_other_and_fall_back_to_the_readers_of_the_box(tmp_path, monkeypatch):
    class Enough(Exception):
        pass

    asked, waits, codes = [], [], iter([collect.OLD_READERS, 0, 1])

    def sleep(seconds):
        waits.append(round(seconds / 60))
        if len(waits) == 2:
            raise Enough

    monkeypatch.setattr(collect, "WORK", tmp_path)
    monkeypatch.setattr(collect, "STATE", tmp_path / "collect.json")
    monkeypatch.setattr(collect, "newest", lambda: True)
    monkeypatch.setattr(collect, "EVERY", 3 * 3600)
    monkeypatch.setattr(collect, "_round", lambda readers: asked.append(readers) or next(codes))
    looked = []
    monkeypatch.setattr(collect, "_look", lambda readers, seconds: looked.append(readers))
    monkeypatch.setenv("JOB_FINDER", "/in-the-box")
    with pytest.raises(Enough):
        collect.main(sleep)
    assert asked == [str(collect.LIVE), "/in-the-box", str(collect.LIVE)]
    assert looked == ["/in-the-box"]  # the quick look fills the rest after a good round, with the readers that worked
    assert waits == [180, 10]  # as set, and ten minutes after a failed round


def test_git_goes_through_the_gateway(tmp_path, monkeypatch):
    """In the box github.com has no address: only the gateway can reach it."""
    asked = []

    def gate(listener):
        link, _ = listener.accept()
        with link:
            asked.append(link.recv(1000).split(b"\r\n")[0])
            link.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")

    for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")  # restored after the test
    with socket.create_server(("127.0.0.1", 0)) as listener:
        threading.Thread(target=gate, args=(listener,), daemon=True).start()
        monkeypatch.setattr(collect.finder, "GATEWAY", f"http://127.0.0.1:{listener.getsockname()[1]}")
        with pytest.raises(subprocess.CalledProcessError):
            collect.newest(tmp_path / "live")
    assert asked == [b"CONNECT github.com:443 HTTP/1.1"]


def test_a_long_download_is_not_cut_off_because_the_other_side_is_silent(monkeypatch):
    import asyncio

    from jobs import gateway

    monkeypatch.setattr(gateway, "QUIET", 0.3)

    async def far(reader, writer):
        for _ in range(8):  # longer than QUIET in all, never silent for that long
            writer.write(b"x")
            await writer.drain()
            await asyncio.sleep(0.1)
        writer.close()

    async def go():
        site = await asyncio.start_server(far, "127.0.0.1", 0)
        real = asyncio.open_connection

        async def allowed(host, port):
            return ["there"]

        async def connect(ips, host, port):
            return await real("127.0.0.1", site.sockets[0].getsockname()[1])

        monkeypatch.setattr(gateway, "allowed", allowed)
        monkeypatch.setattr(gateway, "connect", connect)
        gate = await asyncio.start_server(gateway.serve, "127.0.0.1", 0)
        reader, writer = await real("127.0.0.1", gate.sockets[0].getsockname()[1])
        writer.write(b"CONNECT a.ca:443 HTTP/1.1\r\n\r\n")
        got = await asyncio.wait_for(reader.read(), 10)
        writer.close()
        return got

    assert asyncio.run(go()).endswith(b"x" * 8)
