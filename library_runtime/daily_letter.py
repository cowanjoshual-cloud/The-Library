"""A6 — The daily letter.

The Librarian writes Operator one letter a day: a day-book digest of what
happened, what is open, and what it noticed — grounded only in real
signals, filed to the mailbox, and delivered at dawn.

Composition (``compose``):

* the facts are gathered first — today's heartbeat beats (count, state
  distribution, transitions), the continuity file (open loops, promises,
  recent notes), the mailbox summary, the verification queue, recent
  completed work, and the day-book's own summary line;
* the Librarian then writes the letter through the brain chain under the
  same discipline as the morning letter: ONLY the supplied facts, an
  explicit no-invention rule, plain and short;
* if the brain chain fails or returns nothing, a deterministic digest
  body is filed instead — the daily letter always goes out. The letter
  is stamped ``composed_by: brain | digest``.

Scheduling (``tend``, called by the heartbeat every beat):

* composition — on the first beat at or after ``LIBRARY_DAILY_LETTER_HOUR``
  (default 22, local) when no daily letter is already pending for the
  coming dawn. One per day, never twice;
* delivery — every beat runs the dawn delivery (``letters.morning_deliver``
  generalized to ``daily`` letters too), so a letter composed the night
  before arrives at dawn and a restarted library self-heals a missed
  delivery. ``LIBRARY_DAILY_LETTER=0`` disables the whole tend pass.

The API: ``GET /api/daily-letter`` (status), ``POST /api/daily-letter``
(``{"force": true}`` composes now, bypassing the hour and the one-per-day
rule — the operator's hand on the scale).
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import letters

LETTER_TYPE = "daily"


# --------------------------------------------------------------------- helpers

def _now() -> dt.datetime:
    return dt.datetime.now()


def _today() -> str:
    return _now().strftime("%Y-%m-%d")


def _root() -> Path:
    home = os.environ.get("LIBRARY_HOME")
    return Path(home) if home else Path(__file__).resolve().parent.parent


def _env_int(name: str, default: int) -> int:
    from . import settings
    return settings.env_int(name, default)


def _excerpt(text: str, limit: int = 200) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def compose_hour() -> int:
    """Local hour from which the daily letter may be composed (default 22)."""
    return max(0, min(23, _env_int("LIBRARY_DAILY_LETTER_HOUR", 22)))


def enabled() -> bool:
    return os.environ.get("LIBRARY_DAILY_LETTER", "1") != "0"


def next_dawn() -> dt.datetime:
    now = _now()
    dawn = now.replace(hour=5, minute=0, second=0, microsecond=0)
    if now >= dawn:
        dawn += dt.timedelta(days=1)
    return dawn


# ---------------------------------------------------------------------- digest

def beat_stats(beat_path: Optional[Path] = None, day: Optional[str] = None) -> Dict[str, Any]:
    """Today's pulse from heartbeat.jsonl: beats, state distribution, turns."""
    day = day or _today()
    path = Path(beat_path) if beat_path else _root() / "library" / "heartbeat.jsonl"
    out: Dict[str, Any] = {"day": day, "beats": 0, "states": {}, "transitions": []}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for ln in lines[-2000:]:
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if not str(rec.get("ts", "")).startswith(day):
            continue
        out["beats"] += 1
        state = str(rec.get("state") or "?")
        out["states"][state] = out["states"].get(state, 0) + 1
        if rec.get("transition"):
            out["transitions"].append(f"{rec.get('prev_state')}→{state}")
    return out


def daybook_line(day: Optional[str] = None) -> str:
    """The day-book's own summary line for *day*, if the shelves are compiled."""
    day = day or _today()
    path = _root() / "library" / "shelves" / "days" / f"{day}.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        stripped = line.lstrip("# ").lstrip("- ").strip()
        if stripped.startswith("Records on this day"):
            return _excerpt(stripped, 240)
    for line in text.splitlines():
        if line.strip():
            return _excerpt(line.lstrip("# ").strip(), 240)
    return ""


def continuity_brief(desk) -> Dict[str, Any]:
    """Open loops, promises and recent notes from the continuity file."""
    hb = getattr(desk, "heartbeat", None)
    cont = getattr(hb, "continuity", None)
    if cont is None:
        return {}
    try:
        return cont.summary()
    except Exception:
        return {}


def recent_work(limit: int = 3) -> List[str]:
    """Recent completed jobs — task excerpt + result excerpt."""
    out: List[str] = []
    try:
        jobs = json.loads((_root() / "library" / "jobs.json")
                          .read_text(encoding="utf-8")).get("jobs", {})
        done = [j for j in jobs.values() if j.get("status") == "done"]
        done.sort(key=lambda j: str(j.get("created_at", "")), reverse=True)
        for job in done[:limit]:
            text = _excerpt((job.get("payload") or {}).get("text", ""), 120)
            result = _excerpt((job.get("result") or {}).get("final_answer", ""), 160)
            out.append(f"{text} → {result}" if result else text)
    except Exception:
        pass
    return out


def digest(desk) -> Dict[str, Any]:
    """Everything the daily letter may truthfully say, gathered in one place."""
    hb = getattr(desk, "heartbeat", None)
    beat_path = getattr(hb, "beat_path", None)
    cont = continuity_brief(desk)
    d: Dict[str, Any] = {
        "day": _today(),
        "pulse": beat_stats(beat_path),
        "state": cont.get("state"),
        "was_doing": cont.get("was_doing"),
        "open_loops": [str(x.get("text") or "") for x in (cont.get("open_loops") or [])],
        "promises": [str(x.get("text") or "") for x in (cont.get("promises") or [])],
        "notes": [str(x.get("text") or "") for x in (cont.get("recent_notes") or [])][-3:],
        "mailbox": {},
        "verifications": {},
        "work": recent_work(),
        "daybook": daybook_line(),
    }
    try:
        ls = letters.summary()
        d["mailbox"] = {k: ls.get(k) for k in ("unread", "total", "archive_depth")}
    except Exception:
        pass
    vq = getattr(desk, "verification", None)
    if vq is not None:
        try:
            vs = vq.summary()
            d["verifications"] = {k: vs.get(k) for k in ("pending", "accepted", "rejected")}
            d["verdicts"] = [
                f"{r.get('verdict', '?').upper()} — {_excerpt(r.get('task', ''), 80)}"
                for r in (vs.get("items") or [])[:5] if r.get("verdict")]
        except Exception:
            pass
    return d


def facts_block(d: Dict[str, Any]) -> str:
    """The digest rendered as supplied facts for the prompt (or the fallback)."""
    lines: List[str] = []
    p = d.get("pulse") or {}
    if p.get("beats"):
        states = " · ".join(f"{k} {v}" for k, v in sorted((p.get("states") or {}).items()))
        turns = f" · pulse turned {', '.join(p['transitions'][-4:])}" if p.get("transitions") else ""
        lines.append(f"Pulse: {p['beats']} heartbeat beat(s) on {d.get('day')} — {states}{turns}.")
    else:
        lines.append(f"Pulse: no heartbeat beats recorded on {d.get('day')} yet.")
    if d.get("daybook"):
        lines.append(f"Day-book: {d['daybook']}")
    if d.get("open_loops"):
        lines.append("Open loops: " + "; ".join(d["open_loops"][:6]) + ".")
    if d.get("promises"):
        lines.append("Letters to Operator awaiting a reply: " + "; ".join(d["promises"][:6]) + ".")
    mb = d.get("mailbox") or {}
    if mb:
        lines.append(f"Mailbox: {mb.get('total', 0)} letters, {mb.get('unread', 0)} unread, "
                     f"archive depth {mb.get('archive_depth', 0)}.")
    v = d.get("verifications") or {}
    if v:
        lines.append(f"Verifications: {v.get('pending', 0)} pending, "
                     f"{v.get('accepted', 0)} accepted, {v.get('rejected', 0)} rejected.")
    for verdict in (d.get("verdicts") or [])[:3]:
        lines.append(f"Verdict: {verdict}")
    for w in (d.get("work") or [])[:3]:
        lines.append(f"Completed work: {w}")
    if d.get("notes"):
        lines.append("The Librarian's own recent notes: " + " / ".join(d["notes"][-2:]) + ".")
    if d.get("was_doing"):
        lines.append(f"At the last beat the desk was: {_excerpt(d['was_doing'], 120)}")
    return "\n".join(lines)


def fallback_body(d: Dict[str, Any]) -> str:
    """Deterministic digest body — used when the brain chain cannot write."""
    dawn = next_dawn()
    from .clock import long_date
    parts = [
        f"Dear Operator,\n\nA letter for the dawn of {long_date(dawn)}, "
        f"written from what the library actually recorded on {d.get('day')}.\n",
        facts_block(d),
        "\nThat is the whole of it — the day-book, the pulse, and the open "
        "loops, nothing invented. The full pages are on the shelves if you "
        "want to read further.\n\n— the Librarian",
    ]
    return "\n".join(parts)


# --------------------------------------------------------------------- compose

def _has_no_activity() -> bool:
    """True when the Library has recorded nothing real yet (fresh install):
    no folio entries, no finished jobs, and no letters on disk."""
    try:
        entries = _root() / "library" / "entries"
        if entries.is_dir() and (any(entries.glob("*.md")) or any(entries.glob("*.json"))):
            return False
    except Exception:
        pass
    try:
        jobs = json.loads((_root() / "library" / "jobs.json")
                          .read_text(encoding="utf-8")).get("jobs", {})
        if any(j.get("status") == "done" for j in jobs.values()):
            return False
    except Exception:
        pass
    try:
        if letters.all_letters():
            return False
    except Exception:
        pass
    return True


def _pending_for(dawn: dt.datetime) -> Optional[Dict[str, Any]]:
    """A daily letter already filed for this dawn (delivered or not)."""
    try:
        for letter in letters.all_letters():
            if letter.get("letter_type") != LETTER_TYPE:
                continue
            try:
                when = dt.datetime.fromisoformat(str(letter.get("deliver_at") or ""))
            except (ValueError, TypeError):
                continue
            if when.date() == dawn.date():
                return letter
    except Exception:
        pass
    return None


def compose(desk, lib=None, force: bool = False) -> Dict[str, Any]:
    """Write today's daily letter and file it to the mailbox.

    One per dawn unless ``force``. The brain writes it when it can; the
    deterministic digest is the floor, so a letter always goes out.
    """
    if lib is None:
        lib = getattr(desk, "lib", None)
    dawn = next_dawn()
    if not force:
        existing = _pending_for(dawn)
        if existing:
            return {"skipped": "already-filed", "letter": {
                "id": existing.get("id"), "deliver_at": existing.get("deliver_at"),
                "dawn_delivered": existing.get("dawn_delivered")}}
        quiet = _has_no_activity()
        if quiet:
            # A fresh install has nothing real to say: no folios, no finished
            # jobs, no letters. Composing then files an empty digest letter
            # seconds after first boot — odd for a first-time visitor. Wait
            # until the Library has actually recorded something.
            return {"skipped": "no-activity"}
    d = digest(desk)
    body, composed_by = None, "digest"
    if lib is not None:
        prompt = (
            "You are the Librarian of The Library, and you write the daily "
            "letter that arrives for Operator at dawn. The date the letter covers "
            "(host clock, authoritative): " + d["day"]
            + ". The letter arrives at the dawn of "
            + dawn.strftime("%B %d, %Y").replace(" 0", " ") + ".\n\n"
            "Real facts you may use (everything else is not known to be true):\n"
            + facts_block(d) + "\n\n"
            "Rules: Write only from the facts above. Do not invent people, "
            "places, events, objects, conversations, or sensory scenes, and do "
            "not describe a physical library (windows, shelves, fires, rooms) "
            "as if it were happening. If the facts are thin, say so plainly and "
            "keep it short — that is a good letter. Plain text, a few "
            "paragraphs at most, signed as the Librarian.\n\n"
            "Write the daily letter now."
        )
        try:
            from .models import ask_brain, assigned
            out = ask_brain(lib, assigned("librarian"), prompt, limit=1100, structured=False)
            body = str(out).strip()
            if body:
                composed_by = "brain"
        except Exception:
            body = None
    if not body:
        body = fallback_body(d)
        composed_by = "digest"
    letter = letters.create(
        sender="Librarian",
        to="Operator",
        body=body,
        subject="Daily letter — " + dawn.strftime("%B %d, %Y").replace(" 0", " "),
        thread_id=letters.new_thread_id(),
        letter_type=LETTER_TYPE,
        deliver_at=dawn.isoformat(),
        status="unread",
    )
    letter["metadata"] = {"composed_by": composed_by,
                          "covers": d["day"], "facts": facts_block(d)[:2000]}
    letters.save(letter)
    return {"letter": letter, "deliver_at": letter["deliver_at"],
            "composed_by": composed_by}


# ------------------------------------------------------------------- tend/deliver

def deliver_due(mesh=None) -> Dict[str, Any]:
    """Dawn delivery for daily AND morning letters (idempotent, one per dawn)."""
    return letters.morning_deliver(mesh=mesh)


def tend(desk, mesh=None) -> Dict[str, Any]:
    """End-of-beat tend pass: deliver what is due, compose what is missing.

    Never fatal — the pulse must not die over a letter.
    """
    if not enabled():
        return {"skipped": "disabled"}
    out: Dict[str, Any] = {}
    try:
        out["delivered"] = deliver_due(mesh=mesh)
    except Exception as exc:
        out["delivered"] = {"error": str(exc)[:200]}
    try:
        if _now().hour >= compose_hour():
            out["composed"] = compose(desk)
    except Exception as exc:
        out["composed"] = {"error": str(exc)[:200]}
    return out


# ----------------------------------------------------------------------- status

def status(desk) -> Dict[str, Any]:
    """Cheap read for the API: the latest daily letter + the schedule."""
    dawn = next_dawn()
    last = None
    try:
        for letter in letters.all_letters():
            if letter.get("letter_type") == LETTER_TYPE:
                last = {
                    "id": letter.get("id"),
                    "subject": letter.get("subject"),
                    "deliver_at": letter.get("deliver_at"),
                    "dawn_delivered": letter.get("dawn_delivered"),
                    "composed_by": (letter.get("metadata") or {}).get("composed_by"),
                    "created_at": letter.get("created_at"),
                }
                break
    except Exception:
        pass
    pending = _pending_for(dawn)
    return {
        "enabled": enabled(),
        "compose_hour": compose_hour(),
        "next_dawn": dawn.isoformat(),
        "last": last,
        "pending_for_dawn": bool(pending and not pending.get("dawn_delivered")),
    }