"""python -m jobs courier: brings what was collected to GitHub. The only box with a key, and it never opens a web page.
It also takes the contacts of employers to the owner's private dashboard (contacts.py), never to GitHub.

The key opens one small project, job-inbox, and nothing else: not Job Finder's code, not the website. Whatever lies there is only
taken in after Job Finder's own checks (scripts/take_in.py). The outbox was filled by the box that reads web pages, so it is not
trusted either: only plain JSON files with expected names are taken from it, and no link is followed."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

WORK = Path(os.environ.get("JOBS_WORK", "/work"))
KEY = Path(os.environ.get("JOBS_KEY", "/key")) / "id_ed25519"
POST = Path(os.environ.get("JOBS_POST", "/post"))
OWNER = "jologuevarra555-hue"
INBOX = f"{OWNER}/job-inbox"
REMOTE = os.environ.get("JOBS_INBOX", f"ssh://git@ssh.github.com:443/{INBOX}.git")
NAME = re.compile(
    r"data/raw/[a-z0-9][a-z0-9_-]{0,80}/(?:postings|elsewhere|list)\.json|data/(?:last_tried|unsafe_sites|empty_lists)\.json"
)
LARGEST = 95_000_000  # bytes; GitHub refuses files over 100 MB
LOOK = 20  # seconds
FOUND_EVERY = 3600
GONE_EVERY = 120  # the note of jobs that were taken down (sensor.py) must not wait


def make_key() -> int:
    if not KEY.exists():
        KEY.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "job-scraper", "-f", str(KEY)], check=True)
    print("This is the public half of the key. It is safe to copy; the secret half stays inside Docker.\n")
    print(KEY.with_suffix(".pub").read_text().strip())
    print(f"\nAdd it here, with a tick at 'Allow write access':\nhttps://github.com/{INBOX}/settings/keys/new")
    return 0


def plain_file(top: Path, name: str) -> bytes:
    """The file's content. Every folder on the way is opened without following links."""
    here = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        *folders, last = name.split("/")
        for folder in folders:
            deeper = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=here)
            os.close(here)
            here = deeper
        with os.fdopen(os.open(last, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=here), "rb") as f:
            body = f.read(LARGEST + 1)
    finally:
        os.close(here)
    if len(body) > LARGEST:
        raise ValueError(f"{name} is too large")
    json.loads(body)
    return body


def _push(folder: Path, message: str, remote: str, branch: str) -> None:
    """The folder as one new version that replaces everything on that branch."""
    ssh = (
        f"ssh -i {KEY} -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o BatchMode=yes"
        f" -o UserKnownHostsFile={Path(__file__).with_name('known_hosts')} -o 'ProxyCommand={sys.executable} -m jobs.tunnel %h %p'"
    )
    here = str(Path(__file__).resolve().parents[1])  # git calls the tunnel from the parcel's folder
    env = {
        **os.environ,
        "PYTHONPATH": here,
        "GIT_SSH_COMMAND": ssh,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    who = ["-c", f"user.name={OWNER}", "-c", f"user.email=316733398+{OWNER}@users.noreply.github.com"]

    def git(*args):
        subprocess.run(
            ["git", "-C", str(folder), *args], check=True, env=env, timeout=1800, capture_output=True, text=True
        )

    git("init", "-q", "-b", "main", ".")
    git("add", "-A", ".")
    git(*who, "commit", "-q", "-m", message)
    git("push", "-q", "--force", remote, f"main:{branch}")
    shutil.rmtree(folder, ignore_errors=True)


def send(outbox: Path, folder: Path, remote: str = REMOTE) -> str:
    """Sends the whole outbox as one new version that replaces the last one. Returns its id."""
    note = json.loads(plain_file(outbox, "delivery.json"))
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for name in note["files"]:
        if not NAME.fullmatch(name):
            raise ValueError(f"unexpected file name: {name[:100]!r}")
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(plain_file(outbox, name))
    (folder / "delivery.json").write_text(json.dumps(note), encoding="utf-8")
    if json.loads(plain_file(outbox, "delivery.json"))["id"] != note["id"]:
        raise ValueError("a newer delivery came in between")
    _push(folder, f"Jobs collected {note['made']}", remote, "main")
    return note["id"]


def send_found(found: Path, folder: Path, last: str, remote: str = REMOTE) -> str:
    """The new employers that were found (discover.py), on a branch of their own: they are no delivery of jobs. Returns when it was made."""
    return _send_note(found, "found", "New employers found", folder, last, remote)


def send_gone(gone: Path, folder: Path, last: str, remote: str = REMOTE) -> str:
    """The jobs that were taken down since the last delivery (sensor.py). The board reads it straight from there."""
    return _send_note(gone, "gone", "Jobs taken down", folder, last, remote)


def _send_note(top: Path, name: str, message: str, folder: Path, last: str, remote: str) -> str:
    body = plain_file(top, f"{name}.json")
    made = str(json.loads(body)["made"])
    if made == last:
        return last
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    (folder / f"{name}.json").write_bytes(body)
    _push(folder, f"{message} {made[:25]}", remote, name)
    return made


def main(sleep=time.sleep) -> int:
    if not KEY.exists():
        print("There is no key yet. Run:  scraper key", flush=True)
    from . import contacts

    done = POST / "sent.txt"
    noted, last_note, note_told = POST / "gone.txt", 0.0, ""
    found, looked = POST / "found.txt", 0.0
    asked = 0.0
    told = ""
    while True:
        try:
            waiting = json.loads(plain_file(WORK / "outbox", "delivery.json"))["id"]
        except (OSError, ValueError, KeyError, TypeError):
            waiting = None
        if waiting and KEY.exists() and waiting != (done.read_text() if done.exists() else ""):
            try:
                done.write_text(send(WORK / "outbox", POST / "parcel"))
                print(f"Sent delivery {waiting}.", flush=True)
                told = ""
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
                why = (getattr(e, "stderr", None) or str(e)).strip()[-400:]
                if why != told:
                    print(f"Not sent, trying again: {why}", flush=True)
                told = why
                sleep(100)
        if KEY.exists() and (not last_note or time.monotonic() - last_note > GONE_EVERY):
            last_note = time.monotonic()
            try:
                noted.write_text(send_gone(WORK / "gone", POST / "gone", noted.read_text() if noted.exists() else ""))
                note_told = ""
            except FileNotFoundError:
                pass  # nothing noted yet
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
                if type(e).__name__ != note_told:
                    print(f"The note of closed jobs was not sent, trying again: {type(e).__name__}", flush=True)
                note_told = type(e).__name__
        if KEY.exists() and (not looked or time.monotonic() - looked > FOUND_EVERY):
            looked = time.monotonic()
            try:
                found.write_text(
                    send_found(WORK / "found", POST / "found", found.read_text() if found.exists() else "")
                )
            except FileNotFoundError:
                pass  # nothing found yet
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
                print(f"The new employers were not sent, trying again in an hour: {type(e).__name__}", flush=True)
        if not asked or time.monotonic() - asked > FOUND_EVERY:
            asked = time.monotonic()
            try:
                if many := contacts.send():
                    print(f"Sent the contacts of {many} employers to your private dashboard.", flush=True)
            except FileNotFoundError:
                pass  # nothing looked up yet
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
            ) as e:  # never the message itself: it could hold the address
                print(f"The contacts were not sent, trying again in an hour: {type(e).__name__}", flush=True)
        sleep(LOOK)
