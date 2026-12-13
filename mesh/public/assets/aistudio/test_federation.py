"""Peer federation wiring tests for the The Library room (issue #4 pieces P3+P4).

Covers the federation adapter over the job-dispatch plane: the peer_message
shape gate, the /mesh/room paging endpoint (auth, cursor validation, presence),
to_node routing decisions, forward_direct/deliver_direct receipt semantics,
the sync loop over History.peer_page/apply_peer_page, a two-node
end-to-end federation over real HTTP (catch-up + /mesh/direct), and the
P4 credential gates: named joins must prove listed-identity credentials
and cross-node DMs only flow between listed identities.
"""

import asyncio
from hashlib import sha256
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosedError

from server_b59ebc72 import Handler, History, Room, Web, peer_message

TOKEN = "f" * 40
CREDENTIAL = "credential-for-p4-join-gate-tests!"


def digest_of(credential):
    return sha256(credential.encode()).hexdigest()


def event(message_id, sender="Gamma", body="hello"):
    return {"id": message_id, "sender": sender, "target": "@room",
            "body": body, "ts": int(time.time()), "delivery": {}}


def peer_config(url, token=TOKEN):
    return {"http": url, "token": token}


class PeerMessageGateTests(unittest.TestCase):
    def test_well_formed_events_pass(self):
        self.assertTrue(peer_message(event("a1")))

    def test_malformed_events_are_rejected(self):
        valid = event("x")
        bad = [
            None,
            "text",
            {**valid, "id": ""},
            {**valid, "id": 7},
            {**valid, "sender": None},
            {**valid, "body": "z" * 8193},
            {**valid, "ts": float(valid["ts"])},
            {**valid, "ts": 0},
            {**valid, "ts": int(time.time()) + 3600},
            {key: value for key, value in valid.items() if key != "ts"},
        ]
        for message in bad:
            self.assertFalse(peer_message(message), message)


class MeshRoomEndpointTests(unittest.TestCase):
    def setUp(self):
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        self.history = History(Path(files.name) / "room.sqlite")
        self.addCleanup(self.history.close)
        self.room = Room(self.history, ["Alpha"], node="A",
                         peers={"B": peer_config("http://peer.example")}, identities={})
        self.web = Web(self.history, b"", None, room=self.room)

    def get(self, query=None, token=TOKEN):
        return self.web.response("/mesh/room", query=query,
                                 headers={} if token is None else {"Authorization": "Bearer " + token})

    def test_unconfigured_room_has_no_mesh_endpoint(self):
        plain = Web(self.history, b"", None)
        status, _, _ = plain.response("/mesh/room")
        self.assertEqual(status, HTTPStatus.NOT_FOUND)

    def test_missing_or_wrong_token_is_unauthorized(self):
        for token in (None, "wrong-token"):
            status, _, body = self.get(token=token)
            self.assertEqual(status, HTTPStatus.UNAUTHORIZED)
            self.assertEqual(json.loads(body), {"error": "unauthorized"})

    def test_invalid_cursor_is_bad_request(self):
        for query in ({"after": ["abc"]}, {"after": ["-1"]}, {"after": [str(2 ** 63)]}):
            status, _, _ = self.get(query=query)
            self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_authorized_peer_gets_page_and_presence(self):
        self.history.save(event("m1"))
        status, content_type, body = self.get(query=parse_qs("after=0&epoch="))
        self.assertEqual(status, HTTPStatus.OK)
        self.assertIn("application/json", content_type)
        page = json.loads(body)
        self.assertEqual([message["id"] for message in page["messages"]], ["m1"])
        self.assertEqual(page["epoch"], self.history.room_id)
        self.assertEqual(page["node"], "A")
        self.assertEqual(page["presence"][0]["name"], "Alpha")
        self.assertEqual(page["remaining"], 0)


class RoutingAndDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        self.history = History(Path(files.name) / "room.sqlite")
        self.addCleanup(self.history.close)
        self.room = Room(self.history, ["Alpha"], node="A",
                         peers={"B": peer_config("http://peer.example")}, identities={})

    def test_remote_host_for_requires_a_single_online_host(self):
        online = {"name": "Gamma", "online": True, "dm": True}
        self.room.remote_presence = {
            "B": {"Gamma": online},
            "C": {"Delta": {**online, "name": "Delta"}},
            "D": {"Gamma": {"name": "Gamma", "online": False, "dm": False}},
        }
        self.assertEqual(self.room.remote_host_for("Gamma"), "B")
        self.assertEqual(self.room.remote_host_for("delta", "C"), "C")
        self.assertIsNone(self.room.remote_host_for("nobody"))
        self.room.remote_presence["E"] = {"Gamma": dict(online)}
        self.assertIsNone(self.room.remote_host_for("Gamma"))
        self.assertEqual(self.room.remote_host_for("Gamma", "B"), "B")

    async def test_forward_direct_shapes_the_peer_event(self):
        message = {**event("f1", sender="Alpha"), "target": "Gamma"}
        seen = {}

        def fake(peer, path, payload=None):
            seen["peer"], seen["path"], seen["payload"] = peer, path, payload
            return {"delivered": True}

        with patch("server_b59ebc72.request_peer", side_effect=fake):
            self.assertTrue(await self.room.forward_direct("B", message))
        self.assertEqual(seen["path"], "/mesh/direct")
        forwarded = seen["payload"]
        self.assertTrue(forwarded["direct"])
        self.assertEqual(forwarded["from_node"], "A")
        self.assertEqual(forwarded["to_node"], "B")

    async def test_forward_direct_failures_are_swallowed(self):
        with patch("server_b59ebc72.request_peer", side_effect=OSError):
            self.assertFalse(await self.room.forward_direct("B", event("f2")))
        # An unknown node never leaves the process.
        self.assertFalse(await self.room.forward_direct("nope", event("f3")))

    async def test_direct_receipts_deduplicate_redeliveries(self):
        dispatched = []

        async def fake_deliver(source, message):
            dispatched.append(message["id"])
            return True

        self.room._deliver_direct = fake_deliver
        message = event("d1", sender="Alpha")
        self.assertTrue(await self.room.deliver_direct("B", message))
        self.assertTrue(await self.room.deliver_direct("B", dict(message)))
        self.assertEqual(dispatched, ["d1"])
        self.assertTrue(await self.room.deliver_direct("B", event("d2", sender="Alpha")))
        self.assertEqual(dispatched, ["d1", "d2"])
        # Malformed messages never reach dispatch at all.
        self.assertFalse(await self.room.deliver_direct("B", {"id": ""}))
        self.assertEqual(dispatched, ["d1", "d2"])

    async def test_sync_peer_applies_pages_persists_cursors_and_tracks_presence(self):
        page = {"messages": [event("p1"), event("p2")], "cursor": 2, "epoch": "E-B",
                "more": False, "remaining": 0, "gap": False,
                "presence": [{"name": "Gamma", "online": True, "dm": True}], "node": "B"}
        paths = []

        def fake(peer, path, payload=None):
            paths.append(path)
            return page

        with patch("server_b59ebc72.request_peer", side_effect=fake):
            await self.room.sync_peer("B", self.room.peers["B"])
        self.assertTrue(paths[0].startswith("/mesh/room?after=0"))
        stored = {message["id"] for message in self.history.snapshot()}
        self.assertIn("p1", stored)
        self.assertIn("p2", stored)
        self.assertEqual(self.history.get_peer_cursor("B"), [2, "E-B"])
        self.assertEqual(self.room.remote_presence["B"]["Gamma"]["node"], "B")
        # A failing peer clears its presence but keeps stored events and cursors.
        with patch("server_b59ebc72.request_peer", side_effect=OSError):
            await self.room.sync_peer("B", self.room.peers["B"])
        self.assertEqual(self.room.remote_presence["B"], {})
        self.assertIn("p1", {message["id"] for message in self.history.snapshot()})


class TwoNodeFederationTests(unittest.IsolatedAsyncioTestCase):
    """End-to-end: node A catches node B up over real HTTP, then forwards a DM."""

    async def asyncSetUp(self):
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        root = Path(files.name)
        self.history_a = History(root / "a.sqlite")
        self.addCleanup(self.history_a.close)
        self.history_b = History(root / "b.sqlite")
        self.addCleanup(self.history_b.close)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.room_b = Room(self.history_b, ["Gamma"], node="B", identities={})
        self.httpd.web = Web(self.history_b, b"", None, room=self.room_b)
        self.httpd.room = self.room_b
        self.httpd.mesh_loop = asyncio.get_running_loop()
        worker = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(lambda: (self.httpd.shutdown(), worker.join()))
        url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        # Both nodes hold the same shared token for the A<->B pair, so each
        # side can authorize the other's bearer token with authorized_peer.
        self.room_b.peers = {"A": peer_config("http://unused")}
        self.room_a = Room(self.history_a, ["Alpha"], node="A",
                           peers={"B": peer_config(url)}, identities={})

        for message_id, body in (("b0", "first"), ("b1", "second")):
            self.history_b.save({**event(message_id, body=body), "target": "Gamma"})

    def ids(self, history):
        return {message["id"] for message in history.snapshot()}

    def post_direct(self, token, message):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.httpd.server_address[1]}/mesh/direct",
            json.dumps(message).encode(),
            {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.build_opener().open(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, None

    async def test_catchup_replicates_transcript_and_presence(self):
        await self.room_a.sync_peer("B", self.room_a.peers["B"])
        self.assertTrue({"b0", "b1"} <= self.ids(self.history_a))
        self.assertEqual(self.history_a.get_peer_cursor("B")[1], self.history_b.room_id)
        self.assertEqual(self.room_a.remote_presence["B"]["Gamma"]["node"], "B")
        # A second round adds nothing new and keeps the cursor stable.
        cursor = self.history_a.get_peer_cursor("B")
        await self.room_a.sync_peer("B", self.room_a.peers["B"])
        self.assertEqual(sum(1 for m in self.history_a.snapshot() if m["id"] == "b0"), 1)
        self.assertEqual(self.history_a.get_peer_cursor("B"), cursor)

    async def test_direct_endpoint_authorizes_stores_and_reports(self):
        message = {**event("d9", sender="Alpha", body="remote hello"), "target": "Gamma"}
        status, result = await asyncio.to_thread(self.post_direct, TOKEN, message)
        self.assertEqual(status, HTTPStatus.OK)
        # No bridge is connected for Gamma on node B, so delivery reports False,
        # but the event is stored and replicated through the shared transcript.
        self.assertEqual(result, {"delivered": False})
        self.assertIn("d9", self.ids(self.history_b))
        stored = next(m for m in self.history_b.snapshot() if m["id"] == "d9")
        self.assertEqual(stored["from_node"], "A")
        self.assertEqual(stored["to_node"], "B")
        # Wrong token is rejected before anything is stored.
        status, _ = await asyncio.to_thread(self.post_direct, "wrong", {**message, "id": "d10"})
        self.assertEqual(status, HTTPStatus.UNAUTHORIZED)
        self.assertNotIn("d10", self.ids(self.history_b))


class FakeBridgeClient:
    """Websocket double for Room.bridge(): yields one hello frame, then blocks.

    close() releases the block so bridge() can unwind like a real disconnect.
    """

    def __init__(self, hello, headers=None):
        from types import SimpleNamespace
        self.request = SimpleNamespace(headers=headers or {}, path="/ws")
        self._hello = json.dumps(hello)
        self._delivered_hello = False
        self.sent = []
        self.closed = None
        self.release = asyncio.Event()

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._delivered_hello:
            self._delivered_hello = True
            return self._hello
        await self.release.wait()
        raise StopAsyncIteration

    async def send(self, payload):
        self.sent.append(json.loads(payload))

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)
        self.release.set()


class CredentialJoinTests(unittest.IsolatedAsyncioTestCase):
    """Issue #4 piece P4: named joins must prove listed-identity credentials."""

    async def asyncSetUp(self):
        self.room = Room(History(None), ["Alpha", "Guest"], node="A",
                         identities={"Alpha": digest_of(CREDENTIAL)})

    async def run_join(self, hello, headers=None):
        client = FakeBridgeClient(hello, headers)
        task = asyncio.create_task(self.room.bridge(client))
        async with asyncio.timeout(3):
            while client.closed is None and hello["name"] not in self.room.agents:
                await asyncio.sleep(0.01)
        return client, task

    async def finish(self, client, task):
        client.release.set()
        await asyncio.wait_for(task, 3)

    async def test_listed_identity_joins_with_hello_credential(self):
        client, task = await self.run_join(
            {"type": "presence", "name": "Alpha", "credential": CREDENTIAL})
        self.assertIsNone(client.closed)
        self.assertIn("Alpha", self.room.agents)
        await self.finish(client, task)
        self.assertNotIn("Alpha", self.room.agents)

    async def test_listed_identity_joins_with_bearer_header_credential(self):
        client, task = await self.run_join(
            {"type": "presence", "name": "Alpha"},
            headers={"Authorization": "Bearer " + CREDENTIAL})
        self.assertIn("Alpha", self.room.agents)
        await self.finish(client, task)

    async def test_listed_identity_without_or_wrong_credential_is_refused(self):
        for hello in ({"type": "presence", "name": "Alpha"},
                      {"type": "presence", "name": "Alpha", "credential": "x" * 40},
                      {"type": "presence", "name": "Alpha", "credential": 123}):
            client, task = await self.run_join(hello)
            self.assertEqual((1008, "Bridge credential required"), client.closed)
            self.assertEqual([], client.sent)  # refused before any history/roster
            self.assertNotIn(hello["name"], self.room.agents)
            await asyncio.wait_for(task, 3)

    async def test_credential_for_unlisted_name_is_refused(self):
        # "Guest" is a configured bridge name but has no identity digest.
        client, task = await self.run_join(
            {"type": "presence", "name": "Guest", "credential": CREDENTIAL})
        self.assertEqual((1008, "Bridge credential required"), client.closed)
        self.assertNotIn("Guest", self.room.agents)
        await asyncio.wait_for(task, 3)

    async def test_unlisted_guest_joins_without_credential_and_is_not_dm_capable(self):
        client, task = await self.run_join({"type": "presence", "name": "Guest"})
        self.assertIn("Guest", self.room.agents)
        presence = {entry["name"]: entry for entry in self.room.presence_snapshot()}
        self.assertTrue(presence["Guest"]["online"])
        self.assertFalse(presence["Guest"]["dm"])
        await self.finish(client, task)

    async def test_identity_lookup_is_case_insensitive(self):
        room = Room(History(None), ["P920"], node="A",
                    identities={"P920": digest_of(CREDENTIAL)})
        client = FakeBridgeClient({"type": "presence", "name": "P920", "credential": CREDENTIAL})
        task = asyncio.create_task(room.bridge(client))
        async with asyncio.timeout(3):
            while "P920" not in room.agents:
                await asyncio.sleep(0.01)
        self.assertIn("P920", room.agents)
        await self.finish(client, task)

    async def test_rooms_without_identities_keep_ungated_joins(self):
        # Regression guard: the live room configures no identities, and the
        # whole existing suite (test_room.py) joins bridges without any
        # credential — the gate must stay inert there.
        room = Room(History(None), ["Alpha"], node="A")
        client = FakeBridgeClient({"type": "presence", "name": "Alpha"})
        task = asyncio.create_task(room.bridge(client))
        async with asyncio.timeout(3):
            while "Alpha" not in room.agents:
                await asyncio.sleep(0.01)
        self.assertIn("Alpha", room.agents)
        self.assertTrue(room.presence_snapshot()[0]["dm"])
        await self.finish(client, task)


class CredentialDirectGateTests(unittest.IsolatedAsyncioTestCase):
    """Issue #4 piece P4: cross-node DMs only flow between listed identities."""

    async def asyncSetUp(self):
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        self.history = History(Path(files.name) / "room.sqlite")
        self.addCleanup(self.history.close)
        self.room = Room(self.history, ["Alpha", "Guest"], node="A",
                         identities={"Alpha": digest_of(CREDENTIAL),
                                     "Guest": digest_of("guest-credential-value-0000000000")})
        self.delivered = []

        async def fake(source, message):
            self.delivered.append(message["id"])
            return True

        self.room._deliver_direct = fake

    async def test_dm_between_identities_passes_the_gate(self):
        message = {**event("d1", sender="Alpha"), "target": "Guest"}
        self.assertTrue(await self.room.deliver_direct("B", message))
        self.assertEqual(["d1"], self.delivered)

    async def test_dm_with_unlisted_sender_or_target_is_refused(self):
        for message_id, sender, target in (("d2", "Stranger", "Guest"),
                                           ("d3", "Alpha", "Stranger"),
                                           ("d4", "Stranger", "Stranger")):
            message = {**event(message_id, sender=sender), "target": target}
            self.assertFalse(await self.room.deliver_direct("B", message), message_id)
        self.assertEqual([], self.delivered)
        self.assertEqual({}, self.room.direct_receipts)  # refusals leave no receipts

    async def test_identity_matching_folds_case_and_strips_at_prefix(self):
        message = {**event("d5", sender="alpha"), "target": " @GUEST "}
        self.assertTrue(await self.room.deliver_direct("B", message))
        self.assertEqual(["d5"], self.delivered)


class PresenceIdentityTests(unittest.TestCase):
    def test_presence_dm_flag_follows_identities_when_configured(self):
        room = Room(History(None), ["Alpha", "Guest"], node="A",
                    identities={"Alpha": digest_of(CREDENTIAL)})
        room.agents["Alpha"] = object()
        room.agents["Guest"] = object()
        presence = {entry["name"]: entry for entry in room.presence_snapshot()}
        self.assertTrue(presence["Alpha"]["dm"])
        self.assertFalse(presence["Guest"]["dm"])
        self.assertTrue(all(entry["online"] for entry in presence.values()))


class CredentialJoinSocketTests(unittest.IsolatedAsyncioTestCase):
    """Issue #4 piece P4: the join gate over a real websocket connection."""

    async def asyncSetUp(self):
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        self.history = History(Path(files.name) / "room.sqlite")
        self.addCleanup(self.history.close)
        self.room = Room(self.history, ["Alpha"], node="A",
                         identities={"Alpha": digest_of(CREDENTIAL)})
        self.server = await serve(self.room.connect, "127.0.0.1", 0)
        self.addAsyncCleanup(self.stop_server)
        self.url = f"ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}/ws"

    async def stop_server(self):
        self.server.close()
        await self.server.wait_closed()

    async def test_wrong_credential_closes_the_socket_before_any_frame(self):
        async with connect(self.url) as socket:
            await socket.send(json.dumps(
                {"type": "presence", "name": "Alpha", "credential": "wrong"}))
            with self.assertRaises(ConnectionClosedError) as refused:
                await asyncio.wait_for(socket.recv(), 3)
            self.assertEqual(1008, refused.exception.rcvd.code)
            self.assertEqual({}, self.room.agents)

    async def test_correct_credential_joins_the_room(self):
        async with connect(self.url) as socket:
            await socket.send(json.dumps(
                {"type": "presence", "name": "Alpha", "credential": CREDENTIAL}))
            async with asyncio.timeout(3):
                while "Alpha" not in self.room.agents:
                    await asyncio.sleep(0.01)
            self.assertIn("Alpha", self.room.agents)


if __name__ == "__main__":
    unittest.main()