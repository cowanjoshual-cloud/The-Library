"""The Library mesh: its own room hub, built in. No external room server.

Jarvis joins the hub as a direct target (the bridge client below); other
nodes — the annex, phones, a second Library — join the same hub over
websocket and exchange the same small JSON protocol:

  presence  {"type":"presence","name":X}                 -> welcome + roster
  request   {"type":"request","id":..,"target":X,
             "source_target":X,"mode":"direct","body":..}
            -> delivered to the named peer; its reply comes back as
               {"type":"reply","reply_to":id,"body":..,"failed":bool}
  post      {"type":"post","target":X,"body":..}          -> fire-and-forget
               letter delivery; ack {"type":"posted","ok":bool}

The legacy android shape is kept on /api/mesh/ws/android: on connect the
hub sends a snapshot {"participants":[...],"appearance":{...}}, and a
{"sender":..,"target":"Jarvis","body":..} message is answered by Jarvis
and broadcast as {"sender":"Jarvis","body":..,"failed":..}.
"""
import asyncio
import json
import os
import time
import uuid
from collections import deque
from .concierge import respond

JARVIS_NAME = "Jarvis"


def hub_url():
    """Where the Library's own hub listens (loopback; override for tests
    or a second Library instance acting as hub host)."""
    return os.getenv("LIBRARY_MESH_URL") or "ws://127.0.0.1:%s/api/mesh/ws" % os.getenv("LIBRARY_PORT", "8765")


def delegate(target, task, timeout=300):
    from websockets.sync.client import connect
    payload = {"type": "request", "id": uuid.uuid4().hex,
               "target": target, "source_target": target,
               "mode": "direct", "body": task}
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with connect(hub_url(), open_timeout=8, close_timeout=2, proxy=None) as ws:
            ws.send(json.dumps({"type": "presence", "name": "__delegate__"}))
            ws.recv(timeout=12)
            ws.send(json.dumps(payload))
            res = json.loads(ws.recv(timeout=12))
        if res.get("type") == "reply" and res.get("body"):
            return {"receipt": payload["id"], "peer": target, "result": res["body"]}
        return {"error": res.get("body") or res.get("type") or "No response",
                "receipt": payload["id"]}
    return {"error": "Peer response timed out", "receipt": payload["id"]}


def addressed(packet, name):
    return (packet.get("type") == "request" and packet.get("mode", "direct") == "direct"
            and packet.get("target") == name and packet.get("source_target") != "@all"
            and bool(packet.get("id") and str(packet.get("body", "")).strip()))


async def handle(ws, desk, packet):
    key = packet["id"]
    try:
        answer = await asyncio.to_thread(respond, desk, packet["body"], "mesh", key)
        failed = False
        if "job" in answer:
            poll_end = time.monotonic() + 3600
            while True:
                with desk.cv:
                    job = desk.store.get(answer["job"])
                if job is None:
                    answer = {"final_answer": "That job could not be found."}
                    failed = True
                    break
                if job["status"] in ("done", "failed", "expired"):
                    answer = job["result"] or {"final_answer": "This job expired."}
                    failed = job["status"] != "done"
                    break
                if time.monotonic() > poll_end or (
                        job.get("deadline") and time.time() > float(job["deadline"]) + 60):
                    answer = {"final_answer": "That job did not finish before its deadline."}
                    failed = True
                    break
                await asyncio.sleep(.5)
        body = answer["final_answer"]
    except Exception as exc:
        failed, body = True, f"Jarvis could not finish this request ({type(exc).__name__})."
    await ws.send(json.dumps({"type": "reply", "reply_to": key, "id": uuid.uuid4().hex,
                              "failed": failed, "body": body[:8000]}))


class Hub:
    """In-process room: peers by name, replies routed by request id."""

    def __init__(self, desk):
        self.desk = desk
        self.peers = {}
        self.models = {}  # peer name -> advertised model ids (RD-L6)
        self.pending = {}
        self.android = set()
        self.history = deque(maxlen=200)

    def _status(self):
        names = sorted(n for n, t in self.peers.items() if t and not n.startswith("__"))
        self.desk.mesh = "Online · Library mesh" + (
            f" ({', '.join(names)})" if names else "")
        return self.desk.mesh

    def roster(self):
        names = set(self.peers) | {JARVIS_NAME}
        return [{"name": n, "online": bool(self.peers.get(n)) or n == JARVIS_NAME,
                 "models": list(self.models.get(n, []))}
                for n in sorted(names)]

    async def close_all(self):
        """Close every open peer connection so uvicorn's shutdown drain
        doesn't block on a WebSocket a client never closes: previously a
        live /api/mesh/ws socket made 'Shutting down ... Waiting for
        connections to close' run the full TimeoutStopSec (30s) until
        systemd SIGKILLed the service (15:11 CST, result=timeout, every
        restart with a connected client hung). Closing here lets the drain
        finish in seconds; close_timeout on the client side is handled by
        the bridge's own reconnect loop."""
        transports = []
        for name in list(self.peers):
            for t in list(self.peers[name]):
                transports.append(t)
            self.peers[name].clear()
        for t in list(self.android):
            transports.append(t)
        self.android.clear()
        self.models.clear()
        for t in transports:
            try:
                await t.close()
            except Exception:
                pass
        self._status()

    async def _send(self, transport, payload):
        try:
            await transport.send(json.dumps(payload))
        except Exception:
            pass

    async def serve_conn(self, transport, android=False):
        name = None
        try:
            if android:
                self.android.add(transport)
                from .theme import Theme
                appearance = Theme(self.desk.lib).read() if getattr(self.desk, "lib", None) else {}
                await self._send(transport, {"participants": self.roster(),
                                             "appearance": appearance})
            async for raw in transport:
                try:
                    packet = json.loads(raw)
                except Exception:
                    continue
                if android:
                    await self._android_packet(transport, packet)
                    continue
                name = await self._packet(transport, packet, name)
        except Exception:
            pass
        finally:
            if name:
                self.peers.get(name, set()).discard(transport)
                self.models.pop(name, None)
                self._status()
            self.android.discard(transport)

    async def _packet(self, transport, packet, name):
        kind = packet.get("type")
        if kind == "presence":
            name = str(packet.get("name") or "peer")
            self.peers.setdefault(name, set()).add(transport)
            # RD-L6: a peer may advertise the models it serves. Presence is
            # the advertisement point; an absent or empty list clears it.
            offered = packet.get("models")
            if isinstance(offered, list):
                self.models[name] = [str(m).strip() for m in offered if str(m).strip()][:16]
            else:
                self.models.pop(name, None)
            self._status()
            await self._send(transport, {"type": "welcome", "participants": self.roster(),
                                         "mesh": "library"})
        elif kind == "request":
            target = packet.get("target")
            rid = packet.get("id")
            if rid:
                self.pending[rid] = transport
            delivered = False
            for peer_transport in list(self.peers.get(target, ())):
                await self._send(peer_transport, packet)
                delivered = True
            if not delivered:
                self.pending.pop(rid, None)
                await self._send(transport, {"type": "reply", "reply_to": rid,
                                             "failed": True,
                                             "body": f"{target} is not on the mesh right now."})
        elif kind == "reply":
            requester = self.pending.pop(packet.get("reply_to"), None)
            if requester is not None:
                await self._send(requester, packet)
        elif kind == "post":
            target = packet.get("target")
            body = str(packet.get("body", ""))[:8000]
            self.history.append({"target": target, "body": body, "ts": time.time()})
            delivered = False
            for peer_transport in list(self.peers.get(target, ())):
                await self._send(peer_transport, {"type": "post", "target": target, "body": body})
                delivered = True
            await self._send(transport, {"type": "posted", "ok": delivered, "target": target})
        return name

    async def _android_packet(self, transport, packet):
        body = str(packet.get("body", "")).strip()
        if packet.get("target") == JARVIS_NAME and body:
            try:
                answer = await asyncio.to_thread(
                    respond, self.desk, body, "mesh", packet.get("id") or uuid.uuid4().hex)
                text, failed = answer.get("final_answer", ""), False
                if "job" in answer:
                    text = answer.get("final_answer", "Sent to the Librarian.")
            except Exception as exc:
                text, failed = f"Jarvis could not finish this request ({type(exc).__name__}).", True
            event = {"sender": JARVIS_NAME, "body": text, "failed": failed}
            for other in list(self.android):
                await self._send(other, event)


class _FastAPITransport:
    """Adapt a FastAPI WebSocket to the (send / async-iterate) transport shape."""

    def __init__(self, ws):
        self.ws = ws

    async def send(self, text):
        await self.ws.send_text(text)

    async def close(self):
        try:
            await self.ws.close()
        except Exception:
            pass

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        while True:
            yield await self.ws.receive_text()


_hub = None


def mount(app, desk):
    """Attach the hub to the Library app itself: /api/mesh/ws (+ /android)."""
    global _hub
    from fastapi import WebSocket
    _hub = Hub(desk)
    desk.mesh = _hub._status()

    @app.websocket("/api/mesh/ws")
    async def _ws(websocket: WebSocket):
        await websocket.accept()
        await _hub.serve_conn(_FastAPITransport(websocket))

    @app.websocket("/api/mesh/ws/android")
    async def _ws_android(websocket: WebSocket):
        await websocket.accept()
        await _hub.serve_conn(_FastAPITransport(websocket), android=True)

    return _hub


def current_hub():
    return _hub


async def bridge(desk):
    """Jarvis joins the Library's own hub as its direct target."""
    name = os.getenv("LIBRARY_MESH_NAME", JARVIS_NAME)
    url = hub_url()
    delay = 1
    while True:
        pending = set()
        try:
            from websockets.asyncio.client import connect
            async with connect(url, open_timeout=10, close_timeout=3, proxy=None) as ws:
                await ws.send(json.dumps({"type": "presence", "name": name}))
                await asyncio.sleep(.4)
                await ws.ping()
                desk.mesh, delay = "Online", 1
                async for raw in ws:
                    packet = json.loads(raw)
                    if packet.get("type") == "welcome":
                        continue
                    if addressed(packet, name):
                        task = asyncio.create_task(handle(ws, desk, packet))
                        pending.add(task)
                        task.add_done_callback(pending.discard)
        except Exception as exc:
            if _hub is not None:
                desk.mesh = _hub._status()
            else:
                desk.mesh = "Retrying · " + type(exc).__name__
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        await asyncio.sleep(delay)
        delay = min(30, delay * 2)
