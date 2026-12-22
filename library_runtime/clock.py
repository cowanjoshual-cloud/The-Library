"""Grounded clock — the brain never guesses the time.

Operator (2026-12-14): Hermes agents get the time wrong often, and the
Librarian must not. The host clock is authoritative (America/Chicago,
NTP-synced); models have no sense of it and will confabulate one from
training priors. The rule: every prompt lane that reaches a model gets
``now_line()`` built from the system clock at call time, and the line
itself carries the behavioral rule — never guess or estimate the
current time; run ``date`` when precision matters.

Lanes wired (2026-12-14):
- ``context.Notebook.enter``      — Librarian/director job prompts
- ``google_live.system_instruction`` — Jarvis concierge chat lane
- ``letters.morning_compose``     — the morning letter prompt
"""
from __future__ import annotations

import datetime


def now_line() -> str:
    """One grounded-clock sentence for prompt injection.

    Built fresh at every call — lanes call it while assembling a prompt,
    so the line always carries the current minute, never a cached one.
    """
    now = datetime.datetime.now().astimezone()
    offset = now.utcoffset()
    if offset is None:
        offset = datetime.timedelta(0)
    total_min = int(offset.total_seconds() // 60)
    sign = "+" if total_min >= 0 else "-"
    total_min = abs(total_min)
    off_s = f"UTC{sign}{total_min // 60:02d}:{total_min % 60:02d}"
    tz = now.tzname() or "local"
    return (
        f"Current local time: {now.strftime('%A, %B %d, %Y')} at "
        f"{now.strftime('%I:%M %p')} {tz} ({off_s}). "
        "This line is the host clock and is authoritative — never guess or "
        "estimate the current time; when you need better than minute "
        "precision, run `date` in the terminal."
    )


def date_time_str() -> str:
    """Compact grounded stamp for prompts that already say 'date: ...'."""
    return datetime.datetime.now().astimezone().strftime(
        "%A, %B %d, %Y, %I:%M %p %Z")


def long_date(dt: datetime.datetime) -> str:
    """'December 5, 2026' — %-d is POSIX-only (Windows strftime raises
    ValueError), so build the no-leading-zero day by hand."""
    return f"{dt.strftime('%B')} {dt.day}, {dt.year}"