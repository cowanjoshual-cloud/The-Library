#!/usr/bin/env python3
"""Join a private The Library room with a local Hermes, GitHub Copilot, or Codex CLI."""

import argparse
import asyncio
import json
import logging
import math
import os
import re
import sqlite3
import subprocess
import tempfile
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from fleet_models import hermes_defaults, identifier, read_catalog, resolve_image

LOG = logging.getLogger("agent-mesh-bridge")
CONTEXT_BUDGET = 10_000
INBOX_LIMIT = 16
OUTBOX_LIMIT = 16
# 2026-12-06 (issue #7): the current Hermes CLI oneshot validates --toolsets against
# builtin names only and refuses plugin-provided names (agora, bot_forge, camofox,
# mesh_room, ...) with invalid_params — the old 20-name string killed every fresh
# bridge session (and --resume of stale sessions with exit 2 on toolset mismatch).
# Default = the set validated on GreenHouse + Home + P920; override per deployment
# with HERMES_ROOM_TOOLSET if your CLI accepts more.
ROOM_TOOLSET = os.environ.get("HERMES_ROOM_TOOLSET", "todo,terminal,file,web,skills,cronjob")
PASS = "[[PASS]]"


class ReplyOutbox:
    """Bounded reply delivery that survives socket reconnects.

    Replies are queued here instead of being written to the socket directly:
    a failed send keeps the reply pending so the next connection retries the
    identical frame, and the hub resolves redelivered replies against its
    pending-turn map, making retries idempotent.
    """

    def __init__(self):
        self.queue = asyncio.Queue(maxsize=OUTBOX_LIMIT)
        self.pending = None

    def offer(self, result):
        """Queue one reply frame; False when the outbox is saturated."""
        try:
            self.queue.put_nowait(result)
            return True
        except asyncio.QueueFull:
            return False

    async def drain(self, socket):
        """Send queued replies on one socket; stop keeping pending on failure."""
        while True:
            if self.pending is None:
                self.pending = await self.queue.get()
            try:
                await socket.send(json.dumps(self.pending, ensure_ascii=False))
            except Exception as exc:  # keep the reply; relay reconnects and retries
                LOG.warning("Reply send failed, kept for retry: %s", exc)
                return
            self.pending = None
            self.queue.task_done()


class RoomState:
    """Mirror the room stream and remember the native session for this participant."""

    def __init__(self, path, name, url):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.name = name
        self.url = url
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS rooms (url TEXT PRIMARY KEY, room_id TEXT NOT NULL)")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS transcript (room_id TEXT, sequence INTEGER, payload TEXT NOT NULL, "
                "PRIMARY KEY (room_id, sequence))"
            )
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS sessions (room_id TEXT, agent TEXT, session_id TEXT NOT NULL, "
                "seen INTEGER NOT NULL, PRIMARY KEY (room_id, agent))"
            )
        row = self.db.execute("SELECT room_id FROM rooms WHERE url=?", (url,)).fetchone()
        self.room_id = row[0] if row else None

    def identify(self, room_id):
        with self.db:
            self.db.execute(
                "INSERT INTO rooms VALUES (?, ?) ON CONFLICT (url) DO UPDATE SET room_id=excluded.room_id",
                (self.url, room_id),
            )
        self.room_id = room_id

    def cursor(self):
        return self.db.execute(
            "SELECT COALESCE(MAX(sequence), 0) FROM transcript WHERE room_id=?", (self.room_id,),
        ).fetchone()[0]

    def append(self, messages):
        if not self.room_id:
            return
        with self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO transcript VALUES (?, ?, ?)",
                [(self.room_id, m["sequence"], json.dumps(m, ensure_ascii=False)) for m in messages
                 if isinstance(m, dict) and type(m.get("sequence")) is int],
            )

    @property
    def session_key(self):
        # Hermes freezes tool permissions at native session creation.
        return self.name + ":full" if full_access() else self.name

    def session(self):
        row = self.db.execute(
            "SELECT session_id, seen FROM sessions WHERE room_id=? AND agent=?", (self.room_id, self.session_key),
        ).fetchone()
        return row if row else (None, 0)

    def remember(self, session_id, seen):
        with self.db:
            self.db.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?) "
                "ON CONFLICT (room_id, agent) DO UPDATE SET session_id=excluded.session_id, seen=excluded.seen",
                (self.room_id, self.session_key, session_id, seen),
            )

    def context(self, seen, trigger):
        rows = self.db.execute(
            "SELECT sequence, payload FROM transcript WHERE room_id=? AND sequence>? ORDER BY sequence DESC LIMIT 201",
            (self.room_id, seen),
        ).fetchall()
        selected = []
        space = CONTEXT_BUDGET
        for sequence, payload in rows:
            if sequence == trigger:
                continue
            message = json.loads(payload)
            if message.get("failed"):
                continue
            item = json.dumps({
                "sender": message["sender"], "to": message["target"], "body": message["body"],
            }, ensure_ascii=False)
            if len(item) > space:
                break
            selected.append(item)
            space -= len(item) + 1
        return list(reversed(selected)), len(rows) > len(selected) + 1


def make_prompt(name, request, participants, transcript, omitted, history_label=None):
    peers = ", ".join(participant for participant in participants if participant != name) or "none"
    lines = [
        f"You are {name}, in a shared The Library group chat with the operator and these peers: {peers}.",
        "Everyone in the room can read shared operator messages and Hermes discussion notes.",
    ]
    mode = request.get("mode", "direct")
    if mode in {"consult", "review"}:
        lines.extend((
            "This is a team discussion before one teammate sends the answer to the operator.",
            "Read the room and decide whether you have useful work, information, or a question to contribute.",
            "A person can address you by your name in ordinary prose. Treat that as an invitation to contribute.",
            "If another agent is addressed and you have no useful addition, answer exactly [[PASS]].",
            "Also answer exactly [[PASS]] if you would only repeat what is already in the discussion.",
            "Otherwise, start with [[LEAD: AgentName]], choosing the teammate best placed to answer the operator.",
            "You can nominate yourself. Then put a short substantive working note or peer question on the next line.",
            "Give teammates the actual idea or question in a brief working note. Save the finished answer for the spokesperson.",
        ))
        if mode == "review" and isinstance(request.get("question"), str):
            lines.extend(("", "Original operator question:", request["question"]))
    elif mode == "final":
        lines.extend((
            "Your teammates selected you as the spokesperson for this operator message.",
            "Give one direct, useful answer to the operator. Synthesize the concrete ideas in the team notes.",
            "If the operator asked for contributions from specific teammates, include those teammates' ideas when available.",
            "Keep useful specifics from the notes. If you choose a different idea, explain the reason briefly.",
            "Some teammates might still be working. Do not include nomination or pass markers or start a handoff.",
        ))
        if request.get("team_notes"):
            lines.extend(("", "Team notes for this question:", json.dumps(request["team_notes"], ensure_ascii=False)))
    else:
        lines.extend((
            "Respond to the current message as yourself. To invite a peer to answer or continue the discussion, start",
            "a line with their exact @Name followed by a colon and what you want to ask.",
        ))
    if transcript:
        label = history_label or "New shared room messages since your last turn"
        if omitted:
            label += " (most recent within the context budget)"
        lines.extend(("", label + ":", *transcript))
    lines.extend(("", "Current message:", json.dumps({
        "sender": request["sender"], "to": request.get("source_target", request["target"]),
        "body": request["body"],
    }, ensure_ascii=False)))
    return "\n".join(lines)


def full_access():
    return os.environ.get("AGENT_MESH_FULL_ACCESS") == "1"


async def hermes_reply(executable, prompt, session_id, selection=None, image=None, report_sink=None):
    model = os.environ.get("HERMES_CHAT_MODEL", "").strip()
    with tempfile.TemporaryDirectory(prefix="hermes-mesh-") as directory:
        usage = Path(directory) / "turn.json"
        command = [executable, "-z", prompt, "--usage-file", str(usage)]
        if full_access():
            command.append("--yolo")
        else:
            command.extend(["--toolsets", ROOM_TOOLSET])
        if session_id:
            command.extend(["--resume", session_id])
        if selection:
            command.extend(["--provider", selection["provider"], "-m", selection["model"]])
        elif model:
            command.extend(["-m", model])
        if image:
            command.extend(["--image", str(image)])
        try:
            proc = await asyncio.create_subprocess_exec(
                *command, cwd=Path.home(), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            LOG.warning("Could not start Hermes: %s", exc)
            return "The bridge could not start Hermes on this device.", None
        try:
            # 2026-12-06 (issue #7): 180s → env-configurable, default 1800s. Measured on
            # P920: fresh-session prefill >400s on real ~10-13KB room prompts, and with
            # OLLAMA_MAX_LOADED_MODELS=1 a bridge turn queues behind the serving model
            # (~800s wait observed on an 840s turn whose compute was only 40s). Override
            # with HERMES_ROOM_TURN_TIMEOUT (seconds) per deployment.
            stdout, _ = await asyncio.wait_for(
                proc.communicate(), float(os.environ.get("HERMES_ROOM_TURN_TIMEOUT", "1800"))
            )
        except (TimeoutError, asyncio.CancelledError) as exc:
            if proc.returncode is None:
                proc.kill()
                await proc.communicate()
            if isinstance(exc, asyncio.CancelledError):
                raise
            return "Hermes took too long to reply. You can send a new message.", None
        answer = stdout.decode("utf-8", errors="replace").strip()
        try:
            report = json.loads(usage.read_text(encoding="utf-8"))
            next_session = report.get("session_id") if isinstance(report, dict) else None
            if report_sink is not None and isinstance(report, dict) and identifier(report.get("model")):
                report_sink["model"] = report["model"]
                if identifier(report.get("provider")):
                    report_sink["provider"] = report["provider"]
        except (OSError, ValueError):
            next_session = None
        if proc.returncode or not answer or not isinstance(next_session, str) or not next_session:
            LOG.warning("Hermes could not complete a session turn (exit %s; session reported: %s)",
                        proc.returncode, bool(next_session))
            return "Hermes could not answer in its room session. Check the local Hermes gateway.", None
        return answer, next_session


async def copilot_reply(executable, prompt):
    model = os.environ.get("COPILOT_CHAT_MODEL", "").strip()
    try:
        timeout = float(os.environ.get("COPILOT_CHAT_TURN_TIMEOUT", "300"))
    except ValueError:
        LOG.error("COPILOT_CHAT_TURN_TIMEOUT must be a positive number of seconds")
        return "The Copilot bridge has an invalid turn timeout setting.", None
    if not math.isfinite(timeout) or timeout <= 0:
        LOG.error("COPILOT_CHAT_TURN_TIMEOUT must be a positive number of seconds")
        return "The Copilot bridge has an invalid turn timeout setting.", None
    command = [
        executable, "-s", "--no-ask-user", "--no-auto-update", "--allow-all" if full_access() else "--available-tools=read",
    ]
    if model:
        command.extend(["--model", model])
    proc = None
    try:
        with tempfile.TemporaryDirectory(prefix="agent-mesh-copilot-") as directory:
            proc = await asyncio.create_subprocess_exec(
                *command, cwd=Path.home() if full_access() else directory, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(prompt.encode("utf-8")), timeout)
    except OSError as exc:
        LOG.warning("Could not start Copilot CLI: %s", exc)
        return "The bridge could not start Copilot CLI on this device.", None
    except TimeoutError:
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.communicate()
        return "Copilot CLI took too long to reply. You can send a new message.", None
    except asyncio.CancelledError:
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.communicate()
        raise
    answer = stdout.decode("utf-8", errors="replace").strip()
    if proc.returncode or not answer:
        LOG.warning("Copilot CLI could not complete a room turn (exit %s)", proc.returncode)
        return "Copilot CLI could not answer in its room session. Check its local sign-in and CLI setup.", None
    return answer, "stateless"


async def codex_reply(executable, prompt):
    try:
        timeout = float(os.environ.get("CODEX_CHAT_TURN_TIMEOUT", "300"))
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError
    except ValueError:
        LOG.error("CODEX_CHAT_TURN_TIMEOUT must be a positive number of seconds")
        return "The Codex bridge has an invalid turn timeout setting.", None

    proc = None
    try:
        with tempfile.TemporaryDirectory(prefix="agent-mesh-codex-") as directory:
            response = Path(directory) / "response.txt"
            command = [
                executable, "--ask-for-approval", "never", "exec",
                "--sandbox", "danger-full-access" if full_access() else "read-only", "--skip-git-repo-check", "--ephemeral",
                "--output-last-message", str(response),
            ]
            if not full_access():
                command.insert(command.index("--output-last-message"), "--ignore-user-config")
            model = os.environ.get("CODEX_CHAT_MODEL", "").strip()
            if model:
                command.extend(["--model", model])
            command.append("-")
            proc = await asyncio.create_subprocess_exec(
                *command, cwd=Path.home() if full_access() else directory, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            await asyncio.wait_for(proc.communicate(prompt.encode("utf-8")), timeout)
            if proc.returncode == 0 and response.is_file():
                answer = response.read_text(encoding="utf-8", errors="replace").strip()
                if answer:
                    return answer, "stateless"
            LOG.warning("Codex CLI could not complete a room turn (exit %s)", proc.returncode)
    except OSError as exc:
        LOG.warning("Could not run Codex CLI: %s", exc)
    except (TimeoutError, asyncio.CancelledError) as exc:
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.communicate()
        if isinstance(exc, asyncio.CancelledError):
            raise
        return "Codex took too long to reply. You can send a new message.", None
    return "Codex could not answer. Check its local sign-in and CLI setup.", None


def room_answer(request, answer, session_id, cursor, participants):
    result = {"type": "reply", "id": uuid4().hex, "reply_to": request["id"], "body": answer[:8000],
              "failed": session_id is None, "seen_through": cursor}
    if session_id is None or request.get("mode") not in {"consult", "review"}:
        return result
    text = answer.strip().strip("`").strip()
    if text.upper() == PASS:
        return {"type": "pass", "id": uuid4().hex, "reply_to": request["id"], "seen_through": cursor}
    marker = re.match(r"\[\[LEAD:\s*([A-Za-z0-9_-]+)\s*\]\]", text, re.IGNORECASE)
    if marker:
        body = text[marker.end():].lstrip(" \r\n\t:–—-")
        if not body:
            return {"type": "pass", "id": uuid4().hex, "reply_to": request["id"], "seen_through": cursor}
        result["body"] = body[:8000]
        result["nominee"] = next((name for name in participants if name.casefold() == marker[1].casefold()), None)
    return result


class FleetState:
    def __init__(self, catalog_path, image_root):
        self.catalog_path = catalog_path
        self.image_root = image_root
        self.models = []
        self.defaults = {}

    async def advertise(self, socket, executable):
        while True:
            self.defaults = await asyncio.to_thread(hermes_defaults, executable)
            self.models = await asyncio.to_thread(read_catalog, self.catalog_path, self.defaults)
            await socket.send(json.dumps({"type": "fleet_catalog", "models": self.models,
                                          "default_model": os.environ.get("HERMES_CHAT_MODEL") or self.defaults.get("default"),
                                          "default_provider": self.defaults.get("provider")}))
            await asyncio.sleep(120)

    def selection(self, request):
        return next((item for item in self.models
                     if item["provider"] == request.get("provider") and item["model"] == request.get("model")), None)


async def answer_requests(inbox, outbox, state, participants, executable, socket=None, fleet=None, backend="hermes"):
    while True:
        request = await inbox.get()
        selection = fleet.selection(request) if fleet else None
        scoped = "model" in request
        image = resolve_image(fleet.image_root, request["image"]) if fleet and "image" in request else None
        if (scoped and (backend != "hermes" or selection is None)) or ("image" in request and (
            image is None or selection is None or "vision" not in selection["capabilities"]
        )):
            outbox.offer(room_answer(request, "The selected model or image is unavailable on this machine.",
                                     None, state.cursor(), participants))
            continue
        session_id, seen = (None, state.cursor()) if scoped else state.session()
        cursor = state.cursor()
        stateless = backend != "hermes"
        transcript, omitted = state.context(0 if stateless else seen, request.get("sequence"))
        prompt = make_prompt(
            state.name, request, participants, transcript, omitted,
            history_label="Recent shared room history" if stateless else None,
        )
        LOG.info("answering room message %s (%s native session)", request["id"], "resuming" if session_id else "new")
        if socket:
            await socket.send(json.dumps({"type": "fleet_work", "job": request["id"]}))
        report = {}
        try:
            if backend == "copilot":
                reply, next_session = await copilot_reply(executable, prompt)
            elif backend == "codex":
                reply, next_session = await codex_reply(executable, prompt)
            elif fleet:
                reply, next_session = await hermes_reply(executable, prompt, session_id, selection, image, report)
            else:
                reply, next_session = await hermes_reply(executable, prompt, session_id)
        finally:
            if socket:
                await socket.send(json.dumps({"type": "fleet_work", "job": None, "last_run": report}))
        if next_session and not scoped and not stateless:
            state.remember(next_session, cursor)
        result = room_answer(request, reply, next_session, cursor, participants)
        if not outbox.offer(result):
            LOG.error("Reply outbox saturated; the answer to room message %s was dropped", request["id"])
        LOG.info("room message %s %s (%s)", request["id"],
                 "failed" if not next_session else result["type"], request.get("mode", "direct"))


async def receive(socket, inbox, outbox, state, participants):
    identified = False
    async for raw in socket:
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        match data.get("type"):
            case "room_identity":
                if isinstance(data.get("room_id"), str):
                    state.identify(data["room_id"])
                    identified = True
            case "room_sync":
                if isinstance(data.get("messages"), list):
                    state.append(data["messages"])
            case "room_event":
                state.append([data.get("message")])
            case "room_roster":
                participants[:] = [item["name"] for item in data.get("participants", []) if item.get("online")]
            case "room_error":
                LOG.warning("Hub reported a room error: %s", data.get("body"))
            case "request":
                if (data.get("target") == state.name and isinstance(data.get("sender"), str)
                        and isinstance(data.get("body"), str) and isinstance(data.get("id"), str)):
                    if identified:
                        try:
                            inbox.put_nowait(data)
                        except asyncio.QueueFull:
                            LOG.warning("Inbox saturated at %s entries; request %s from %s answered as failed",
                                        inbox.maxsize, data["id"], data["sender"])
                            if not outbox.offer({
                                "type": "reply", "id": uuid4().hex, "reply_to": data["id"], "failed": True,
                                "body": "This bridge is busy; the message was not queued.",
                            }):
                                LOG.error("Reply outbox also saturated; request %s from %s was dropped",
                                          data["id"], data["sender"])
                    else:
                        if not outbox.offer({
                            "type": "reply", "id": uuid4().hex, "reply_to": data["id"], "failed": True,
                            "body": "This bridge needs a hub with shared room sessions.",
                        }):
                            LOG.error("Reply outbox saturated; request %s from %s was dropped",
                                      data["id"], data["sender"])


async def relay(state, url, token, executable, fleet=None, backend="hermes"):
    headers = {"Authorization": f"Bearer {token}"} if token else None
    delay = 2
    outbox = ReplyOutbox()
    while True:
        try:
            async with connect(url, additional_headers=headers, open_timeout=10) as socket:
                await socket.send(json.dumps({
                    "type": "presence", "name": state.name, "room_protocol": 3,
                    "room_id": state.room_id, "cursor": state.cursor(),
                }))
                LOG.info("%s connected to the room", state.name)
                delay = 2
                inbox = asyncio.Queue(maxsize=INBOX_LIMIT)
                participants = []
                reader = asyncio.create_task(receive(socket, inbox, outbox, state, participants))
                worker = asyncio.create_task(answer_requests(
                    inbox, outbox, state, participants, executable, socket, fleet, backend
                ))
                sender = asyncio.create_task(outbox.drain(socket))
                tasks = [reader, worker, sender]
                if fleet:
                    tasks.append(asyncio.create_task(fleet.advertise(socket, executable)))
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        except (OSError, TimeoutError, WebSocketException) as exc:
            LOG.warning("Room disconnected: %s", exc)
        LOG.info("Reconnecting in %s seconds", delay)
        await asyncio.sleep(delay)
        delay = min(delay * 2, 30)


def main():
    parser = argparse.ArgumentParser(description="Join an The Library room")
    parser.add_argument("name", nargs="?", default="hermes-1")
    parser.add_argument("--backend", choices=("hermes", "copilot", "codex"), default="hermes")
    parser.add_argument("--url", default=os.environ.get("HERMES_CHAT_URL"))
    parser.add_argument("--hermes-bin", default=os.environ.get("HERMES_CHAT_BIN", "hermes"))
    parser.add_argument("--copilot-bin", default=os.environ.get("COPILOT_CHAT_BIN", "copilot"))
    parser.add_argument("--codex-bin", default=os.environ.get("CODEX_CHAT_BIN", "codex"))
    parser.add_argument("--log", type=Path, help="Write a rotating local bridge log")
    parser.add_argument("--state", type=Path, help="Local room transcript and native session state")
    parser.add_argument("--catalog", type=Path, help="Provider catalog configuration, reloaded periodically")
    parser.add_argument("--image-root", type=Path, help="Directory of images eligible for explicit model jobs")
    parser.add_argument("--full-access", action="store_true", help="Allow room tasks to use the local account's tools, files and network")
    args = parser.parse_args()
    if args.full_access:
        os.environ["AGENT_MESH_FULL_ACCESS"] = "1"
    host = os.environ.get("HERMES_CHAT_HOST", "127.0.0.1")
    port = os.environ.get("HERMES_CHAT_PORT", "8124")
    url = args.url or f"ws://{host}:{port}/ws"
    win_base = os.environ.get("LOCALAPPDATA")
    directory = Path(win_base) / "HermesMesh" if win_base else Path.home() / ".local/share/hermes-mesh"
    if args.backend != "hermes" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", args.name):
        parser.error("Non-Hermes participants need a name made of letters, digits, underscores, or hyphens")
    state_name = "room-bridge.sqlite" if args.backend == "hermes" else f"{args.backend}-{args.name}.sqlite"
    state_path = args.state or directory / state_name
    fleet = None
    if args.backend == "hermes":
        fleet = FleetState(args.catalog or directory / "fleet-catalog.json", args.image_root or directory / "images")
    handlers = [RotatingFileHandler(args.log, maxBytes=1_000_000, backupCount=2, encoding="utf-8")] if args.log else None
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=handlers)
    if urlsplit(url).scheme not in {"ws", "wss"}:
        parser.error("--url must use ws:// or wss://")
    state = RoomState(state_path, args.name, url)
    try:
        executable = {"hermes": args.hermes_bin, "copilot": args.copilot_bin, "codex": args.codex_bin}[args.backend]
        asyncio.run(relay(
            state, url, os.environ.get("HERMES_CHAT_TOKEN", "").strip(), executable, fleet, args.backend
        ))
    except KeyboardInterrupt:
        pass
    finally:
        state.db.close()


if __name__ == "__main__":
    main()
