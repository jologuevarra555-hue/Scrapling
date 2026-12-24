"""Our own part of this fork: the reader Job Finder uses for employers' official job sites.

Everything of ours lives in this folder, so updates of Scrapling itself still go in. Start with README.md."""

import os

# Scrapling reads this once, when it is first imported: "0" refuses addresses inside the home network. Set, not merely
# defaulted, so nothing on the computer can switch the protection off by accident.
os.environ["SCRAPLING_INTERNAL_REQUESTS"] = "0"
