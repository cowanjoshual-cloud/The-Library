"""Connect an active ChatGPT Work session to direct The Library requests."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

from websockets.asyncio.client import connect

DEFAULT_SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR") or Path.home() / ".local/run") / "agent-mesh-work" / "room.sock"


async def run_room(args):
    path = args.socket
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.stat().st_mode & 0o077 or path.parent.stat().st_uid != os.getuid():
        raise ValueError("Use a socket directory owned by this user with mode 0700")
    if path.exists():
        try:
            _, probe = await asyncio.open_unix_connection(path)
        except ConnectionRefusedError:
            pass  # asyncio replaces a stale Unix socket at startup.
        else:
            probe.close()
            await probe.wait_closed()
            raise ValueError("A Work room session is already using this socket")
    token = os.environ.get("HERMES_CHAT_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else None
    async with connect(args.url, additional_headers=headers, open_timeout=10) as room:
        # Protocol 1 receives addressed turns without downloading room history.
        await room.send(json.dumps({"type": "presence", "name": args.name}))
        pending = {}

        async def handle(reader, writer):
            try:
                request = json.loads(await asyncio.wait_for(reader.readline(), 10))
                if request["op"] == "inbox":
                    result = list(pending.values())
                elif request["op"] == "reply":
                    key, body = request["id"], request["body"]
                    if key not in pending or not isinstance(body, str) or not 0 < len(body.strip()) <= 8000:
                        raise ValueError("Expected a pending request and a reply of 1 to 8000 characters")
                    item = pending.pop(key)
                    try:
                        await room.send(json.dumps({"type": "reply", "id": uuid4().hex, "reply_to": key, "body": body.strip()}))
                    except Exception:
                        pending[key] = item
                        raise
                    result = {"submitted": key}
                else:
                    raise ValueError("Unknown operation")
            except Exception as exc:
                result = {"error": str(exc)}
            try:
                writer.write(json.dumps(result).encode() + b"\n")
                await writer.drain()
            finally:
                writer.close()

        server = await asyncio.start_unix_server(handle, path=path, limit=128 * 1024)
        try:
            async with server:
                async for raw in room:
                    packet = json.loads(raw)
                    if packet.get("type") == "request" and packet.get("target") == args.name:
                        if packet.get("mode", "direct") == "direct" and packet.get("source_target") == args.name:
                            pending[packet["id"]] = {k: packet[k] for k in ("id", "sender", "body")}
                        else:
                            await room.send(json.dumps({"type": "reply", "id": uuid4().hex, "reply_to": packet["id"],
                                                        "failed": True, "body": "Address ChatGPT Work directly."}))
        finally:
            path.unlink(missing_ok=True)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", type=Path, default=DEFAULT_SOCKET)
    sub = parser.add_subparsers(dest="op", required=True)
    join = sub.add_parser("join")
    join.add_argument("--url", required=True)
    join.add_argument("--name", default="ChatGPT-Work")
    sub.add_parser("inbox")
    sub.add_parser("reply").add_argument("id")
    args = parser.parse_args()
    if args.op == "join":
        await run_room(args)
        return
    payload = {"op": args.op}
    if args.op == "reply":
        payload.update(id=args.id, body=sys.stdin.read())
    reader, writer = await asyncio.open_unix_connection(args.socket, limit=16 * 1024 * 1024)
    try:
        writer.write(json.dumps(payload).encode() + b"\n")
        await writer.drain()
        result = json.loads(await reader.readline())
        print(json.dumps(result, ensure_ascii=False))
        if isinstance(result, dict) and "error" in result:
            raise SystemExit(1)
    finally:
        writer.close()


if __name__ == "__main__":
    asyncio.run(main())
