"""API package split regression guard (2026-12-24 modularization).

library_runtime/api.py became the library_runtime/api/ package: create()
kept in __init__.py (desk, lifetime, middleware, static mounts) with the
routes moved into six group modules. The public surface gui.py imports is
`create`; this guard checks the package imports and that every route group
still registers its endpoints on a stubbed app.
"""
import sys
import unittest

REPO_ROOT = __import__("os").path.dirname(
    __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

API_MODULES = [
    "library_runtime.api",
    "library_runtime.api.chat",
    "library_runtime.api.google_routes",
    "library_runtime.api.letters_routes",
    "library_runtime.api.memory_routes",
    "library_runtime.api.setup_routes",
    "library_runtime.api.system_routes",
]

# Routes every group must keep registering (method, path).
EXPECTED_ROUTES = [
    ("POST", "/api/concierge"),
    ("GET", "/api/concierge/chat"),
    ("POST", "/api/concierge/chat"),
    ("GET", "/api/concierge/status"),
    ("POST", "/api/setup/complete"),
    ("GET", "/api/google/config"),
    ("GET", "/api/google/gmail/messages"),
    ("POST", "/api/google/gmail/send"),
    ("GET", "/api/change-requests"),
    ("POST", "/api/council/message"),
    ("GET", "/api/heartbeat"),
    ("GET", "/api/presence"),
    ("GET", "/api/continuity"),
    ("POST", "/api/continuity/note"),
    ("GET", "/api/daily-letter"),
    ("GET", "/api/mailbox-tidy"),
    ("GET", "/api/routes"),
    ("GET", "/api/consolidation"),
    ("GET", "/api/memory/tiers"),
    ("POST", "/api/memory/adventure"),
    ("POST", "/api/memory/multistream"),
    ("GET", "/api/network/info"),
    ("GET", "/api/verification"),
    ("POST", "/api/verification/submit"),
    ("GET", "/api/gpu/broker"),
    ("GET", "/api/letters"),
    ("POST", "/api/letters/send"),
    ("GET", "/api/journal/atlas"),
]


class FakeDesk:
    def __init__(self, lib=None):
        self.lib = lib

    class broker:
        @staticmethod
        def brief():
            return {}

        @staticmethod
        def status():
            return {}

    class heartbeat:
        @staticmethod
        def status():
            return {}

        @staticmethod
        def recent(limit=20):
            return []

    class verification:
        @staticmethod
        def summary():
            return {}

    class mesh:
        pass

    def jobs(self):
        return []


class StubLib:
    base_dir = "/tmp"

    class gateway:
        open_access = False

    class catalog:
        @staticmethod
        def snapshot():
            return {}

    class memory:
        pass


class ApiPackageTest(unittest.TestCase):
    def test_modules_import(self):
        for name in API_MODULES:
            with self.subTest(module=name):
                __import__(name)

    def test_create_exposed(self):
        from library_runtime import api
        self.assertTrue(callable(api.create))

    def test_route_groups_register_endpoints(self):
        from library_runtime import api
        real_desk = api.Desk
        api.Desk = FakeDesk
        try:
            app = api.create(StubLib())
        finally:
            api.Desk = real_desk
        routes = set()
        for r in app.routes:
            methods = getattr(r, "methods", None)
            if not methods:
                continue
            for m in methods:
                if m != "HEAD":
                    routes.add((m, getattr(r, "path", "")))
        for want in EXPECTED_ROUTES:
            with self.subTest(route=want):
                self.assertIn(want, routes)


if __name__ == "__main__":
    unittest.main()
