"""Job-store lifecycle smoke test on a temp file (no live data touched)."""
import os
import tempfile
import unittest

from library_runtime.jobs import (
    DONE, FAILED, OPEN_STATUSES, QUEUED, WORKING, JobStore,
)


class JobStoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = JobStore(os.path.join(self._tmp.name, "jobs.json"))

    def tearDown(self):
        self._tmp.cleanup()

    def test_full_lifecycle(self):
        job = self.store.create("research", "josh", {"task": "summarize folios"})
        self.assertEqual(job["status"], QUEUED)
        self.store.dispatch(job["id"])
        self.store.mark_working(job["id"])
        done = self.store.complete(job["id"], {"summary": "ok"})
        self.assertEqual(done["status"], DONE)
        self.assertEqual(done["result"]["summary"], "ok")
        self.assertEqual(done["attempts"], 1)

    def test_fail_and_open_statuses(self):
        job = self.store.create("coding", "josh", {"task": "fix bug"})
        failed = self.store.fail(job["id"], "boom")
        self.assertEqual(failed["status"], FAILED)
        self.assertEqual(self.store.list(status=WORKING), [])
        for status in OPEN_STATUSES:
            self.assertIn(status, (QUEUED, "dispatched", WORKING))

    def test_terminal_state_is_final(self):
        job = self.store.create("research", "josh", {})
        self.store.complete(job["id"], "done deal")
        with self.assertRaises(ValueError):
            self.store.mark_working(job["id"])  # DONE -> WORKING is not allowed

    def test_state_survives_reload(self):
        job = self.store.create("research", "josh", {"task": "x"})
        reloaded = JobStore(os.path.join(self._tmp.name, "jobs.json"))
        self.assertIsNotNone(reloaded.get(job["id"]))
        self.assertEqual(reloaded.get(job["id"])["status"], QUEUED)


if __name__ == "__main__":
    unittest.main()
