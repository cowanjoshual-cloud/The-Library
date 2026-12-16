from fastapi.testclient import TestClient
from gui import app

client = TestClient(app)

def test_health():
    r = client.get("/api/health")
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok"
    assert d["panels"] >= 1

def test_panels_list():
    r = client.get("/api/panels")
    assert r.status_code == 200
    assert isinstance(r.json(), list)

def test_add_remove_panel():
    pid = "test_panel_xyz"
    r = client.post("/api/panels", json={"panel_id": pid, "name": "Test", "description": "d", "capabilities": ["t"]})
    assert r.status_code == 200 and r.json()["ok"]
    r = client.delete(f"/api/panels/{pid}")
    assert r.status_code == 200 and r.json()["ok"]

def test_entries():
    r = client.get("/api/entries")
    assert r.status_code == 200
    assert isinstance(r.json(), list)

def test_chat_stream(monkeypatch):
    import gui
    monkeypatch.setattr(gui.lib, "process_input",
                        lambda *args, **kwargs: {"final_answer": "4"})
    r = client.post("/api/chat", json={"input": "What is 2+2?"})
    assert r.status_code == 200
    assert "event: result" in r.text and "final_answer" in r.text
    assert "event: error" not in r.text


def test_scene_is_default_and_workshop_is_separate():
    # "/" is the 3D living hall; the flat scene stays at /classic,
    # the reading room at /reading-room and the workshop at /workshop.
    scene = client.get("/")
    assert scene.status_code == 200
    assert "world.js" in scene.text
    assert "THE LIBRARY" in scene.text.upper()

    classic = client.get("/classic")
    assert classic.status_code == 200
    assert "scene.js" in classic.text

    room = client.get("/reading-room")
    assert room.status_code == 200
    assert 'id="deskTitle">Jarvis' in room.text
    assert 'The Librarian' in room.text and 'id="openJournal"' in room.text

    workshop = client.get("/workshop")
    assert workshop.status_code == 200
    assert 'Reading Room</a>' in workshop.text
    assert 'id="panels"' in workshop.text and 'Model catalog' in workshop.text


def test_api_token_required_when_set(monkeypatch):
    """LIBRARY_API_TOKEN gates /api routes (health exempt) — the token
    is what authenticates a non-loopback bind, since the Host-header
    check is client-controlled (2026-12-15 code upgrades)."""
    monkeypatch.setenv("LIBRARY_API_TOKEN", "sekrit")
    assert client.get("/api/panels").status_code == 401
    assert client.get("/api/panels", headers={"X-Library-Token": "wrong"}).status_code == 401
    assert client.get("/api/panels", headers={"X-Library-Token": "sekrit"}).status_code == 200
    assert client.get("/api/health").status_code == 200


def test_reading_room_assets_and_local_boundary():
    for path in ("reading-room.js", "reading-room.css", "reading-room.webp"):
        assert client.get("/desk/" + path).status_code == 200
    for path in ("/", "/workshop"):
        assert client.get(path, headers={"Host": "external.example"}).status_code == 403


def test_allowed_hosts_extend_local_boundary(monkeypatch):
    """LIBRARY_ALLOWED_HOSTS (e.g. the host's Tailscale IP/name) lets the
    operator open the GUI from another of their own machines; anything
    not listed — and loopback-only default — still gets the 403."""
    monkeypatch.setenv("LIBRARY_ALLOWED_HOSTS", "100.126.80.45, josh-thinkstation-p920.tail595215.ts.net")
    assert client.get("/", headers={"Host": "100.126.80.45:8765"}).status_code == 200
    assert client.get("/", headers={"Host": "josh-thinkstation-p920.tail595215.ts.net:8765"}).status_code == 200
    assert client.get("/", headers={"Host": "external.example"}).status_code == 403
