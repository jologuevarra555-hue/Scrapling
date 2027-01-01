import os
import sys
import types

from jobs import __main__ as program
from jobs import collect, discover, finder, learned, practice, sensor

from test_collect import put  # noqa: F401
from test_sensor import box, save  # noqa: F401

SCRIPT = "import pathlib, sys\npathlib.Path(__file__).with_name('asked.txt').write_text(' '.join(sys.argv[1:]))\nsys.exit(len(sys.argv) - 3)\n"


def places(tmp_path, monkeypatch, *have):
    for name, top in (("CODE", discover), ("LIVE", collect), ("JOB_FINDER", finder)):
        folder = tmp_path / name / "scripts"
        folder.mkdir(parents=True)
        if name in have:
            (folder / "learned.py").write_text(SCRIPT)
        monkeypatch.setattr(top, name, tmp_path / name)
    monkeypatch.setattr(practice, "WORK", tmp_path / "work")


def test_what_was_learned_and_the_way_back_are_job_finders_program(tmp_path, monkeypatch):
    places(tmp_path, monkeypatch, "LIVE", "JOB_FINDER")
    home = tmp_path / "work" / "learned"
    for typed, asked in (("learned", "show"), ("learned versions", "versions"), ("undo", "undo"), ("undo 3", "undo 3"), ("undo 0", "undo 0")):
        assert program.main(typed.split()) == len(asked.split())  # the program's own answer comes back
        assert (tmp_path / "LIVE" / "scripts" / "asked.txt").read_text() == f"--folder {home} {asked}"
    assert not (tmp_path / "JOB_FINDER" / "scripts" / "asked.txt").exists()


def test_before_the_first_start_it_says_what_to_do(tmp_path, monkeypatch, capsys):
    places(tmp_path, monkeypatch)
    assert program.main(["undo"]) == 1
    assert "scraper start" in capsys.readouterr().out


def test_only_the_collector_says_that_it_is_the_collector(tmp_path, monkeypatch):
    monkeypatch.delenv("JF_WHO", raising=False)
    monkeypatch.setattr(collect, "WORK", tmp_path)
    who = []
    monkeypatch.setattr(finder, "start", lambda hours: who.append(os.environ.get("JF_WHO")))
    discover.one_turn()
    collect._ready()
    assert who == [None, "collector"]


def test_employers_that_post_often_are_looked_at_more_often(box, monkeypatch):  # noqa: F811
    who = [{"id": x} for x in ("quiet", "left", "posts", "seldom", "both")]
    for name, closed in (("quiet", []), ("left", ["1", "2", "3"]), ("posts", []), ("seldom", []), ("both", ["1", "2"])):
        save(box.root, name, ["x"], closed=closed)
    signals = box.fresh(who)
    assert [s["id"] for s in signals.busiest(who)] == ["left", "both"]  # nothing learned: as before
    rhythm = {"posts": 2.0, "seldom": 0.2, "both": 1}
    teacher = types.SimpleNamespace(load=lambda where: {"rhythm": rhythm} if where == practice.WORK / "learned" else {})
    monkeypatch.setitem(sys.modules, "pipeline", types.SimpleNamespace(learned=teacher))
    assert [s["id"] for s in signals.busiest(who)] == ["posts", "both", "left"]
    assert [s["id"] for s in signals.busiest(who, 1)] == ["posts"]
    browser = [{**s, "read_with": "browser"} if s["id"] in ("posts", "left") else s for s in who]
    assert [s["id"] for s in signals.busiest(browser)] == ["both"]  # the one browser is for the round
    teacher.load = lambda where: {}
    assert sensor._rhythm() == {}


def test_the_status_says_what_it_remembers(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(discover, "FOUND", tmp_path)
    monkeypatch.setattr(discover, "STATE", tmp_path / "turn.json")

    def said(**blocks):
        put(tmp_path, "found.json", {"counts": {"employers": 1}, **blocks})
        discover.status()
        return [line for line in capsys.readouterr().out.splitlines() if line.startswith("Learned")]

    learned_ = {"version": 7, "attempts": {"collector": 1000, "searcher": 234}}
    assert said() == said(learned=None, experiments=[]) == []
    assert said(learned=learned_) == ["Learned: version 7 is in use; 1,234 attempts remembered."]
    assert said(learned=learned_, experiments={"paused": ""}) == ["Learned: version 7 is in use; 1,234 attempts remembered; experiments not paused."]
    assert said(learned={"attempts": 5}, experiments={"paused": "results\ngot worse"}) == [
        "Learned: nothing in use yet; 0 attempts remembered; experiments PAUSED (results got worse)."
    ]
