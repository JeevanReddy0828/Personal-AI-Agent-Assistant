from __future__ import annotations

import asyncio
import io
import json
import tempfile
import unittest
from pathlib import Path

from test_everyday_requests import Everyday

from laptop_agent.access import acting_as
from laptop_agent.failures import FAILURES
from laptop_agent.mcp_server import TOOLS, Channel, Server, approver, caller, config_entry, serve
from laptop_agent.safety import ApprovalDenied, ApprovalRequest, RiskLevel
from laptop_agent.tools.mcp import PROTOCOL


def call(server: Server, method: str, params: dict | None = None, ident: object = 1) -> dict:
    message: dict = {"jsonrpc": "2.0", "id": ident, "method": method}
    if params is not None:
        message["params"] = params
    reply = asyncio.run(server.respond(message))
    assert reply is not None
    return reply


async def echo(request: str) -> tuple[bool, str]:
    return True, f"heard: {request}"


class ProtocolTests(unittest.TestCase):
    def test_the_handshake_names_the_version_and_the_one_tool(self) -> None:
        server = Server(echo)
        hello = call(server, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}})["result"]
        self.assertEqual(hello["protocolVersion"], "2025-03-26")
        self.assertEqual(hello["capabilities"], {"tools": {}})
        newer = call(server, "initialize", {"protocolVersion": "2099-01-01"})["result"]
        self.assertEqual(newer["protocolVersion"], PROTOCOL)
        tools = call(server, "tools/list")["result"]["tools"]
        self.assertEqual(
            [tool["name"] for tool in tools],
            ["ask_jarvis", "reminders", "add_reminder", "calendar", "search_knowledge"],
        )
        self.assertEqual(call(server, "ping")["result"], {})

    def test_a_call_returns_the_reply_as_text(self) -> None:
        reply = call(Server(echo), "tools/call", {"name": "ask_jarvis", "arguments": {"request": " what time is it "}})
        self.assertEqual(
            reply["result"], {"content": [{"type": "text", "text": "heard: what time is it"}], "isError": False}
        )

    def test_bad_calls_get_json_rpc_errors_and_notifications_get_nothing(self) -> None:
        server = Server(echo)
        self.assertEqual(call(server, "resources/list")["error"]["code"], -32601)
        self.assertEqual(call(server, "tools/call", {"name": "rm_rf", "arguments": {}})["error"]["code"], -32602)
        self.assertEqual(call(server, "tools/call", {"name": "ask_jarvis", "arguments": {}})["error"]["code"], -32602)
        invalid = asyncio.run(server.respond(["not", "a", "request"]))
        self.assertEqual(invalid["error"]["code"] if invalid else None, -32600)
        self.assertIsNone(asyncio.run(server.respond({"jsonrpc": "2.0", "method": "notifications/initialized"})))

    def test_a_refusal_or_a_crash_is_an_error_result_and_the_crash_is_recorded(self) -> None:
        async def denied(request: str) -> tuple[bool, str]:
            raise ApprovalDenied("Approval denied for: Run a shell command")

        async def broken(request: str) -> tuple[bool, str]:
            raise RuntimeError("boom")

        arguments = {"name": "ask_jarvis", "arguments": {"request": "x"}}
        refused = call(Server(denied), "tools/call", arguments)["result"]
        self.assertTrue(refused["isError"])
        self.assertIn("Approval denied", refused["content"][0]["text"])
        FAILURES.clear()
        crashed = call(Server(broken), "tools/call", arguments)["result"]
        self.assertTrue(crashed["isError"])
        self.assertEqual([entry["where"] for entry in FAILURES.recent(1)], ["mcp-server/call"])

    def test_the_stream_is_one_json_message_per_line(self) -> None:
        lines = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": PROTOCOL}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            "",
            "{not json",
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "ask_jarvis", "arguments": {"request": "hi"}},
                }
            ),
        ]
        sink = io.StringIO()
        asyncio.run(serve(Channel(io.StringIO("\n".join(lines) + "\n"), sink), echo))
        replies = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual([reply.get("id") for reply in replies], [1, None, 2])
        self.assertEqual(replies[1]["error"]["code"], -32700)
        self.assertEqual(replies[2]["result"]["content"][0]["text"], "heard: hi")


class DirectToolTests(unittest.TestCase):
    def test_each_tool_is_one_request_and_bad_arguments_are_refused(self) -> None:
        server = Server(echo)

        def text(name: str, arguments: dict) -> str:
            reply = call(server, "tools/call", {"name": name, "arguments": arguments})
            return reply["result"]["content"][0]["text"] if "result" in reply else f"error {reply['error']['code']}"

        self.assertEqual(text("reminders", {}), "heard: reminders")
        self.assertEqual(
            text("add_reminder", {"reminder": "to call mom at 6pm"}), "heard: remind me to call mom at 6pm"
        )
        self.assertEqual(text("calendar", {"when": "week"}), "heard: calendar week")
        self.assertEqual(text("search_knowledge", {"query": "tax forms"}), "heard: knowledge search tax forms")
        self.assertEqual(text("calendar", {"when": "; shell del"}), "error -32602")
        self.assertEqual(text("add_reminder", {}), "error -32602")

    def test_every_tool_declares_an_object_schema(self) -> None:
        for tool in TOOLS:
            self.assertEqual(tool["inputSchema"]["type"], "object", tool["name"])


def _channel(*answers: dict) -> tuple[Channel, io.StringIO]:
    sink = io.StringIO()
    return Channel(io.StringIO("".join(json.dumps(answer) + "\n" for answer in answers)), sink), sink


class ApprovalTests(unittest.TestCase):
    HIGH = ApprovalRequest("Cancel all 2 reminders", RiskLevel.HIGH, "They cannot be brought back.", everyday=True)

    def test_reads_run_and_critical_is_never_asked(self) -> None:
        channel, sink = _channel()
        channel.can_ask = True
        decide = approver(channel)
        self.assertTrue(decide(ApprovalRequest("x", RiskLevel.LOW, "y")))
        self.assertTrue(decide(ApprovalRequest("x", RiskLevel.MEDIUM, "y")))
        self.assertFalse(decide(ApprovalRequest("Run a shell command", RiskLevel.CRITICAL, "y")))
        self.assertEqual(sink.getvalue(), "", "nothing was put to the client")

    def test_a_client_that_cannot_ask_has_high_refused_without_asking(self) -> None:
        channel, sink = _channel({"jsonrpc": "2.0", "id": "jarvis-approval-1", "result": {"action": "accept"}})
        self.assertFalse(approver(channel)(self.HIGH))
        self.assertEqual(sink.getvalue(), "")

    def test_high_is_asked_and_only_an_explicit_approve_is_a_yes(self) -> None:
        answers = {
            "accept-true": ({"action": "accept", "content": {"approve": True}}, True),
            "accept-false": ({"action": "accept", "content": {"approve": False}}, False),
            "accept-string": ({"action": "accept", "content": {"approve": "true"}}, False),
            "decline": ({"action": "decline"}, False),
            "decline-with-approve": ({"action": "decline", "content": {"approve": True}}, False),
            "cancel": ({"action": "cancel"}, False),
        }
        for label, (result, expected) in answers.items():
            channel, sink = _channel({"jsonrpc": "2.0", "id": "jarvis-approval-1", "result": result})
            channel.can_ask = True
            self.assertIs(approver(channel)(self.HIGH), expected, label)
            (asked,) = [json.loads(line) for line in sink.getvalue().splitlines()]
            self.assertEqual(asked["method"], "elicitation/create")
            self.assertIn("Cancel all 2 reminders", asked["params"]["message"])
            self.assertEqual(asked["params"]["requestedSchema"]["required"], ["approve"])

    def test_a_message_that_arrives_while_asking_is_held_and_a_closed_stream_is_a_no(self) -> None:
        ping = {"jsonrpc": "2.0", "id": 7, "method": "ping"}
        approve = {
            "jsonrpc": "2.0",
            "id": "jarvis-approval-1",
            "result": {"action": "accept", "content": {"approve": True}},
        }
        channel, _sink = _channel(ping, approve)
        channel.can_ask = True
        self.assertTrue(approver(channel)(self.HIGH))
        self.assertEqual([json.loads(line) for line in channel.held], [ping])
        closed, _ = _channel()
        closed.can_ask = True
        self.assertFalse(approver(closed)(self.HIGH))

    def test_the_handshake_reads_whether_the_client_can_ask(self) -> None:
        for capabilities, can in (({"elicitation": {}}, True), ({}, False), ({"elicitation": True}, False)):
            channel, _ = _channel()
            call(Server(echo, channel), "initialize", {"protocolVersion": PROTOCOL, "capabilities": capabilities})
            self.assertIs(channel.can_ask, can, capabilities)


class ThroughTheAppTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.everyday = Everyday(Path(self._tmp.name), llm="none")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_session(self, role: str, *messages: dict) -> list[dict]:
        sink = io.StringIO()
        channel = Channel(io.StringIO("".join(json.dumps(message) + "\n" for message in messages)), sink)
        self.everyday.orchestrator.context.web.approval_gate._ask = approver(channel)
        orchestrator, who = self.everyday.orchestrator, caller(role)

        async def ask(request: str) -> tuple[bool, str]:
            with acting_as(who):
                result = await orchestrator.handle(request)
            return result.ok, result.message

        asyncio.run(serve(channel, ask))
        return [json.loads(line) for line in sink.getvalue().splitlines()]

    @staticmethod
    def hello(elicitation: bool) -> dict:
        capabilities = {"elicitation": {}} if elicitation else {}
        params = {"protocolVersion": "2025-06-18", "capabilities": capabilities}
        return {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": params}

    @staticmethod
    def ask(ident: int, request: str) -> dict:
        params = {"name": "ask_jarvis", "arguments": {"request": request}}
        return {"jsonrpc": "2.0", "id": ident, "method": "tools/call", "params": params}

    def reminders(self) -> list:
        return self.everyday.orchestrator.context.reminders.list()

    def test_clearing_reminders_waits_for_approve_in_the_client(self) -> None:
        self.everyday.say("remind me to call mom at 6pm")
        self.everyday.say("remind me to pay rent tomorrow at 9am")
        declined = self.run_session(
            "personal",
            self.hello(True),
            self.ask(2, "cancel all reminders"),
            {"jsonrpc": "2.0", "id": "jarvis-approval-1", "result": {"action": "decline"}},
        )
        self.assertEqual(declined[1]["method"], "elicitation/create")
        self.assertTrue(declined[2]["result"]["isError"])
        self.assertEqual(len(self.reminders()), 2, "declined: both kept")

        approved = self.run_session(
            "personal",
            self.hello(True),
            self.ask(2, "cancel all reminders"),
            {"jsonrpc": "2.0", "id": "jarvis-approval-1", "result": {"action": "accept", "content": {"approve": True}}},
        )
        self.assertFalse(approved[2]["result"]["isError"], approved[2])
        self.assertEqual(self.reminders(), [])

    def test_a_client_that_cannot_ask_never_clears_them(self) -> None:
        self.everyday.say("remind me to call mom at 6pm")
        self.everyday.say("remind me to pay rent tomorrow at 9am")
        replies = self.run_session("personal", self.hello(False), self.ask(2, "cancel all reminders"))
        self.assertEqual([reply.get("id") for reply in replies], [1, 2], "nothing was put to the client")
        self.assertTrue(replies[1]["result"]["isError"])
        self.assertEqual(len(self.reminders()), 2)

    def test_shell_is_refused_even_for_the_owner_and_never_asked(self) -> None:
        for role in ("personal", "dev"):
            replies = self.run_session(role, self.hello(True), self.ask(2, "shell echo hi"))
            self.assertEqual([reply.get("id") for reply in replies], [1, 2], role)
            self.assertTrue(replies[1]["result"]["isError"], role)

    def test_answers_and_the_owner_only_knowledge(self) -> None:
        replies = self.run_session("personal", self.hello(False), self.ask(2, "what is 12 * 12"))
        self.assertIn("144", replies[1]["result"]["content"][0]["text"])
        params = {"name": "search_knowledge", "arguments": {"query": "tax"}}
        search = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": params}
        personal = self.run_session("personal", self.hello(False), search)
        self.assertTrue(personal[1]["result"]["isError"], "the knowledge base is the owner's")
        owner = self.run_session("dev", self.hello(False), search)
        self.assertNotIn("developer", owner[1]["result"]["content"][0]["text"].lower())

    def test_an_unknown_role_is_the_everyday_one(self) -> None:
        self.assertEqual(caller("root").role, "personal")
        self.assertEqual(caller(None).role, "personal")
        self.assertEqual(caller("dev").role, "dev")


class ConfigTests(unittest.TestCase):
    def test_the_claude_desktop_entry_runs_this_checkout(self) -> None:
        folder = Path("C:/code/jarvis")
        entry = config_entry(folder, python="C:/Python/python.exe")["mcpServers"]["jarvis"]
        self.assertEqual(entry["command"], "C:/Python/python.exe")
        self.assertEqual(entry["args"], ["-m", "laptop_agent.mcp_server", str(folder)])
        self.assertEqual(entry["env"], {"PYTHONPATH": str(folder / "src")})


if __name__ == "__main__":
    unittest.main()
