"""Which sites refuse a plain download and need the browser, so the next run starts there. A small file in the output
folder; deleting it only costs a little time."""

import json
import os
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

TRY_AGAIN = 7 * 24 * 3600  # after a week the faster way gets another chance


class Memory:
    def __init__(self, path=None, now=time.time):
        self.path, self.now = Path(path) if path else None, now
        self.lock = threading.Lock()
        self.sites = {}
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8")) if self.path else {}
            self.sites = {str(k): float(v) for k, v in saved.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            pass  # no file yet, or an unreadable one: start again

    def needs_browser(self, url: str) -> bool:
        return self.now() - self.sites.get(urlsplit(url).netloc.lower(), 0) < TRY_AGAIN

    def browser_worked(self, url: str) -> None:
        with self.lock:
            self.sites[urlsplit(url).netloc.lower()] = self.now()
            self._save()

    def download_worked(self, url: str) -> None:
        with self.lock:
            if self.sites.pop(urlsplit(url).netloc.lower(), None) is not None:
                self._save()

    def _save(self) -> None:
        if not self.path:
            return
        try:
            new = self.path.with_suffix(".new")
            new.write_text(json.dumps(self.sites, indent=1, sort_keys=True), encoding="utf-8")
            os.replace(new, self.path)
        except OSError:
            pass  # remembering is a convenience: never a reason to lose a page
