import subprocess
import sys

import pytest

from jobs import courier, discover, finder

from test_collect import git, github, put  # noqa: F401


def test_every_turn_begins_with_the_newest_lists(github, tmp_path):  # noqa: F811
    put(github, "discover/candidates_x.json", {"candidates": []})
    git(github, "add", "-A")
    git(github, "commit", "-qm", "lists")
    code = tmp_path / "find" / "jobs"
    discover.newest(code, f"file://{github}")
    assert (code / "discover/candidates_x.json").exists() and not (code / "data").exists()  # no saved jobs: it needs none
    put(github, "discover/candidates_x.json", {"candidates": ["new"]})
    git(github, "commit", "-qam", "more")
    discover.newest(code, f"file://{github}")
    assert "new" in (code / "discover/candidates_x.json").read_text()


def test_a_turn_runs_job_finders_program_and_goes_quiet_when_nobody_is_due(tmp_path, monkeypatch):
    begun, slept = [], []
    monkeypatch.setattr(discover, "HOME", tmp_path)
    monkeypatch.setattr(discover, "STATE", tmp_path / "turn.json")
    monkeypatch.setattr(discover, "newest", lambda: None)
    codes = iter([0, 4])

    def run(command, **how):
        begun.append((command, how["env"]["JOB_FINDER"]))
        return subprocess.CompletedProcess(command, next(codes))

    monkeypatch.setattr(discover.subprocess, "run", run)

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 2:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        discover.main(sleep)
    assert begun[0] == ([sys.executable, "-m", "jobs", "turn"], str(discover.CODE))
    assert slept == [discover.REST, discover.QUIET]


def test_the_status_says_how_far_it_is(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(discover, "FOUND", tmp_path)
    monkeypatch.setattr(discover, "STATE", tmp_path / "turn.json")
    discover.status()
    assert capsys.readouterr().out == ""
    put(tmp_path, "found.json", {"counts": {"employers": 100, "not looked at yet": 60, "ready": 5, "empty": 2, "watch": 20}})
    discover.status()
    assert "40 of 100 looked at; 7 can be collected (5 have jobs now), 20 have a careers page" in capsys.readouterr().out


def test_the_status_says_how_far_the_second_look_is(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(discover, "FOUND", tmp_path)
    monkeypatch.setattr(discover, "STATE", tmp_path / "turn.json")
    now = {"failed": {"ready": 3, "failed": 10, "not yet": 7}, "no website": {"read": 1, "not yet": 4}}
    put(tmp_path, "found.json", {"counts": {"employers": 100}, "recheck": {"now": now}})
    discover.status()
    assert "14 of 25 done; 4 of them can be collected after all" in capsys.readouterr().out


def test_the_courier_keeps_found_employers_apart_from_jobs(tmp_path):
    inbox = tmp_path / "inbox.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(inbox)], check=True)
    put(tmp_path / "found", "found.json", {"made": "2026-12-30T10:00:00+00:00", "found": {}})
    (tmp_path / "found" / "state.json").write_text("private to the box")
    made = courier.send_found(tmp_path / "found", tmp_path / "parcel", "", str(inbox))
    assert git(inbox, "ls-tree", "-r", "--name-only", "found") == "found.json"
    assert git(inbox, "branch", "--list", "main") == ""
    assert courier.send_found(tmp_path / "found", tmp_path / "parcel", made, "nowhere") == made  # already sent


def test_without_job_finder_there_is_no_turn(tmp_path, monkeypatch):
    monkeypatch.setattr(finder, "JOB_FINDER", tmp_path)
    assert discover.one_turn() == 1
    assert not list(tmp_path.iterdir())
