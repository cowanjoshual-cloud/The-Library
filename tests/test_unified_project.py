"""Regression checks across the desktop, private room and Android source tree."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from document_rag import DocumentRAG
from library_runtime import mesh

ROOT = Path(__file__).resolve().parents[1]
ROOM = ROOT / "mesh/public/assets/aistudio"


def test_index_includes_mesh_without_build_or_signing_data(tmp_path):
    app = tmp_path / "mesh/app"
    app.mkdir(parents=True)
    for name in ["build.gradle.kts", "firestore.rules", "local.properties", "google-services.json",
                 ".gradle/events.log", "build/generated.kt", "src/MainActivity.kt"]:
        file = app / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("LibraryTestUniqueMarker")
    index = DocumentRAG(str(tmp_path), str(tmp_path / "library"))
    index.refresh()
    hits = index.search("LibraryTestUniqueMarker", top_k=20)
    assert {Path(hit["path"]).name for hit in hits} == {"build.gradle.kts", "firestore.rules", "MainActivity.kt"}


def test_jarvis_private_turn_and_appearance(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOM))
    from server_b59ebc72 import History, Room
    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve

    theme = tmp_path / "appearance.json"
    theme.write_text(json.dumps({"accent": "#004488", "chatSize": 18}))
    monkeypatch.setenv("LIBRARY_APPEARANCE_FILE", str(theme))
    monkeypatch.setenv("LIBRARY_MESH_NAME", "Jarvis")
    monkeypatch.setattr(mesh, "respond", lambda desk, text, owner, key: {"final_answer": owner + "/" + text})

    async def run():
        room = Room(History(None), ["Jarvis"])
        async with serve(room.connect, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/ws"
            monkeypatch.setenv("LIBRARY_MESH_URL", url)
            desk = SimpleNamespace(mesh="Starting")
            worker = asyncio.create_task(mesh.bridge(desk))
            try:
                while desk.mesh != "Online":
                    await asyncio.sleep(.02)
                async with connect(url + "/android", proxy=None) as client:
                    snapshot = json.loads(await client.recv())
                    assert snapshot["appearance"] == {"accent": "#004488", "chatSize": "18"}
                    await client.send(json.dumps({"sender":"phone", "target":"Jarvis", "body":"test"}))
                    async for raw in client:
                        event = json.loads(raw)
                        if event.get("sender") == "Jarvis":
                            assert event["body"] == "mesh/test" and not event["failed"]
                            return
                    raise AssertionError("missing Jarvis reply")
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    asyncio.run(asyncio.wait_for(run(), timeout=10))
