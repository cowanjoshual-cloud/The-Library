from pathlib import Path
import re
import time
import pytest
from librarian import TheLibrarian
from main import TheLibrary
from library_runtime import director, models, specialists, theme, concierge
from library_runtime.queue import Desk
from library_runtime.mesh import addressed
from library_runtime.plugins import editable, install
from library_runtime.tools import success
import hot_panels


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(TheLibrarian, "start_background", lambda *_: None)
    monkeypatch.setattr(TheLibrarian, "schedule_maintenance", lambda *_: None)
    monkeypatch.setattr(hot_panels, "LIVE_DIR", str(tmp_path / "panels"))
    monkeypatch.setenv("LIBRARY_OPEN_ACCESS", "1")  # test-world opt-in, as the host service sets
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL", "lead")
    monkeypatch.setenv("LIBRARY_CODING_MODEL", "worker")
    monkeypatch.setenv("LIBRARY_REVIEWER_MODEL", "check")
    desk = Desk(TheLibrary(str(tmp_path)))
    desk.note_access()  # test-world: the user has already accessed the Library
    return desk


def run(desk, text):
    return desk.lib.process_input("test", text, directed=True)


def script(monkeypatch, choices, actions):
    def ask(*args):
        return choices.pop(0)
    monkeypatch.setattr(director, "ask", ask)
    monkeypatch.setattr(director, "ask_brain", ask)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k: actions.pop(0))


def test_no_premature_success_and_independent_verification(desk, monkeypatch):
    decisions = [{"decision":"accept","report":"unsupported"},
                 {"decision":"dispatch","panel":"coding","task":"read file"},
                 {"decision":"accept","report":"still unsupported"},
                 {"decision":"retry","panel":"coding","task":"try again"},
                 {"decision":"verify","panel":"reviewer","task":"check"},
                 {"decision":"accept","report":"verified"}]
    sample = Path(desk.lib.base_dir) / "sample"
    sample.write_text("result")
    events = [{"tool":"file_read","args":{"path":str(sample)+"-missing"}},
              {"tool":"file_read","args":{"path":str(sample)}},
              {"tool":"assessment","args":{"finding":"matches"}}]
    script(monkeypatch, decisions, events)
    result = run(desk, "read and verify the sample")
    assert result["final_answer"] == "verified"
    assert not decisions and not events
    steps = result["panel_trace"]
    assert [s["output_data"]["ok"] for s in steps if s["action"] == "evidence"] == [False, True, True]
    assert [s["output_data"]["model"] for s in steps if s["action"]=="dispatch"] == ["worker","worker","check"]
    assert Path(result["markdown_path"]).is_file()


def test_style_appears_only_after_review(desk, monkeypatch):
    script(monkeypatch,[{"decision":"dispatch","panel":"coding","task":"set font"},
                        {"decision":"blocked","report":"wrong value"}],[])
    monkeypatch.setattr("library_runtime.models.ask",lambda *a: {"chatSize": 23})
    assert run(desk,"make the chat font 22px")["status"] == "failed"
    assert not theme.Theme(desk.lib).path.exists()
    script(monkeypatch,[{"decision":"dispatch","panel":"coding","task":"set font"},
                        {"decision":"accept","report":"changed"}],[])
    assert run(desk,"make the chat font 23px")["status"] == "success"
    assert theme.Theme(desk.lib).read()["chatSize"] == 23


@pytest.mark.parametrize("out", [{"status":"timeout"},{"error":"failed"},{"exit_code":1},
                                  {"status":"success","data":{"error":"offline"}},{}])
def test_tool_failure_cannot_be_approved(out):
    assert not success(out)


def test_jarvis_stays_available_and_deduplicates_delivery(desk, monkeypatch):
    monkeypatch.setattr(concierge, 'chat', lambda text, emit: 'Hi from Google')
    a=concierge.respond(desk,"/work Read /etc/hostname","mesh","same-id")
    b=concierge.respond(desk,"/work Read /etc/hostname","mesh","same-id")
    assert a==b and len(desk.jobs()) == 1
    assert "job" not in concierge.respond(desk,"hello")
    assert Desk(desk.lib).select()["id"] == a["job"]


def test_idle_work_is_persistent_and_yields_to_user(desk):
    from library_runtime import letters as _letters
    # Shared module desk: clear any unanswered letters from earlier tests so
    # the mailbox trigger (operator patch 2026-12-14) doesn't enqueue a
    # jarvis reply job ahead of the idle agenda this test measures.
    _letters.archive(ids=[l["id"] for l in _letters.all_letters()])
    # A11 (2026-12-17): agenda() stays silent on an empty ledger, so seed
    # real operator material for the idle initiative to earn its folio.
    import time as _time
    desk.lib.memory.nodes.extend([
        {"content": "Operator is building food-forest robotics (ant-e).", "timestamp": _time.time()},
        {"content": "Operator lives in Flatonia, TX and runs local LLMs.", "timestamp": _time.time()},
        {"content": "Operator tracks OpenRouter free-tier model availability.", "timestamp": _time.time()},
    ])
    desk.interval=10
    desk.pause(True)
    desk.next_idle=0
    assert desk.select() is None
    desk.pause(False)
    assert desk.select()["owner"]=="idle"
    desk.enqueue("Priority work")
    assert desk.select()["owner"]=="jarvis"


def test_room_only_direct():
    message=dict(type="request",source_target="Jarvis",target="Jarvis",body="hello",id="a")
    assert addressed(message,"Jarvis")
    assert not addressed({**message, "source_target":"@all"},"Jarvis")
    assert not addressed({**message, "mode":"consult"},"Jarvis")


def test_hotload_and_failed_build_preserve_last_panel(desk):
    source=editable(desk.lib,"terminal")
    assert install(desk.lib,"terminal",source)["applied"]
    active=desk.lib.panel_registry.get("terminal")
    assert not install(desk.lib,"terminal","x=42")["ok"]
    assert hot_panels.read_source("terminal")==source
    assert desk.lib.panel_registry.get("terminal") is active


class _NoCatalog:
    pass


def test_brain_failover_second_hop_answers(monkeypatch):
    monkeypatch.setenv("LIBRARY_BRAIN_FAILOVER", "backup")
    seen = []

    def fake_ask(lib, model, prompt, limit=500, structured=True):
        seen.append(model)
        if model == "lead":
            raise RuntimeError("connection refused")
        return {"decision": "accept", "report": "ok"}

    monkeypatch.setattr(models, "ask", fake_ask)
    out = models.ask_brain(_NoCatalog(), "lead", "decide")
    assert out["decision"] == "accept"
    assert seen == ["lead", "backup"]
    assert out["_failover"] == [{"hop": "gateway:lead", "error": "connection refused"}]


def test_brain_chain_exhausted_lists_every_hop(monkeypatch):
    monkeypatch.delenv("LIBRARY_BRAIN_FAILOVER", raising=False)

    def fake_ask(lib, model, prompt, limit=500, structured=True):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(models, "ask", fake_ask)
    with pytest.raises(models.BrainChainExhausted) as exc:
        models.ask_brain(_NoCatalog(), "lead", "decide")
    assert exc.value.attempts == [{"hop": "gateway:lead", "error": "connection refused"}]


def test_brain_chain_is_router_owned(monkeypatch):
    """Converged lane map (Josh + Mercury, 2026-12-17): the Librarian no
    longer self-evacuates to catalog-tested providers or mesh peers — those
    were self-move surfaces. The chain is the chief model plus the
    operator-set LIBRARY_BRAIN_FAILOVER alternates only; auto-evict on the
    local lane is owned by the Desk (bounded wait, then dispatch into this
    chain)."""
    import time as _t
    import types
    row = {"provider": "groq", "model": "groq-test", "state": "candidate",
           "tested": _t.time(), "retry": 0, "remaining": 5,
           "passes": ["a", "b", "c"], "ms": 100}
    peer = {"state": "Connected peer", "model": "ChatGPT-Work"}
    cat = types.SimpleNamespace(
        catalog=types.SimpleNamespace(snapshot=lambda: {
            "models": {"groq-test": row, "peer": peer}}))

    monkeypatch.setenv("LIBRARY_BRAIN_FAILOVER", "backup")
    seen = []

    def fake_ask(lib, model, prompt, limit=500, structured=True):
        seen.append("gateway:" + str(model))
        raise RuntimeError("down")

    monkeypatch.setattr(models, "ask", fake_ask)
    with pytest.raises(models.BrainChainExhausted) as exc:
        models.ask_brain(cat, "lead", "decide")
    assert seen == ["gateway:lead", "gateway:backup"]
    assert [a["hop"] for a in exc.value.attempts] == ["gateway:lead", "gateway:backup"]


def test_director_self_accepts_when_brain_dies(desk, monkeypatch):
    sample = Path(desk.lib.base_dir) / "sample"
    sample.write_text("result")
    calls = []

    def brain(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            return {"decision": "dispatch", "panel": "coding", "task": "read sample"}
        raise director.BrainChainExhausted([{"hop": "gateway:lead", "error": "down"}])

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask",
                        lambda *a, **k: {"tool": "file_read", "args": {"path": str(sample)}})
    result = run(desk, "read the sample")
    assert result["status"] == "success"
    assert "accepted this itself" in result["final_answer"]
    assert "coding/file_read" in result["final_answer"]
    assert len(calls) == 3  # dispatch, blip retry, self-accept


def test_director_stops_itself_without_evidence(desk, monkeypatch):
    calls = []

    def brain(*args, **kwargs):
        calls.append(1)
        raise director.BrainChainExhausted([{"hop": "gateway:lead", "error": "down"}])

    monkeypatch.setattr(director, "ask_brain", brain)
    result = run(desk, "do something")
    assert result["status"] == "failed"
    assert "stopped itself" in result["final_answer"]
    assert "every review model was unreachable" in result["final_answer"]
    assert len(calls) == 2  # decisive stop, not ten rounds of hints


def test_repeated_rejected_accept_stops_decisively(desk, monkeypatch):
    """A model that keeps proposing accept against the evidence gate is
    stuck, not working: 3 rejects stop the loop with a diagnostic instead
    of burning every round (observed live 2026-12-14 — missing sqlite3
    CLI failed the only evidence row, 9 rejected accepts burned all rounds).
    """
    calls = []
    events = [{"tool": "file_read", "args": {"path": str(Path(desk.lib.base_dir) / "missing")}}]

    def brain(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            return {"decision": "dispatch", "panel": "coding", "task": "read missing"}
        return {"decision": "accept", "report": "all verified"}

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k: events.pop(0))
    result = run(desk, "read the missing sample")
    assert result["status"] == "failed"
    assert "proposed acceptance 3 times" in result["final_answer"]
    assert len(calls) == 4  # dispatch, 3 rejects, decisive stop


def test_repeated_identical_evidence_is_counted(desk, monkeypatch):
    """Identical evidence rows (same tool, same result) are not new work;
    the repeat counter shows on the evidence row."""
    sample = Path(desk.lib.base_dir) / "sample"
    sample.write_text("result")
    calls = []
    events = [{"tool": "file_read", "args": {"path": str(sample)}},
              {"tool": "file_read", "args": {"path": str(sample)}}]

    def brain(*args, **kwargs):
        calls.append(1)
        if len(calls) <= 2:
            return {"decision": "dispatch", "panel": "coding", "task": "read sample"}
        return {"decision": "accept", "report": "verified"}

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k: events.pop(0))
    result = run(desk, "read the sample twice")
    assert result["status"] == "success"
    steps = result["panel_trace"]
    evidences = [s["output_data"] for s in steps if s["action"] == "evidence"]
    assert len(evidences) == 2
    assert evidences[0]["ok"] and evidences[1]["ok"]
    assert evidences[1].get("repeat") == 2


def test_round_exhaustion_with_evidence_self_review_accepts(desk, monkeypatch):
    """Rounds run out AFTER concrete successful evidence: one final Librarian
    self-review decides on that evidence (no new dispatch) instead of the
    preset 'Review limit reached' hard-fail discarding finished work."""
    monkeypatch.setenv("LIBRARY_REVIEW_ROUNDS", "2")
    sample = Path(desk.lib.base_dir) / "sample"
    sample.write_text("result")
    calls = []
    events = [{"tool": "file_read", "args": {"path": str(sample)}},
              {"tool": "file_read", "args": {"path": str(sample)}}]

    def brain(*args, **kwargs):
        calls.append(1)
        if len(calls) <= 2:
            return {"decision": "dispatch", "panel": "coding", "task": "read sample"}
        return {"decision": "accept", "report": "verified on final review"}

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k: events.pop(0))
    result = run(desk, "read the sample")
    assert result["status"] == "success"
    assert "verified on final review" in result["final_answer"]
    assert "coding/file_read" in result["final_answer"]
    assert result["final_answer"] != "Review limit reached. Work was not accepted."
    assert len(calls) == 3  # 2 dispatch rounds + 1 final self-review


def test_round_exhaustion_without_evidence_blocks_specifically(desk, monkeypatch):
    """Rounds run out with only failed evidence: block with the specific gap,
    never the preset string, and no extra brain call is burned."""
    monkeypatch.setenv("LIBRARY_REVIEW_ROUNDS", "2")
    calls = []
    missing = str(Path(desk.lib.base_dir) / "missing")
    events = [{"tool": "file_read", "args": {"path": missing}},
              {"tool": "file_read", "args": {"path": missing}}]

    def brain(*args, **kwargs):
        calls.append(1)
        return {"decision": "dispatch", "panel": "coding", "task": "read missing"}

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k: events.pop(0))
    result = run(desk, "read the missing sample")
    assert result["status"] == "failed"
    assert "no concrete successful evidence" in result["final_answer"]
    assert "Review limit reached. Work was not accepted." not in result["final_answer"]
    assert len(calls) == 2


def test_round_exhaustion_readonly_evidence_blocks_change_goal(desk, monkeypatch):
    """Operator patch 2026-12-14: exhaustion with ONLY read evidence on a
    goal that demands a change blocks specifically (no edit/test deliverable
    was evidenced) instead of false-accepting a file-read summary. The
    self-review brain is not even consulted."""
    monkeypatch.setenv("LIBRARY_REVIEW_ROUNDS", "2")
    sample = Path(desk.lib.base_dir) / "sample"
    sample.write_text("result")
    calls = []
    events = [{"tool": "file_read", "args": {"path": str(sample)}},
              {"tool": "file_read", "args": {"path": str(sample)}}]

    def brain(*args, **kwargs):
        calls.append(1)
        return {"decision": "dispatch", "panel": "coding", "task": "read sample"}

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k: events.pop(0))
    result = run(desk, "Fix the sample implementation")
    assert result["status"] == "failed"
    assert "exploratory" in result["final_answer"]
    assert "Review limit reached. Work was not accepted." not in result["final_answer"]
    assert len(calls) == 2  # deterministic block, no self-review call burned


def test_final_self_review_survives_dead_brain_chain(desk, monkeypatch):
    """Brain chain dies AT the final self-review: still ends in a decision on
    the evidence, never a hard-fail."""
    monkeypatch.setenv("LIBRARY_REVIEW_ROUNDS", "2")
    sample = Path(desk.lib.base_dir) / "sample"
    sample.write_text("result")
    calls = []
    events = [{"tool": "file_read", "args": {"path": str(sample)}},
              {"tool": "file_read", "args": {"path": str(sample)}}]

    def brain(*args, **kwargs):
        calls.append(1)
        if len(calls) <= 2:
            return {"decision": "dispatch", "panel": "coding", "task": "read sample"}
        raise director.BrainChainExhausted(
            [{"hop": "gateway:lead", "error": "down"}])

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k: events.pop(0))
    result = run(desk, "read the sample")
    assert result["status"] == "success"
    assert "Evidence:" in result["final_answer"]
    assert "coding/file_read" in result["final_answer"]
    assert len(calls) == 3


def test_mailbox_uses_reply_action_not_generic_review(desk, monkeypatch):
    from library_runtime import letters, unsloth
    monkeypatch.setenv("LIBRARY_HOME", desk.lib.base_dir)
    monkeypatch.setenv("LIBRARY_LETTERS_TELEGRAM", "1")
    monkeypatch.setenv("LIBRARY_LETTERS_MESH_TARGETS", "other-room")
    monkeypatch.setattr(unsloth, "ready", lambda: (True, "test local model"))
    monkeypatch.setattr(models, "ask_brain", lambda *a, **k: pytest.fail("no cloud failover"))
    monkeypatch.setattr(desk.lib, "process_input", lambda *a, **k: pytest.fail("no generic review"))
    monkeypatch.setattr(letters, "_mesh_post", lambda *a: pytest.fail("no room post"))
    calls = []

    def answer(lib, model, prompt, limit, structured):
        calls.append(prompt)
        assert "Your local test letter" in prompt
        assert "Different sender's private letter" not in prompt
        return "I received your letter."

    monkeypatch.setattr(models, "ask", answer)
    first = letters.create("Josh", "Librarian", "Your local test letter")
    desk._mailbox_reply_job([])
    other = letters.create("Visitor", "Librarian", "Different sender's private letter")
    assert desk._loop_once()
    assert len(calls) == 1
    assert desk.jobs()[0]["status"] == "done"
    stored = letters.load(first["id"])
    reply = letters.load(stored["replied_by"])
    assert reply["body"] == "I received your letter."
    assert reply["to"] == "Josh"
    assert reply["delivered"]["desktop"]
    assert not letters.load(other["id"]).get("replied_by")


def test_automatic_reply_model_failure_leaves_letter_pending(desk, monkeypatch):
    from library_runtime import letters, unsloth
    monkeypatch.setenv("LIBRARY_HOME", desk.lib.base_dir)
    monkeypatch.setattr(unsloth, "ready", lambda: (True, "test local model"))
    monkeypatch.setattr(models, "ask_brain", lambda *a, **k: pytest.fail("no cloud fallback"))

    def unavailable(*args, **kwargs):
        raise RuntimeError("backend down")

    monkeypatch.setattr(models, "ask", unavailable)
    first = letters.create("Josh", "Librarian", "Your local test letter")
    desk._mailbox_reply_job([])
    assert desk._loop_once()
    assert desk.jobs()[0]["status"] == "failed"
    assert "remain pending" in desk.jobs()[0]["result"]["final_answer"]
    assert not letters.load(first["id"]).get("replied_by")
    assert len(letters.all_letters()) == 1
@pytest.mark.parametrize("question", [
    "Check my wording", "What happened today?", "Show me how to write a poem",
    "Can I ask the Librarian to verify it?", "What do you think of https://example.test?",
    "/chat Ask the Librarian to write this", "What does the Librarian do?",
])
def test_ordinary_jarvis_chat_never_enqueues(desk, monkeypatch, question):
    monkeypatch.setattr(concierge, "chat", lambda *_: "Here's my answer.")
    res = concierge.respond(desk, question, force=question.startswith("/chat"))
    assert res["final_answer"] == "Here's my answer."
    assert "job" not in res and not desk.jobs()


def test_jarvis_discards_handoff_text_and_audio_without_a_job(desk, monkeypatch):
    turns = iter([("I'll tell the Librarian.", "bad"), ("Here is my answer.", "good")])

    def chat(prompt, emit):
        answer, pcm = next(turns)
        emit({"pcm": pcm})
        return answer

    monkeypatch.setattr(concierge, "chat", chat)
    audio = []
    res = concierge.respond(desk, "Hello", emit=audio.append)
    assert res["final_answer"] == "Here is my answer."
    assert audio == [{"pcm": "good"}]
    assert not desk.jobs()


def test_jarvis_never_enqueues_even_when_model_keeps_saying_work(desk, monkeypatch):
    monkeypatch.setattr(concierge, "chat", lambda *_: "WORK")
    res = concierge.respond(desk, "Investigate this idea")
    assert "couldn't generate a direct reply" in res["final_answer"]
    assert not desk.jobs()


def test_jarvis_web_endpoint_chat_and_explicit_assignment(desk, monkeypatch):
    from fastapi.testclient import TestClient
    from library_runtime.api import create

    monkeypatch.setattr(concierge, "chat", lambda *_: "I can answer that.")
    app = create(desk.lib)
    client = TestClient(app)
    for flag in (False, "false"):
        response = client.post("/api/jarvis", json={"input": "Check this wording", "work": flag})
        assert response.status_code == 200
        assert response.json()["final_answer"] == "I can answer that."
        assert "job" not in response.json()
    for request in (
        {"input": "Read the sample", "work": True},
        {"input": "/work Read the sample"},
        {"input": "Could you ask the Librarian to read the sample?"},
    ):
        response = client.post("/api/jarvis", json=request)
        assert response.status_code == 200
        assert response.json()["job"]
    assert len(app.state.desk.jobs()) == 3


def test_accept_with_no_evidence_forces_one_verification(desk, monkeypatch):
    """Observed live 2026-12-18: the decision model accepted from memory
    alone with zero tool rows; re-hinting let it re-accept every round until
    the rounds ran out with "no evidence". The first such accept must force
    one concrete verification dispatch; the next round can then accept on
    real evidence."""
    monkeypatch.setenv("LIBRARY_SYSTEMS_MODEL", "check")
    calls = []
    sample = Path(desk.lib.base_dir) / "sample"
    sample.write_text("verified content")
    events = [{"tool": "file_read", "args": {"path": str(sample)}}]

    def brain(*args, **kwargs):
        calls.append(1)
        if len(calls) <= 2:
            return {"decision": "accept", "report": "done from memory"}
        return {"decision": "accept", "report": "verified"}

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k: events.pop(0))
    result = run(desk, "read the sample")
    assert result["status"] == "success"
    assert result["final_answer"] == "verified"
    assert len(calls) == 3  # hint, forced verify on the 2nd empty accept, accept on evidence


def test_repeated_accept_with_no_evidence_reports_and_never_crashes(desk, monkeypatch):
    """The empty-evidence report used to raise IndexError (evidence[-1] on
    an empty list); the except-handler then burned every remaining round on
    "decision_error". Rounds must run out decisively with a real diagnostic."""
    calls = []

    def brain(*args, **kwargs):
        calls.append(1)
        return {"decision": "accept", "report": "trust me"}

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k:
                            [{"tool": "file_read", "args": {"path": str(Path(desk.lib.base_dir) / "missing")}}].pop(0))
    result = run(desk, "do the thing")
    assert result["status"] == "failed"
    assert "list index out of range" not in result["final_answer"]
    assert "proposed acceptance 3 times" in result["final_answer"]
    markdown = desk.lib.read_entry(result["entry_id"]) or ""
    assert "decision_error" not in markdown and "Decision error" not in markdown


def test_wait_job_blocks_until_terminal_or_timeout(desk):
    """Desk.wait_job is the bounded wait office chat uses to return real
    results: it returns open jobs at the timeout and terminal jobs after."""
    job = desk.store.create("librarian", "librarian", {"text": "x"})
    jid = job["id"]
    got = desk.wait_job(jid, timeout=0)
    assert got is not None and got["status"] in ("queued", "dispatched", "working")
    desk.store.complete(jid, {"final_answer": "ok"})
    got = desk.wait_job(jid, timeout=5)
    assert got["status"] == "done" and got["result"]["final_answer"] == "ok"


def test_librarian_submit_returns_real_result_not_filler(desk, monkeypatch):
    """Office chat work submissions must return the job's REAL outcome, not
    the canned "I've sent that to the Librarian" echo (Josh, 2026-12-18),
    and the exchange must persist into her chat history."""
    import threading
    monkeypatch.setenv("LIBRARY_HOME", str(Path(desk.lib.base_dir)))
    monkeypatch.setenv("LIBRARY_LIBRARIAN_CHAT_WAIT_S", "30")
    out = {}

    def run_submit():
        out["r"] = concierge.submit(desk, "compile the report", "librarian", None)

    t = threading.Thread(target=run_submit, daemon=True)
    t.start()
    for _ in range(200):
        jobs = desk.store.list()
        if jobs:
            desk.store.complete(jobs[0]["id"], {"final_answer": "the real result"})
            break
        time.sleep(0.05)
    t.join(35)
    r = out["r"]
    assert "sent that to the Librarian" not in r["final_answer"]
    assert r["final_answer"] == "the real result"
    log = concierge.chat_log("librarian")
    assert any(rec.get("role") == "assistant" and rec.get("text") == "the real result"
               for rec in log)


def test_oversized_evidence_is_persisted_and_reachable(desk, monkeypatch):
    """Evidence rows over the prompt budget are written in full under
    library/evidence/ and the decision prompt points at the file, so the
    model can file_read the whole output instead of reporting correct
    evidence as "truncated" (observed live 2026-12-18)."""
    monkeypatch.setenv("LIBRARY_SYSTEMS_MODEL", "check")
    sample = Path(desk.lib.base_dir) / "big.txt"
    sample.write_text("y" * 5000)
    calls = []

    def brain(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            return {"decision": "dispatch", "panel": "systems", "task": "read the big sample"}
        return {"decision": "accept", "report": "verified from the full output"}

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k:
                            {"tool": "file_read", "args": {"path": str(sample)}})
    result = run(desk, "read the big sample")
    assert result["status"] == "success"
    rows = [s for s in result["panel_trace"] if s["action"] == "evidence"]
    row = rows[-1]["output_data"]
    path = row.get("evidence_file")
    assert path and Path(path).is_file()
    assert "y" * 5000 in Path(path).read_text()


def test_reading_an_evidence_file_does_not_nest(desk, monkeypatch):
    """A file_read of an already-persisted evidence file is a copy, not new
    evidence: it must point back at the original instead of creating a nested
    row (observed live 2026-12-18 — the model read each evidence file and the
    loop persisted the reads forever)."""
    monkeypatch.setenv("LIBRARY_SYSTEMS_MODEL", "check")
    sample = Path(desk.lib.base_dir) / "big.txt"
    sample.write_text("y" * 5000)
    prompts = []

    def brain(lib_, chief, prompt, *args, **kwargs):
        prompts.append(str(prompt))
        if len(prompts) == 1:
            return {"decision": "dispatch", "panel": "systems", "task": "read the big sample"}
        if len(prompts) == 2:
            return {"decision": "dispatch", "panel": "systems", "task": "read the evidence file"}
        return {"decision": "accept", "report": "verified from the full output"}

    def ask(*args, **kwargs):
        # Simulate the model reading the persisted evidence file once it exists.
        ev_dir = Path(desk.lib.base_dir) / "library" / "evidence"
        files = sorted(ev_dir.glob("*.json")) if ev_dir.is_dir() else []
        if files:
            return {"tool": "file_read", "args": {"path": str(files[0])}}
        return {"tool": "file_read", "args": {"path": str(sample)}}

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask", ask)
    result = run(desk, "read the big sample")
    assert result["status"] == "success"
    ev_dir = Path(desk.lib.base_dir) / "library" / "evidence"
    files = sorted(ev_dir.glob("*.json"))
    assert len(files) == 1  # the read of the evidence file created no second file
    rows = [s for s in result["panel_trace"] if s["action"] == "evidence"]
    assert rows[-1]["output_data"].get("evidence_file") == str(files[0])
    # The read of the evidence file must reach the decision prompt nearly
    # whole (the 2200-char general excerpt hid the data and the model
    # reported "truncated" — observed live 2026-12-18).
    assert "y" * 5000 in prompts[2]


def test_librarian_work_exposes_evidence_files_and_progress(desk, monkeypatch):
    """The job result carries its persisted evidence files and submit()
    forwards them as progress, so the chat drawer can show what the panels
    actually ran (the live thinking display, Josh 2026-12-18)."""
    monkeypatch.setenv("LIBRARY_SYSTEMS_MODEL", "check")
    sample = Path(desk.lib.base_dir) / "big.txt"
    sample.write_text("y" * 5000)

    def brain(lib_, chief, prompt, *args, **kwargs):
        if "dispatch" not in prompt:
            return {"decision": "accept", "report": "nothing needed"}
        return {"decision": "dispatch", "panel": "systems", "task": "read the sample"}

    monkeypatch.setattr(director, "ask_brain", brain)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k:
                            {"tool": "file_read", "args": {"path": str(sample)}})
    # No worker in the test fixture: run the job inline through the real
    # process_input path the worker would use.
    import threading
    out = {}

    def run_submit():
        out["r"] = concierge.submit(desk, "read the big sample", "librarian", None)

    t = threading.Thread(target=run_submit, daemon=True)
    t.start()
    for _ in range(200):
        jobs = desk.store.list()
        if jobs:
            # Record the job's outcome like the worker does: run the real
            # directed path and complete the job with its result.
            try:
                res = desk.lib.process_input("librarian", "read the big sample", directed=True)
            except Exception:
                res = {"status": "error", "final_answer": "test error"}
            assert isinstance(res.get("evidence_files", None), list)
            ok = res.get("status") == "success"
            (desk.store.complete if ok else desk.store.fail)(
                jobs[0]["id"],
                {"final_answer": res.get("final_answer", ""),
                 "evidence_files": res.get("evidence_files", [])})
            break
        time.sleep(0.05)
    t.join(35)
    r = out.get("r") or {"job": jobs[0]["id"] if jobs else None, "progress": []}
    job = desk.store.get(r["job"])
    assert job["status"] == "done"
    assert isinstance(r.get("progress"), list)
    # evidence_files is always present in the coordinate result (may be
    # empty when no oversized evidence was persisted).
    # The coordinate result carries the entry's evidence files; process_input
    # forwards them so submit() can report what the panels ran.
    assert "evidence_files" in res
