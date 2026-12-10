"""Talk to J.A.R.V.I.S from Telegram: started by the app itself when TELEGRAM_BOT_TOKEN is set.

A bot you create with @BotFather long-polls Telegram from the laptop, so nothing listens on a
port. It answers one chat only, TELEGRAM_ALLOWED_CHAT_ID; a message from any other chat is
ignored and recorded in the failure log (`failures`) with its chat id, so the owner can find
theirs. `python -m laptop_agent.telegram_bridge [project folder]` runs it without the web app.

Each message is handled as if typed in the app, with no signed-in account (like the scheduler):
the allowed chat is the owner's phone. A read runs; a HIGH action sends Approve / Deny buttons
to the chat and waits up to WAIT_SECONDS for a tap, denying when none comes; a CRITICAL one
(shell, shutdown) is always refused from the phone: that is done at the laptop. Inside the app
a turn from the phone asks the phone and a turn from the page asks the page (`routed`).

Reminders, timers and alarms that come due while it runs are sent to the chat too. A voice note
is converted to WAV with ffmpeg (when installed) and transcribed by the app's own speech-to-text,
then answered like a typed message. It never starts on a hosted copy (`LAPTOP_AGENT_HOSTED`),
where it would act with the owner's rights on someone else's server.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from laptop_agent.failures import record_failure
from laptop_agent.safety import ApprovalDenied, ApprovalRequest, RiskLevel

Api = Callable[[str, dict[str, Any]], Any]
Download = Callable[[str], bytes]
Handle = Callable[[str], Awaitable[tuple[bool, str]]]
Voice = Callable[[bytes], tuple[bool, str]]
Reminders = Callable[[], list[dict[str, Any]]]
WAIT_SECONDS = 120
POLL_SECONDS = 30
REMINDER_SECONDS = 15
CHUNK = 4000  # Telegram's limit is 4,096 characters a message
MAX_VOICE_BYTES = 10_000_000
_ASKING: contextvars.ContextVar[Bridge | None] = contextvars.ContextVar("telegram_asking", default=None)
_RUNNING: list[Bridge] = []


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


def telegram_download(token: str) -> Download:
    def download(file_path: str) -> bytes:
        url = f"https://api.telegram.org/file/bot{token}/{file_path}"
        with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310
            return bytes(response.read(MAX_VOICE_BYTES + 1))

    return download


def chunks(text: str, size: int = CHUNK) -> list[str]:
    text = text or "(no reply)"
    return [text[start : start + size] for start in range(0, len(text), size)]


def routed(fallback: Callable[[ApprovalRequest], bool]) -> Callable[[ApprovalRequest], bool]:
    """The gate's question goes to the phone for a turn that came from it, else to `fallback`."""

    def ask(request: ApprovalRequest) -> bool:
        bridge = _ASKING.get()
        return bridge.ask(request) if bridge is not None else fallback(request)

    return ask


def voice_to_text(transcribe: Callable[..., Any], runner: Callable[..., Any] = subprocess.run) -> Voice:
    """OGG/Opus from Telegram -> 16 kHz mono WAV with ffmpeg -> the app's speech-to-text."""

    def hear(audio: bytes) -> tuple[bool, str]:
        if shutil.which("ffmpeg") is None:
            return False, "Voice notes need ffmpeg on the laptop to read Telegram's audio. Install it, or type instead."
        with tempfile.TemporaryDirectory(prefix="jarvis-voice-") as raw:
            source, wav = Path(raw) / "note.ogg", Path(raw) / "note.wav"
            source.write_bytes(audio)
            command = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(source), "-ar", "16000", "-ac", "1"]
            try:
                done = runner([*command, "-sample_fmt", "s16", str(wav)], capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.SubprocessError) as exc:
                record_failure("telegram/voice", exc)
                return False, "ffmpeg could not read that voice note."
            if done.returncode != 0 or not wav.is_file():
                record_failure("telegram/voice", str(getattr(done, "stderr", ""))[:300] or "no output")
                return False, "ffmpeg could not read that voice note."
            result = transcribe(str(wav))
        text = str(result.data.get("text") or "").strip() if result.ok else ""
        if not result.ok:
            return False, result.message
        return (True, text) if text else (False, "I couldn't make out any words in that voice note.")

    return hear


class Bridge:
    def __init__(
        self,
        api: Api,
        allowed_chat: int | None,
        handle: Handle,
        wait_seconds: float = WAIT_SECONDS,
        *,
        download: Download | None = None,
        voice: Voice | None = None,
        reminders: Reminders | None = None,
        started: datetime | None = None,
    ) -> None:
        self._api = api
        self.allowed_chat = allowed_chat
        self._handle = handle
        self._wait = wait_seconds
        self._download = download
        self._voice = voice
        self._reminders = reminders
        self._started = started or datetime.now().astimezone()
        self._pushed: set[str] = set()
        self._pending: dict[str, tuple[threading.Event, list[bool]]] = {}
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="telegram")
        self._loop: asyncio.AbstractEventLoop | None = None
        self.last_error: str | None = None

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
        if chat != self.allowed_chat or self.allowed_chat is None:
            record_failure("telegram/unknown-chat", "a message from a chat that is not allowed", chat=chat)
            print(
                f"Ignored a Telegram message from chat {chat}. If that is you, set TELEGRAM_ALLOWED_CHAT_ID={chat}.",
                file=sys.stderr,
            )
            return
        text = message.get("text")
        voice = message.get("voice") or message.get("audio")
        if isinstance(text, str) and text.strip():
            self._worker.submit(self._answer, text.strip())
        elif isinstance(voice, dict) and voice.get("file_id"):
            self._worker.submit(self._answer_voice, str(voice["file_id"]))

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
        token = _ASKING.set(self)
        try:
            _ok, reply = self._loop.run_until_complete(self._handle(text))
        except ApprovalDenied as exc:
            reply = str(exc)
        except Exception as exc:
            record_failure("telegram/answer", exc)
            reply = "Something went wrong answering that; it is in the failure log on the laptop."
        finally:
            _ASKING.reset(token)
        for part in chunks(reply):
            self._send(part)

    def _answer_voice(self, file_id: str) -> None:
        if self._voice is None or self._download is None:
            self._send("I can't listen to voice notes here; type it instead.")
            return
        try:
            found = self._api("getFile", {"file_id": file_id})
            audio = self._download(str((found or {}).get("file_path") or ""))
        except Exception as exc:
            record_failure("telegram/voice", exc)
            self._send("I couldn't fetch that voice note from Telegram.")
            return
        if len(audio) > MAX_VOICE_BYTES:
            self._send("That voice note is too long for me; keep it under a few minutes.")
            return
        heard, text = self._voice(audio)
        if not heard:
            self._send(text)
            return
        self._send(f"Heard: “{text}”")
        self._answer(text)

    def push_due(self, now: datetime | None = None) -> int:
        """Send each reminder that has come due since the bridge started, once."""
        if self._reminders is None or self.allowed_chat is None:
            return 0
        now = now or datetime.now().astimezone()
        sent = 0
        for item in self._reminders():
            try:
                at = datetime.fromisoformat(str(item.get("due_at", "")))
            except ValueError:
                continue
            key = f"{item.get('id')}@{item.get('due_at')}"
            if self._started <= at <= now and key not in self._pushed:
                self._pushed.add(key)
                self._send(f"⏰ {item.get('message') or 'Reminder'}")
                sent += 1
        return sent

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

    def run(self, stop: threading.Event) -> None:
        offset = 0
        while not stop.is_set():
            try:
                offset = self.poll_once(offset)
                self.last_error = None
            except Exception as exc:
                record_failure("telegram/poll", exc)
                self.last_error = str(exc)[:200]
                stop.wait(5)

    def watch_reminders(self, stop: threading.Event) -> None:
        while not stop.wait(REMINDER_SECONDS):
            try:
                self.push_due()
            except Exception as exc:  # a broken store must not stop the watch
                record_failure("telegram/reminders", exc)

    def close(self) -> None:
        self._worker.shutdown(wait=True)


def settings() -> tuple[str, int | None] | None:
    """The bot token and the allowed chat from the environment, or None with no token."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        return None
    raw_chat = os.environ.get("TELEGRAM_ALLOWED_CHAT_ID", "").strip()
    return token, int(raw_chat) if raw_chat.lstrip("-").isdigit() else None


def build(orchestrator: Any, token: str, allowed: int | None) -> Bridge:
    async def handle(text: str) -> tuple[bool, str]:
        result = await orchestrator.handle(text)
        return result.ok, result.message

    context = orchestrator.context
    return Bridge(
        telegram_api(token),
        allowed,
        handle,
        download=telegram_download(token),
        voice=voice_to_text(context.transcribe.transcribe_media),
        reminders=context.reminders.list,
    )


def start(orchestrator: Any, stop: threading.Event | None = None) -> Bridge | None:
    """Start the bridge beside the web app, on daemon threads, when a token is set."""
    from laptop_agent.access import hosted

    found = settings()
    if found is None or hosted():
        return None
    bridge = build(orchestrator, *found)
    stop = stop or threading.Event()
    threading.Thread(target=bridge.run, args=(stop,), name="telegram-poll", daemon=True).start()
    threading.Thread(target=bridge.watch_reminders, args=(stop,), name="telegram-reminders", daemon=True).start()
    _RUNNING[:] = [bridge]
    return bridge


def status() -> dict[str, object] | None:
    """For Setup: None when no bot is configured; else whether a chat is allowed, whether the
    bridge runs in this process, and the last error reaching Telegram."""
    found = settings()
    if found is None:
        return None
    bridge = _RUNNING[0] if _RUNNING else None
    return {"chat": found[1] is not None, "running": bridge is not None, "error": bridge.last_error if bridge else None}


def main() -> None:
    if len(sys.argv) > 1:
        os.chdir(sys.argv[1])
    from laptop_agent.app import build_orchestrator
    from laptop_agent.config import load_config

    load_config()  # reads .env into the environment
    found = settings()
    if found is None:
        sys.exit("Set TELEGRAM_BOT_TOKEN in .env (create a bot with @BotFather) and run this again.")
    if found[1] is None:
        print("No TELEGRAM_ALLOWED_CHAT_ID yet: message the bot once and its id is printed here.", file=sys.stderr)
    holder: list[Bridge] = []
    orchestrator = build_orchestrator(approval_callback=lambda request: holder[0].ask(request))
    bridge = build(orchestrator, *found)
    holder.append(bridge)
    stop = threading.Event()
    threading.Thread(target=bridge.watch_reminders, args=(stop,), daemon=True).start()
    print("J.A.R.V.I.S is listening on Telegram. Ctrl+C stops it.", file=sys.stderr)
    try:
        bridge.run(stop)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        bridge.close()


if __name__ == "__main__":
    main()
