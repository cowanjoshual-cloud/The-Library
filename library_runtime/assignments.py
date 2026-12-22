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


# Standing routing floor (Operator, 2026-12-17): the Library runs on the local
# local model studio model (follow-loaded — the same model Hermes runs on). The
# Nvidia NIM free lane is retired: its upstream capacity dropped out
# 2026-12-17 (504s/no capacity) and Operator ordered the local model everywhere.
# Null roles fall through to the resolver's provider default (local).
# The Librarian's catalog assignments override these when a tested candidate
# exists. Keep in step with config/models.json roles.
DEFAULTS = {"coding": None, "reasoning": None}


def defaults():
    """Standing routing defaults (Operator, 2026-12-17): the everyday lane is the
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
    """Standing floor + Nvidia rotation preference (R2, Operator 2026-12-17):
    when a floor role's default model is out of quota or ineligible, rotate
    to a tested rotation-family candidate with spare free quota instead of
    burning one model's limit."""
    picked = standing_floor(rows)
    rotating = {k: r for k, r in rows.items() if r.get("rotating") and eligible(r)}
    for role, token in picked.items():
        default_row = next((r for k, r in rows.items() if k == token), None)
        if default_row is None or not default_row.get("rotating"):
            continue  # not part of Operator's rotation family
        if eligible(default_row, role) and default_row.get("remaining", 1) > 0:
            continue  # the default still has quota — no rotation needed
        candidates = [(k, r) for k, r in rotating.items()
                      if role in r.get("passes", []) and r.get("remaining", 1) > 0]
        if candidates:
            best = max(candidates, key=lambda kr: (kr[1].get("remaining", 1), kr[1].get("tested", 0)))
            picked[role] = best[0]
    # RD-L6 increment 2: bench-eligible candidates are assignable. When a floor
    # role has no default row or its default is ineligible, the best tested
    # candidate for that role takes the assignment — this is what lets
    # consult() run panel work on a mesh-discovered model: mesh lanes pass the
    # same bench and become eligible like any other candidate.
    for role in list(picked):
        token = picked[role]
        row = rows.get(token) if isinstance(token, str) else None
        if row is not None and eligible(row, role):
            continue
        candidates = shortlist(rows, role)
        if candidates:
            picked[role] = candidates[0][0]
    return picked


def assign(lib, rows):
    """Hardcoded router (converged lane map, Operator + Mercury, 2026-12-17).

    The Librarian no longer picks models for panels — the old prompt offered
    "use 0 for your own local model", a self-move surface that could land
    panel work on the Librarian's own lane. Triage is queue+router code with
    zero model access: the standing floor and the tested rotation candidates
    are applied mechanically here. Tested candidates stay visible for the
    catalog UI; the router never asks the Librarian's brain."""
    options = shortlist(rows)
    picked = _rotation_floor(rows)
    reason = ("Hardcoded router floor; the Librarian does not pick models."
              + (" %d tested candidates remain visible for panels." % len(options)
                 if options else " No qualified candidates; standing defaults."))
    return picked, reason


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
