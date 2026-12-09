"""`python -m laptop_agent.telegram_bridge [project folder]`: talk to J.A.R.V.I.S from Telegram.

A bot you create with @BotFather (TELEGRAM_BOT_TOKEN) long-polls Telegram from the laptop, so
nothing listens on a port. It answers one chat only, TELEGRAM_ALLOWED_CHAT_ID; a message from
any other chat is ignored and its id printed here, on the laptop, so the owner can find theirs.

Each message is handled as if typed in the app. A read runs; a HIGH action sends Approve / Deny
buttons to the chat and waits up to WAIT_SECONDS for a tap, denying when none comes; a CRITICAL
one (shutdown, deleting many files) is always refused from the phone: that is done at the
laptop. Messages are answered one at a time, while the poll keeps reading taps. Anyone holding
the phone's Telegram can approve, so the allowed chat should be yours alone. Proof of concept.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
import threading
import time
import urllib.request
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from laptop_agent.failures import record_failure
from laptop_agent.safety import ApprovalDenied, ApprovalRequest, RiskLevel

Api = Callable[[str, dict[str, Any]], Any]
Handle = Callable[[str], Awaitable[tuple[bool, str]]]
WAIT_SECONDS = 120
POLL_SECONDS = 30
CHUNK = 4000  # Telegram's limit is 4,096 characters a message


def telegram_api(token: str) -> Api:
    def call(method: str, params: dict[str, Any]) -> Any:
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/{method}",
            data=json.dumps(params).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=int(params.get("timeout", 0)) + 15) as response:  # noqa: S310
            body = json.loads(response.read())
        if not body.get("ok"):
            raise RuntimeError(f"Telegram {method}: {body.get('description', 'not ok')}")
        return body.get("result")

    return call


def chunks(text: str, size: int = CHUNK) -> list[str]:
    text = text or "(no reply)"
    return [text[start : start + size] for start in range(0, len(text), size)]


class Bridge:
    def __init__(self, api: Api, allowed_chat: int | None, handle: Handle, wait_seconds: float = WAIT_SECONDS) -> None:
        self._api = api
        self.allowed_chat = allowed_chat
        self._handle = handle
        self._wait = wait_seconds
        self._pending: dict[str, tuple[threading.Event, list[bool]]] = {}
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="telegram")
        self._loop: asyncio.AbstractEventLoop | None = None

    def ask(self, request: ApprovalRequest) -> bool:
        """The approval gate's question, asked in the chat; runs on the worker thread."""
        if request.risk in (RiskLevel.LOW, RiskLevel.MEDIUM):
            return True
        if request.risk == RiskLevel.CRITICAL or self.allowed_chat is None:
            return False
        key = secrets.token_hex(8)
        event, answer = threading.Event(), [False]
        self._pending[key] = (event, answer)
        text = f"Approve? {request.action}\nRisk: {request.risk.value}. {request.reason}"
        if request.preview:
            text += "\n\n" + request.preview[:600]
        try:
            self._send(
                text,
                reply_markup={
                    "inline_keyboard": [
                        [
                            {"text": "Approve", "callback_data": f"approve:{key}"},
                            {"text": "Deny", "callback_data": f"deny:{key}"},
                        ]
                    ]
                },
            )
            return event.wait(self._wait) and answer[0]
        finally:
            self._pending.pop(key, None)

    def on_update(self, update: dict[str, Any]) -> None:
        query = update.get("callback_query")
        if isinstance(query, dict):
            self._on_tap(query)
            return
        message = update.get("message")
        if not isinstance(message, dict):
            return
        chat = (message.get("chat") or {}).get("id")
        text = message.get("text")
        if chat != self.allowed_chat or self.allowed_chat is None:
            print(
                f"Ignored a Telegram message from chat {chat}. If that is you, set TELEGRAM_ALLOWED_CHAT_ID={chat}.",
                file=sys.stderr,
            )
            return
        if isinstance(text, str) and text.strip():
            self._worker.submit(self._answer, text.strip())

    def _on_tap(self, query: dict[str, Any]) -> None:
        try:
            self._api("answerCallbackQuery", {"callback_query_id": query.get("id")})
        except Exception as exc:
            record_failure("telegram/tap", exc)
        chat = ((query.get("message") or {}).get("chat") or {}).get("id")
        if chat != self.allowed_chat or self.allowed_chat is None:
            return
        verdict, _sep, key = str(query.get("data") or "").partition(":")
        pending = self._pending.get(key)
        if pending is not None and verdict in ("approve", "deny"):
            pending[1][0] = verdict == "approve"
            pending[0].set()

    def _answer(self, text: str) -> None:
        if self._loop is None:
            self._loop = asyncio.new_event_loop()
        try:
            _ok, reply = self._loop.run_until_complete(self._handle(text))
        except ApprovalDenied as exc:
            reply = str(exc)
        except Exception as exc:
            record_failure("telegram/answer", exc)
            reply = "Something went wrong answering that; it is in the failure log on the laptop."
        for part in chunks(reply):
            self._send(part)

    def _send(self, text: str, **extra: Any) -> None:
        try:
            self._api("sendMessage", {"chat_id": self.allowed_chat, "text": text, **extra})
        except Exception as exc:
            record_failure("telegram/send", exc)

    def poll_once(self, offset: int) -> int:
        updates = self._api(
            "getUpdates", {"offset": offset, "timeout": POLL_SECONDS, "allowed_updates": ["message", "callback_query"]}
        )
        for update in updates or []:
            offset = max(offset, int(update.get("update_id", 0)) + 1)
            self.on_update(update)
        return offset

    def close(self) -> None:
        self._worker.shutdown(wait=True)


def main() -> None:
    if len(sys.argv) > 1:
        os.chdir(sys.argv[1])
    from laptop_agent.app import build_orchestrator
    from laptop_agent.config import load_config

    load_config()  # reads .env into the environment
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("Set TELEGRAM_BOT_TOKEN in .env (create a bot with @BotFather) and run this again.")
    raw_chat = os.environ.get("TELEGRAM_ALLOWED_CHAT_ID", "").strip()
    allowed = int(raw_chat) if raw_chat.lstrip("-").isdigit() else None
    if allowed is None:
        print("No TELEGRAM_ALLOWED_CHAT_ID yet: message the bot once and its id is printed here.", file=sys.stderr)

    holder: list[Bridge] = []
    orchestrator = build_orchestrator(approval_callback=lambda request: holder[0].ask(request))

    async def handle(text: str) -> tuple[bool, str]:
        result = await orchestrator.handle(text)
        return result.ok, result.message

    bridge = Bridge(telegram_api(token), allowed, handle)
    holder.append(bridge)
    offset = 0
    print("J.A.R.V.I.S is listening on Telegram. Ctrl+C stops it.", file=sys.stderr)
    try:
        while True:
            try:
                offset = bridge.poll_once(offset)
            except Exception as exc:
                record_failure("telegram/poll", exc)
                time.sleep(5)
    except KeyboardInterrupt:
        pass
    finally:
        bridge.close()


if __name__ == "__main__":
    main()
