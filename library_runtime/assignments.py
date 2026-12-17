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


# Standing routing floor (Josh, 2026-12-17): the Library runs on the local
# Unsloth Studio model (follow-loaded — the same model Hermes runs on). The
# Nvidia NIM free lane is retired: its upstream capacity dropped out
# 2026-12-17 (504s/no capacity) and Josh ordered the local model everywhere.
# Null roles fall through to the resolver's provider default (local).
# The Librarian's catalog assignments override these when a tested candidate
# exists. Keep in step with config/models.json roles.
DEFAULTS = {"coding": None, "reasoning": None}


def defaults():
    """Standing routing defaults (Josh, 2026-12-17): the everyday lane is the
    free Google tier; the stronger Google model is reserved for coding and
    deep-reasoning roles. The Librarian may override these per catalog
    assignment; these are the floor the router falls back to."""
    return dict(DEFAULTS)


def standing_floor(rows):
    """DEFAULTS as catalog tokens (provider/model) so consult() and the
    catalog UI can resolve them; a bare id when no row carries that model."""
    tokens = {r.get("model"): k for k, r in rows.items() if isinstance(r.get("model"), str)}
    return {role: tokens.get(model, model) for role, model in DEFAULTS.items()}


def _rotation_floor(rows):
    """Standing floor + Nvidia rotation preference (R2, Josh 2026-12-17):
    when a floor role's default model is out of quota or ineligible, rotate
    to a tested rotation-family candidate with spare free quota instead of
    burning one model's limit."""
    picked = standing_floor(rows)
    rotating = {k: r for k, r in rows.items() if r.get("rotating") and eligible(r)}
    for role, token in picked.items():
        default_row = next((r for k, r in rows.items() if k == token), None)
        if default_row is None or not default_row.get("rotating"):
            continue  # not part of Josh's rotation family
        if eligible(default_row, role) and default_row.get("remaining", 1) > 0:
            continue  # the default still has quota — no rotation needed
        candidates = [(k, r) for k, r in rotating.items()
                      if role in r.get("passes", []) and r.get("remaining", 1) > 0]
        if candidates:
            best = max(candidates, key=lambda kr: (kr[1].get("remaining", 1), kr[1].get("tested", 0)))
            picked[role] = best[0]
    return picked


def assign(lib, rows):
    options = shortlist(rows)
    if not options:
        return _rotation_floor(rows), "No qualified candidates; using standing free-tier defaults"
    offered = {str(i): {"id": k, "passed": r["passes"], "latency_ms": r["ms"],
                        "remaining": r.get("remaining", "unknown"), "quota": r["limits"],
                        "rotating": bool(r.get("rotating"))}
               for i, (k, r) in enumerate(options, 1)}
    prompt = ("You are the Librarian. Select the best tested model for each of the five specialist panels. "
              "Choose only a model that passed that role. Prefer full scores, spare quota, speed and diverse "
              "providers for independent reviews. Models marked rotating are Josh's Nvidia rotation family: "
              "prefer a rotating model with spare free quota and rotate across the family instead of spending "
              "one model's limit. Use 0 for your own local model when needed. "
              'Return only JSON {"coding":1,"research":1,"reviewer":1,"systems":1,"archivist":1,'
              '"reason":"one short sentence"}. Use model numbers, not names. Tests are small screening '
              "checks, not proof. Jarvis and Librarian are fixed. Options: " + json.dumps(offered))
    decision = ask(lib, assigned("librarian"), prompt, 350)
    picked = _rotation_floor(rows)  # standing free-tier floor; catalog picks override it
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
