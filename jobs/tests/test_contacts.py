import base64
import hashlib
import hmac
import json
import sys
import types

import pytest

from jobs import contacts, discover

from test_collect import put

KEY = "k" * 64
CODE = "A" * 40 + "." + KEY


def row(name, **more):
    return {"id": name, "status": "general", "email": f"info@{name}.ca", **more}


@pytest.fixture
def box(tmp_path):
    """The two folders, and what the dashboard got."""
    (tmp_path / "post").mkdir()
    got = []

    def give(address, body):
        sent = json.loads(body)
        right = hmac.new(KEY.encode(), sent["contacts"].encode(), hashlib.sha256).digest()
        assert base64.urlsafe_b64decode(sent["sign"]) == right and body.startswith(b'{"contacts":')
        assert address == f"https://script.google.com/macros/s/{'A' * 40}/exec"
        got.append(json.loads(sent["contacts"]))
        return True

    def send(give=give, now=1e9):
        return contacts.send(tmp_path / "found", tmp_path / "post", give, lambda s: None, lambda: now)

    return types.SimpleNamespace(top=tmp_path, got=got, send=send)


def found(box, *rows):
    put(box.top, "found/contacts.json", {"made": "2026-12-31T10:00:00+00:00", "counts": {"employers": len(rows)}, "rows": rows})


def test_only_news_is_sent_and_only_fields_we_know(box):
    found(box, row("one", secret="x"), row("two"), {"id": "../x"}, {"id": 5})
    assert box.send() == 0  # not connected: nothing leaves
    assert contacts.connect(CODE, box.top / "post") == 0
    assert (box.top / "post" / contacts.LINK).stat().st_mode & 0o077 == 0
    assert box.send() == 2
    assert box.got[0]["rows"] == [row("one"), row("two")]
    assert box.send() == 0 and len(box.got) == 1
    found(box, row("one"), row("two", phone="416-555-0100"))
    assert box.send() == 1 and box.got[1]["rows"][0]["id"] == "two"
    assert box.send(now=1e9 + 13 * 3600) == 0 and box.got[2]["rows"] == []  # a sign of life
    contacts.connect(CODE, box.top / "post")
    assert box.send() == 2  # a new code: everything once more


def test_many_go_in_small_messages(box):
    found(box, *(row(f"e{i}", address="é" * 300) for i in range(250)))
    contacts.connect(CODE, box.top / "post")
    assert box.send() == 250
    assert len(box.got) > 2 and all(len(json.dumps(g)) < 45_000 and len(g["rows"]) <= 100 for g in box.got)


def test_what_was_not_taken_is_sent_again(box):
    found(box, row("one"))
    contacts.connect(CODE, box.top / "post")
    with pytest.raises(ValueError):
        box.send(give=lambda *_: False)
    assert box.send() == 1


def test_a_wrong_code_changes_nothing(tmp_path):
    assert contacts.connect("https://example.com/x", tmp_path) == 1
    assert not list(tmp_path.iterdir())


def test_a_problem_with_contacts_does_not_stop_the_search(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "scripts", types.ModuleType("scripts"))  # an older Job Finder without it
    assert discover.contacts({}) == 0
    assert "not looked up" in capsys.readouterr().out
