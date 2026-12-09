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
from laptop_agent.mcp_server import CALLER, Server, reads_only, serve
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
        self.assertEqual([tool["name"] for tool in tools], ["ask_jarvis"])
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
        asyncio.run(serve(io.StringIO("\n".join(lines) + "\n"), sink, echo))
        replies = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual([reply.get("id") for reply in replies], [1, None, 2])
        self.assertEqual(replies[1]["error"]["code"], -32700)
        self.assertEqual(replies[2]["result"]["content"][0]["text"], "heard: hi")


class SafetyTests(unittest.TestCase):
    def test_with_no_one_to_ask_only_reads_run(self) -> None:
        for risk, allowed in ((RiskLevel.MEDIUM, True), (RiskLevel.HIGH, False), (RiskLevel.CRITICAL, False)):
            self.assertIs(reads_only(ApprovalRequest("x", risk, "y")), allowed, risk)

    def test_a_client_gets_answers_but_cannot_run_a_shell_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            everyday = Everyday(Path(tmp), llm="none")

            async def ask(request: str) -> tuple[bool, str]:
                with acting_as(CALLER):
                    result = await everyday.orchestrator.handle(request)
                return result.ok, result.message

            server = Server(ask)
            maths = call(server, "tools/call", {"name": "ask_jarvis", "arguments": {"request": "what is 12 * 12"}})
            self.assertIn("144", maths["result"]["content"][0]["text"])
            everyday.approvals.clear()
            shell = call(server, "tools/call", {"name": "ask_jarvis", "arguments": {"request": "shell echo hi"}})
            self.assertTrue(shell["result"]["isError"])
            self.assertEqual(everyday.approvals, [], "refused before any card")


if __name__ == "__main__":
    unittest.main()
