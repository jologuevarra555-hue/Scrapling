# Job scraper

Our own part of this fork of [Scrapling](https://github.com/D4Vinci/Scrapling). It reads employers' official job sites for
[Job Finder](https://github.com/jologuevarra555-hue/Job-board). The plan is in that repository: `docs/SCRAPER_PLAN.md`.

**Now at steps 4 and 5:** it looks for the job sites of employers that are not on the list yet, and it collects for real, every 3 hours, and leaves the jobs in the small project `job-inbox`, where Job Finder's workflow "Take in jobs" checks and publishes them.

## Set it up on Windows
1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start it. Wait until it says "Engine running".
2. Download this code: [ZIP file](https://github.com/jologuevarra555-hue/Scrapling/archive/refs/heads/job-scraper.zip). Unpack it.
3. Open the `jobs` folder inside it. Click the address bar at the top of the window, type `cmd` and press Enter. A black window opens.
4. Type `scraper setup` and press Enter. This takes several minutes the first time.
5. Type `scraper check`. It should say "5 of 5 protections work." and end with "5 of 5 job sites were read."

**To update:** download the ZIP again, unpack it in place of the old folder, and do steps 3 to 5 again.

To read any page, keep the quotes around the address:

```
scraper read "https://careers.winnipeg.ca/"
```

The text is saved in `jobs\output`.

To read 50 employers from the beginning and hold the result against what Job Finder has today:

```
scraper compare
```

The table at the end is also saved as `jobs\output\compare.txt`. Nothing changes in Job Finder.

```
scraper practice
```
reads all employers (more than 3,400) once and publishes nothing. It takes hours. It starts from the jobs Job Finder has saved, about 100 MB to
download and 1 GB inside Docker. Stop it with Ctrl+C; the same command goes on where it was, also after a restart of the computer. When it is
finished, the same command begins a new run. The report is `jobs\output\practice.txt`. Do not run `scraper setup` while it is going.

## Collecting for real
Once: make a public project `job-inbox` on GitHub, run `scraper key`, and add the key it shows to that project (Settings, Deploy keys, with write access).

| Command | What it does |
|---|---|
| `scraper start` | collects every 3 hours and looks for new employers, also after a restart of the computer, as long as Docker runs |
| `scraper stop` | stops; the next start goes on where it was |
| `scraper status` | what it is doing, the last delivery, and whether it was sent |
| `scraper learned` | what it has learned by itself (`scraper learned versions`: every version of it) |
| `scraper undo` | goes back to what it had learned before (`scraper undo 3`: to version 3, `scraper undo 0`: nothing learned) |

- The newest readers and list of employers are fetched before every round. `scraper setup` is only needed for a new version of the scraper itself.
- **Jobs that are taken down** leave the site within minutes (`sensor.py`). Every reading notes which jobs left the employer's list, and the 300 employers with the most
  changes (jobs that left, and the new ones they usually post) are read again every 30 minutes, also between two rounds. The courier brings the small note to `job-inbox` (branch `gone`) and the site hides those jobs.
  Jobs that could not be confirmed for 48 hours of collecting are hidden too, until they are seen again. Time with the computer off does not count.
  `JOBS_QUICK_MINUTES` (30; 0: never) and `JOBS_QUICK_EMPLOYERS` (300) in `.env` change it; `scraper status` shows the last quick look.
- The report of the last finished round is `jobs\output\last-round.txt`. `collect.txt` is the round that is going on now.
- The box that reads web pages has no key. The key lies in the courier's box (`courier.py`), which opens no web page, and it opens `job-inbox` only.
- Nothing is lost while GitHub or the computer is off: what was read stays here until GitHub took it in.
- On a stronger computer or a server, set `JOBS_EVERY_HOURS` (3: a round every 3 hours; 0: always), `JF_PARALLEL` (employers at the same time), `JOBS_CPUS` and `JOBS_MEMORY` in a file `.env` next to `compose.yaml`.

## Finding new employers
`scraper start` also starts a third box, the searcher (`discover.py`). It works through every employer on Job Finder's lists that is not collected yet:
official website, careers page, hiring system, settings, and a trial that reads its jobs exactly as the collection would. The work itself is Job
Finder's `scripts/look_up.py`, fetched new every 3 hours.
- It remembers where it was. An employer with nothing open is looked at again every week, one without a careers page every month.
- It gives way to the collection when the computer is busy. `JOBS_SEARCH_CPUS` (2) and `JOBS_SEARCH_MEMORY` (3g) in `.env` change what it may use.
- A website counts as missing only when the name service says so on two different days. When it gives no answer, the searcher waits (2, 6 and 15 seconds) and asks
  again, and looks at that employer again the next day.
- A website that now leads to another one is followed only when that one proves to be the same employer's (name and address). The others are listed for the owner.
- Nothing is switched on here. The courier brings the list to `job-inbox` (branch `found`) every hour; Job Finder's `scripts/add_found.py` checks it and adds the employers.
- `scraper status` shows how many were looked at.

## What it learns by itself
Ordinary counting, no AI, and nothing of it leaves this computer but a summary in `found.json`. The work is Job Finder's `pipeline/learned.py`.
- Every try to read an employer is one line in `/work/learned`: which site, hiring system and method, what came of it, why not, and how long it took. Never text of a
  page. Six months are kept. The collector writes its own file (it tells Job Finder who it is with `JF_WHO=collector`), the searcher another.
- From those lines and the saved jobs the searcher learns which method to try first for a site or hiring system, and how often each employer posts jobs.
  Employers that post often are looked at more often (`sensor.py`).
- What is learned has numbered versions, and none is ever written over. `scraper undo` goes back one; what was undone is only learned again from new tries.
- `scraper status` shows in one line which version is in use, how many tries are remembered, and whether experiments are paused.
- Nothing learned, or the files damaged? Then everything goes the usual way.

## Contacts of employers
The searcher also looks up what employers publish about themselves: a copyright or legal e-mail address first, else a general one, with telephone,
address and contact page. New job sites come first, then the others on Job Finder's lists. The work is Job Finder's `scripts/find_contacts.py`, fetched
new every 3 hours. Each turn it takes at most one hour, so finding job sites goes on.
- Once: open your private dashboard, Job sources, Contact finder, Connect my computer. Paste the line it shows in the black window.
- The contacts go to that dashboard only, signed, once an hour (`contacts.py`, in the courier's box). They never go to GitHub.
- The code can put contacts in the dashboard and can read nothing. Lost it, or somebody saw it? Make a new one there; the old one stops working.

## How a page is read
1. A plain download that looks like Chrome.
2. If that is refused or nearly empty: a hidden browser.
3. If the site shows a Cloudflare check: a hidden browser that solves it.

It stops at once when an address is not safe, the security certificate is broken (the report says what is wrong with it), the page is gone, or the site says "too many requests".

Job Finder's readers come in through `door.py`, which works the same way but gives back exactly what the site sent. It also:
- gives all employers on one server one queue, and goes slower after "too many requests" (`pace.py`);
- remembers which sites need the browser, for a week (`memory.py`, saved as `output\memory.json`);
- stops a site that sends visitors to an address that is no employer or hiring system we know, and lists it under "STOPPED FOR SAFETY" (`report.py`).

## What protects the computer
| Protection | Where |
|---|---|
| It runs in a Docker box, not as administrator, and sees one folder of the computer: `jobs\output` | `compose.yaml`, `Dockerfile` |
| Chrome's own sandbox is on (Scrapling leaves it off) | `reader.py`, `seccomp.json` |
| Broken security certificates are refused (Scrapling's browser accepts them). When a site only forgot to send the middle part of its certificate, Chrome looks that part up and decides, as strictly as for any visitor | `reader.py`, `door.py` |
| The scraper and its browser have no internet of their own. Everything goes through a small gateway that checks each connection, also those a page makes by itself | `gateway.py`, `compose.yaml` |
| Addresses inside the home network are refused (Scrapling allows them) | `safety.py`, `__init__.py` |
| Known dangerous sites are refused: names are looked up with Cloudflare's free malware-blocking service (1.1.1.2) | `compose.yaml`, `safety.py` |
| Only the ordinary web ports, and at most 100 MB per connection (1 GB from github.com, for Job Finder's saved jobs) | `gateway.py` |
| Downloads are refused; only the text of a page is saved | `reader.py`, `__main__.py` |
| Every package has an exact version and fingerprint | `requirements.txt` |

`scraper check` tests five of these on your own computer each time. If one says FAILED, do not use the scraper until it is fixed.

No list knows every dangerous site, so still use it only for employers' official sites.

## For whoever works on this
- Everything of ours is in `jobs/`. Leave Scrapling's own files alone, so its updates still go in.
- This repository is public: no passwords, keys, proxy logins or personal details.
- Tests: `pip install -e ".[rag]" pytest pyyaml`, then `python -m pytest jobs/tests`.
- `seccomp.json` is [Playwright's profile](https://github.com/microsoft/playwright/blob/main/utils/docker/seccomp_profile.json) (Apache 2.0), unchanged.
- The box holds one exact version of Job Finder's readers: `JOB_FINDER_VERSION` in `Dockerfile`. Its side of the switch is `pipeline/own_scraper.py`.
- New package versions: run the command at the top of `requirements.txt`, look at what changed, test, then save.
