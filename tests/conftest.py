import os

# Allow TheLibrary() instantiation during test collection even when
# the live process holds the instance lock.
os.environ.setdefault("LIBRARY_ALLOW_MULTI_INSTANCE", "1")

# X4 hysteresis: the heartbeat needs `confirm_beats` consecutive beats before
# declaring a state change (production default 3). The mechanics tests (daily
# letter, consolidation, verification, continuity) assume a single differing
# beat transitions, so the suite runs with confirm_beats=1; the dedicated
# hysteresis test in test_heartbeat.py enables it explicitly.
os.environ.setdefault("LIBRARY_HEARTBEAT_CONFIRM_BEATS", "1")
