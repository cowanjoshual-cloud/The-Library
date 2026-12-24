"""Smoke suite for The Library (stdlib unittest; pytest was dropped on purpose).

Run:  python3 -m unittest discover -s tests -v
These three modules are the CI smoke check promised in
.github/workflows/verification.yml: redaction, module layout after the
2026-12-23 modularization, and the job-store lifecycle.
"""
