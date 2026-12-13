"""Jarvis joins the private room as a direct target. No room history or group triggers."""
import asyncio
import json
import os
import time
import uuid
from pathlib import Path
from .concierge import respond


def delegate(target, task, timeout=300):
    from websockets.sync.client import connect
    path = Path(os.environ["LIBRARY_MESH_CREDENTIAL"]).expanduser()
    conf = json.loads(path.read_text())
    payload = {"type": "send", "id": uuid.uuid4().hex, "agent": conf["agent"],
               "token": conf["token"], "target": target, "body": task}
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with connect(conf["url"], open_timeout=8, close_timeout=2, proxy=None) as ws:
            ws.send(json.dumps(payload))
            res = json.loads(ws.recv(timeout=12))
        if res.get("status") == "replied" and res.get("reply", {}).get("body"):
            return {"receipt": payload["id"], "peer": target, "result": res["reply"]["body"]}
        if res.get("status") != "waiting":
            return {"error": res.get("body") or res.get("status") or "No response", "receipt": payload["id"]}
        payload["type"] = "result"
        time.sleep(2)
    return {"error": "Peer response timed out", "receipt": payload["id"]}


def addressed(packet, name):
    return (packet.get("type") == "request" and packet.get("mode", "direct") == "direct"
            and packet.get("target") == packet.get("source_target") == name
            and bool(packet.get("id") and str(packet.get("body", "")).strip()))


async def handle(ws, desk, packet):
    key = packet["id"]
    try:
        answer = await asyncio.to_thread(respond, desk, packet["body"], "mesh", key)
        failed = False
        if "job" in answer:
            # Bound the poll by the job deadline (plus grace): a stuck or
            # dead worker must not hang the mesh reply forever.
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


async def bridge(desk):
    from websockets.asyncio.client import connect
    name = os.getenv("LIBRARY_MESH_NAME", "Jarvis")
    url = os.environ["LIBRARY_MESH_URL"]
    delay = 1
    while True:
        pending = set()
        try:
            async with connect(url, open_timeout=10, close_timeout=3, proxy=None) as ws:
                await ws.send(json.dumps({"type": "presence", "name": name}))
                await asyncio.sleep(.4)
                await (await ws.ping())
                desk.mesh, delay = "Online", 1
                async for raw in ws:
                    packet = json.loads(raw)
                    if addressed(packet, name):
                        task = asyncio.create_task(handle(ws, desk, packet))
                        pending.add(task)
                        task.add_done_callback(pending.discard)
        except Exception as exc:
            desk.mesh = "Retrying · " + type(exc).__name__
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        await asyncio.sleep(delay)
        delay = min(30, delay * 2)
