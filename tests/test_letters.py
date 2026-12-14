"""The Letterbox — letters are folios.

Store round-trips, threading, grouping as an OPTION (the caller chooses the
set; group=true answers every unread letter at once),
the deepening archive, morning-letter composition/delivery, and the panel
surface. Delivery channels are faked; the real ones are exercised live.
"""
import datetime
import json

import pytest

from library_runtime import letters
from library_parts.panel_letters import LettersPanel


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_LETTERS_MESH_TARGETS", "P920")
    monkeypatch.setenv("LIBRARY_LETTERS_TELEGRAM", "1")
    pings, posts = [], []
    monkeypatch.setattr(letters, "_telegram_ping",
                        lambda subject, body: pings.append((subject, body)) or {"ok": True})
    monkeypatch.setattr(letters, "_mesh_post",
                        lambda text, target: posts.append((text, target)) or {"ok": True, "target": target})
    return {"pings": pings, "posts": posts}


def fake_brain(monkeypatch, answer):
    monkeypatch.setattr("library_runtime.models.ask_brain",
                        lambda lib, model, prompt, limit=0, structured=False: answer)
    monkeypatch.setattr("library_runtime.models.assigned", lambda role: "test-model")


# -- store --------------------------------------------------------------------

def test_create_save_load_roundtrip():
    letter = letters.create("Josh", "Librarian", "Dearest Librarian,", subject="Hello")
    loaded = letters.load(letter["id"])
    assert loaded["body"].startswith("Dearest Librarian")
    assert loaded["kind"] == "letter"
    assert loaded["status"] == "unread"
    assert loaded["thread_id"].startswith("thread_")
    md = (letters.letters_dir() / (letter["id"] + ".md")).read_text()
    assert "Dearest Librarian" in md and letter["id"] in md


def test_list_sorts_newest_first_and_counts_unread(box):
    a = letters.create("Josh", "Librarian", "first")
    b = letters.create("Librarian", "Josh", "second")
    data = letters.list_letters()
    assert [letter["id"] for letter in data["letters"]] == [b["id"], a["id"]]
    assert data["unread"] == 2
    assert data["count"] == 2
    letters.mark_read(a["id"])
    assert letters.summary()["unread"] == 1


def test_mark_read_records_time(box):
    letter = letters.create("Josh", "Librarian", "ping")
    letters.mark_read(letter["id"])
    loaded = letters.load(letter["id"])
    assert loaded["status"] == "read"
    assert loaded["read_at"]


def test_archive_deepens_but_never_deletes(box):
    fresh = letters.create("Josh", "Librarian", "fresh")
    old = letters.create("Josh", "Librarian", "ancient")
    old["created_at"] = (datetime.datetime.now() - datetime.timedelta(days=40)).isoformat()
    letters.save(old)
    data = letters.list_letters()
    assert [letter["id"] for letter in data["letters"]] == [fresh["id"]]
    assert data["archive_depth"] == 1
    # The folio survives on disk forever.
    assert letters.load(old["id"])["status"] == "archived"
    assert (letters.letters_dir() / (old["id"] + ".json")).exists()
    with_archived = letters.list_letters(include_archived=True)
    assert with_archived["count"] == 2


# -- replies: a chosen set, grouping as an option ------------------------------

def test_group_option_answers_every_unread_letter(box, monkeypatch):
    fake_brain(monkeypatch, "Dear Josh, answering everything at once.")
    first = letters.create("Josh", "Librarian", "Question one?")
    second = letters.create("Josh", "Librarian", "Question two?")
    panel = LettersPanel()
    panel.lib = object()
    result = panel.execute({"action": "reply", "group": True})
    assert result["status"] == "success"
    reply = result["data"]["reply"]
    assert reply["letter_type"] == "reply"
    assert reply["reply_to"] and set(reply["reply_to"]) == {first["id"], second["id"]}
    assert result["data"]["count"] == 2
    for letter_id in (first["id"], second["id"]):
        answered = letters.load(letter_id)
        assert answered["status"] == "replied"
        assert answered["replied_by"] == reply["id"]
    # One brain call for the whole group, one delivery pass.
    assert len(box["pings"]) == 1
    assert len(box["posts"]) == 1


def test_reply_threads_with_the_letters(box, monkeypatch):
    fake_brain(monkeypatch, "Reply in thread.")
    original = letters.create("Josh", "Librarian", "Start the thread.")
    panel = LettersPanel()
    panel.lib = object()
    panel.execute({"action": "reply", "letter_ids": [original["id"]]})
    thread = letters.load(original["id"])["thread_id"]
    replies = [letter for letter in letters.list_letters()["letters"]
               if letter["letter_type"] == "reply"]
    assert replies[0]["thread_id"] == thread


def test_reply_without_a_choice_asks_the_caller(box, monkeypatch):
    fake_brain(monkeypatch, "should never be written")
    letters.create("Josh", "Librarian", "Unanswered for now.")
    panel = LettersPanel()
    panel.lib = object()
    result = panel.execute({"action": "reply"})
    assert result["status"] == "error"
    assert "chooses" in result["data"]["error"]
    # The library guessed nothing: the letter is still unread.
    assert letters.summary()["unread"] == 1


def test_manual_reply_skips_the_brain(box, monkeypatch):
    def exploding(*args, **kwargs):
        raise AssertionError("brain should not run for a manual reply")
    monkeypatch.setattr("library_runtime.models.ask_brain", exploding)
    letter = letters.create("Josh", "Librarian", "Answer this by hand.")
    result = letters.compose_group_reply(object(), letter_ids=[letter["id"]],
                                         manual="Written by hand.")
    assert result["reply"]["body"] == "Written by hand."


def test_reply_with_no_unread_letters_errors(box, monkeypatch):
    fake_brain(monkeypatch, "nope")
    letters.create("Josh", "Librarian", "already read")
    letters.mark_read(letters.list_letters()["letters"][0]["id"])
    result = letters.compose_group_reply(object(), group=True)
    assert "error" in result


# -- the morning letter ---------------------------------------------------------

def test_morning_letter_waits_for_dawn(box, monkeypatch):
    fake_brain(monkeypatch, "The lamps are lit again, Josh.")
    composed = letters.morning_compose(object())
    letter = composed["letter"]
    assert letter["letter_type"] == "morning"
    assert letter["deliver_at"]
    assert letter["body"] == "The lamps are lit again, Josh."
    # Composition alone delivers nothing.
    assert not letter["delivered"]["telegram"]
    # Dawn hasn't arrived: delivery is a no-op.
    assert letters.morning_deliver()["count"] == 0
    # Push dawn past the letter and it goes out — once.
    letter["deliver_at"] = (datetime.datetime.now() - datetime.timedelta(minutes=5)).isoformat()
    letters.save(letter)
    first = letters.morning_deliver()
    assert first["delivered"] == [letter["id"]]
    assert letters.load(letter["id"])["dawn_delivered"] is True
    assert letters.load(letter["id"])["delivered"]["telegram"]
    assert letters.morning_deliver()["count"] == 0


# -- panel surface --------------------------------------------------------------

def test_panel_status_list_send_read(box):
    panel = LettersPanel()
    status = panel.execute({"action": "status"})
    assert status["data"]["unread"] == 0
    sent = panel.execute({"action": "send", "subject": "From the desk",
                          "body": "A letter.", "channels": []})
    assert sent["status"] == "success"
    letter_id = sent["data"]["letter"]["id"]
    assert panel.execute({"action": "list"})["data"]["unread"] == 1
    read = panel.execute({"action": "read", "letter_id": letter_id})
    assert read["data"]["letter"]["status"] == "read"
    assert panel.execute({"action": "send", "body": ""})["status"] == "error"
    assert panel.execute({"action": "nonsense"})["status"] == "error"


def test_panel_send_delivers_through_channels(box):
    panel = LettersPanel()
    sent = panel.execute({"action": "send", "subject": "Pinged", "body": "Ring ring."})
    letter = letters.load(sent["data"]["letter"]["id"])
    assert letter["delivered"]["telegram"]
    assert letter["delivered"]["mesh"]
    assert box["pings"][0][0] == "Pinged"
    assert box["posts"][0][1] == "P920"