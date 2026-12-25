"""Multi-stream guardrails regression tests (2026-12-24 post-mortem of the
'Greetings :))' session).

That run turned one 'hi' into ten drifting investigation streams over 13
minutes, answered greetings with keyword-search dumps of $HOME, hit a 403 on
terminal_execute, and reported writing artifact files that never existed.
Each guard added in response gets a test here.
"""
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = __import__("os").path.dirname(
    __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from library_runtime.multi_stream import (
    MultiStreamEngine,
    _artifact_check,
    _similar_objective,
)
from library_runtime.concierge_tools import _grounded_fallback, _is_smalltalk


class SmalltalkGuard(unittest.TestCase):
    def test_greetings_are_smalltalk(self):
        for t in ("hi", "hello", "hey", "Greetings :))", "hello there", "thanks"):
            self.assertTrue(_is_smalltalk(t), t)

    def test_task_queries_are_not_smalltalk(self):
        for t in ("summarize the ant-e worklist",
                  "what is the model catalog status?",
                  "check whether the library service is healthy"):
            self.assertFalse(_is_smalltalk(t), t)

    def test_hi_spawns_no_streams_and_answers_politely(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = MultiStreamEngine(tmp)
            out = engine.run_session(object(), "hi", persona="librarian")
        self.assertEqual(out["session"]["streams"], [])
        self.assertIn("assist", out["final_answer"].lower())
        self.assertEqual(out["session"]["status"], "completed")

    def test_grounded_fallback_never_dumps_stacks_for_smalltalk(self):
        reply = _grounded_fallback(object(), "hi")
        self.assertNotIn("stacks", reply)
        self.assertIn("assist", reply.lower())

    def test_grounded_fallback_skips_stream_directives(self):
        reply = _grounded_fallback(object(), "[Stream: greet-and-assess] Acknowledge the greeting")
        self.assertNotIn("stacks", reply)


class ObjectiveDedup(unittest.TestCase):
    SEEN = {
        "probe each of the 12 cataloged model IDs for capability tags "
        "(context length, modalities, tool-use support), assign specialist roles",
    }

    def test_reworded_same_task_is_duplicate(self):
        dup = ("Probe each of the 12 catalog models with standardized test "
               "prompts to assign capability tags (reasoning, code, vision)")
        self.assertTrue(_similar_objective(dup, self.SEEN))

    def test_unrelated_objective_passes(self):
        self.assertFalse(_similar_objective("write a morning letter for the operator", self.SEEN))


class ArtifactCheck(unittest.TestCase):
    def test_missing_claimed_files_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "library").mkdir()
            (root / "library" / "present.json").write_text("{}")
            summary = ("Schema designed and seeded at library/memory_schema.json; "
                       "present file library/present.json also written.")
            missing = _artifact_check(summary, root)
        self.assertIn("library/memory_schema.json", missing)
        self.assertNotIn("library/present.json", missing)

    def test_clean_summary_has_no_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_artifact_check("No files were written.", Path(tmp)), [])


class GatewayPermissions(unittest.TestCase):
    def test_library_core_may_run_terminal(self):
        from library_runtime.gateway import ToolGateway
        gw = ToolGateway()
        perms = gw.permissions_for("library_core")
        self.assertIn("terminal_execute", perms)
        self.assertIn("process_list", perms)


class DeploymentUnit(unittest.TestCase):
    def test_repo_unit_matches_repo_paths_and_terminal_optin(self):
        unit = Path(REPO_ROOT, "deploy", "the-library.service").read_text()
        self.assertNotIn("library_project", unit)
        self.assertIn("LIBRARY_ALLOW_TERMINAL_EXECUTION=1", unit)
        self.assertIn("%h/The-Library/launch_library.py", unit)


if __name__ == "__main__":
    unittest.main()
