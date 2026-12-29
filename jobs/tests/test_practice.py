import json
from types import SimpleNamespace as Result

import pytest

from jobs import practice
from jobs.practice import Progress, reader, report

EMPLOYERS = [{"id": "a", "company": "A Inc."}, {"id": "b"}, {"id": "c"}]


def save(root, name, *jobs):
    folder = root / "data" / "raw" / name
    folder.mkdir(parents=True, exist_ok=True)
    postings = [{"canonical_url": u, "document_text": "x", "listed_now": True} for u in jobs]
    (folder / "postings.json").write_text(json.dumps({"postings": postings}))


@pytest.fixture
def progress(tmp_path):
    p = Progress(tmp_path / "practice.json")
    p.begin(3)
    return p


def test_a_good_reading_is_counted_against_the_saved_jobs(tmp_path, progress):
    save(tmp_path, "a", "1", "2")

    def run_source(source, out, delay):
        save(tmp_path, "a", "2", "3", "4")
        return Result(status="ok", message="fine")

    assert reader(run_source, tmp_path, progress)(EMPLOYERS[0], tmp_path / "data", delay=1.0).status == "ok"
    row = progress.data["done"]["a"]
    assert (row["good"], row["before"], row["after"], row["new"], row["no_text"]) == (True, 2, 3, 2, 0)


def test_an_empty_list_is_only_fine_when_it_was_empty_before(tmp_path, progress):
    save(tmp_path, "a", "1")
    run = reader(lambda *a, **k: Result(status="no_postings_found", message=""), tmp_path, progress)
    run(EMPLOYERS[0], tmp_path)
    run(EMPLOYERS[1], tmp_path)
    assert [progress.data["done"][x]["good"] for x in "ab"] == [False, True]


def test_a_crash_is_noted_and_passed_on(tmp_path, progress):
    def run_source(*a, **k):
        raise ValueError("oops")

    with pytest.raises(ValueError):
        reader(run_source, tmp_path, progress)(EMPLOYERS[0], tmp_path)
    assert progress.data["done"]["a"]["message"] == "ValueError: oops"


def test_after_a_stop_it_goes_on_and_failures_get_one_more_try(tmp_path, progress):
    row = {"good": True, "before": 0, "after": 0, "new": 0, "no_text": 0, "seconds": 1, "status": "ok", "message": ""}
    progress.add("a", dict(row))
    progress.add("b", dict(row, good=False))
    again = Progress(tmp_path / "practice.json")
    assert again.going and [s["id"] for s in again.left(EMPLOYERS)] == ["c"]
    again.add("c", dict(row))
    assert [s["id"] for s in again.left(EMPLOYERS)] == ["b"]
    again.add("b", dict(row, good=False))
    assert again.left(EMPLOYERS) == []


def test_the_report_names_what_needs_a_look(progress):
    row = {"good": True, "before": 0, "after": 3, "new": 3, "no_text": 1, "seconds": 90, "status": "ok", "message": ""}
    progress.add("a", dict(row, before=10))
    progress.add("b", dict(row, good=False, status="fetch_failed", message="HTTP 403"))
    text = report(progress, EMPLOYERS, {"b": "reported for viruses"})
    assert "Failed:            1" in text
    progress.add("b", dict(row, good=False, status="no_postings_found", message="No jobs"))
    again = report(progress, EMPLOYERS, {})
    assert "Failed:            0" in again and "EMPTY LIST TODAY" in again
    assert "Employers read:    1 of 3" in text and "b: [fetch_failed] HTTP 403" in text
    assert "a: 10 jobs before, 3 now" in text and "NOT REACHED:\n  c" in text
    assert "STOPPED FOR SAFETY:\n  b: reported for viruses" in text


def test_only_one_run_at_a_time(tmp_path, monkeypatch, capsys):
    import fcntl

    monkeypatch.setattr(practice, "WORK", tmp_path)
    with open(tmp_path / "lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert practice.main() == 1
    assert "already going" in capsys.readouterr().out
