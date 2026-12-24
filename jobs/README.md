# Job scraper

Our own part of this fork of [Scrapling](https://github.com/D4Vinci/Scrapling). It reads employers' official job sites for
[Job Finder](https://github.com/jologuevarra555-hue/Job-board). The plan is in that repository: `docs/SCRAPER_PLAN.md`.

**Now at step 1:** it reads one page at a time. It does not collect jobs yet.

## Set it up on Windows
1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start it. Wait until it says "Engine running".
2. Download this code: [ZIP file](https://github.com/jologuevarra555-hue/Scrapling/archive/refs/heads/job-scraper.zip). Unpack it.
3. Open the `jobs` folder inside it. Click the address bar at the top of the window, type `cmd` and press Enter. A black window opens.
4. Type `scraper setup` and press Enter. This takes several minutes the first time.
5. Type `scraper check`. It reads five real job sites and should end with "5 of 5 job sites were read."

To read any page, keep the quotes around the address:

```
scraper read "https://careers.winnipeg.ca/"
```

The text is saved in `jobs\output`.

## How a page is read
1. A plain download that looks like Chrome.
2. If that is refused or nearly empty: a hidden browser.
3. If the site shows a Cloudflare check: a hidden browser that solves it.

It stops at once when an address is not safe, the security certificate is broken, the page is gone, or the site says "too many requests".

## What protects the computer
| Protection | Where |
|---|---|
| It runs in a Docker box, not as administrator, and sees one folder of the computer: `jobs\output` | `compose.yaml`, `Dockerfile` |
| Chrome's own sandbox is on (Scrapling leaves it off) | `reader.py`, `seccomp.json` |
| Broken security certificates are refused (Scrapling's browser accepts them) | `reader.py` |
| Addresses inside the home network are refused (Scrapling allows them) | `__init__.py`, `reader.py` |
| Downloads are refused; only the text of a page is saved | `reader.py`, `__main__.py` |
| Every package has an exact version and fingerprint | `requirements.txt` |

**Not there yet (step 2):** a list of known bad sites, and a wall between a page opened in the browser and the home network. Until then, use it only for employers'
official sites.

## For whoever works on this
- Everything of ours is in `jobs/`. Leave Scrapling's own files alone, so its updates still go in.
- This repository is public: no passwords, keys, proxy logins or personal details.
- Tests: `pip install -e ".[rag]" pytest`, then `python -m pytest jobs/tests`.
- `seccomp.json` is [Playwright's profile](https://github.com/microsoft/playwright/blob/main/utils/docker/seccomp_profile.json) (Apache 2.0), unchanged.
- New package versions: run the command at the top of `requirements.txt`, look at what changed, test, then save.
