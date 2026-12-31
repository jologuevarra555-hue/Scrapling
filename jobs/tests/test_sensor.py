import json
import subprocess
import sys
import time
import types
from types import SimpleNamespace as Result

import pytest

from jobs import courier, sensor
from jobs.sensor import QuickLook, Sensors

A = [{"id": "a"}]


def save(root, name, listed, closed=(), when=None):
    folder = root / "data" / "raw" / name
    folder.mkdir(parents=True, exist_ok=True)
    seen = listed if isinstance(listed, dict) else dict.fromkeys(listed, when or sensor._now())
    jobs = [{"canonical_url": u, "last_seen": t, "listed_now": True} for u, t in seen.items()]
    jobs += [{"canonical_url": u, "last_seen": sensor._now(), "listed_now": False} for u in closed]
    (folder / "postings.json").write_text(json.dumps({"postings": jobs}))


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def box(tmp_path):
    clock = Clock()
    fresh = lambda who=A: Sensors(tmp_path, who, tmp_path / "gone", clock)  # noqa: E731

    def read(signals, name, *listed, status="ok", closed=()):
        def run_source(source, out):
            if status == "ok":
                save(tmp_path, name, *listed, closed=closed)
            return Result(status=status, message="")

        signals.around(run_source)({"id": name}, tmp_path / "data")
        signals.save()
        return json.loads((tmp_path / "gone" / "gone.json").read_text())

    return Result(root=tmp_path, clock=clock, fresh=fresh, read=read)


def test_a_job_that_left_the_list_is_noted_and_taken_off_when_it_is_back(box):
    save(box.root, "a", ["1", "2"])
    signals = box.fresh()
    assert box.read(signals, "a", ["1"], closed=["2"])["gone"] == {"a": ["2"]}
    assert box.read(box.fresh(), "a", ["1"])["gone"] == {"a": ["2"]}  # another program goes on with the same note
    assert box.read(signals, "a", ["1", "2"])["gone"] == {}


def test_a_failed_reading_hides_nothing(box):
    save(box.root, "a", ["1", "2"])
    note = box.read(box.fresh(), "a", status="fetch_failed")
    assert (note["gone"], note["silent"]) == ({}, [])


def test_githubs_older_copy_does_not_bring_a_closed_job_back(box):
    old = "2020-01-01T00:00:00+00:00"
    save(box.root, "a", ["1", "2"])
    box.read(box.fresh(), "a", ["1"], closed=["2"])
    save(box.root, "a", ["1", "2"], when=old)  # the next round begins from a copy made before
    signals = box.fresh()
    signals.published()
    assert box.read(signals, "a", {"1": "9999", "2": old})["gone"] == {"a": ["2"]}  # a list read in part does not say it is back


def test_what_github_knows_too_leaves_the_note_after_a_while(box):
    save(box.root, "a", ["1", "2"])
    signals = box.fresh()
    box.read(signals, "a", ["1"], closed=["2"])
    signals.published()
    assert signals.gone["a"]  # the site may not have been built yet
    signals.gone["a"]["2"] = "2020-01-01T00:00:00+00:00"
    signals.published()
    assert json.loads((box.root / "gone" / "gone.json").read_text())["gone"] == {}


def test_two_days_without_a_signal(box):
    who = [{"id": "a"}, {"id": "b"}]
    save(box.root, "a", ["1"])
    save(box.root, "b", ["2"])
    signals = box.fresh(who)
    for _ in range(4 * 47):
        box.clock.now += 15 * 60
        note = box.read(signals, "a", ["1"])
        box.read(signals, "b", status="fetch_failed")
    assert note["silent"] == []
    for _ in range(5):
        box.clock.now += 15 * 60
        note = box.read(signals, "a", ["1"])
    assert note["silent"] == ["b"]
    assert box.read(signals, "b", ["2"])["silent"] == []


def test_a_night_off_or_no_internet_counts_for_nothing(box):
    save(box.root, "a", ["1"])
    signals = box.fresh([{"id": "a"}, {"id": "b"}])
    box.clock.now += 90 * 86400
    assert box.read(signals, "a", status="fetch_failed")["silent"] == []
    assert box.read(signals, "a", ["1"])["silent"] == []


def test_a_job_that_a_partly_read_list_never_shows(box):
    old = "2020-01-01T00:00:00+00:00"
    signals = box.fresh()
    save(box.root, "a", {"1": old, "2": old})
    for _ in range(4 * 47):
        box.clock.now += 15 * 60
        note = box.read(signals, "a", {"1": "9999", "2": old})
    assert note["gone"] == {}
    for _ in range(6):
        box.clock.now += 15 * 60
        note = box.read(signals, "a", {"1": "9999", "2": old})
    assert note == {**note, "gone": {"a": ["2"]}, "silent": []}
    assert box.read(signals, "a", {"1": "9999", "2": "9999"})["gone"] == {}


def test_the_busiest_are_read_and_a_server_that_refuses_is_left_alone(box, monkeypatch):
    who = [{"id": x} for x in ("quiet", "busy", "same", "later", "just")]
    for name, closed in (("quiet", []), ("busy", ["1"]), ("same", ["1", "2", "3"]), ("later", ["1", "2"]), ("just", ["1"])):
        save(box.root, name, ["x"], closed=closed)
    budget = types.SimpleNamespace(deadline=__import__("contextvars").ContextVar("d", default=None))
    monkeypatch.setitem(sys.modules, "pipeline", types.SimpleNamespace(budget=budget))
    monkeypatch.setitem(sys.modules, "pipeline.budget", budget)
    monkeypatch.setattr(sensor, "REST", 0)
    asked = []

    def run_source(source, out, delay):
        asked.append(source["id"])
        assert budget.deadline.get()
        return Result(status="ok", message="") if source["id"] == "busy" else Result(status="fetch_failed", message="HTTP 429")

    signals = box.fresh(who)
    signals.read_at["just"] = time.time()
    assert [s["id"] for s in signals.busiest(who, 2)] == ["same", "later"]
    lane = lambda s: "one" if s["id"] in ("same", "later") else s["id"]  # noqa: E731
    assert QuickLook(signals, who, run_source, lane, every=1800).look() == 1
    assert sorted(asked) == ["busy", "same"]


def test_a_quick_look_ends_when_it_is_told_to(box, monkeypatch):
    looks = []
    quick = QuickLook(box.fresh(), A, None, None, every=1800)
    monkeypatch.setattr(quick, "look", lambda: looks.append(1) or 1 / 0)  # and a fault does not get out
    quick.start()
    while not looks:
        time.sleep(0.01)
    quick.stop()
    assert not quick.thread.is_alive() and looks == [1]


def test_the_courier_brings_the_note_only_when_it_changed(tmp_path):
    inbox, home = tmp_path / "inbox.git", tmp_path / "gone"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(inbox)], check=True)
    sensor._write(home / "gone.json", {"made": "2026-12-31", "gone": {"a": ["1"]}, "silent": []})
    assert courier.send_gone(home, tmp_path / "parcel", "", str(inbox)) == "2026-12-31"
    assert courier.send_gone(home, tmp_path / "parcel", "2026-12-31", "nowhere") == "2026-12-31"
    shown = subprocess.run(["git", "-C", str(inbox), "show", "gone:gone.json"], check=True, capture_output=True, text=True)
    assert json.loads(shown.stdout)["gone"] == {"a": ["1"]}
