"""How fast a site may be read. All employers on one server share one queue, so it never sees several of us at once."""

import threading
import time
from collections import defaultdict
from urllib.parse import urlsplit

GAP = 0.5  # seconds between two requests to one server
SLOWEST = 15.0  # the gap never grows beyond this
EASIER = 40  # good answers in a row before a slowed server is read a little faster again
LONGEST_WAIT = 120.0  # seconds, however long the site asks for


def server(url: str) -> str:
    """What counts as one server: jobs.example.ca and www.example.ca do; Workday's wd3 and wd5 are two."""
    parts = (urlsplit(url).hostname or "").lower().split(".")
    return ".".join(parts[-3:] if "myworkday" in parts[-2:][0] else parts[-2:])


class Pace:
    def __init__(self, clock=time.monotonic, sleep=time.sleep):
        self.clock, self.sleep = clock, sleep
        self.lock = threading.Lock()
        self.next = defaultdict(float)
        self.gap = defaultdict(lambda: GAP)
        self.good = defaultdict(int)

    def wait(self, url: str) -> None:
        """Returns when it is this request's turn."""
        name = server(url)
        with self.lock:
            now = self.clock()
            turn = max(now, self.next[name])
            self.next[name] = turn + self.gap[name]
        if turn > now:
            self.sleep(turn - now)

    def too_many(self, url: str, retry_after=None) -> float:
        """The site said "too many requests": everyone waits as long as it asks, and goes slower from then on."""
        name = server(url)
        try:
            pause = min(LONGEST_WAIT, max(1.0, float(retry_after)))
        except (TypeError, ValueError):
            pause = 15.0
        with self.lock:
            self.good[name] = 0
            self.gap[name] = min(SLOWEST, self.gap[name] * 2)
            self.next[name] = max(self.next[name], self.clock() + pause)
        return pause

    def fine(self, url: str) -> None:
        """A good answer. A run takes hours, so a server that once said "too many requests" is not read slowly for ever."""
        name = server(url)
        with self.lock:
            self.good[name] += 1
            if self.good[name] >= EASIER:
                self.good[name] = 0
                self.gap[name] = max(GAP, self.gap[name] * 0.7)
