"""A9 — The mailbox sweep.

The mailbox accumulates junk mail: every expedition cycle files a progress
note ("Expedition: N projects, M steps done"), and every verification verdict
files a notice. The desk mailbox never cleaned itself, and the age-based
archive (letters.age_stale, 21 days) left weeks of near-identical notes in
view — 39 expedition notes had piled up by 2026-12-19.

This pass is the janitor: from time to time the library walks the mailbox,
groups the junk, files ONE grounded sweep summary letter (no invention —
counts and dates only, straight from the folios), and sinks the junk to the
archive. Letters are never deleted; the archive deepens forever, exactly as
letters.age_stale does.

Junk rules (everything else is sacred — morning letters, daily letters,
Operator's own letters, live threads, the newest expedition note):

* expedition notes older than LIBRARY_MAILBOX_TIDY_EXPEDITION_AGE_H
  (default 6h) are archived; the NEWEST one is always kept;
* verification notices older than LIBRARY_MAILBOX_TIDY_VERIFICATION_AGE_H
  (default 48h) are archived — the verdict itself lives on in the
  verification queue and the LEDGER shelf, the letter was just a ping.

Scheduling (``tend``, called by the heartbeat every beat):

* at most once per LIBRARY_MAILBOX_TIDY_EVERY_S (default 6h), measured from
  the last "Mailbox sweep" letter — the mailbox itself is the schedule
  record, so a restart self-heals;
* fewer than LIBRARY_MAILBOX_TIDY_MIN (default 3) junk candidates: nothing
  is archived, no letter is filed, the next beat retries;
* LIBRARY_MAILBOX_TIDY=0 disables the whole pass; the desk pause file also
  stops it.

The source is throttled too: queue._run_expedition files an expedition
letter only when LIBRARY_EXPEDITION_LETTER_EVERY_S (default 24h) has passed
since the last one — one progress note per day, not one per cycle.

The API: ``GET /api/mailbox-tidy`` (status), ``POST /api/mailbox-tidy``
(``{"force": true}`` sweeps now — the operator's hand on the scale).
"""
from __future__ import annotations

import datetime as dt
import os
from typing import Any, Dict, List, Optional, Tuple

from . import letters
from .settings import env_float, env_int

SWEEP_PREFIX = "Mailbox sweep"
EXPEDITION_PREFIX = "Expedition:"
VERIFICATION_PREFIX = "Verification:"


def _now() -> dt.datetime:
    return dt.datetime.now()


# ------------------------------------------------------------------ knobs

def enabled() -> bool:
    return os.environ.get("LIBRARY_MAILBOX_TIDY", "1") != "0"


def sweep_every_s() -> float:
    return max(600.0, env_float("LIBRARY_MAILBOX_TIDY_EVERY_S", 21600.0))


def min_junk() -> int:
    return max(1, env_int("LIBRARY_MAILBOX_TIDY_MIN", 3))


def expedition_age_h() -> float:
    # Pings arrive roughly every 30 min; 6h keeps a working window without
    # letting a day of near-identical notes pile up in view.
    return env_float("LIBRARY_MAILBOX_TIDY_EXPEDITION_AGE_H", 6.0)


def verification_age_h() -> float:
    return env_float("LIBRARY_MAILBOX_TIDY_VERIFICATION_AGE_H", 48.0)


def expedition_letter_every_s() -> float:
    return max(0.0, env_float("LIBRARY_EXPEDITION_LETTER_EVERY_S", 86400.0))


# ------------------------------------------------------------------ helpers

def _age_hours(letter: Dict[str, Any]) -> Optional[float]:
    try:
        created = dt.datetime.fromisoformat(str(letter.get("created_at", "")))
    except ValueError:
        return None
    return (_now() - created).total_seconds() / 3600.0


def _last_sweep() -> Optional[Dict[str, Any]]:
    for letter in letters.all_letters():          # newest first
        if str(letter.get("subject", "")).startswith(SWEEP_PREFIX):
            return letter
    return None


def _classify() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Split the ACTIVE mailbox into junk candidates: (expeditions, verifs).

    The newest expedition note is always kept, whatever its age.
    """
    expedition: List[Dict[str, Any]] = []
    verification: List[Dict[str, Any]] = []
    newest_seen = False
    for letter in letters.all_letters():          # newest first
        if letter.get("status") == "archived":
            continue
        subject = str(letter.get("subject", ""))
        age = _age_hours(letter)
        if age is None:
            continue
        if subject.startswith(EXPEDITION_PREFIX):
            if not newest_seen:
                newest_seen = True                # keep the newest, always
            elif age >= expedition_age_h():
                expedition.append(letter)
        elif subject.startswith(VERIFICATION_PREFIX) and age >= verification_age_h():
            verification.append(letter)
    return expedition, verification


# ------------------------------------------------------- source throttle

def expedition_letter_due() -> bool:
    """May the Desk file another expedition progress letter?

    At most one per LIBRARY_EXPEDITION_LETTER_EVERY_S (default 24h), judged
    from the newest expedition letter on disk — self-healing across restarts.
    """
    every = expedition_letter_every_s()
    if every <= 0:
        return True
    for letter in letters.all_letters():
        if str(letter.get("subject", "")).startswith(EXPEDITION_PREFIX):
            age = _age_hours(letter)
            if age is None:
                return True
            return age * 3600.0 >= every
    return True


# ------------------------------------------------------------------ sweep

def _digest(expeditions: List[Dict[str, Any]], verifications: List[Dict[str, Any]]) -> str:
    """Grounded summary — counts and dates from the folios themselves."""
    total = len(expeditions) + len(verifications)
    lines = [
        f"Mailbox sweep — {_now().strftime('%B %d, %Y')}.",
        "",
        f"Archived {total} letters. Nothing was deleted — every folio stays "
        "on disk, archived.",
        "",
    ]
    if expeditions:
        oldest = min(str(l.get("created_at", "")) for l in expeditions)
        lines.append(f"* Expedition progress notes: {len(expeditions)} "
                     f"(oldest from {oldest[:10]}; the newest note stays in the mailbox).")
    if verifications:
        accepted = sum(1 for l in verifications if "ACCEPTED" in str(l.get("subject", "")))
        rejected = sum(1 for l in verifications if "REJECTED" in str(l.get("subject", "")))
        other = len(verifications) - accepted - rejected
        tail = f", {other} other" if other else ""
        lines.append(f"* Verification notices: {len(verifications)} "
                     f"({accepted} accepted, {rejected} rejected{tail}). "
                     "The verdicts themselves live on in the verification queue.")
    lines += [
        "",
        f"Expedition letters are now throttled to at most one per day, and "
        f"this sweep runs about every {sweep_every_s() / 3600.0:g} hours.",
    ]
    return "\n".join(lines)


def sweep(force: bool = False) -> Dict[str, Any]:
    """One sweep pass: archive the junk candidates, file the summary letter.

    Idempotent by nature — archived letters are never candidates again.
    ``force`` runs even when the pass is disabled by env.
    """
    if not force and not enabled():
        return {"skipped": "disabled"}
    expeditions, verifications = _classify()
    junk = expeditions + verifications
    if len(junk) < min_junk():
        return {"skipped": "too-few", "candidates": len(junk),
                "expedition": len(expeditions), "verification": len(verifications)}
    ids = [letter["id"] for letter in junk]
    result = letters.archive(ids=ids)
    letter = letters.create(
        "Jarvis", "Operator", _digest(expeditions, verifications),
        subject=f"{SWEEP_PREFIX} — {result['count']} letters archived",
        letter_type="note",
    )
    return {
        "archived": result["count"],
        "expedition": len(expeditions),
        "verification": len(verifications),
        "letter": letter["id"],
    }


def tend(desk=None) -> Dict[str, Any]:
    """End-of-beat tend pass: sweep at most once per interval. Never fatal."""
    if not enabled():
        return {"skipped": "disabled"}
    pause = getattr(desk, "pause_file", None)
    if pause is not None and pause.exists():
        return {"skipped": "paused"}
    last = _last_sweep()
    if last is not None:
        age = _age_hours(last)
        if age is not None and age * 3600.0 < sweep_every_s():
            return {"skipped": "interval",
                    "next_in_s": round(sweep_every_s() - age * 3600.0)}
    return sweep()


def status(desk=None) -> Dict[str, Any]:
    """Cheap read for the API: the schedule, the last sweep, the candidates."""
    expeditions, verifications = _classify()
    last = _last_sweep()
    return {
        "enabled": enabled(),
        "every_s": sweep_every_s(),
        "candidates": {"expedition": len(expeditions),
                       "verification": len(verifications),
                       "total": len(expeditions) + len(verifications)},
        "min_junk": min_junk(),
        "last_sweep": None if last is None else {
            "id": last.get("id"),
            "subject": last.get("subject"),
            "created_at": last.get("created_at"),
        },
    }
