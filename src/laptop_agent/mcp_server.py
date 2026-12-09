"""`python -m laptop_agent.mcp_server [project folder]`: J.A.R.V.I.S as an MCP server over stdio.

An MCP client (Claude Desktop, an IDE) starts this process and calls one tool, `ask_jarvis`,
with a request in plain words; the reply is the same text the app would show. There is no
approval card on the other end, so every request runs as a `personal` account: reads and
lookups run, while anything HIGH or CRITICAL (writing files, shell, sending mail, system
controls) and every developer-only command is refused before it starts. The client's model
reads every reply and may carry it off the laptop, which is one more reason the caller is held
to the everyday mode.

stdout carries only the protocol, one JSON-RPC message per line; anything the app prints goes
to stderr. With a project folder argument the process works from there, so `.env` and the data
folder are the app's own whatever folder the client started it in. Proof of concept.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from typing import IO, Any

from laptop_agent import __version__
from laptop_agent.access import acting_as
from laptop_agent.accounts import Principal
from laptop_agent.failures import record_failure
from laptop_agent.safety import ApprovalDenied, ApprovalRequest, RiskLevel
from laptop_agent.tools.mcp import PROTOCOL

Ask = Callable[[str], Awaitable[tuple[bool, str]]]
SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_REQUEST = 4000
CALLER = Principal("mcp-client", "mcp client", "personal")
TOOLS = [
    {
        "name": "ask_jarvis",
        "description": (
            "Ask the user's laptop assistant J.A.R.V.I.S, in plain words: their reminders, lists and "
            "remembered facts, the calendar, weather, news, web search, maths, units and time zones, "
            "and their notes and knowledge base. Read-only: it will not change files, run commands or "
            "send anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"request": {"type": "string", "description": "What to ask, as the user would say it."}},
            "required": ["request"],
        },
    }
]


def reads_only(request: ApprovalRequest) -> bool:
    """The gate's answer with no one to ask: a read or lookup runs, a change never does."""
    return request.risk in (RiskLevel.LOW, RiskLevel.MEDIUM)


def _error(ident: object, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


class Server:
    def __init__(self, ask: Ask) -> None:
        self._ask = ask

    async def respond(self, message: object) -> dict[str, Any] | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, -32600, "Not a JSON-RPC 2.0 request.")
        ident, method = message.get("id"), message.get("method")
        raw_params = message.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        if "id" not in message:
            return None  # a notification, such as notifications/initialized
        if method == "initialize":
            asked = params.get("protocolVersion")
            result: dict[str, Any] = {
                "protocolVersion": asked if asked in SUPPORTED else PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "jarvis", "version": __version__},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            if params.get("name") != "ask_jarvis":
                return _error(ident, -32602, f"Unknown tool: {params.get('name')}")
            raw_arguments = params.get("arguments")
            arguments: dict[str, Any] = raw_arguments if isinstance(raw_arguments, dict) else {}
            request = arguments.get("request")
            if not isinstance(request, str) or not request.strip():
                return _error(ident, -32602, "ask_jarvis needs a 'request' string.")
            result = await self._call(request.strip()[:MAX_REQUEST])
        else:
            return _error(ident, -32601, f"Method not found: {method}")
        return {"jsonrpc": "2.0", "id": ident, "result": result}

    async def _call(self, request: str) -> dict[str, Any]:
        try:
            ok, text = await self._ask(request)
        except ApprovalDenied as exc:
            ok, text = False, str(exc)
        except Exception as exc:
            record_failure("mcp-server/call", exc)
            ok, text = False, "J.A.R.V.I.S could not answer that just now."
        return {"content": [{"type": "text", "text": text}], "isError": not ok}


async def serve(source: IO[str], sink: IO[str], ask: Ask) -> None:
    server = Server(ask)
    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, source.readline)
        if not line:
            return
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            reply: dict[str, Any] | None = _error(None, -32700, "Parse error.")
        else:
            reply = await server.respond(message)
        if reply is not None:
            sink.write(json.dumps(reply) + "\n")
            sink.flush()


def main() -> None:
    if len(sys.argv) > 1:
        os.chdir(sys.argv[1])
    protocol_out = sys.stdout
    sys.stdout = sys.stderr  # a print anywhere in the app must not corrupt the protocol

    from laptop_agent.app import build_orchestrator

    orchestrator = build_orchestrator(approval_callback=reads_only)

    async def ask(request: str) -> tuple[bool, str]:
        with acting_as(CALLER):
            result = await orchestrator.handle(request)
        return result.ok, result.message

    asyncio.run(serve(sys.stdin, protocol_out, ask))


if __name__ == "__main__":
    main()
