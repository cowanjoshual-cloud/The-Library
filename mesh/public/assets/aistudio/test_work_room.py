import asyncio
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, skipUnless

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from server_b59ebc72 import History, Room
from work_room import run_room


class WorkRoomTest(IsolatedAsyncioTestCase):
    @skipUnless(hasattr(asyncio, "start_unix_server"), "ChatGPT Work uses a local Unix socket")
    async def test_address_and_reply(self):
        with TemporaryDirectory() as root, ExitStack() as cleanup:
            history = History(Path(root) / "room.sqlite")
            cleanup.callback(history.close)
            name = "ChatGPT-Work"
            room = Room(history, [name])
            async with serve(room.connect, "127.0.0.1", 0) as server:
                url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/ws"
                path = Path(root) / "local.sock"
                async with connect(url, origin="http://localhost") as operator:
                    await operator.recv()
                    bridge = asyncio.create_task(run_room(SimpleNamespace(socket=path, name=name, url=url)))
                    try:
                        async with asyncio.timeout(5):
                            roster = json.loads(await operator.recv())
                            self.assertTrue(roster["participants"][0]["online"])
                            await operator.send(json.dumps({"sender": "Operator", "target": name, "body": "ping"}))
                            receipt = json.loads(await operator.recv())
                            while not path.exists() or not (items := await self.command(path, op="inbox")):
                                await asyncio.sleep(0.01)
                            self.assertEqual(items, [{"id": receipt["id"], "sender": "Operator", "body": "ping"}])
                            result = await self.command(path, op="reply", id=receipt["id"], body="pong")
                            self.assertEqual(result["submitted"], receipt["id"])
                            answer = json.loads(await operator.recv())
                            self.assertEqual((answer["sender"], answer["body"]), (name, "pong"))
                            duplicate = await self.command(path, op="reply", id=receipt["id"], body="pong")
                            self.assertIn("error", duplicate)
                    finally:
                        bridge.cancel()
                        await asyncio.gather(bridge, return_exceptions=True)

    async def command(self, path, **payload):
        reader, writer = await asyncio.open_unix_connection(path)
        writer.write(json.dumps(payload).encode() + b"\n")
        await writer.drain()
        reply = json.loads(await reader.readline())
        writer.close()
        await writer.wait_closed()
        return reply
