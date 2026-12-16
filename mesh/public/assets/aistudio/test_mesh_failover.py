"""Failover and federation acceptance tests for The Library room.

JournalTests pins the mesh_peer.Journal contract; HistoryPeerTests (issue #4
piece P2) re-points those scenarios at History; MeshIntegrationTests (issue #4
piece P5) re-points the old main-branch failover acceptance test at the wired
federation runtime (disposition map: issue #3 comment 7439148529; port map:
issue #4 comment 7442161678). Four rooms federated over real HTTP/WebSocket
prove catch-up replication of a public transcript, bridge failover between
hosts with history continuity, credential-gated rejoins, guest-DM refusal at
the receiving node's identity gate, cross-node private-DM dispatch with reply
replication through the shared transcript, presence-driven offline routing,
multi-page backlog catch-up, and peer-token rejection. The old test's bridge
send-ack scenario belongs to the bridge plane and is covered by P1's
ReplyOutbox unit tests (test_bridge).
"""

import asyncio
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosedError

from mesh_peer import Journal, request_peer
from server_b59ebc72 import Handler, History, Room, Web


async def receive(ws, predicate):
    async with asyncio.timeout(3):
        while True:
            message = json.loads(await ws.recv())
            if predicate(message):
                return message


class MeshIntegrationTests(unittest.IsolatedAsyncioTestCase):
    """Issue #4 piece P5: four hosts, one shared transcript, real federation."""

    async def asyncSetUp(self):
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        directory = Path(files.name)
        loop = asyncio.get_running_loop()
        names = ("primary", "home", "greenhouse", "fourth")
        self.operator_token = "o" * 48
        self.agent_token = "g" * 48
        identities = {"operator": sha256(self.operator_token.encode()).hexdigest(),
                      "hermes-greenhouse": sha256(self.agent_token.encode()).hexdigest()}
        self.rooms, self.histories, self.sockets, self.http = {}, {}, {}, {}
        for name in names:
            history = History(directory / f"{name}.sqlite")
            self.addCleanup(history.close)
            # Home knows this agent by name even when its bridge is on greenhouse.
            configured = ["operator", "hermes-greenhouse"] if name == "home" else []
            room = Room(history, configured, node=name, identities=identities)
            ws_server = await serve(room.connect, "127.0.0.1", 0)
            web_server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            web_server.web = Web(history, b"", None, room=room)
            web_server.room = room
            web_server.mesh_loop = loop
            worker = threading.Thread(target=web_server.serve_forever, daemon=True)
            worker.start()
            self.rooms[name] = room
            self.histories[name] = history
            self.sockets[name] = ws_server
            self.http[name] = web_server
            self.addAsyncCleanup(ws_server.wait_closed)
            self.addCleanup(ws_server.close)
            self.addCleanup(lambda server=web_server, worker=worker: (server.shutdown(), worker.join()))
        for name in names:
            for peer in set(names) - {name}:
                self.rooms[name].peers[peer] = {
                    "token": "-".join(sorted((name, peer))).ljust(40, "x"),
                    "http": f"http://127.0.0.1:{self.http[peer].server_port}",
                    "ws": self.uri(peer),
                }

    def uri(self, name):
        return f"ws://127.0.0.1:{self.sockets[name].sockets[0].getsockname()[1]}/ws"

    def stored_count(self, node, message_id):
        row = self.histories[node].db.execute(
            "SELECT COUNT(*) FROM messages WHERE id = ?", (message_id,)).fetchone()
        return row[0]

    def total_count(self, node):
        return self.histories[node].db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]

    def find_event(self, node, message_id):
        row = self.histories[node].db.execute(
            "SELECT payload FROM messages WHERE id = ?", (message_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def bodies(self, node):
        rows = self.histories[node].db.execute("SELECT payload FROM messages").fetchall()
        return {json.loads(row[0])["body"] for row in rows}

    async def wait_until(self, predicate):
        async with asyncio.timeout(5):
            while not predicate():
                await asyncio.sleep(0.01)

    async def join_bridge(self, node, name, credential="", protocol=None):
        room = self.rooms[node]
        socket = await connect(self.uri(node))
        self.addAsyncCleanup(socket.close)
        hello = {"type": "presence", "name": name, "credential": credential}
        if protocol is not None:
            hello["room_protocol"] = protocol
        await socket.send(json.dumps(hello))
        await self.wait_until(lambda: name in room.agents)
        return socket

    async def drain_join(self, socket):
        """Collect the frames a room_protocol-2 bridge receives on joining."""
        synced = []
        async with asyncio.timeout(5):
            while True:
                message = await receive(socket, lambda m: m.get("type") in {"room_sync", "room_roster"})
                if message["type"] == "room_roster":
                    return synced
                synced.extend(message.get("messages", []))

    async def open_browser(self, node):
        socket = await connect(self.uri(node), origin="http://mesh.test")
        self.addAsyncCleanup(socket.close)
        await receive(socket, lambda m: m.get("type") == "room_snapshot")
        return socket

    async def test_four_hosts_failover_catchup_and_direct_isolation(self):
        operator = await self.join_bridge("primary", "operator", self.operator_token)
        greenhouse = await self.join_bridge("greenhouse", "hermes-greenhouse", self.agent_token)
        fourth = await self.join_bridge("fourth", "observer")
        primary_browser = await self.open_browser("primary")
        await primary_browser.send(json.dumps({"sender": "operator", "target": "@all", "body": "before outage"}))
        public = await receive(primary_browser, lambda m: m.get("body") == "before outage")

        # Catch-up: every peer replicates the public transcript off primary, and
        # a second sync round is a no-op (idempotent by message id, cursor stable).
        for node in ("home", "greenhouse", "fourth"):
            room = self.rooms[node]
            await room.sync_peer("primary", room.peers["primary"])
            cursor = room.history.get_peer_cursor("primary")
            await room.sync_peer("primary", room.peers["primary"])
            self.assertEqual(1, self.stored_count(node, public["id"]))
            self.assertEqual(cursor, room.history.get_peer_cursor("primary"))
            self.assertIn("before outage", self.bodies(node))

        # Failover: primary's WebSocket host goes down; the credentialed operator
        # bridge reconnects to home and resumes from the shared history.
        self.sockets["primary"].close()
        await self.sockets["primary"].wait_closed()
        await self.wait_until(lambda: not self.rooms["primary"].agents)
        operator = await self.join_bridge("home", "operator", self.operator_token, protocol=2)
        synced = await self.drain_join(operator)
        self.assertIn("before outage", {message["body"] for message in synced})
        # Peers refresh presence: primary's host is gone, so its stale online
        # entry clears on the next sync round (as the background loop would).
        for node in ("home", "greenhouse", "fourth"):
            await self.rooms[node].sync_peer("primary", self.rooms[node].peers["primary"])

        home_browser = await self.open_browser("home")
        await home_browser.send(json.dumps({"sender": "operator", "target": "@all", "body": "after outage"}))
        after = await receive(home_browser, lambda m: m.get("body") == "after outage")
        for node in ("greenhouse", "fourth"):
            room = self.rooms[node]
            await room.sync_peer("home", room.peers["home"])
            self.assertEqual({"before outage", "after outage"}, self.bodies(node))
            self.assertEqual(1, self.stored_count(node, public["id"]))

        # Credential gate: an uncredentialed rejoin under a listed name is
        # refused before any frame, and the refusal stores nothing anywhere.
        totals = {node: self.total_count(node) for node in self.rooms}
        async with connect(self.uri("home")) as impostor:
            await impostor.send(json.dumps({"type": "presence", "name": "operator"}))
            with self.assertRaises(ConnectionClosedError) as refused:
                await asyncio.wait_for(impostor.recv(), 3)
            self.assertEqual(1008, refused.exception.rcvd.code)
        self.assertIn("operator", self.rooms["home"].agents)
        self.assertEqual(totals, {node: self.total_count(node) for node in self.rooms})

        # Direct isolation (guest): fourth's guest observer DMs the operator
        # hosted on home; home's identity gate refuses the unlisted sender,
        # so the attempt is stored undelivered and dispatched to no agent.
        fourth_browser = await self.open_browser("fourth")
        await fourth_browser.send(json.dumps({"sender": "observer", "target": "operator", "body": "guest attempt"}))
        guest = await receive(fourth_browser, lambda m: m.get("body") == "guest attempt")
        self.assertEqual({"operator": "offline"}, guest["delivery"])
        self.assertEqual("home", guest["forwarded_to"])
        for socket in (operator, greenhouse):
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(receive(socket, lambda m: m.get("body") == "guest attempt"), 0.3)

        # Direct isolation (identity DM): a private DM between listed
        # identities crosses nodes — home routes it to greenhouse via to_node,
        # greenhouse dispatches it to the agent, and its reply replicates back
        # to home through the shared transcript.
        await self.rooms["home"].sync_peer("greenhouse", self.rooms["home"].peers["greenhouse"])
        # The browser plane caps bodies at MESSAGE_LIMIT (8000); the old test's
        # 8192-character body now draws a room_error instead of a DM.
        private_body = chr(0x1F63A) * 7999
        await home_browser.send(json.dumps({"sender": "operator", "target": "hermes-greenhouse",
                                            "body": private_body, "to_node": "greenhouse"}, ensure_ascii=False))
        dm = await receive(home_browser, lambda m: m.get("body") == private_body)
        self.assertEqual({"hermes-greenhouse": "waiting"}, dm["delivery"])
        self.assertEqual("greenhouse", dm["forwarded_to"])
        job = await receive(greenhouse, lambda m: m.get("type") == "request" and m.get("body") == private_body)
        self.assertEqual("direct", job["mode"])
        self.assertEqual("operator", job["sender"])
        stored = self.find_event("greenhouse", dm["id"])
        self.assertEqual(("home", "greenhouse", True),
                         (stored["from_node"], stored["to_node"], stored["direct"]))
        # Isolation: the private body reaches no other node's clients.
        for socket in (operator, fourth):
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(receive(socket, lambda m: m.get("body") == private_body), 0.3)
        # The agent's reply replicates back to home and reaches the operator bridge.
        await greenhouse.send(json.dumps({"type": "reply", "reply_to": job["id"], "body": "private reply"}))
        await self.rooms["home"].sync_peer("greenhouse", self.rooms["home"].peers["greenhouse"])
        echoed = await receive(operator, lambda m: m.get("type") == "room_event"
                               and m.get("message", {}).get("body") == "private reply")
        self.assertEqual("hermes-greenhouse", echoed["message"]["sender"])

        # Presence: once greenhouse's agent disconnects, home's next sync
        # clears it and a further DM is no longer forwarded — it is stored
        # locally as undelivered instead.
        await greenhouse.close()
        await self.wait_until(lambda: "hermes-greenhouse" not in self.rooms["greenhouse"].agents)
        await self.rooms["home"].sync_peer("greenhouse", self.rooms["home"].peers["greenhouse"])
        await home_browser.send(json.dumps({"sender": "operator", "target": "hermes-greenhouse", "body": "still private"}))
        offline = await receive(home_browser, lambda m: m.get("body") == "still private")
        self.assertEqual({"hermes-greenhouse": "offline"}, offline["delivery"])
        self.assertNotIn("forwarded_to", offline)

        # Peer tokens: an invalid bearer is rejected on /mesh/room.
        with self.assertRaises(HTTPError) as denied:
            await asyncio.to_thread(request_peer,
                {**self.rooms["fourth"].peers["greenhouse"], "token": "invalid"}, "/mesh/room")
        self.assertEqual(401, denied.exception.code)

        # Multi-page catch-up: a backlog written while fourth was away is
        # paged through and stored in full (sync_peer pages at 200/round).
        for index in range(210):
            self.histories["home"].save({
                "id": f"backlog-{index}", "type": "chat", "sender": "operator",
                "target": "@all", "ts": public["ts"] - 120, "body": f"backlog {index}",
            })
        await self.rooms["fourth"].sync_peer("home", self.rooms["fourth"].peers["home"])
        stored = self.histories["fourth"].db.execute(
            "SELECT COUNT(*) FROM messages WHERE id LIKE 'backlog-%'").fetchone()[0]
        self.assertEqual(210, stored)


class JournalTests(unittest.TestCase):
    def test_cursor_pages_retained_history_and_detects_retention_gap(self):
        journal = Journal(":memory:", capacity=205)
        self.addCleanup(journal.db.close)
        for index in range(206):
            journal.add({"id": str(index), "ts": index, "body": str(index)})
        first = journal.peer_page(0, "")
        self.assertTrue(first["gap"])
        self.assertTrue(first["more"])
        self.assertEqual("1", first["messages"][0]["id"])
        second = journal.peer_page(first["cursor"], first["epoch"])
        self.assertFalse(second["gap"])
        self.assertFalse(second["more"])
        self.assertEqual(["201", "202", "203", "204", "205"],
                         [event["id"] for event in second["messages"]])
        self.assertFalse(journal.add({"id": "0", "ts": 0, "body": "already seen"}))
        self.assertTrue(journal.peer_page(second["cursor"], "previous-database")["gap"])

    def test_receiver_resumes_persisted_peer_cursor_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            with_source = Journal(Path(directory) / "source.db")
            receiver_path = Path(directory) / "receiver.db"
            receiver = Journal(receiver_path)
            try:
                for index in range(4):
                    with_source.add({"id": str(index), "ts": index, "body": str(index)})
                page = with_source.peer_page(0, "", limit=2)
                self.assertEqual(2, page["remaining"])
                receiver.apply_peer_page(page["messages"], "peer:source", [page["cursor"], page["epoch"]])
                receiver.db.close()
                receiver = Journal(receiver_path)
                cursor, epoch = receiver.load_state("peer:source")
                remaining = with_source.peer_page(cursor, epoch, limit=2)
                self.assertEqual(["2", "3"], [event["id"] for event in remaining["messages"]])
                self.assertFalse(remaining["gap"])
                self.assertEqual(0, remaining["remaining"])
            finally:
                receiver.db.close()
                with_source.db.close()

    def test_large_unicode_history_pages_make_forward_progress(self):
        journal = Journal(":memory:")
        self.addCleanup(journal.db.close)
        body = chr(0x1F63A) * 8192
        for index in range(25):
            journal.add({"id": str(index), "ts": index, "body": body})
        first = journal.peer_page(0, "")
        self.assertTrue(first["more"])
        self.assertGreater(len(first["messages"]), 0)
        self.assertLess(len(json.dumps(first, ensure_ascii=False).encode()), 530_000)
        second = journal.peer_page(first["cursor"], first["epoch"])
        self.assertFalse(second["more"])
        self.assertEqual(25, len(first["messages"]) + len(second["messages"]))


class HistoryPeerTests(unittest.TestCase):
    """Issue #4 piece P2: the JournalTests scenarios re-pointed at History.

    History is the one message plane; these pin its peer-sync primitives
    (peer_page / get_peer_cursor / set_peer_cursor / apply_peer_page) so P3
    can wire Room federation over them without a second store.
    """

    def test_peer_page_cursors_and_gap_detection(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as files:
            history = History(Path(directory) / "history.sqlite")
            files.callback(history.close)
            self.assertEqual([], history.peer_page("peer-a", 0, "")["messages"])
            for index in range(30):
                history.save({"id": str(index), "body": str(index)})
            first = history.peer_page("peer-a", 0, "", limit=12)
            self.assertFalse(first["gap"])
            self.assertTrue(first["more"])
            self.assertEqual([str(index) for index in range(12)],
                             [event["id"] for event in first["messages"]])
            self.assertEqual(12, first["cursor"])
            self.assertEqual(18, first["remaining"])
            second = history.peer_page("peer-a", first["cursor"], first["epoch"], limit=12)
            self.assertFalse(second["gap"])
            self.assertTrue(second["more"])
            third = history.peer_page("peer-a", second["cursor"], second["epoch"], limit=12)
            self.assertFalse(third["gap"])
            self.assertFalse(third["more"])
            self.assertEqual(0, third["remaining"])
            self.assertEqual([str(index) for index in range(24, 30)],
                             [event["id"] for event in third["messages"]])
            # A peer on a different room epoch is resynchronised from the start.
            elsewhere = history.peer_page("peer-a", third["cursor"], "previous-room", limit=12)
            self.assertTrue(elsewhere["gap"])
            self.assertEqual([str(index) for index in range(12)],
                             [event["id"] for event in elsewhere["messages"]])
            # A cursor ahead of our last sequence is a reset with a warning.
            with self.assertLogs("hermes-mesh", level="WARNING") as logs:
                ahead = history.peer_page("peer-a", 999, history.room_id, limit=12)
            self.assertTrue(ahead["gap"])
            self.assertTrue(any("peer-a" in line for line in logs.output))
            # Applying a page to another room stores it once, idempotently.
            with tempfile.TemporaryDirectory() as other, ExitStack() as cleanup:
                receiver = History(Path(other) / "receiver.sqlite")
                cleanup.callback(receiver.close)
                added = receiver.apply_peer_page(third["messages"], "source", third["cursor"], third["epoch"])
                self.assertEqual([str(index) for index in range(24, 30)], [event["id"] for event in added])
                self.assertEqual([], receiver.apply_peer_page(third["messages"], "source", third["cursor"],
                                                 third["epoch"]))
                self.assertEqual(6, len(receiver.snapshot()))
                self.assertEqual([third["cursor"], third["epoch"]], receiver.get_peer_cursor("source"))
            self.assertEqual(30, len(history.snapshot()))

    def test_peer_cursor_persists_across_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            source = History(Path(directory) / "source.sqlite")
            receiver_path = Path(directory) / "receiver.sqlite"
            receiver = History(receiver_path)
            try:
                for index in range(4):
                    source.save({"id": str(index), "body": str(index)})
                page = source.peer_page("receiver", 0, "", limit=2)
                self.assertEqual(2, page["remaining"])
                receiver.apply_peer_page(page["messages"], "source", page["cursor"], page["epoch"])
                # A local write between syncs must not collide with peer sequences.
                receiver.save({"id": "local", "body": "only here"})
                receiver.close()
                receiver = History(receiver_path)
                cursor, epoch = receiver.get_peer_cursor("source")
                remaining = source.peer_page("receiver", cursor, epoch, limit=2)
                self.assertEqual(["2", "3"], [event["id"] for event in remaining["messages"]])
                self.assertFalse(remaining["gap"])
                self.assertEqual(0, remaining["remaining"])
                added = receiver.apply_peer_page(remaining["messages"], "source",
                                                 remaining["cursor"], remaining["epoch"])
                self.assertEqual(["2", "3"], [event["id"] for event in added])
                # Peer sequences were stripped: local numbering stays dense and unique.
                self.assertEqual({"0": 1, "1": 2, "local": 3, "2": 4, "3": 5},
                                 {message["id"]: message["sequence"] for message in receiver.snapshot()})
            finally:
                receiver.close()
                source.close()

    def test_large_unicode_pages_make_forward_progress(self):
        history = History(None)
        self.addCleanup(history.close)
        body = chr(0x1F63A) * 8192
        for index in range(25):
            history.save({"id": str(index), "body": body})
        first = history.peer_page("peer", 0, "", limit=200)
        self.assertTrue(first["more"])
        self.assertGreater(len(first["messages"]), 0)
        self.assertLess(len(json.dumps(first, ensure_ascii=False).encode()), 530_000)
        second = history.peer_page("peer", first["cursor"], first["epoch"], limit=200)
        self.assertFalse(second["more"])
        self.assertEqual(25, len(first["messages"]) + len(second["messages"]))


if __name__ == "__main__":
    unittest.main()
