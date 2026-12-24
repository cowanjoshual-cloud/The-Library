"""Concierge split regression guards (2026-12-24 modularization).

Guards the concierge.py split into concierge_{prompts,local,tools,jarvis,
chat,loop}: the re-export surface other modules import, the pure gating
functions, and the shared tool loop's contract (tool rounds, WORK routing,
ungrounded-claim verification) with the model call stubbed.
"""
import sys
import unittest

REPO_ROOT = __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

SPLIT_MODULES = [
    "library_runtime.concierge",
    "library_runtime.concierge_chat",
    "library_runtime.concierge_jarvis",
    "library_runtime.concierge_local",
    "library_runtime.concierge_loop",
    "library_runtime.concierge_prompts",
    "library_runtime.concierge_tools",
]

# The names api.py / council.py / mesh.py / multi_stream.py / voice.py import.
REEXPORTS = ["respond", "submit", "chat_log", "direct_reply", "local_reply",
             "request_mode", "_librarian_system", "_local_chat"]


class ModuleSurfaceTest(unittest.TestCase):
    def test_split_modules_import(self):
        for name in SPLIT_MODULES:
            with self.subTest(module=name):
                __import__(name)

    def test_concierge_reexports_public_surface(self):
        from library_runtime import concierge
        for name in REEXPORTS:
            with self.subTest(name=name):
                self.assertTrue(hasattr(concierge, name))


class RequestModeTest(unittest.TestCase):
    def test_slash_commands_and_handoff(self):
        from library_runtime.concierge import request_mode
        self.assertEqual(request_mode("/work fix the bug", False), (True, "fix the bug", False))
        self.assertEqual(request_mode("/chat just talk", False), (False, "just talk", True))
        self.assertEqual(
            request_mode("can you ask the librarian to research X", False),
            (True, "research X", False))
        self.assertEqual(request_mode("hello there", False), (False, "hello there", False))
        # A bare "chat" is prose, not the /chat command.
        self.assertEqual(request_mode("chat just talk", False), (False, "chat just talk", False))


class JarvisGatingTest(unittest.TestCase):
    def test_write_allowed_scope(self):
        from library_runtime.concierge_jarvis import _jarvis_write_allowed
        from library_runtime.concierge_tools import _library_root
        root = _library_root()
        self.assertFalse(_jarvis_write_allowed(root + "/library/entries/x.json"))
        self.assertFalse(_jarvis_write_allowed(root + "/library_runtime/api.py"))
        self.assertTrue(_jarvis_write_allowed(root + "/notes/mine.md"))
        self.assertTrue(_jarvis_write_allowed("/home/josh/other/project.py"))

    def test_shell_write_guard(self):
        from library_runtime.concierge_jarvis import _jarvis_shell_write_blocked
        self.assertNotEqual(_jarvis_shell_write_blocked("echo hi > library/entries/x.json"), "")
        self.assertEqual(_jarvis_shell_write_blocked("echo hi > /tmp/out.json"), "")
        self.assertEqual(_jarvis_shell_write_blocked("grep -r foo library/"), "")


class ToolLoopTest(unittest.TestCase):
    """run_chat_tool_loop with the model call stubbed — no desk, no network."""

    def _run(self, scripted, **kwargs):
        """scripted: list of (text, calls) the stub returns in order."""
        import library_runtime.concierge_loop as loop
        calls_out = iter(scripted)
        original = loop._local_chat

        def fake_local_chat(desk, system, messages, tools=None, num_predict=1200):
            return next(calls_out)

        loop._local_chat = fake_local_chat
        try:
            tools_run, collected = [], []
            answer, tools_run, collected, route = loop.run_chat_tool_loop(
                desk=None, system="sys", messages=[{"role": "user", "content": "hi"}],
                schemas=[{"type": "function", "function": {"name": "t1"}}],
                execute_tool=lambda name, args: collected.append(name) or f"obs:{name}",
                **kwargs)
            return answer, tools_run, collected, route
        finally:
            loop._local_chat = original

    def test_tool_round_then_answer(self):
        answer, tools_run, collected, route = self._run([
            ("", [{"name": "t1", "args": {"q": "x"}, "id": "c1"}]),
            ("all done", []),
        ])
        self.assertEqual(answer, "all done")
        self.assertEqual(tools_run, ["t1"])
        self.assertIsNone(route)

    def test_work_line_routes(self):
        _answer, _tools, _collected, route = self._run([
            ("WORK: build the shelf report", []),
        ])
        self.assertEqual(route, "build the shelf report")

    def test_ungrounded_claim_gets_verification_pass(self):
        # suspicious() fires on the first tool-less answer; the verification
        # pass returns different text, which must replace the claim.
        answer, tools_run, _collected, _route = self._run([
            ("nothing found anywhere", []),
            ("verified: the folder exists", []),
        ], suspicious=lambda a: "nothing found" in a, verify_prompt="verify")
        self.assertEqual(answer, "verified: the folder exists")
        self.assertEqual(tools_run, [])


if __name__ == "__main__":
    unittest.main()
