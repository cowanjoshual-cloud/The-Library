"""Tests for shared room transcript and local CLI bridge behavior."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bridge_181f97bf import (
    INBOX_LIMIT,
    OUTBOX_LIMIT,
    ReplyOutbox,
    RoomState,
    copilot_reply,
    codex_reply,
    make_prompt,
    receive,
    room_answer,
)


class RoomStateTest(unittest.TestCase):
    def test_reconnect_retains_native_session_and_loads_news_from_everyone(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "room.sqlite"
            state = RoomState(path, "Alpha", "ws://room.example/ws")
            state.identify("first-room")
            state.append([
                {"sequence": 1, "sender": "Operator", "target": "@all", "body": "Shared note"},
                {"sequence": 2, "sender": "Beta", "target": "Alpha", "body": "@Alpha: Check the note"},
            ])
            state.remember("native-session-A", 1)
            state.db.close()

            reopened = RoomState(path, "Alpha", "ws://room.example/ws")
            try:
                self.assertEqual(reopened.room_id, "first-room")
                self.assertEqual(reopened.cursor(), 2)
                self.assertEqual(reopened.session(), ("native-session-A", 1))
                reopened.append([
                    {"sequence": 2, "sender": "Beta", "target": "Alpha", "body": "Duplicate event"},
                    {"sequence": 3, "sender": "Operator", "target": "@all", "body": "New room detail"},
                    {"sequence": 4, "sender": "Beta", "target": "Alpha", "body": "What changed?"},
                ])
                transcript, omitted = reopened.context(1, 4)
                self.assertFalse(omitted)
                self.assertEqual(len(transcript), 2)
                self.assertIn("Check the note", transcript[0])
                self.assertIn("New room detail", transcript[1])
                full_history, _ = reopened.context(0, 4)
                self.assertEqual(len(full_history), 3)
                prompt = make_prompt("Alpha", {
                    "sender": "Beta", "target": "Alpha", "body": "What changed?",
                }, ["Alpha", "Beta"], full_history, omitted, history_label="Recent shared room history")
                self.assertIn("New room detail", prompt)
                self.assertIn("Recent shared room history", prompt)
                self.assertIn('"sender": "Beta"', prompt)
                reopened.identify("different-room")
                self.assertEqual(reopened.cursor(), 0)
                self.assertEqual(reopened.session(), (None, 0))
            finally:
                reopened.db.close()

    def test_group_output_hides_passes_and_nomination_metadata(self):
        turn = {"id": "question", "mode": "consult"}
        self.assertEqual(room_answer(turn, "[[PASS]]", "session", 4, ["Beta"])["type"], "pass")
        result = room_answer(turn, "[[LEAD: beta]]\nA useful note.", "session", 4, ["Beta"])
        self.assertEqual(result["nominee"], "Beta")
        self.assertEqual(result["body"], "A useful note.")
        self.assertEqual(result["seen_through"], 4)
        for text in ("[[LEAD: Beta]]\r\nMy note.", "[[LEAD: Beta]] — My note."):
            result = room_answer(turn, text, "session", 4, ["Beta"])
            self.assertEqual(result["nominee"], "Beta")
            self.assertEqual(result["body"], "My note.")

    def test_room_answers_carry_unique_frame_ids(self):
        turn = {"id": "question", "mode": "direct"}
        first = room_answer(turn, "hello", "session", 4, [])
        second = room_answer(turn, "hello", "session", 4, [])
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(first["reply_to"], "question")
        passed = room_answer({"id": "q2", "mode": "consult"}, "[[PASS]]", "session", 4, ["Beta"])
        self.assertEqual(passed["type"], "pass")
        self.assertTrue(passed["id"])


class AccessModeTest(unittest.IsolatedAsyncioTestCase):
    async def test_full_access_uses_native_tools_and_preserves_restricted_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            state = RoomState(Path(directory) / "room.sqlite", "Home", "ws://room/ws")
            state.identify("room")
            state.remember("original", 1)
            try:
                with patch.dict("os.environ", {"AGENT_MESH_FULL_ACCESS": "1"}):
                    self.assertEqual(state.session(), (None, 0))
                    state.remember("full", 2)
                    proc = AsyncMock()
                    proc.returncode = 0
                    proc.communicate.return_value = (b"done", b"")
                    with patch("bridge_181f97bf.asyncio.create_subprocess_exec", return_value=proc) as run:
                        await copilot_reply("copilot", "hello")
                        self.assertIn("--allow-all", run.call_args.args)
                        self.assertNotIn("--available-tools=read", run.call_args.args)
                        self.assertEqual(run.call_args.kwargs["cwd"], Path.home())
                        await codex_reply("codex", "hello")
                        self.assertIn("danger-full-access", run.call_args.args)
                        self.assertNotIn("--ignore-user-config", run.call_args.args)
                        self.assertEqual(run.call_args.kwargs["cwd"], Path.home())
                self.assertEqual(state.session(), ("original", 1))
            finally:
                state.db.close()


class CopilotReplyTest(unittest.TestCase):
    def test_runs_read_only_copilot_cli_and_returns_stateless_success(self):
        process = type("Process", (), {
            "returncode": 0,
            "communicate": AsyncMock(return_value=(b"Copilot answer", b"")),
        })()

        async def create_process(*args, **kwargs):
            return process

        with patch("bridge_181f97bf.asyncio.create_subprocess_exec", side_effect=create_process) as run:
            answer, session = asyncio.run(copilot_reply("copilot", "room prompt"))

        self.assertEqual((answer, session), ("Copilot answer", "stateless"))
        command = run.call_args.args
        self.assertEqual(command[:2], ("copilot", "-s"))
        self.assertIn("--available-tools=read", command)
        self.assertIn("--no-ask-user", command)
        self.assertNotIn("--allow-all-tools", command)
        self.assertEqual(process.communicate.await_args.args, (b"room prompt",))
        self.assertTrue(Path(run.call_args.kwargs["cwd"]).name.startswith("agent-mesh-copilot-"))

    def test_failed_copilot_cli_returns_failure_without_success_session(self):
        process = type("Process", (), {
            "returncode": 1,
            "communicate": AsyncMock(return_value=(b"", b"authentication failed")),
        })()

        async def create_process(*args, **kwargs):
            return process

        with patch("bridge_181f97bf.asyncio.create_subprocess_exec", side_effect=create_process):
            answer, session = asyncio.run(copilot_reply("copilot", "room prompt"))

        self.assertIsNone(session)
        self.assertIn("sign-in", answer)


class CodexReplyTest(unittest.IsolatedAsyncioTestCase):
    async def test_sends_prompt_on_stdin_and_reads_only_final_answer(self):
        async def create_process(*command, **kwargs):
            self.assertEqual(command[:5], ("codex", "--ask-for-approval", "never", "exec", "--sandbox"))
            self.assertEqual(command[5], "read-only")
            self.assertEqual(command[-1], "-")
            self.assertNotIn("room prompt", command)
            self.assertTrue(Path(kwargs["cwd"]).name.startswith("agent-mesh-codex-"))
            path = Path(command[command.index("--output-last-message") + 1])
            path.write_text("Final reply", encoding="utf-8")
            return process

        process = type("Process", (), {"returncode": 0, "communicate": AsyncMock()})()
        with patch("bridge_181f97bf.asyncio.create_subprocess_exec", side_effect=create_process):
            self.assertEqual(await codex_reply("codex", "room prompt"), ("Final reply", "stateless"))
        process.communicate.assert_awaited_once_with(b"room prompt")

    async def test_failed_codex_turn_is_not_reported_as_success(self):
        process = type("Process", (), {"returncode": 1, "communicate": AsyncMock()})()
        with patch("bridge_181f97bf.asyncio.create_subprocess_exec", return_value=process):
            response, session = await codex_reply("codex", "room prompt")
        self.assertIn("sign-in", response)
        self.assertIsNone(session)


class FakeSocket:
    """Minimal websocket double: iterates canned frames and records sends."""

    def __init__(self, frames=(), fail_sends=0):
        self.frames = list(frames)
        self.fail_sends = fail_sends
        self.sent = []

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.frames:
            raise StopAsyncIteration
        return self.frames.pop(0)

    async def send(self, payload):
        if self.fail_sends:
            self.fail_sends -= 1
            raise ConnectionResetError("simulated send failure")
        self.sent.append(json.loads(payload))


def identity_frame(room_id="test-room"):
    return json.dumps({"type": "room_identity", "room_id": room_id})


def request_frame(number):
    return json.dumps({
        "type": "request", "id": f"request-{number}", "target": "Alpha",
        "sender": "Operator", "body": f"Question {number}",
    })


class ReplyOutboxTest(unittest.TestCase):
    def test_failed_send_keeps_reply_pending_and_reconnect_retries_identical_frame(self):
        outbox = ReplyOutbox()
        outbox.offer({"type": "reply", "id": "reply-1", "reply_to": "request-1", "body": "answer"})

        async def scenario():
            await outbox.drain(FakeSocket(fail_sends=1))
            self.assertIsNotNone(outbox.pending)
            self.assertEqual(outbox.pending["id"], "reply-1")
            healed = FakeSocket()
            sender = asyncio.create_task(outbox.drain(healed))
            await asyncio.sleep(0.01)
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
            return healed.sent

        sent = asyncio.run(scenario())
        self.assertEqual([frame["id"] for frame in sent], ["reply-1"])

    def test_saturated_outbox_rejects_without_blocking(self):
        outbox = ReplyOutbox()
        for index in range(OUTBOX_LIMIT):
            self.assertTrue(outbox.offer({"id": index}))
        self.assertFalse(outbox.offer({"id": "overflow"}))


class ReceiveTest(unittest.TestCase):
    def run_receive(self, frames, name="Alpha"):
        with tempfile.TemporaryDirectory() as directory:
            state = RoomState(Path(directory) / "room.sqlite", name, "ws://room.example/ws")
            try:
                inbox = asyncio.Queue(maxsize=INBOX_LIMIT)
                outbox = ReplyOutbox()
                socket = FakeSocket(frames)
                asyncio.run(receive(socket, inbox, outbox, state, []))
                queued = [inbox.get_nowait() for _ in range(inbox.qsize())]
                failed = [outbox.queue.get_nowait() for _ in range(outbox.queue.qsize())]
                return queued, failed, socket.sent
            finally:
                state.db.close()

    def test_requests_queue_up_to_the_limit_then_fail_fast_with_logging(self):
        frames = [identity_frame()] + [request_frame(n) for n in range(INBOX_LIMIT + 3)]
        with self.assertLogs("agent-mesh-bridge", level="WARNING") as logs:
            queued, failed, sent = self.run_receive(frames)
        self.assertEqual(len(queued), INBOX_LIMIT)
        self.assertEqual([frame["reply_to"] for frame in failed],
                         [f"request-{n}" for n in range(INBOX_LIMIT, INBOX_LIMIT + 3)])
        self.assertTrue(all(frame["failed"] for frame in failed))
        self.assertEqual(sent, [])  # the socket is no longer written to directly
        self.assertTrue(any("saturated" in line.lower() for line in logs.output))

    def test_room_error_frames_are_logged(self):
        frames = [identity_frame(), json.dumps({"type": "room_error", "body": "This message is too long."})]
        with self.assertLogs("agent-mesh-bridge", level="WARNING") as logs:
            self.run_receive(frames)
        self.assertTrue(any("too long" in line for line in logs.output))

    def test_unidentified_bridge_fails_fast_through_the_outbox(self):
        queued, failed, sent = self.run_receive([request_frame(0)])
        self.assertEqual(queued, [])
        self.assertEqual(len(failed), 1)
        self.assertTrue(failed[0]["failed"])
        self.assertEqual(sent, [])
