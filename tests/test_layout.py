"""Layout smoke test: the 2026-12-23 modularization stays intact.

Guards two regression classes:
  1. internal modules live in library_runtime/ and import cleanly;
  2. __file__-relative data paths still anchor to the repo root, not the
     package directory (the classic breakage when modules move).
"""
import importlib
import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

MOVED_MODULES = [
    "library_runtime.memory", "library_runtime.memory_ledger", "library_runtime.gateway",
    "library_runtime.panels", "library_runtime.model_registry", "library_runtime.model_defaults",
    "library_runtime.session_manager", "library_runtime.router_dynamic", "library_runtime.document_rag",
    "library_runtime.lora_manager", "library_runtime.activity", "library_runtime.jobs",
    "library_runtime.hot_panels",
]


class ModuleLayoutTest(unittest.TestCase):
    def test_moved_modules_import(self):
        for name in MOVED_MODULES:
            with self.subTest(module=name):
                importlib.import_module(name)

    def test_root_entrypoints_import(self):
        for name in ("main", "librarian", "soul", "launch_library"):
            with self.subTest(module=name):
                importlib.import_module(name)
        try:
            importlib.import_module("gui")
        except ModuleNotFoundError as e:
            if e.name != "fastapi":
                raise  # only a missing optional runtime dep is acceptable

    def test_data_paths_anchor_to_repo_root(self):
        from library_runtime import activity, gateway, hot_panels
        self.assertEqual(os.path.dirname(activity.ACTIVITY_DIR), os.path.join(REPO_ROOT, "library"))
        self.assertEqual(gateway.ToolGateway._BASE_DIR, REPO_ROOT)
        self.assertEqual(os.path.realpath(hot_panels.PACKAGED_DIR), os.path.realpath(os.path.join(REPO_ROOT, "live_panels")))

    def test_no_stray_root_copies(self):
        for name in MOVED_MODULES:
            mod = name.split(".", 1)[1]
            self.assertFalse(
                os.path.exists(os.path.join(REPO_ROOT, mod + ".py")),
                f"{mod}.py reappeared at the repo root",
            )


if __name__ == "__main__":
    unittest.main()
