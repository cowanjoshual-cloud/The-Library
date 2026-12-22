"""Grounded clock — the brain never guesses the time.

Operator (2026-12-14): Hermes agents get the time wrong often, and the
Librarian must not. ``now_line()``/``date_time_str()`` are built from the
host clock at call time, and every prompt lane that reaches a model
(Notebook.enter, the Jarvis concierge instruction, the morning letter)
carries the line.
"""
import datetime
import re

from library_runtime import clock
from library_runtime import google_live


def test_now_line_shape():
    line = clock.now_line()
    now = datetime.datetime.now().astimezone()
    assert line.startswith("Current local time: ")
    assert now.strftime("%B %d, %Y") in line            # grounded date
    assert now.strftime("%I") in line                   # same hour, host clock
    assert "authoritative" in line
    assert "never guess" in line
    assert re.search(r"UTC[+-]\d{2}:\d{2}", line)       # explicit offset


def test_date_time_str_shape():
    s = clock.date_time_str()
    now = datetime.datetime.now().astimezone()
    assert now.strftime("%A, %B %d, %Y") in s
    assert now.strftime("%I") in s


def test_google_live_instruction_carries_clock():
    instr = google_live.system_instruction()
    assert "## Clock" in instr
    assert "Current local time:" in instr
    # the clock section sits before the soul section when a soul is present
    if "## The Librarian" in instr:
        assert instr.index("## Clock") < instr.index("## The Librarian")