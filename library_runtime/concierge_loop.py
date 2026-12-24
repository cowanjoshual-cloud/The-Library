"""The shared chat tool loop: one implementation for both the Librarian
and the Jarvis lanes (split out of concierge.py on 2026-12-24 — the two
lanes carried near-identical ~250-line copies of this loop).

Operator's design law (2026-12-19, reaffirmed 2026-12-20): thorough not
fast — NO caps on tool calls or time. The loop runs until the job is
done; loop detection (repeat-call guard, spin bound below) is what stops
a runaway, not a time budget.

Live fix 2026-12-21: "unlimited" was unbounded in a literal sense and a
small local model spun — observed on the desk chat: sed -n one line of
EVOLUTION.md at a time, 625 messages / 50k chars / 5+ minutes, repeating
verbatim calls (349p, 348p...) that the exact-signature guard never caught
because the arguments changed every round. A spin bound (wall-clock) is
kept at a large value so a genuine multi-minute job still finishes, but a
stall is force-answered from the evidence already collected instead of
hanging Operator forever.
"""
import json
import os
import re
import time

from .concierge_local import _local_chat

TOOL_BUDGET_S = float(os.environ.get("LIBRARY_LIBRARIAN_TOOL_BUDGET_S", "1800"))  # 30 min spin bound
TOOL_MAX_ROUNDS = int(os.environ.get("LIBRARY_LIBRARIAN_MAX_ROUNDS", "0"))  # 0 = unlimited (spin bound above governs)
# Context cap for the chat tool loop (atomic-call design law): total message
# chars beyond this collapse the OLDEST tool observations to stubs. Observed
# live 2026-12-20: a librarian chat loop reached 500 messages / 150k chars and
# resent the whole world every second, starving Operator's chat behind it.
CHAT_CONTEXT_CAP = int(os.environ.get("LIBRARY_CHAT_CONTEXT_CAP", "24000"))

_SPIN_BOUND_MSG = ("You have been working this too long without converging. "
                   "Stop calling tools; answer Operator plainly from what you "
                   "already found.")
_REPEAT_MSG = ("You ran the same tool call three times with no new information. "
               "Stop calling tools; answer Operator plainly from what you "
               "already found.")
_PLAIN_MSG = ("Answer Operator plainly in one short paragraph from what you "
              "found. No tools.")


def _append_tool_round(messages, text_out, calls, execute_tool, tools_run, collected):
    """Record the assistant's tool request, run each tool, append observations."""
    messages.append({
        "role": "assistant", "content": text_out or None,
        "tool_calls": [
            {"id": c.get("id") or f"call_{i}", "type": "function",
             "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
            for i, c in enumerate(calls)]})
    for i, c in enumerate(calls):
        obs = execute_tool(c["name"], c["args"])
        tools_run.append(c["name"])
        collected.append(obs)
        messages.append({"role": "tool",
                         "tool_call_id": c.get("id") or f"call_{i}",
                         "content": obs})


def _collapse_old_observations(messages):
    """Context cap: collapse the OLDEST tool observations once the loop
    passes the cap; the newest four stay whole. Trimmed observations keep
    their leading content (the first 110 chars) so a collapsed tool message
    still counts as seen evidence for the repeat guard."""
    total = sum(len(str(m.get("content") or "")) for m in messages)
    if total > CHAT_CONTEXT_CAP:
        tool_idx = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
        for i in tool_idx[:-4]:
            body = str(messages[i].get("content") or "")
            if len(body) > 140:
                messages[i]["content"] = body[:110] + " …[earlier observation trimmed]"


def run_chat_tool_loop(desk, system, messages, schemas, execute_tool, *,
                       suspicious=None, verify_prompt="", verify_with_tools=False,
                       reenter_after_verify=False, count_verify_rounds=False,
                       prior_answer="", nudge_context=""):
    """Run one chat turn's tool loop. `messages` is mutated in place.

    execute_tool(name, args) -> observation string (never raises; the lane's
    executor handles its own errors).

    suspicious(answer) -> bool marks an answer that claims facts without any
    tool having run this turn; the loop then forces one verification pass
    (verify_prompt, optionally with tools) before it reaches Operator:
      - verification used tools -> their observations join the loop and it
        continues (count_verify_rounds controls the round counter, kept per
        lane for exact historical behaviour);
      - otherwise the verified text replaces the claim when reenter_after_verify
        is False, or the loop re-enters so the model answers from the nudge.

    prior_answer/nudge_context enable the verbatim loop guard (Librarian
    lane): a reply identical to the previous saved answer is regenerated once
    before that copy reaches Operator as an "answer".

    Returns (answer, tools_run, collected, route_work) — route_work is the
    task text when the answer carried a WORK: line, else None.
    """
    tools_run: list = []
    collected: list = []
    answer = ""
    rounds = 0
    call_seen: dict = {}
    loop_start = time.monotonic()
    while TOOL_MAX_ROUNDS <= 0 or rounds < TOOL_MAX_ROUNDS:
        if time.monotonic() - loop_start > TOOL_BUDGET_S:
            # Spin bound hit: force a plain answer from the evidence
            # already collected instead of looping forever.
            messages.append({"role": "user", "content": _SPIN_BOUND_MSG})
            try:
                plain, _pc = _local_chat(desk, system, messages)
            except Exception:
                plain = ""
            if plain and plain.strip():
                answer = plain
            break
        text_out, calls = _local_chat(desk, system, messages, tools=schemas)
        if not text_out and not calls:
            # Studio often briefly busy (model swap, download); one
            # retry before degrading so a hiccup never decides it is
            # unreachable.
            time.sleep(1.0)
            text_out, calls = _local_chat(desk, system, messages, tools=schemas)
            if not text_out and not calls:
                break
        if calls:
            # Repeat guard (Operator, 2026-12-20): the same tool call three
            # times in a row is a spin, not work. Same tool name 4+ times
            # even with changing arguments is the observed EVOLUTION.md
            # line-by-line sed spin (each sed differs by one line number,
            # so the exact-signature guard never fired). Count per name too.
            sig = json.dumps([(c.get("name"), c.get("args")) for c in calls],
                             sort_keys=True, default=str)
            call_seen[sig] = call_seen.get(sig, 0) + 1
            for c in calls:
                nm = str(c.get("name") or "")
                if nm:
                    call_seen["name:" + nm] = call_seen.get("name:" + nm, 0) + 1
                    if call_seen["name:" + nm] >= 4:
                        sig = "name:" + nm
                        break
            if call_seen[sig] >= 3:
                messages.append({"role": "user", "content": _REPEAT_MSG})
                try:
                    plain, _pc = _local_chat(desk, system, messages)
                except Exception:
                    plain = ""
                if plain and plain.strip():
                    answer = plain
                break
            _append_tool_round(messages, text_out, calls, execute_tool,
                               tools_run, collected)
            _collapse_old_observations(messages)
            rounds += 1
            continue
        # No tool requested: this is its answer.
        answer = text_out
        # WORK anywhere in the answer routes the job to the panels.
        m = re.search(r"\bWORK:\s*(.+)", answer, re.I)
        if m and m.group(1).strip():
            return answer, tools_run, collected, m.group(1).strip()
        # Ungrounded-claim guard (Operator, 2026-12-19/21): a denial or
        # contents listing with no tool run this turn is a guess — one
        # forced verification pass before it reaches Operator.
        if answer and not tools_run and suspicious is not None and suspicious(answer):
            verified, v_calls = _local_chat(
                desk, system,
                messages + [{"role": "user", "content": verify_prompt}],
                tools=schemas if verify_with_tools else None)
            if v_calls:
                _append_tool_round(messages, verified, v_calls, execute_tool,
                                   tools_run, collected)
                if count_verify_rounds:
                    rounds += 1
                answer = ""  # loop continues; next pass answers from the tool result
                continue
            if verified and verified.strip() and verified.strip() != answer.strip():
                if reenter_after_verify:
                    answer = ""  # re-enter: the model answers from the nudge
                    continue
                answer = verified
            break
        break
    # Verbatim loop guard: a reply identical to the previous saved answer
    # means the model copied itself — one explicit regeneration before that
    # copy reaches Operator as an "answer".
    if prior_answer and answer and answer.strip() == prior_answer.strip():
        nudge = ("You repeated your previous reply word for word and "
                 "Operator wrote something new: \"" + nudge_context +
                 "\". Answer what he actually just wrote, in one or "
                 "two sentences. Do not reuse your previous reply.")
        try:
            retry_text, _retry_calls = _local_chat(
                desk, system,
                messages + [{"role": "user", "content": nudge}])
            if retry_text and retry_text.strip() != prior_answer.strip():
                answer = retry_text
        except Exception:
            pass
    if not answer and tools_run:
        # Loop ended (bound or rounds) on tool calls: one plain-answer pass
        # so the observations already run still reach Operator as words.
        text_out, _ = _local_chat(
            desk, system,
            messages + [{"role": "user", "content": _PLAIN_MSG}])
        answer = text_out
    return answer, tools_run, collected, None
