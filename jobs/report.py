"""What was read, what failed and why, per site."""

import threading
from collections import Counter, defaultdict
from urllib.parse import urlsplit


class Report:
    def __init__(self):
        self.lock = threading.Lock()
        self.ways = defaultdict(Counter)  # site -> {"download": 12, "browser": 1, "failed": 2}
        self.reasons = defaultdict(Counter)
        self.warnings = []

    def read(self, url: str, how: str) -> None:
        with self.lock:
            self.ways[urlsplit(url).netloc.lower()][how] += 1

    def failed(self, url: str, reason: str) -> None:
        host = urlsplit(url).netloc.lower()
        with self.lock:
            self.ways[host]["failed"] += 1
            self.reasons[host][reason[:300]] += 1

    def unsafe(self, url: str, reason: str) -> None:
        self.failed(url, reason)
        with self.lock:
            line = f"{urlsplit(url).netloc}: {reason}"
            if line not in self.warnings:
                self.warnings.append(line)

    def pages(self) -> dict:
        """{"download": 801, "browser": 10, ...}"""
        with self.lock:
            return dict(sum(self.ways.values(), Counter()))

    def text(self) -> str:
        with self.lock:
            total = sum(self.ways.values(), Counter())
            lines = [f"Pages: {', '.join(f'{n} {how}' for how, n in total.most_common()) or 'none'}"]
            if self.warnings:
                lines += ["", "STOPPED FOR SAFETY:"] + [f"  {w}" for w in self.warnings]
            if self.reasons:
                lines += ["", "Not read:"]
                for host, reasons in sorted(self.reasons.items()):
                    lines += [f"  {host}: {n}x {reason}" for reason, n in reasons.most_common(3)]
            return "\n".join(lines)
