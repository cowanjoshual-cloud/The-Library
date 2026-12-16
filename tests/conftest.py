import os

# Allow TheLibrary() instantiation during test collection even when
# the live process holds the instance lock.
os.environ.setdefault("LIBRARY_ALLOW_MULTI_INSTANCE", "1")
