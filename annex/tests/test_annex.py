"""Unit tests for the Library Annex client (no network needed).

Run:  python3 -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import annex  # noqa: E402


def fake_cfg(home: Path) -> dict:
    return {
        "device_id": "dev-home-123",
        "device_name": "Home",
        "main_url": "http://127.0.0.1:8765",
        "token": "",
    }


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_entries_are_stamped_with_box_identity(self):
        cfg = fake_cfg(self.tmp)
        e = annex.append_journal(
            {"role": "user", "text": "hi", "synced": True}, cfg, home=self.tmp)
        self.assertEqual(e["device_id"], "dev-home-123")
        self.assertEqual(e["device_name"], "Home")
        self.assertEqual(e["via"], "library-annex")
        self.assertIn("ts", e)
        self.assertIn("entry_id", e)

    def test_recent_from_box_filters_other_devices(self):
        cfg = fake_cfg(self.tmp)
        annex.append_journal({"role": "user", "text": "mine", "synced": True},
                             cfg, home=self.tmp)
        other = {**cfg, "device_id": "dev-gh-9", "device_name": "GreenHouse"}
        annex.append_journal({"role": "user", "text": "not mine", "synced": True},
                             other, home=self.tmp)
        mine = annex.recent_from_box(cfg, home=self.tmp)
        self.assertEqual([e["text"] for e in mine], ["mine"])

    def test_queued_and_mark_synced(self):
        cfg = fake_cfg(self.tmp)
        e = annex.append_journal({"role": "note", "text": "n1", "synced": False},
                                 cfg, home=self.tmp)
        self.assertEqual(len(annex.queued_entries(cfg, home=self.tmp)), 1)
        annex.mark_synced({e["entry_id"]}, home=self.tmp)
        self.assertEqual(annex.queued_entries(cfg, home=self.tmp), [])
        self.assertTrue(annex.read_journal(self.tmp)[0]["synced"])

    def test_quickload_pack_contents(self):
        cfg = fake_cfg(self.tmp)
        annex.append_journal({"role": "user", "text": "hello annex", "synced": False},
                             cfg, home=self.tmp)
        pack = annex.build_quickload(cfg, {"status": "ok", "panels": 23,
                                           "entries": 337}, home=self.tmp)
        self.assertEqual(pack["device_name"], "Home")
        self.assertEqual(pack["queued_count"], 1)
        self.assertEqual(pack["main_health"]["panels"], 23)
        self.assertEqual(pack["recent_from_this_box"][0]["text"], "hello annex")
        on_disk = json.loads((self.tmp / "quickload.json").read_text())
        self.assertEqual(on_disk["device_id"], "dev-home-123")


SSE_SAMPLE = (
    'event: status\ndata: {"stage": "opened"}\n\n'
    'event: result\ndata: {"final_answer": "Hello from the Librarian", '
    '"panel_trace": []}\n\n'
)


class TransportTests(unittest.TestCase):
    def test_parse_sse_result(self):
        res = annex.parse_sse_result(SSE_SAMPLE)
        self.assertEqual(res["final_answer"], "Hello from the Librarian")
        self.assertEqual(annex.extract_answer(res), "Hello from the Librarian")

    def test_extract_answer_fallbacks(self):
        self.assertEqual(annex.extract_answer("plain"), "plain")
        self.assertEqual(annex.extract_answer({"answer": "A"}), "A")
        self.assertIn("boom", annex.extract_answer({"error": "boom"}))
        self.assertIn("no result", annex.extract_answer(None))

    def test_chat_once_sends_annex_metadata_and_headers(self):
        cfg = {**fake_cfg(Path(".")), "token": "sekrit"}
        seen = {}

        def fake_transport(method, url, headers, body, timeout):
            seen.update(method=method, url=url, headers=headers,
                        body=json.loads(body.decode()))
            return 200, SSE_SAMPLE

        answer, _ = annex.chat_once(cfg, "hello", transport=fake_transport)
        self.assertEqual(answer, "Hello from the Librarian")
        self.assertEqual(seen["method"], "POST")
        self.assertTrue(seen["url"].endswith("/api/chat"))
        self.assertEqual(seen["body"]["input"], "hello")
        self.assertEqual(seen["body"]["annex"]["device_name"], "Home")
        self.assertEqual(seen["headers"]["X-Library-Annex-Device"], "dev-home-123")
        self.assertEqual(seen["headers"]["Authorization"], "Bearer sekrit")

    def test_health_parses_main_response(self):
        cfg = fake_cfg(Path("."))

        def fake_transport(method, url, headers, body, timeout):
            return 200, '{"status": "ok", "panels": 23, "entries": 337}'

        h = annex.health(cfg, transport=fake_transport)
        self.assertEqual(h["panels"], 23)


if __name__ == "__main__":
    unittest.main()
