"""The Librarian owns assignments. Include measured results and availability in each decision."""
import json
import time
from .bench import EXPECTED
from .models import ask, assigned


def eligible(row, role=None):
    now = time.time()
    return (row.get("state") == "candidate" and not row.get("error")
            and row.get("tested", 0) > now - 86400 and row.get("retry", 0) <= now
            and row.get("remaining", 1) > 0 and len(row.get("passes", [])) >= 3
            and (role is None or role in row["passes"]))


def shortlist(rows, role=None):
    candidates = [(key, row) for key, row in rows.items() if eligible(row, role)]
    return sorted(candidates, key=lambda pair: (-len(pair[1]["passes"]), pair[1]["ms"]))[:16]


# Standing routing floor (Josh, 2026-12-17): the Library runs on the Nvidia
# NIM lane (OpenRouter, per-model free quotas — rotate across them); Google
# is Jarvis only. The Librarian's catalog assignments override these when a
# tested candidate exists. Keep in step with config/models.json roles.
DEFAULTS = {"coding": "nvidia/nemotron-3-ultra-550b-a55b:free",
            "reasoning": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"}


def defaults():
    """Standing routing defaults (Josh, 2026-12-17): the everyday lane is the
    free Google tier; the stronger Google model is reserved for coding and
    deep-reasoning roles. The Librarian may override these per catalog
    assignment; these are the floor the router falls back to."""
    return dict(DEFAULTS)


def assign(lib, rows):
    options = shortlist(rows)
    if not options:
        return defaults(), "No qualified candidates; using standing free-tier defaults"
    offered = {str(i): {"id": k, "passed": r["passes"], "latency_ms": r["ms"],
                        "remaining": r.get("remaining", "unknown"), "quota": r["limits"]}
               for i, (k, r) in enumerate(options, 1)}
    prompt = ("You are the Librarian. Select the best tested model for each of the five specialist panels. "
              "Choose only a model that passed that role. Prefer full scores, spare quota, speed and diverse "
              "providers for independent reviews. Use 0 for your own local model when needed. "
              'Return only JSON {"coding":1,"research":1,"reviewer":1,"systems":1,"archivist":1,'
              '"reason":"one short sentence"}. Use model numbers, not names. Tests are small screening '
              "checks, not proof. Jarvis and Librarian are fixed. Options: " + json.dumps(offered))
    decision = ask(lib, assigned("librarian"), prompt, 350)
    picked = defaults()  # standing free-tier floor; catalog picks override it
    for role in EXPECTED:
        selected = offered.get(str(decision.get(role)))
        if selected and role in selected["passed"]:
            picked[role] = selected["id"]
    return picked, str(decision.get("reason", ""))[:260]


def invitation(snapshot):
    active = {r: k for r, k in snapshot["assignments"].items() if eligible(snapshot["models"].get(k, {}), r)}
    if not active:
        return ""
    return ("\nYour tested panel models: " + json.dumps(active) +
            "\nUse an assigned panel for public work. Include the public_task field like this: "
            '{"decision":"dispatch","panel":"research","task":"lookup paper","public_task":"Find a paper on memory retrieval."} '
            "Public task is a separate field. "
            "Write a complete standalone public brief for the external panel. Include relevant public "
            "evidence for checks. Never include private details, files, paths or credentials. Omit public_task "
            "for private or host operations. Your local panel will handle these. Use local execution for "
            "any task that cannot be described publicly.")
