"""Wire and dispatch tests use a fake Camofox server, never a running browser."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

import activity
import hot_panels
import model_defaults
from gateway import ToolGateway
from library_parts.panel_camofox import CamofoxReaderPanel, MAX_EVIDENCE, MAX_RESPONSE
from library_runtime import director, specialists
from library_runtime.queue import Desk
from librarian import TheLibrarian
from main import TheLibrary
from model_registry import ModelRegistry
from panels import PanelRegistry


SOURCE = "https://example.test/article"


@pytest.fixture
def stub(monkeypatch, tmp_path):
    state = SimpleNamespace(calls=[], tab={"tabId": "tab_1", "url": SOURCE, "httpStatus": 200},
                            snapshot={"url": SOURCE, "snapshot": "Visible article"},
                            get_status=200, cleanup_status=200, create_status=200)

    class Handler(BaseHTTPRequestHandler):
        def handle_call(self):
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length)) if length else None
            state.calls.append((self.command, self.path, data, self.headers.get("Authorization")))
            if self.command == "POST":
                status, result = state.create_status, state.tab
            elif self.command == "GET":
                status, result = state.get_status, state.snapshot
            else:
                status, result = state.cleanup_status, {"ok": True}
            raw = json.dumps(result).encode()
            self.send_response(status)
            if status == 307:
                self.send_header("Location", "http://127.0.0.1:1/must-not-follow")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_POST = do_GET = do_DELETE = handle_call

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("LIBRARY_CAMOFOX_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("LIBRARY_CAMOFOX_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("LIBRARY_CAMOFOX_ACCESS_KEY", "test-service-key")
    monkeypatch.setattr(ModelRegistry, "load_models", lambda self: None)
    monkeypatch.setitem(model_defaults._cache, "default_model", "stub-local-model")
    monkeypatch.delenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    monkeypatch.delenv("LIBRARY_PROVIDER_FILE", raising=False)
    monkeypatch.delenv("LIBRARY_OPEN_ACCESS", raising=False)
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("no_proxy", "")
    monkeypatch.setattr(activity, "ACTIVITY_DIR", str(tmp_path / "activity"))
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_wire_contract_session_lifetime_and_bounded_snapshot(stub):
    stub.snapshot["snapshot"] = "A" * (MAX_EVIDENCE + 8)
    panel = CamofoxReaderPanel.configured()
    answer = panel.execute({"url": SOURCE})
    assert answer["status"] == "success"
    assert answer["data"] == {"url": SOURCE, "content": "A" * MAX_EVIDENCE,
                              "trust": "untrusted_web_content", "truncated": True}
    post, get, delete = stub.calls
    owner = post[2]["userId"]
    assert owner.startswith("library-read-") and len(owner) == 45
    assert post[:3] == ("POST", "/tabs", {"userId": owner, "sessionKey": owner, "url": SOURCE})
    assert get[:2] == ("GET", "/tabs/tab_1/snapshot?userId=" + owner)
    assert delete[:2] == ("DELETE", "/sessions/" + owner)
    assert all(call[3] == "Bearer test-service-key" for call in stub.calls)
    assert "test-service-key" not in json.dumps(answer)
    panel.execute({"url": SOURCE})
    assert stub.calls[3][2]["userId"] != owner


@pytest.mark.parametrize("url", [
    "http://example.test/", "https://example.test.evil.test/", "https://example.test:444/",
    "https://example.test@evil.test/", "https://example.test\\@evil.test/", "file:///etc/hosts",
])
def test_unapproved_or_malformed_urls_never_contact_browser(stub, url):
    result = CamofoxReaderPanel.configured().execute({"url": url})
    assert result["status"] == "error" and not stub.calls


@pytest.mark.parametrize("failed_at", ["navigation", "response_origin", "snapshot_origin", "tab_id", "size", "redirect"])
def test_invalid_browser_responses_discard_content_and_close_session(stub, failed_at):
    if failed_at == "navigation":
        stub.tab["httpStatus"] = 403
    elif failed_at == "response_origin":
        stub.tab["url"] = "https://other.test/final"
    elif failed_at == "snapshot_origin":
        stub.snapshot["url"] = "https://other.test/final"
    elif failed_at == "tab_id":
        stub.tab["tabId"] = "../misc"
    elif failed_at == "size":
        stub.snapshot["snapshot"] = "a" * (MAX_RESPONSE + 1)
    else:
        stub.create_status = 307
    out = CamofoxReaderPanel.configured().execute({"url": SOURCE})
    assert out["status"] == "error" and "data" not in out
    assert stub.calls[-1][:2] == ("DELETE", "/sessions/" + stub.calls[0][2]["userId"])
    assert [row[0] for row in stub.calls] == (
        ["POST", "GET", "DELETE"] if failed_at in {"snapshot_origin", "size"} else ["POST", "DELETE"])
    if failed_at == "redirect":
        assert out["error"] == "Camofox returned HTTP 307"


def test_cleanup_failure_is_not_silent(stub):
    stub.cleanup_status = 500
    answer = CamofoxReaderPanel.configured().execute({"url": SOURCE})
    assert answer["status"] == "success" and "cleanup_warning" in answer


def test_release_default_and_nonlocal_service_leave_panel_absent(stub, monkeypatch, tmp_path):
    monkeypatch.setattr(hot_panels, "LIVE_DIR", str(tmp_path / "panels"))
    for endpoint in ("", "http://other.test:9377", "http://127.0.0.1:9377/elsewhere",
                     "http://127.0.0.1:0", "http://127.0.0.1:99999"):
        monkeypatch.setenv("LIBRARY_CAMOFOX_URL", endpoint)
        gateway = ToolGateway()
        registry = PanelRegistry(ModelRegistry(), gateway)
        assert registry.get("camofox_reader") is None
        assert registry.get("web_reader") is not None
        assert not gateway.open_access  # release default: project-only unless a host opts in
    assert not stub.calls


def test_directed_research_runs_real_panel_and_records_evidence(stub, monkeypatch, tmp_path):
    monkeypatch.setattr(TheLibrarian, "start_background", lambda *_: None)
    monkeypatch.setattr(TheLibrarian, "schedule_maintenance", lambda *_: None)
    monkeypatch.setattr(hot_panels, "LIVE_DIR", str(tmp_path / "panels"))
    lib = Desk(TheLibrary(str(tmp_path))).lib
    decisions = iter([{"decision": "dispatch", "panel": "research", "task": "Read " + SOURCE},
                      {"decision": "accept", "report": "Verified: Visible article"}])
    monkeypatch.setattr(director, "ask", lambda *args: next(decisions))
    monkeypatch.setattr(director, "ask_brain", lambda *args: next(decisions))

    def tool_choice(lib, model, prompt, length):
        assert "camofox_reader {url}" in prompt and "untrusted evidence" in prompt
        return {"tool": "camofox_reader", "args": {"url": SOURCE}}

    monkeypatch.setattr(specialists, "ask", tool_choice)
    answer = lib.process_input("camofox_test", "Read the approved article", directed=True)
    assert answer["status"] == "success" and answer["final_answer"] == "Verified: Visible article"
    evidence = next(row["output_data"] for row in answer["panel_trace"] if row["action"] == "evidence")
    assert evidence["tool"] == "camofox_reader" and evidence["ok"]
    assert evidence["result"]["data"]["content"] == "Visible article"
    assert parse_qs(urlsplit(stub.calls[1][1]).query)["userId"] == [stub.calls[0][2]["userId"]]
