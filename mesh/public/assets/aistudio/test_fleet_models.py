import asyncio
from contextlib import ExitStack
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bridge_181f97bf import FleetState, ReplyOutbox, RoomState, answer_requests
from fleet_models import read_catalog, resolve_image
from server_b59ebc72 import History, Room


class FleetTests(unittest.IsolatedAsyncioTestCase):
    async def test_batch_checks_entire_assignment_before_dispatching(self):
        room = Room(History(None), ["Home", "Greenhouse"])
        room.agents = {"Home": object(), "Greenhouse": object()}
        room.pending = {name: {} for name in room.agents}
        model = {"provider": "local", "model": "vision-model", "price": "local", "capabilities": ["vision"]}
        room.fleet = {name: {"models": [model]} for name in room.agents}
        room.send = AsyncMock(return_value=True)
        valid = {"target": "Home", "provider": "local", "model": "vision-model",
                 "body": "Describe this image", "image": "diagram.png"}
        invalid = {**valid, "target": "Greenhouse", "model": "removed-model"}

        await room.fleet_jobs(object(), {"sender": "Operator", "jobs": [valid, invalid]})
        self.assertEqual(room.history.snapshot(), [])
        self.assertEqual(room.send.call_args.args[1]["type"], "room_error")
        room.send.reset_mock()

        await room.fleet_jobs(object(), {"sender": "Operator", "jobs": [valid, {**valid, "target": "Greenhouse"}]})
        messages = room.history.snapshot()
        self.assertEqual([message["target"] for message in messages], ["Home", "Greenhouse"])
        self.assertEqual(room.send.call_count, 2)
        request = room.send.call_args_list[0].args[1]
        self.assertEqual((request["type"], request["model"], request["image"]),
                         ("request", "vision-model", "diagram.png"))
        room.announce_fleet = AsyncMock()
        await room.update_fleet("Home", {"type": "fleet_work", "job": request["id"]})
        self.assertEqual(room.roster()[0]["activity"], "working")
        self.assertEqual(room.roster()[0]["active_model"], "vision-model")
        await room.update_fleet("Home", {"type": "fleet_work", "job": None,
                                       "last_run": {"provider": "local", "model": "actual-model"}})
        self.assertEqual(room.roster()[0]["activity"], "idle")
        self.assertEqual(room.roster()[0]["last_model"], "actual-model")

    async def test_bridge_rechecks_catalog_and_uses_a_separate_session_for_selected_model(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            root = Path(directory)
            (root / "diagram.png").write_bytes(b"test")
            state = RoomState(root / "room.db", "Home", "ws://room/ws")
            cleanup.callback(state.db.close)
            state.identify("room")
            state.remember("normal-room-session", 0)
            fleet = FleetState(root / "catalog.json", root)
            fleet.models = [{"provider": "local", "model": "vision-model", "price": "local", "capabilities": ["vision"]}]
            inbox = asyncio.Queue()
            outbox = ReplyOutbox()
            await inbox.put({"id": "test", "sender": "Operator", "target": "Home", "body": "Describe",
                             "provider": "local", "model": "vision-model", "image": "diagram.png"})
            with patch("bridge_181f97bf.hermes_reply", new=AsyncMock(return_value=("Done", "scoped-session"))) as run:
                worker = asyncio.create_task(answer_requests(inbox, outbox, state, [], "hermes", fleet=fleet))
                try:
                    self.assertFalse((await asyncio.wait_for(outbox.queue.get(), 2))["failed"])
                    self.assertIsNone(run.call_args.args[2])
                    self.assertEqual(run.call_args.args[3]["model"], "vision-model")
                    self.assertEqual(run.call_args.args[4], root / "diagram.png")
                    self.assertEqual(state.session()[0], "normal-room-session")
                finally:
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)

    def test_catalog_reload_and_image_path_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            images = root / "images"
            images.mkdir()
            (root / "private.png").write_bytes(b"test")
            self.assertIsNone(resolve_image(images, "../private.png"))
            catalog = root / "catalog.json"
            catalog.write_text(json.dumps({"sources": [{"provider": "first"}]}))
            def live_models(source):
                return [{"provider": source["provider"], "model": "from-endpoint", "price": "free",
                         "capabilities": ["vision"]}]
            with patch("fleet_models.source_models", side_effect=live_models):
                self.assertEqual(read_catalog(catalog)[0]["provider"], "first")
                catalog.write_text(json.dumps({"sources": [{"provider": "replaced"}]}))
                self.assertEqual(read_catalog(catalog)[0]["provider"], "replaced")
