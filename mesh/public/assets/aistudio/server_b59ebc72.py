#!/usr/bin/env python3
"""Serve the private The Library room and route requests to its bridges."""

import argparse
import asyncio
import hashlib
import hmac
import json
import logging
import os
import random
import re
import shutil
import sqlite3
import threading
import time
from collections import Counter, deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from fleet_models import identifier, normalize_models
from mesh_peer import authorized_peer, matches_identity, mesh_config, request_peer

LOG = logging.getLogger("hermes-mesh")
ASSETS = Path(__file__).resolve().parent
HISTORY_LIMIT = 200
HISTORY_PAGE_BYTES = 512_000
MESSAGE_LIMIT = 8000
SYNC_PAGE = 16
MAX_HANDOFFS = 6
SYNTHESIS_GRACE = 18
GROUP_TARGETS = {"@all", "@room", "@agents"}


def peer_message(message):
    """Shape gate for events and direct messages crossing node boundaries.

    Issue #4 piece P3: the whole transcript replicates between federated
    rooms — this runtime has no private channel (every stored message is
    already visible to local clients), so the gate bounds fields, mirroring
    mesh_peer.public_event's limits, instead of filtering by target/type.
    """
    return (isinstance(message, dict)
            and isinstance(message.get("id"), str) and 0 < len(message["id"]) <= 160
            and isinstance(message.get("sender"), str) and 0 < len(message["sender"]) <= 80
            and isinstance(message.get("body"), str) and 0 < len(message["body"]) <= 8192
            and type(message.get("ts")) is int and 0 < message["ts"] <= time.time() + 300)


class History:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = None
        self.messages = deque(maxlen=HISTORY_LIMIT)
        self.peer_cursors = {}
        self.room_id = uuid4().hex
        self.last_sequence = 0
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Federated rooms are read from HTTP handler threads as well as the
            # event loop; every database access below is serialised by self.lock.
            self.db = sqlite3.connect(path, check_same_thread=False)
            with self.db:
                self.db.execute("CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
                self.db.execute("CREATE TABLE IF NOT EXISTS room_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                self.db.execute("INSERT OR IGNORE INTO room_metadata VALUES ('room_id', ?)", (self.room_id,))
            self.room_id = self.db.execute("SELECT value FROM room_metadata WHERE key='room_id'").fetchone()[0]
            recent = self.db.execute(
                "SELECT rowid, payload FROM messages ORDER BY rowid DESC LIMIT ?", (HISTORY_LIMIT,),
            ).fetchall()
            for sequence, payload in reversed(recent):
                self.messages.append({**json.loads(payload), "sequence": sequence})
                self.last_sequence = sequence
            pending = self.db.execute(
                "SELECT messages.id, delivery.key FROM messages, "
                "json_each(messages.payload, '$.delivery') AS delivery WHERE delivery.value = 'waiting'"
            ).fetchall()
            for message_id, agent in pending:
                self.set_delivery(message_id, agent, "interrupted")

    def snapshot(self):
        with self.lock:
            return list(self.messages)

    def save(self, *messages):
        with self.lock:
            for message in messages:
                if "sequence" not in message:
                    self.last_sequence += 1
                    message["sequence"] = self.last_sequence
            if self.db is not None:
                with self.db:
                    self.db.executemany(
                        "INSERT INTO messages (rowid, id, payload) VALUES (?, ?, ?) "
                        "ON CONFLICT (id) DO UPDATE SET payload=excluded.payload",
                        [(m["sequence"], m["id"], json.dumps(m, ensure_ascii=False)) for m in messages],
                    )
            for message in messages:
                if self.messages and message["sequence"] < self.messages[0]["sequence"]:
                    continue
                for index, previous in enumerate(self.messages):
                    if previous["id"] == message["id"]:
                        self.messages[index] = message
                        break
                else:
                    self.messages.append(message)

    def events_after(self, sequence, limit=SYNC_PAGE):
        with self.lock:
            if self.db is None:
                return [m for m in self.messages if m["sequence"] > sequence][:limit]
            rows = self.db.execute(
                "SELECT rowid, payload FROM messages WHERE rowid > ? ORDER BY rowid LIMIT ?",
                (sequence, limit),
            )
            return [{**json.loads(payload), "sequence": rowid} for rowid, payload in rows]

    def peer_page(self, peer, after, epoch, limit=200):
        """Page durable events for a peer's catch-up sync (issue #4 piece P2).

        Mirrors the peer_page contract of mesh_peer.Journal so peer sync has
        one message plane: messages are paged by local sequence, capped by
        HISTORY_PAGE_BYTES, and the response carries the peer's epoch (this
        room's id) plus gap detection. A peer whose epoch differs from ours,
        or whose cursor is ahead of our last sequence, is resynchronised from
        the start with gap=True (and a warning log); a cursor below the
        oldest retained row is likewise a retention gap.
        """
        with self.lock:
            mismatch = bool(epoch and epoch != self.room_id)
            ahead = after > self.last_sequence
            reset = mismatch or ahead
            if reset:
                LOG.warning("peer %s catch-up reset: %s", peer,
                            "room epoch mismatch" if mismatch
                            else f"cursor {after} ahead of sequence {self.last_sequence}")
                after = 0
            floor = None
            if self.db is not None:
                floor = self.db.execute("SELECT MIN(rowid) FROM messages").fetchone()[0]
            gap = reset or (floor is not None and after < floor - 1)
            rows = self.events_after(after, limit=limit + 1)
            messages = []
            byte_count = 0
            cursor = after
            for message in rows[:limit]:
                size = len(json.dumps(message, ensure_ascii=False).encode())
                if messages and byte_count + size > HISTORY_PAGE_BYTES:
                    break
                messages.append(message)
                byte_count += size
                cursor = message["sequence"]
            return {"messages": messages, "cursor": cursor, "epoch": self.room_id,
                    "more": len(messages) < len(rows),
                    "remaining": max(0, self.last_sequence - cursor), "gap": gap}

    def get_peer_cursor(self, peer):
        with self.lock:
            if self.db is None:
                return self.peer_cursors.get(peer)
            row = self.db.execute(
                "SELECT value FROM room_metadata WHERE key = ?", (f"peer:{peer}",),
            ).fetchone()
            return json.loads(row[0]) if row else None

    def set_peer_cursor(self, peer, cursor, epoch):
        with self.lock:
            if self.db is None:
                self.peer_cursors[peer] = [cursor, epoch]
                return
            with self.db:
                self.db.execute(
                    "INSERT OR REPLACE INTO room_metadata VALUES (?, ?)",
                    (f"peer:{peer}", json.dumps([cursor, epoch])),
                )

    def apply_peer_page(self, events, peer, cursor, epoch):
        """Store a peer page locally and persist that peer's cursor.

        History.save is idempotent by message id, so re-delivered events are
        skipped (Journal.seen semantics) and the local sequence numbering
        stays dense; incoming peer sequences are stripped so every stored
        event carries a local sequence. Returns the events newly stored.
        """
        with self.lock:
            added = []
            for event in events:
                local = {key: value for key, value in event.items() if key != "sequence"}
                if self.find(local["id"]) is not None:
                    continue
                self.save(local)
                added.append(local)
            self.set_peer_cursor(peer, cursor, epoch)
            return added

    def find(self, message_id):
        with self.lock:
            if self.db is not None:
                result = self.db.execute("SELECT rowid, payload FROM messages WHERE id = ?", (message_id,)).fetchone()
                return {**json.loads(result[1]), "sequence": result[0]} if result else None
            return next((m for m in self.snapshot() if m["id"] == message_id), None)

    def direct_reply(self, message_id, sender):
        with self.lock:
            if self.db is not None:
                result = self.db.execute(
                    "SELECT payload FROM messages WHERE json_extract(payload, '$.reply_to') = ? "
                    "AND json_extract(payload, '$.sender') = ? AND json_extract(payload, '$.type') = 'reply' "
                    "ORDER BY rowid LIMIT 1",
                    (message_id, sender),
                ).fetchone()
                return json.loads(result[0]) if result else None
            return next((m for m in self.snapshot() if m.get("reply_to") == message_id
                         and m["sender"] == sender and m.get("type") == "reply"), None)

    def with_delivery(self, message_id, agent, status):
        message = self.find(message_id)
        if message is not None and message.get("delivery", {}).get(agent) == "waiting":
            return {**message, "delivery": {**message["delivery"], agent: status}}
        return None

    def set_delivery(self, message_id, agent, status):
        updated = self.with_delivery(message_id, agent, status)
        if updated is not None:
            self.save(updated)
        return updated is not None

    def close(self):
        if self.db is not None:
            self.db.close()


class Exchange:
    def __init__(self, root, members=()):
        self.root = root
        self.members = members
        self.remaining_handoffs = MAX_HANDOFFS
        self.votes = {}
        self.team_notes = {}
        self.read_through = {}
        self.latest_note = {}
        self.reviewed = set()
        self.attempted = set()
        self.spokesperson = None
        self.finished = False
        self.grace_expired = False
        self.timer = None


class Room:
    def __init__(self, history, names, agent_hashes=None, node="local", peers=None, identities=None):
        self.history = history
        self.names = names
        self.agent_hashes = agent_hashes or {}
        self.node = node
        self.peers = peers or {}
        # Issue #4 piece P4: participant digests are looked up case-insensitively
        # (mesh-config already stores them casefolded; direct construction may not).
        self.identities = {
            key.casefold(): value for key, value in (identities or {}).items()
            if isinstance(key, str) and isinstance(value, str)
        }
        self.remote_presence = {}
        self.direct_receipts = {}
        self.browsers = set()
        self.agents = {}
        self.session_bridges = set()
        self.group_bridges = set()
        self.pending = {}
        self.fleet = {}
        self.turn_lock = asyncio.Lock()

    def roster(self):
        entries = []
        for name in dict.fromkeys([*self.names, *self.agents]):
            entry = {"name": name, "online": name in self.agents}
            if name in self.fleet:
                entry.update(self.fleet[name])
            entries.append(entry)
        return entries

    async def announce_fleet(self):
        await self.broadcast({"type": "room_roster", "participants": self.roster(), "fleet_supported": True})

    async def update_fleet(self, name, data):
        fleet = self.fleet.setdefault(name, {})
        if data["type"] == "fleet_catalog":
            fleet["models"] = normalize_models(data.get("models"))
            fleet.setdefault("activity", "idle")
            for key in ("default_model", "default_provider"):
                fleet[key] = data[key] if identifier(data.get(key)) else None
        else:
            job = data.get("job")
            if isinstance(job, str) and job in self.pending[name]:
                exchange, _ = self.pending[name][job]
                selection = exchange.root.get("fleet_selection") or {}
                fleet["activity"] = "working"
                fleet["active_model"] = selection.get("model") or fleet.get("default_model")
                fleet["active_provider"] = selection.get("provider") or fleet.get("default_provider")
            elif job is None:
                fleet["activity"] = "idle"
                fleet["active_model"] = None
                fleet["active_provider"] = None
                report = data.get("last_run")
                if isinstance(report, dict) and identifier(report.get("model")):
                    fleet["last_model"] = report["model"]
                    if identifier(report.get("provider")):
                        fleet["last_provider"] = report["provider"]
                    else:
                        fleet.pop("last_provider", None)
            else:
                return
        await self.announce_fleet()

    async def fleet_jobs(self, client, data):
        jobs, sender = data.get("jobs"), data.get("sender")
        if not isinstance(jobs, list) or not 1 <= len(jobs) <= 8 or not isinstance(sender, str) or not sender.strip():
            await self.send(client, {"type": "room_error", "body": "Invalid fleet assignment."})
            return
        messages = []
        targets = set()
        for job in jobs:
            if not isinstance(job, dict):
                break
            target, provider, model, body = (job.get(key) for key in ("target", "provider", "model", "body"))
            image = job.get("image")
            if not all(isinstance(v, str) and v.strip() for v in (target, provider, model, body)):
                break
            if target in targets or target not in self.agents or self.pending.get(target) or len(body) > MESSAGE_LIMIT:
                break
            profiles = self.fleet.get(target, {}).get("models", [])
            profile = next((item for item in profiles
                            if item["provider"] == provider and item["model"] == model), None)
            if profile is None or (image is not None and (
                not isinstance(image, str) or not 0 < len(image) <= 256 or "vision" not in profile["capabilities"]
            )):
                break
            selection = {"provider": provider, "model": model}
            if image is not None:
                selection["image"] = image
            messages.append({"id": uuid4().hex, "sender": sender.strip()[:24], "target": target,
                             "body": body.strip(), "ts": int(time.time()), "delivery": {},
                             "fleet_selection": selection})
            targets.add(target)
        if len(messages) != len(jobs):
            await self.send(client, {"type": "room_error",
                                    "body": "Assignments changed or a selected agent is busy. Refresh and try again."})
            return
        dispatches = []
        for message in messages:
            exchange = Exchange(message)
            bridges = self.start_jobs(message, [message["target"]], exchange, mode="direct")
            dispatches.append((message, bridges))
        self.history.save(*messages)
        for message, bridges in dispatches:
            await self.publish_message(message)
            await self.dispatch(message, bridges)

    def presence_snapshot(self):
        """Agent presence advertised to peers over /mesh/room (issue #4 P3/P4).

        With configured identities, DM capability follows the participant
        list (guests join but are not DM targets); without them, every online
        agent is DM-capable as before.
        """
        return [
            {"name": name, "host": self.node, "node": self.node,
             "online": name in self.agents,
             "dm": (name.casefold() in self.identities) if self.identities else name in self.agents}
            for name in dict.fromkeys([*self.names, *self.agents])
        ]

    def remote_host_for(self, target, requested=None):
        """Peer node name hosting `target`, or None (issue #4 P3 to_node routing)."""
        cf = target.casefold()
        hosts = [peer for peer, entries in self.remote_presence.items()
                 if any(entry.get("name", "").casefold() == cf and entry.get("online") and entry.get("dm")
                        for entry in entries.values())]
        if isinstance(requested, str) and requested in hosts:
            return requested
        return hosts[0] if len(hosts) == 1 else None

    async def forward_direct(self, node, message):
        """Hand a direct message to the peer node hosting its target."""
        peer = self.peers.get(node)
        if peer is None:
            return False
        event = {**message, "direct": True, "from_node": self.node, "to_node": node}
        try:
            result = await asyncio.to_thread(request_peer, peer, "/mesh/direct", event)
            return result.get("delivered") is True
        except (OSError, ValueError, TypeError, AttributeError):
            return False

    async def deliver_direct(self, source, message):
        """Accept a peer-forwarded direct message for a local agent (issue #4 P3).

        Issue #4 piece P4: when the room configures participant identities,
        both sender and target must be listed identities — DMs cross node
        boundaries only between credentialed participants, mirroring the
        join gate in bridge(). Without identities, the per-peer bearer token
        that authorized the /mesh/direct call remains the only gate.
        Redeliveries of the same (sender, id) within 600s resolve to the
        first outcome instead of re-dispatching the job.
        """
        if not peer_message(message):
            return False
        if self.identities:
            target = message.get("target")
            target = target.strip().lstrip("@") if isinstance(target, str) else ""
            if (message["sender"].casefold() not in self.identities
                    or target.casefold() not in self.identities):
                LOG.info("Direct message refused: sender or target is not a room identity")
                return False
        receipt = (message["sender"].casefold(), message["id"])
        now = time.monotonic()
        self.direct_receipts = {key: record for key, record in self.direct_receipts.items()
                                if now - record[0] < 600}
        if receipt in self.direct_receipts:
            return await asyncio.shield(self.direct_receipts[receipt][1])
        delivery = asyncio.create_task(self._deliver_direct(source, message))
        self.direct_receipts[receipt] = (now, delivery)
        delivered = await asyncio.shield(delivery)
        if not delivered:
            self.direct_receipts.pop(receipt, None)
        return delivered

    async def _deliver_direct(self, source, message):
        target = message["target"].strip().lstrip("@")
        resolved = next((name for name in (*self.names, *self.agents)
                         if name.casefold() == target.casefold()), None)
        if resolved is None:
            return False
        async with self.turn_lock:
            event = {**message, "target": resolved, "delivery": {}, "direct": True,
                     "from_node": source, "to_node": self.node}
            event.pop("sequence", None)
            bridges = self.start_jobs(event, [resolved], Exchange(event), mode="direct")
            self.history.save(event)
            await self.publish_message(event)
            await self.dispatch(event, bridges)
            return bool(bridges)

    async def sync_peer(self, name, peer):
        """Catch one peer room up over the shared transcript (issue #4 P3).

        Pages History.peer_page through the peer's /mesh/room endpoint and
        stores new events with History.apply_peer_page, so sync is idempotent
        by message id and resumes from the persisted per-peer cursor.
        """
        state = self.history.get_peer_cursor(name)
        cursor, epoch = state if state else (0, "")
        try:
            # Bound work per round so a busy peer cannot monopolize synchronization.
            for _ in range(5):
                query = urlencode({"after": cursor, "epoch": epoch})
                snapshot = await asyncio.to_thread(request_peer, peer, "/mesh/room?" + query)
                presence = {entry["name"]: {**entry, "node": name}
                            for entry in snapshot.get("presence", [])
                            if isinstance(entry.get("name"), str)}
                if snapshot.get("gap"):
                    LOG.warning("History gap or room reset while syncing peer %s", name)
                events = [event for event in snapshot.get("messages", []) if peer_message(event)]
                added = self.history.apply_peer_page(
                    events, name, snapshot.get("cursor", cursor), snapshot.get("epoch", epoch),
                )
                cursor, epoch = snapshot.get("cursor", cursor), snapshot.get("epoch", epoch)
                for event in added:
                    await self.publish_message(event)
                if not snapshot.get("more"):
                    break
            else:
                LOG.info("History catch-up for %s will continue in the next sync round", name)
            LOG.debug("Peer %s cursor %s; events behind %s; visible participants %s",
                      name, cursor, snapshot.get("remaining", "unknown"), len(presence))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            presence = {}
        self.remote_presence[name] = presence

    async def sync(self):
        while True:
            await asyncio.gather(*(self.sync_peer(name, peer) for name, peer in self.peers.items()))
            await asyncio.sleep(random.uniform(1.8, 2.2))

    @staticmethod
    async def send(client, message):
        try:
            await client.send(json.dumps(message, ensure_ascii=False))
            return True
        except ConnectionClosed:
            return False

    async def broadcast(self, message):
        for client in tuple(self.browsers):
            await self.send(client, message)

    async def announce_roster(self):
        event = {"type": "room_roster", "participants": self.roster(), "fleet_supported": True}
        await self.broadcast(event)
        for client in tuple(self.session_bridges):
            await self.send(client, event)

    async def publish_message(self, message):
        await self.broadcast(message)
        event = {"type": "room_event", "message": message}
        for client in tuple(self.session_bridges):
            await self.send(client, event)

    async def publish_delivery(self, message_id, agent, status):
        if self.history.set_delivery(message_id, agent, status):
            await self.broadcast({"type": "room_delivery", "id": message_id, "agent": agent, "status": status})

    def mentions(self, body, sender=None):
        names = {name.casefold(): name for name in dict.fromkeys([*self.names, *self.agents])}
        selected = []
        for match in re.finditer(r"(?m)^[ \t]*@([A-Za-z0-9_-]+)(?=[: ,\t]|\r?$)", body):
            name = names.get(match[1].casefold())
            if name and name != sender and name not in selected:
                selected.append(name)
        return selected

    def start_jobs(self, message, recipients, exchange, mode="direct", visible=True):
        bridges = {}
        for name in recipients:
            client = self.agents.get(name)
            if client is None:
                if visible:
                    message["delivery"][name] = "offline"
            else:
                if visible:
                    message["delivery"][name] = "waiting"
                self.pending[name][message["id"]] = (exchange, mode)
                bridges[name] = client
        return bridges

    async def dispatch(self, message, bridges):
        for name, client in bridges.items():
            turn = self.pending.get(name, {}).get(message["id"])
            if turn is None:
                continue
            exchange, mode = turn
            job = {
                "type": "request", "id": message["id"], "sender": message["sender"],
                "source_target": message["target"], "target": name, "body": message["body"],
                "sequence": message["sequence"], "mode": mode,
            }
            if message.get("fleet_selection"):
                job.update(message["fleet_selection"])
            if mode == "review":
                job["question"] = exchange.root["body"]
            elif mode == "final":
                job["team_notes"] = [
                    {"sender": agent, "body": note[:1600]} for agent, note in exchange.team_notes.items()
                ]
            if client not in self.session_bridges:
                job["context"] = [
                    {"sender": item["sender"], "body": item["body"][:1200]}
                    for item in self.history.snapshot()[-13:]
                    if item["id"] != message["id"] and not item.get("failed")
                ]
            if self.agents.get(name) is not client or not await self.send(client, job):
                self.pending.get(name, {}).pop(message["id"], None)
                if exchange.spokesperson == name and mode == "final":
                    exchange.spokesperson = None
                await self.publish_delivery(message["id"], name, "offline")

    async def browser_message(self, client, data):
        if data.get("type") == "fleet_jobs":
            await self.fleet_jobs(client, data)
            return
        sender, target, body = (data.get(key) for key in ("sender", "target", "body"))
        if not all(isinstance(value, str) and value.strip() for value in (sender, target, body)):
            return
        body = body.strip()
        if len(body) > MESSAGE_LIMIT:
            await self.send(client, {"type": "room_error", "body": "This message is too long."})
            return
        mentions = self.mentions(body) if target in GROUP_TARGETS else []
        is_group = target in GROUP_TARGETS and not mentions
        if mentions:
            recipients = mentions
            target = ", ".join(mentions)
        elif is_group:
            recipients = [name for name, bridge in self.agents.items() if bridge in self.group_bridges]
        else:
            recipients = [target[:64]]

        message = {
            "id": uuid4().hex, "sender": sender.strip()[:24], "target": target[:192],
            "body": body, "ts": int(time.time()), "delivery": {},
        }
        # Issue #4 P3: hand single-target DMs to the peer node hosting the
        # target when no local agent does; the peer stores, dispatches, and
        # its reply replicates back through the shared transcript.
        if not is_group and not mentions and self.peers:
            remote_target = target.strip().lstrip("@")[:64]
            locally_hosted = any(
                name.casefold() == remote_target.casefold()
                for name in self.agents
            )
            node = None if locally_hosted else self.remote_host_for(remote_target, data.get("to_node"))
            if node is not None:
                delivered = await self.forward_direct(node, message)
                message["delivery"][remote_target] = "waiting" if delivered else "offline"
                message["forwarded_to"] = node
                self.history.save(message)
                await self.publish_message(message)
                return
        exchange = Exchange(message, tuple(recipients) if is_group else ())
        bridges = self.start_jobs(message, recipients, exchange, mode="consult" if is_group else "direct")
        self.history.save(message)
        await self.publish_message(message)
        await self.dispatch(message, bridges)

    async def browser(self, client):
        from library_appearance import appearance
        self.browsers.add(client)
        try:
            await self.send(client, {
                "type": "room_snapshot", "appearance": appearance(), "messages": self.history.snapshot(), "participants": self.roster(),
                "fleet_supported": True,
            })
            async for data in self.read_messages(client):
                async with self.turn_lock:
                    await self.browser_message(client, data)
        finally:
            self.browsers.discard(client)

    def agent_result(self, message):
        target = message["target"]
        status = message["delivery"].get(target, "interrupted")
        result = {
            "type": "agent_result", "id": message["id"], "sender": message["sender"],
            "target": target, "status": status,
        }
        if status in {"replied", "failed"}:
            reply = self.history.direct_reply(message["id"], target)
            if reply:
                result["reply"] = {"sender": reply["sender"], "body": reply["body"]}
        return result

    async def agent_request(self, request):
        sender, token = request.get("agent"), request.get("token")
        expected = self.agent_hashes.get(sender) if isinstance(sender, str) else None
        if not expected or not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token):
            return {"type": "agent_error", "body": "Unknown agent credential."}
        if not hmac.compare_digest(hashlib.sha256(token.encode("ascii")).hexdigest(), expected):
            return {"type": "agent_error", "body": "Unknown agent credential."}
        message_id = request.get("id")
        if not isinstance(message_id, str) or not re.fullmatch(r"[0-9a-f]{32}", message_id):
            return {"type": "agent_error", "body": "A 32-digit hexadecimal message ID is required."}
        existing = self.history.find(message_id)
        owned = existing and existing.get("agent_originated") is True and existing["sender"] == sender
        if request.get("type") == "result":
            if owned:
                return self.agent_result(existing)
            return {"type": "agent_error", "body": "Message not found for this agent."}
        if request.get("type") != "send":
            return {"type": "agent_error", "body": "Unknown agent request type."}
        target, body = request.get("target"), request.get("body")
        names = {name.casefold(): name for name in self.names}
        target = names.get(target.casefold()) if isinstance(target, str) else None
        if target is None or target == sender or not isinstance(body, str) or not body.strip() or len(body) > MESSAGE_LIMIT:
            return {"type": "agent_error", "body": "Choose another configured node and enter a message up to 8,000 characters."}
        body = body.strip()
        if existing:
            if owned and existing["target"] == target and existing["body"] == body:
                return self.agent_result(existing)
            return {"type": "agent_error", "body": "Message ID already in use."}
        message = {
            "id": message_id, "sender": sender, "target": target, "body": body,
            "ts": int(time.time()), "delivery": {}, "agent_originated": True,
        }
        bridges = self.start_jobs(message, [target], Exchange(message))
        self.history.save(message)
        await self.publish_message(message)
        await self.dispatch(message, bridges)
        return self.agent_result(self.history.find(message_id))

    async def agent_client(self, client):
        messages = self.read_messages(client)
        try:
            async with asyncio.timeout(8):
                request = await anext(messages, None)
        except TimeoutError:
            return
        if request is not None:
            async with self.turn_lock:
                result = await self.agent_request(request)
            await self.send(client, result)

    async def sync_bridge(self, client, hello):
        cursor = hello.get("cursor")
        if (
            hello.get("room_id") != self.history.room_id or type(cursor) is not int
            or not 0 <= cursor <= self.history.last_sequence
        ):
            cursor = 0
        if not await self.send(client, {"type": "room_identity", "room_id": self.history.room_id}):
            return False
        while page := self.history.events_after(cursor):
            if not await self.send(client, {"type": "room_sync", "messages": page}):
                return False
            cursor = page[-1]["sequence"]
        return True

    def discussing(self, exchange, name):
        return any(
            owner is exchange and mode in {"consult", "review"}
            for owner, mode in self.pending.get(name, {}).values()
        )

    async def review_notes(self, exchange):
        if exchange.finished or exchange.spokesperson is not None or exchange.grace_expired:
            return
        for name, note in exchange.latest_note.items():
            if (
                name not in exchange.reviewed and note["sequence"] > exchange.read_through.get(name, 0)
                and not self.discussing(exchange, name) and self.agents.get(name) in self.group_bridges
            ):
                exchange.reviewed.add(name)
                await self.dispatch(note, self.start_jobs(note, [name], exchange, mode="review", visible=False))

    async def close_consultation(self, exchange):
        async with self.turn_lock:
            exchange.grace_expired = True
            await self.choose_spokesperson(exchange)

    async def choose_spokesperson(self, exchange):
        if exchange.finished or exchange.spokesperson is not None or not exchange.votes:
            return
        busy = {name for name in exchange.members if self.discussing(exchange, name)}
        if busy and not exchange.grace_expired:
            return
        counts = Counter(exchange.votes.values())
        candidates = [
            name for name in (*counts, *exchange.votes)
            if name not in busy and name not in exchange.attempted and self.agents.get(name) in self.group_bridges
        ]
        while candidates and exchange.spokesperson is None:
            name = max(candidates, key=lambda n: counts[n])
            exchange.spokesperson = name
            exchange.attempted.add(name)
            await self.dispatch(
                exchange.root, self.start_jobs(exchange.root, [name], exchange, mode="final", visible=False),
            )
            candidates = [candidate for candidate in candidates if candidate != name]

    async def accept_consultation(self, exchange, mode, name, reply_to, data):
        reported = data.get("seen_through")
        if type(reported) is int:
            exchange.read_through[name] = max(
                exchange.read_through.get(name, 0), min(reported, self.history.last_sequence),
            )
        if data.get("failed") is True:
            if mode == "consult":
                await self.publish_delivery(reply_to, name, "unavailable")
        elif data.get("type") == "pass":
            if mode == "consult":
                await self.publish_delivery(reply_to, name, "passed")
        else:
            body = data["body"][:MESSAGE_LIMIT]
            nominee = data.get("nominee")
            exchange.votes[name] = nominee if nominee in exchange.members else name
            notes = exchange.team_notes.setdefault(name, "")
            exchange.team_notes[name] = (notes[:750] + "\n" + body[:840]).strip() if notes else body[:1600]
            note = {
                "id": uuid4().hex, "type": "discussion", "sender": name, "target": "Team discussion",
                "body": body, "discussion_of": exchange.root["id"], "ts": int(time.time()), "delivery": {},
            }
            self.history.save(note)
            await self.publish_message(note)
            if mode == "consult":
                await self.publish_delivery(reply_to, name, "contributed")
            for peer in exchange.members:
                if peer != name:
                    exchange.latest_note[peer] = note
            if exchange.timer is None:
                exchange.timer = asyncio.get_running_loop().call_later(
                    SYNTHESIS_GRACE, lambda: asyncio.create_task(self.close_consultation(exchange)),
                )
        await self.review_notes(exchange)
        await self.choose_spokesperson(exchange)

    async def accept_reply(self, client, name, data):
        reply_to, body, kind = data.get("reply_to"), data.get("body"), data.get("type")
        if not isinstance(reply_to, str) or kind not in {"reply", "pass"}:
            return
        turn = self.pending[name].get(reply_to)
        if turn is None:
            return
        exchange, mode = turn
        if kind == "pass":
            if mode not in {"consult", "review"}:
                return
        elif not isinstance(body, str) or not body.strip():
            return
        del self.pending[name][reply_to]
        if mode in {"consult", "review"}:
            await self.accept_consultation(exchange, mode, name, reply_to, data)
            return

        failed = data.get("failed") is True
        if mode == "final":
            if failed:
                exchange.spokesperson = None
                await self.choose_spokesperson(exchange)
                return
            exchange.finished = True
            if exchange.timer:
                exchange.timer.cancel()

        body = body[:MESSAGE_LIMIT]
        recipients = []
        if mode == "direct" and not failed and client in self.session_bridges and not exchange.root.get("fleet_selection"):
            mentioned = [agent for agent in self.mentions(body, sender=name)
                         if self.agents.get(agent) in self.session_bridges]
            recipients = mentioned[:exchange.remaining_handoffs]
            exchange.remaining_handoffs -= len(recipients)
        result = {
            "id": uuid4().hex, "type": "reply", "sender": name,
            "target": ", ".join(recipients) or "@all", "body": body,
            "reply_to": reply_to, "ts": int(time.time()), "failed": failed, "delivery": {},
        }
        bridges = self.start_jobs(result, recipients, exchange)
        status = "failed" if failed else "replied"
        updated = self.history.with_delivery(reply_to, name, status)
        self.history.save(*([updated, result] if updated is not None else [result]))
        await self.publish_message(result)
        if updated is not None:
            await self.broadcast({"type": "room_delivery", "id": reply_to, "agent": name, "status": status})
        await self.dispatch(result, bridges)

    async def bridge(self, client):
        name = None
        messages = self.read_messages(client)
        try:
            async with asyncio.timeout(10):
                hello = await anext(messages, {})
            requested = hello.get("name")
            if (
                hello.get("type") != "presence" or not isinstance(requested, str)
                or not requested.strip() or len(requested) > 64 or requested.startswith("@")
                or (self.names and requested not in self.names) or requested in self.agents
            ):
                await client.close(1008, "Bridge name unavailable")
                return
            # Issue #4 piece P4: credential-gated join. When the room
            # configures participant identities, a name with a digest must
            # prove its credential (hello frame or Bearer header) and a
            # credential for an unlisted name is refused — the gate runs
            # before sync_bridge so a rejected joiner never sees history.
            if self.identities:
                digest = self.identities.get(requested.strip().casefold())
                credential = hello.get("credential")
                if not isinstance(credential, str) or not credential:
                    authorization = client.request.headers.get("Authorization", "")
                    credential = authorization[7:] if authorization.startswith("Bearer ") else ""
                if (digest is not None and not matches_identity(digest, credential)) or (
                    digest is None and credential
                ):
                    LOG.warning("Bridge %s refused: invalid or missing room credential", requested)
                    await client.close(1008, "Bridge credential required")
                    return
            room_protocol = hello.get("room_protocol")
            shared_session = room_protocol in (2, 3)
            if shared_session and not await self.sync_bridge(client, hello):
                return
            if requested in self.agents:
                await client.close(1008, "Bridge name unavailable")
                return
            name = requested
            self.agents[name] = client
            self.pending[name] = {}
            if shared_session:
                self.session_bridges.add(client)
            if room_protocol == 3:
                self.group_bridges.add(client)
            LOG.info("bridge online: %s (room protocol %s)", name, room_protocol if shared_session else 1)
            await self.announce_roster()
            async for data in messages:
                async with self.turn_lock:
                    if data.get("type") in {"fleet_catalog", "fleet_work"} and shared_session:
                        await self.update_fleet(name, data)
                    else:
                        await self.accept_reply(client, name, data)
        except TimeoutError:
            await client.close(1008, "Bridge did not register")
        finally:
            if name is not None:
                del self.agents[name]
                self.fleet.pop(name, None)
                self.session_bridges.discard(client)
                self.group_bridges.discard(client)
                pending = self.pending.pop(name)
                LOG.info("bridge offline: %s", name)
                async with self.turn_lock:
                    for message_id, (exchange, mode) in pending.items():
                        if mode == "final":
                            exchange.spokesperson = None
                        await self.publish_delivery(message_id, name, "interrupted")
                        await self.choose_spokesperson(exchange)
                    await self.announce_roster()

    @staticmethod
    async def read_messages(client):
        try:
            async for raw in client:
                try:
                    data = json.loads(raw)
                except (UnicodeError, ValueError, TypeError):
                    continue
                if isinstance(data, dict):
                    yield data
        except ConnectionClosed:
            pass

    async def connect(self, client):
        path = urlsplit(client.request.path).path
        if path == "/ws/agent":
            await self.agent_client(client)
        elif client.request.headers.get("Origin") or path == "/ws/android":
            await self.browser(client)
        else:
            await self.bridge(client)


class Web:
    def __init__(self, history, ui, ws_port, room=None):
        self.history = history
        self.room = room
        self.ui = ui.replace(b"__HERMES_WS_PORT__", str(ws_port or "").encode("ascii"))

    def response(self, path, query=None, headers=None):
        if path == "/":
            return HTTPStatus.OK, "text/html; charset=utf-8", self.ui
        if path == "/api/messages":
            messages = self.history.snapshot()
            body = json.dumps({"messages": messages, "count": len(messages)}).encode("utf-8")
            return HTTPStatus.OK, "application/json", body
        if path == "/health":
            return HTTPStatus.OK, "text/plain; charset=utf-8", b"ok\n"
        if path == "/mesh/room":
            return self.mesh_room(query, headers)
        return HTTPStatus.NOT_FOUND, "text/plain; charset=utf-8", b"Not found\n"

    def mesh_room(self, query, headers):
        """GET /mesh/room — peer catch-up page + presence (issue #4 P3).

        Bearer-token authorized against this room's peer config; pages are
        served by History.peer_page so peers resume from persisted cursors
        and detect epoch resets / retention gaps.
        """
        room = self.room
        if room is None or not room.peers:
            return HTTPStatus.NOT_FOUND, "text/plain; charset=utf-8", b"Not found\n"
        source = authorized_peer(room.peers, (headers or {}).get("Authorization", ""))
        if source is None:
            return (HTTPStatus.UNAUTHORIZED, "application/json",
                    json.dumps({"error": "unauthorized"}).encode("utf-8"))
        query = query or {}
        try:
            after = int(query.get("after", ["0"])[0])
            if not 0 <= after <= 2**63 - 1:
                raise ValueError
        except (ValueError, IndexError):
            return (HTTPStatus.BAD_REQUEST, "application/json",
                    json.dumps({"error": "invalid cursor"}).encode("utf-8"))
        epoch = query.get("epoch", [""])[0]
        page = room.history.peer_page(source, after, epoch)
        page = {**page, "presence": room.presence_snapshot(), "node": room.node}
        return HTTPStatus.OK, "application/json", json.dumps(page, ensure_ascii=False).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        status, content_type, body = self.server.web.response(
            url.path, query=parse_qs(url.query), headers=self.headers,
        )
        self.send_response(status)
        for key, value in response_headers(content_type, body).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        url = urlsplit(self.path)
        room = getattr(self.server, "room", None)
        if url.path != "/mesh/direct" or room is None or not room.peers:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        source = authorized_peer(room.peers, self.headers.get("Authorization", ""))
        if source is None:
            self.send_error(HTTPStatus.UNAUTHORIZED)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return
            message = json.loads(self.rfile.read(size))
            if not isinstance(message, dict):
                raise ValueError
        except (ValueError, OSError):
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        loop = getattr(self.server, "mesh_loop", None)
        if loop is None:
            self.send_error(HTTPStatus.SERVICE_UNAVAILABLE)
            return
        try:
            result = asyncio.run_coroutine_threadsafe(
                room.deliver_direct(source, message), loop,
            ).result(5)
        except (TimeoutError, OSError):
            self.send_error(HTTPStatus.GATEWAY_TIMEOUT)
            return
        body = json.dumps({"delivered": bool(result)}).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        for key, value in response_headers("application/json", body).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)


class DownloadHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_apk(include_body=True)

    def do_HEAD(self):
        self.send_apk(include_body=False)

    def send_apk(self, include_body):
        if self.headers.get_all("Tailscale-User-Login") != [self.server.owner]:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        url = urlsplit(self.path)
        if url.path not in {"/", "/download/the-library.apk", "/download/open-swarm.apk", "/download/hermes-mesh.apk"}:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        private_edition = parse_qs(url.query).get("edition") == ["private"]
        apk_path = self.server.private_apk_path if private_edition else self.server.apk_path
        if apk_path is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        filename = "The-Library-Private.apk" if private_edition else "The-Library.apk"
        try:
            apk = apk_path.open("rb")
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        with apk:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/vnd.android.package-archive")
            self.send_header("Content-Length", str(os.fstat(apk.fileno()).st_size))
            self.send_header("Content-Disposition", "attachment; filename=" + filename)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if include_body:
                try:
                    shutil.copyfileobj(apk, self.wfile)
                except (BrokenPipeError, ConnectionResetError):
                    pass


def response_headers(content_type, body):
    return {
        "Content-Type": content_type, "Content-Length": str(len(body)),
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
    }


def handshake(host, port, web=None, proxy_origin=None, tailscale_user=None):
    def process_request(connection, request):
        if tailscale_user and request.headers.get_all("Tailscale-User-Login") != [tailscale_user]:
            return connection.respond(HTTPStatus.FORBIDDEN, "This room is private\n")

        url = urlsplit(request.path)
        path = url.path
        if path not in {"/ws", "/ws/android", "/ws/agent", "/"} or not request.headers.get("Upgrade"):
            if web is None:
                return connection.respond(HTTPStatus.NOT_FOUND, "WebSocket endpoint: /ws\n")
            # Peer federation (issue #4 P3): /mesh/room must see the query
            # string and the bearer token even when served behind the proxy.
            status, content_type, body = web.response(
                path, query=parse_qs(url.query), headers=request.headers,
            )
            response = connection.respond(status, "")
            response.body = body
            for key, value in response_headers(content_type, body).items():
                if key in response.headers:
                    del response.headers[key]
                response.headers[key] = value
            return response

        origins = request.headers.get_all("Origin")
        if not origins:
            return None
        if proxy_origin:
            allowed = origins == [proxy_origin]
        else:
            hosts = {host.lower()}
            if host == "127.0.0.1":
                hosts.add("localhost")
            allowed = len(origins) == 1 and origins[0] in {
                f"http://{name}{':' + str(port) if port != 80 else ''}" for name in hosts
            }
        if not allowed:
            return connection.respond(HTTPStatus.FORBIDDEN, "Unexpected browser origin\n")
        return None

    return process_request


async def run(args, ui, history):
    node, peers, identities = ("local", {}, {})
    if args.mesh_config:
        node, peers, identities = mesh_config(args.mesh_config)
    if peers and args.host in ("0.0.0.0", "::"):
        raise ValueError("Bind a federated room to the machine's Tailscale IP")
    room = Room(history, args.agent, args.agent_hashes, node=node, peers=peers, identities=identities)
    proxy_mode = args.proxy_origin is not None
    ws_port = args.port if proxy_mode else (args.ws_port or args.port + 1)
    web = Web(history, ui, None if proxy_mode else ws_port, room=room)
    process_request = handshake(
        args.host, args.port, web if proxy_mode else None, args.proxy_origin, args.tailscale_user,
    )
    if os.getenv("LIBRARY_APPEARANCE_FILE"):
        from library_appearance import follow
        room.appearance_task = asyncio.create_task(follow(room))
    async with serve(room.connect, args.host, ws_port, process_request=process_request, max_size=128_000):
        if proxy_mode:
            LOG.info("room on %s:%d behind %s", args.host, args.port, args.proxy_origin)
            sync_task = asyncio.create_task(room.sync()) if peers else None
            if args.android_apk is None:
                try:
                    await asyncio.get_running_loop().create_future()
                finally:
                    if sync_task is not None:
                        sync_task.cancel()
            else:
                with ThreadingHTTPServer(("127.0.0.1", args.android_download_port), DownloadHandler) as downloads:
                    downloads.owner = args.tailscale_user
                    downloads.apk_path = args.android_apk
                    downloads.private_apk_path = args.android_private_apk
                    worker = threading.Thread(target=downloads.serve_forever, daemon=True)
                    worker.start()
                    try:
                        await asyncio.get_running_loop().create_future()
                    finally:
                        downloads.shutdown()
                        worker.join()
                        if sync_task is not None:
                            sync_task.cancel()
            return
        with ThreadingHTTPServer((args.host, args.port), Handler) as httpd:
            httpd.web = web
            httpd.room = room
            httpd.mesh_loop = asyncio.get_running_loop()
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            sync_task = asyncio.create_task(room.sync()) if peers else None
            LOG.info("room on %s (HTTP %d, WebSocket %d)%s", args.host, args.port, ws_port,
                     f" federated with {', '.join(sorted(peers))}" if peers else "")
            try:
                await asyncio.get_running_loop().create_future()
            finally:
                if sync_task is not None:
                    sync_task.cancel()
                httpd.shutdown()
                worker.join()


def main():
    parser = argparse.ArgumentParser(description="The Library room")
    parser.add_argument("--port", type=int, default=int(os.environ.get("HERMES_CHAT_PORT", "8123")))
    parser.add_argument("--ws-port", type=int, help="WebSocket port (standalone default: --port + 1)")
    parser.add_argument("--host", default=os.environ.get("HERMES_CHAT_HOST", "127.0.0.1"))
    parser.add_argument("--history", type=Path, help="Archive room messages in this SQLite file")
    parser.add_argument("--mesh-config", help="Peer federation config JSON (node/peers/participants); enables sync + /mesh endpoints")
    parser.add_argument("--agent", action="append", default=[], help="Known bridge name. Repeat per agent.")
    parser.add_argument("--proxy-origin", help="Serve HTTP and WebSockets on one loopback port behind this origin")
    parser.add_argument("--tailscale-user", default=os.environ.get("HERMES_CHAT_TAILSCALE_USER"))
    parser.add_argument("--android-apk", type=Path, help="Serve this APK to the authorized Tailscale account")
    parser.add_argument("--android-private-apk", type=Path, help="Optional side-by-side Android APK")
    parser.add_argument("--android-download-port", type=int, default=18125)
    args = parser.parse_args()
    if args.android_private_apk is not None and args.android_apk is None:
        parser.error("--android-private-apk requires --android-apk")
    if args.android_apk is not None and not args.proxy_origin:
        parser.error("Android downloads require private proxy mode")
    if args.proxy_origin:
        if args.host != "127.0.0.1" or args.ws_port is not None or not args.tailscale_user:
            parser.error("proxy mode requires loopback, one port, and an allowed Tailscale user")
        args.proxy_origin = args.proxy_origin.rstrip("/")
    elif args.tailscale_user:
        parser.error("Tailscale identity requires proxy mode")
    elif not 1 <= (args.ws_port or args.port + 1) <= 65535 or args.ws_port == args.port:
        parser.error("HTTP and WebSocket ports must be distinct and between 1 and 65535")
    if not 1 <= args.port <= 65535:
        parser.error("invalid HTTP port")
    if args.mesh_config:
        try:
            mesh_config(args.mesh_config)
        except (OSError, ValueError, KeyError, TypeError) as error:
            parser.error(f"Cannot load mesh config: {error}")

    args.agent_hashes = {}
    agent_credentials = ASSETS / "agent-key-hashes.json"
    if agent_credentials.is_file():
        try:
            hashes = json.loads(agent_credentials.read_text(encoding="utf-8"))
            if not args.proxy_origin or not isinstance(hashes, dict) or any(
                name not in args.agent or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                for name, digest in hashes.items()
            ):
                raise ValueError("Expected named agent credentials on a private room")
            args.agent_hashes = hashes
        except (OSError, ValueError) as error:
            parser.error(f"Cannot load agent credentials: {error}")

    ui_path = ASSETS / "ui_11551038.html"
    if not ui_path.is_file():
        ui_path = ASSETS / "ui.html"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    history = History(args.history)
    try:
        asyncio.run(run(args, ui_path.read_bytes(), history))
    except KeyboardInterrupt:
        pass
    finally:
        history.close()


if __name__ == "__main__":
    main()
