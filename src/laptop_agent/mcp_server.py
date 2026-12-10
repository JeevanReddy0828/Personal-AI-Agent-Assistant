"""`python -m laptop_agent.mcp_server [project folder]`: J.A.R.V.I.S as an MCP server over stdio.

An MCP client (Claude Desktop, an IDE) starts this process and calls its tools: `ask_jarvis`
with a request in plain words, and four direct ones (`reminders`, `add_reminder`, `calendar`,
`search_knowledge`). Each becomes one request through `handle()`, so it is routed, limited by
the account and asked about at its own risk exactly as if it were typed in the app.

Who is asking: a `personal` account by default (LAPTOP_AGENT_MCP_ROLE=dev makes it the owner,
which the knowledge base and other developer-only commands need). The client's model reads
every reply and may carry it off the laptop, which is why the default is the everyday mode.

Approvals: a read or lookup (LOW, MEDIUM) runs. A HIGH step is put to the person in the client
with MCP elicitation, an Approve question, when the client said at `initialize` that it can ask;
a client that cannot ask has every HIGH step refused. A CRITICAL step (shell, power) is never
asked from a client: it is refused, and done at the laptop.

stdout carries only the protocol, one JSON-RPC message per line; anything the app prints goes
to stderr. With a project folder argument the process works from there, so `.env` and the data
folder are the app's own whatever folder the client started it in. `--config` prints the entry
to paste into Claude Desktop's `claude_desktop_config.json`.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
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
ROLES = ("personal", "dev")
CALENDAR_SPANS = ("today", "tomorrow", "week", "next")


def _text_input(name: str, description: str) -> dict[str, Any]:
    return {"type": "object", "properties": {name: {"type": "string", "description": description}}, "required": [name]}


TOOLS = [
    {
        "name": "ask_jarvis",
        "description": (
            "Ask the user's laptop assistant J.A.R.V.I.S, in plain words: reminders, lists and remembered "
            "facts, the calendar, weather, news, web search, maths, units and time zones. Everyday changes "
            "(a reminder, a list item) are made; anything risky is put to the user to approve first, and "
            "shell commands are never run from here."
        ),
        "inputSchema": _text_input("request", "What to ask, as the user would say it."),
    },
    {
        "name": "reminders",
        "description": "The user's upcoming reminders, timers and alarms.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "add_reminder",
        "description": "Set a reminder on the user's laptop, said as they would: 'call mom at 6pm', 'pay rent tomorrow'.",
        "inputSchema": _text_input("reminder", "What to be reminded of, and when."),
    },
    {
        "name": "calendar",
        "description": "The user's calendar: today, tomorrow, this week, or the next event.",
        "inputSchema": {
            "type": "object",
            "properties": {"when": {"type": "string", "enum": list(CALENDAR_SPANS)}},
            "required": ["when"],
        },
    },
    {
        "name": "search_knowledge",
        "description": "Search the user's indexed notes and documents (needs the owner's role).",
        "inputSchema": _text_input("query", "What to look for."),
    },
]


def _command(name: object, arguments: dict[str, Any]) -> str | None:
    """The one request a tool call stands for, or None when its arguments do not fit."""

    def text(key: str) -> str | None:
        value = arguments.get(key)
        return value.strip()[:MAX_REQUEST] if isinstance(value, str) and value.strip() else None

    if name == "ask_jarvis":
        return text("request")
    if name == "reminders":
        return "reminders"
    if name == "add_reminder":
        what = text("reminder")
        return f"remind me to {what.removeprefix('to ')}" if what else None
    if name == "calendar":
        when = arguments.get("when")
        return f"calendar {when}" if when in CALENDAR_SPANS else None
    if name == "search_knowledge":
        query = text("query")
        return f"knowledge search {query}" if query else None
    return None


def caller(role: str | None) -> Principal:
    return Principal("mcp-client", "mcp client", role if role in ROLES else "personal")


def _error(ident: object, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


class Channel:
    """The client's end of stdio. Besides replies it carries the one request this server sends
    back, `elicitation/create`, read inside a tool call: the main loop is waiting on that call
    and not reading, so nothing else takes the answer. Any other message that arrives meanwhile
    is held and answered after the call."""

    def __init__(self, source: IO[str], sink: IO[str]) -> None:
        self.source, self.sink = source, sink
        self.can_ask = False
        self.held: list[str] = []
        self._asked = 0

    def send(self, message: dict[str, Any]) -> None:
        self.sink.write(json.dumps(message) + "\n")
        self.sink.flush()

    def ask(self, question: str) -> bool:
        """Put a yes-or-no to the person in the client; only an explicit Approve is a yes."""
        if not self.can_ask:
            return False
        self._asked += 1
        ident = f"jarvis-approval-{self._asked}"
        schema = {
            "type": "object",
            "properties": {
                "approve": {"type": "boolean", "title": "Approve", "description": "Let J.A.R.V.I.S do this."}
            },
            "required": ["approve"],
        }
        self.send(
            {
                "jsonrpc": "2.0",
                "id": ident,
                "method": "elicitation/create",
                "params": {"message": question, "requestedSchema": schema},
            }
        )
        while True:
            line = self.source.readline()
            if not line:
                return False
            try:
                reply = json.loads(line)
            except json.JSONDecodeError:
                self.held.append(line)
                continue
            if isinstance(reply, dict) and reply.get("id") == ident and "method" not in reply:
                result = reply.get("result")
                if not isinstance(result, dict) or result.get("action") != "accept":
                    return False
                content = result.get("content")
                return isinstance(content, dict) and content.get("approve") is True
            self.held.append(line)


def approver(channel: Channel) -> Callable[[ApprovalRequest], bool]:
    def decide(request: ApprovalRequest) -> bool:
        if request.risk in (RiskLevel.LOW, RiskLevel.MEDIUM):
            return True
        if request.risk is RiskLevel.HIGH:
            preview = f"\n\n{request.preview}" if request.preview else ""
            return channel.ask(f"J.A.R.V.I.S asks before it will: {request.action}.\n{request.reason}{preview}")
        return False

    return decide


class Server:
    def __init__(self, ask: Ask, channel: Channel | None = None) -> None:
        self._ask = ask
        self._channel = channel

    async def respond(self, message: object) -> dict[str, Any] | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, -32600, "Not a JSON-RPC 2.0 request.")
        ident, method = message.get("id"), message.get("method")
        raw_params = message.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        if "id" not in message or method is None:
            return None  # a notification, or a late answer to an approval that already ended
        if method == "initialize":
            asked = params.get("protocolVersion")
            capabilities = params.get("capabilities")
            if self._channel is not None and isinstance(capabilities, dict):
                self._channel.can_ask = isinstance(capabilities.get("elicitation"), dict)
                info = params.get("clientInfo")
                client: dict[str, Any] = info if isinstance(info, dict) else {}
                print(
                    f"jarvis mcp: {client.get('name', 'a client')} {client.get('version', '')} connected; "
                    f"approvals {'asked in the client' if self._channel.can_ask else 'refused (it cannot ask)'}",
                    file=sys.stderr,
                )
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
            name = params.get("name")
            if name not in {tool["name"] for tool in TOOLS}:
                return _error(ident, -32602, f"Unknown tool: {name}")
            raw_arguments = params.get("arguments")
            arguments: dict[str, Any] = raw_arguments if isinstance(raw_arguments, dict) else {}
            request = _command(name, arguments)
            if request is None:
                return _error(ident, -32602, f"{name} was called without the arguments its schema asks for.")
            result = await self._call(request)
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


async def serve(channel: Channel, ask: Ask) -> None:
    server = Server(ask, channel)
    loop = asyncio.get_running_loop()
    while True:
        line = channel.held.pop(0) if channel.held else await loop.run_in_executor(None, channel.source.readline)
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
            channel.send(reply)


def config_entry(folder: Path, python: str = sys.executable) -> dict[str, Any]:
    """The `mcpServers` entry for Claude Desktop, with this interpreter and this checkout."""
    return {
        "mcpServers": {
            "jarvis": {
                "command": python,
                "args": ["-m", "laptop_agent.mcp_server", str(folder)],
                "env": {"PYTHONPATH": str(folder / "src")},
            }
        }
    }


def main() -> None:
    if sys.argv[1:2] == ["--config"]:
        print(json.dumps(config_entry(Path(__file__).resolve().parents[2]), indent=2))
        return
    if len(sys.argv) > 1:
        os.chdir(sys.argv[1])
    protocol_out = sys.stdout
    sys.stdout = sys.stderr  # a print anywhere in the app must not corrupt the protocol

    from laptop_agent.app import build_orchestrator

    channel = Channel(sys.stdin, protocol_out)
    orchestrator = build_orchestrator(approval_callback=approver(channel))
    who = caller(os.environ.get("LAPTOP_AGENT_MCP_ROLE"))

    async def ask(request: str) -> tuple[bool, str]:
        with acting_as(who):
            result = await orchestrator.handle(request)
        return result.ok, result.message

    asyncio.run(serve(channel, ask))


if __name__ == "__main__":
    main()
