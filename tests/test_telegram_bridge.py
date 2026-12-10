from __future__ import annotations

import os
import shutil
import threading
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from laptop_agent import telegram_bridge
from laptop_agent.failures import FAILURES
from laptop_agent.health import _telegram_row
from laptop_agent.safety import ApprovalDenied, ApprovalGate, ApprovalRequest, RiskLevel
from laptop_agent.telegram_bridge import CHUNK, Bridge, routed, voice_to_text

ME, STRANGER = 1001, 2002


class FakeTelegram:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.updates: list[dict[str, Any]] = []

    def __call__(self, method: str, params: dict[str, Any]) -> Any:
        self.calls.append((method, params))
        if method == "getUpdates":
            ready, self.updates = self.updates, []
            return ready
        return True

    def sent(self) -> list[dict[str, Any]]:
        return [params for method, params in self.calls if method == "sendMessage"]


def message(chat: int, text: str, update_id: int = 1) -> dict[str, Any]:
    return {"update_id": update_id, "message": {"chat": {"id": chat}, "text": text}}


def tap(chat: int, data: str) -> dict[str, Any]:
    return {"update_id": 9, "callback_query": {"id": "q", "data": data, "message": {"chat": {"id": chat}}}}


class MessageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.api = FakeTelegram()
        self.heard: list[str] = []

        async def handle(text: str) -> tuple[bool, str]:
            self.heard.append(text)
            if text == "long":
                return True, "x" * (CHUNK + 10)
            if text == "risky":
                raise ApprovalDenied("Approval denied for: Run a shell command")
            return True, f"reply to {text}"

        self.bridge = Bridge(self.api, ME, handle, wait_seconds=0.2)

    def test_only_the_allowed_chat_is_answered(self) -> None:
        self.bridge.on_update(message(STRANGER, "what's on my calendar"))
        self.bridge.on_update(message(ME, "what's the weather"))
        self.bridge.close()
        self.assertEqual(self.heard, ["what's the weather"])
        self.assertEqual(self.api.sent(), [{"chat_id": ME, "text": "reply to what's the weather"}])

    def test_a_long_reply_is_split_and_a_refusal_is_said(self) -> None:
        self.bridge.on_update(message(ME, "long"))
        self.bridge.on_update(message(ME, "risky"))
        self.bridge.close()
        texts = [params["text"] for params in self.api.sent()]
        self.assertEqual([len(text) for text in texts[:2]], [CHUNK, 10])
        self.assertEqual(texts[2], "Approval denied for: Run a shell command")

    def test_polling_moves_past_what_it_read(self) -> None:
        self.api.updates = [message(ME, "a", update_id=41), message(ME, "b", update_id=42)]
        self.assertEqual(self.bridge.poll_once(0), 43)
        self.bridge.close()
        self.assertEqual(self.heard, ["a", "b"])


class ApprovalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.api = FakeTelegram()

        async def handle(text: str) -> tuple[bool, str]:
            return True, ""

        self.bridge = Bridge(self.api, ME, handle, wait_seconds=2)
        self.addCleanup(self.bridge.close)

    def asked(self, risk: RiskLevel, then: dict[str, Any] | None) -> bool:
        answer: list[bool] = []
        worker = threading.Thread(
            target=lambda: answer.append(self.bridge.ask(ApprovalRequest("Delete notes.txt", risk, "A change.")))
        )
        worker.start()
        if then is not None:
            for _ in range(100):
                if self.api.sent():
                    break
                time.sleep(0.01)
            key = self.api.sent()[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"].split(":", 1)[1]
            self.bridge.on_update(tap(then["chat"], f"{then['verdict']}:{key}"))
        worker.join(5)
        return answer[0]

    def test_a_tap_on_approve_or_deny_answers_the_card(self) -> None:
        self.assertTrue(self.asked(RiskLevel.HIGH, {"chat": ME, "verdict": "approve"}))
        self.assertFalse(self.asked(RiskLevel.HIGH, {"chat": ME, "verdict": "deny"}))
        self.assertIn("Approve? Delete notes.txt", self.api.sent()[0]["text"])

    def test_a_tap_from_another_chat_does_not_count_and_silence_denies(self) -> None:
        self.bridge._wait = 0.3
        self.assertFalse(self.asked(RiskLevel.HIGH, {"chat": STRANGER, "verdict": "approve"}))

    def test_reads_run_and_critical_is_never_asked_from_the_phone(self) -> None:
        self.assertTrue(self.bridge.ask(ApprovalRequest("Look up the weather", RiskLevel.MEDIUM, "network")))
        self.assertFalse(self.bridge.ask(ApprovalRequest("Shut down", RiskLevel.CRITICAL, "power")))
        self.assertEqual(self.api.sent(), [])


class ThroughTheGateTests(unittest.TestCase):
    """The bridge as the callback of the app's own ApprovalGate, the way `main` wires it."""

    def ask_for(self, risk: RiskLevel, verdict: str | None) -> list[str]:
        api = FakeTelegram()
        holder: list[Bridge] = []
        gate = ApprovalGate(lambda request: holder[0].ask(request))
        ran: list[str] = []

        async def handle(text: str) -> tuple[bool, str]:
            gate.require(ApprovalRequest(f"Delete {text}", risk, "A file is removed."))
            ran.append(text)
            return True, f"deleted {text}"

        bridge = Bridge(api, ME, handle, wait_seconds=5)
        holder.append(bridge)
        bridge.on_update(message(ME, "notes.txt"))
        if verdict is not None:
            cards: list[dict[str, Any]] = []
            for _ in range(500):
                cards = [params for params in api.sent() if "reply_markup" in params]
                if cards:
                    break
                time.sleep(0.01)
            key = cards[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"].split(":", 1)[1]
            bridge.on_update(tap(ME, f"{verdict}:{key}"))
        bridge.close()
        return ran + [params["text"] for params in api.sent() if "reply_markup" not in params]

    def test_a_risky_request_runs_only_after_approve_is_tapped(self) -> None:
        self.assertEqual(self.ask_for(RiskLevel.HIGH, "approve"), ["notes.txt", "deleted notes.txt"])
        self.assertEqual(self.ask_for(RiskLevel.HIGH, "deny"), ["Approval denied for: Delete notes.txt"])

    def test_a_critical_request_is_refused_without_a_card(self) -> None:
        self.assertEqual(self.ask_for(RiskLevel.CRITICAL, None), ["Approval denied for: Delete notes.txt"])


class InAppTests(unittest.TestCase):
    def test_a_turn_from_the_phone_asks_the_phone_and_any_other_asks_the_page(self) -> None:
        page: list[str] = []

        def fallback(request: ApprovalRequest) -> bool:
            page.append(request.action)
            return True

        ask = routed(fallback)
        high = ApprovalRequest("Cancel all 2 reminders", RiskLevel.HIGH, "y", everyday=True)
        self.assertTrue(ask(high))
        self.assertEqual(page, ["Cancel all 2 reminders"])

        api = FakeTelegram()
        seen: list[bool] = []

        async def handle(text: str) -> tuple[bool, str]:
            seen.append(ask(high))
            return True, "done"

        bridge = Bridge(api, ME, handle, wait_seconds=0.1)
        bridge.on_update(message(ME, "cancel all reminders"))
        bridge.close()
        self.assertEqual(seen, [False], "no tap came, so the phone's question was denied")
        self.assertEqual(page, ["Cancel all 2 reminders"], "the page was not asked")
        self.assertIn("Approve?", api.sent()[0]["text"])

    def test_due_reminders_are_pushed_once_and_old_ones_never(self) -> None:
        started = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
        items = [
            {"id": 1, "message": "before start", "due_at": "2026-12-09T08:59:00+00:00"},
            {"id": 2, "message": "call mom", "due_at": "2026-12-09T09:05:00+00:00"},
            {"id": 3, "message": "later", "due_at": "2026-12-09T10:00:00+00:00"},
            {"id": 4, "message": "bad", "due_at": "not a date"},
        ]
        api = FakeTelegram()
        bridge = Bridge(api, ME, _never_handle, reminders=lambda: items, started=started)
        now = datetime(2026, 12, 9, 9, 10, tzinfo=UTC)
        self.assertEqual(bridge.push_due(now), 1)
        self.assertEqual(bridge.push_due(now), 0)
        self.assertEqual([sent["text"] for sent in api.sent()], ["⏰ call mom"])
        items[1] = {**items[1], "due_at": "2026-12-09T09:08:00+00:00"}
        self.assertEqual(bridge.push_due(now), 1, "a repeat comes due again at a new time")
        silent = Bridge(FakeTelegram(), None, _never_handle, reminders=lambda: items, started=started)
        self.assertEqual(silent.push_due(now), 0, "no allowed chat, nowhere to send")
        bridge.close()
        silent.close()

    def test_a_voice_note_is_fetched_heard_and_answered(self) -> None:
        api = FakeTelegram()
        heard: list[str] = []
        fetched: list[str] = []

        def calls(method: str, params: dict[str, Any]) -> Any:
            return {"file_path": "voice/f1.oga"} if method == "getFile" else api(method, params)

        async def handle(text: str) -> tuple[bool, str]:
            heard.append(text)
            return True, f"reply to {text}"

        def download(path: str) -> bytes:
            fetched.append(path)
            return b"OggS"

        bridge = Bridge(calls, ME, handle, download=download, voice=lambda audio: (True, "what's the time"))
        bridge.on_update({"update_id": 3, "message": {"chat": {"id": ME}, "voice": {"file_id": "abc"}}})
        bridge.close()
        self.assertEqual(fetched, ["voice/f1.oga"])
        self.assertEqual(heard, ["what's the time"])
        self.assertEqual(
            [sent["text"] for sent in api.sent()], ["Heard: “what's the time”", "reply to what's the time"]
        )

        api2 = FakeTelegram()
        deaf = Bridge(
            lambda m, p: {"file_path": "v"} if m == "getFile" else api2(m, p),
            ME,
            _never_handle,
            download=lambda path: b"x",
            voice=lambda audio: (False, "Voice notes need ffmpeg"),
        )
        deaf.on_update({"update_id": 4, "message": {"chat": {"id": ME}, "voice": {"file_id": "abc"}}})
        deaf.close()
        self.assertEqual([sent["text"] for sent in api2.sent()], ["Voice notes need ffmpeg"])

    def test_voice_to_text_converts_with_ffmpeg_then_transcribes(self) -> None:
        commands: list[list[str]] = []

        def runner(command: list[str], **kwargs: Any) -> Any:
            commands.append(command)
            Path(command[-1]).write_bytes(b"RIFF")
            return SimpleNamespace(returncode=0, stderr="")

        def transcribe(path: str) -> Any:
            self.assertTrue(path.endswith(".wav"))
            return SimpleNamespace(ok=True, message="", data={"text": " hello there "})

        with patch.object(shutil, "which", return_value="ffmpeg"):
            self.assertEqual(voice_to_text(transcribe, runner)(b"OggS"), (True, "hello there"))
            self.assertIn("16000", commands[0])
            silent = voice_to_text(lambda path: SimpleNamespace(ok=True, message="", data={"text": ""}), runner)
            self.assertFalse(silent(b"OggS")[0])
            failed = voice_to_text(lambda path: SimpleNamespace(ok=False, message="no engine", data={}), runner)
            self.assertEqual(failed(b"OggS"), (False, "no engine"))
        with patch.object(shutil, "which", return_value=None):
            self.assertIn("ffmpeg", voice_to_text(transcribe, runner)(b"OggS")[1])

    def test_a_stranger_is_recorded_with_their_chat_id(self) -> None:
        FAILURES.clear()
        bridge = Bridge(FakeTelegram(), None, _never_handle)
        bridge.on_update(message(STRANGER, "hi"))
        bridge.close()
        self.assertEqual(FAILURES.recent(1)[0]["where"], "telegram/unknown-chat")


async def _never_handle(text: str) -> tuple[bool, str]:
    raise AssertionError(f"handled {text!r}")


class StartTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(telegram_bridge._RUNNING.clear)

    def test_no_token_no_bridge_and_no_row(self) -> None:
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": ""}):
            self.assertIsNone(telegram_bridge.start(object()))
            self.assertIsNone(telegram_bridge.status())
            self.assertIsNone(_telegram_row(telegram_bridge.status()))

    def test_never_on_a_hosted_copy(self) -> None:
        env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_ALLOWED_CHAT_ID": str(ME), "LAPTOP_AGENT_HOSTED": "1"}
        with patch.dict(os.environ, env), patch.object(telegram_bridge, "build") as build:
            self.assertIsNone(telegram_bridge.start(object()))
        build.assert_not_called()

    def test_with_a_token_it_runs_beside_the_app_and_setup_says_so(self) -> None:
        ran = threading.Event()
        fake = SimpleNamespace(run=lambda stop: ran.set(), watch_reminders=lambda stop: None, last_error=None)
        env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_ALLOWED_CHAT_ID": str(ME), "LAPTOP_AGENT_HOSTED": ""}
        with patch.dict(os.environ, env), patch.object(telegram_bridge, "build", return_value=fake) as build:
            self.assertIs(telegram_bridge.start(object()), fake)
            self.assertTrue(ran.wait(5))
            self.assertEqual(build.call_args.args[1:], ("t", ME))
            self.assertEqual((_telegram_row(telegram_bridge.status()) or {})["state"], "ready")
            fake.last_error = "timed out"
            self.assertEqual((_telegram_row(telegram_bridge.status()) or {})["state"], "busy")

    def test_setup_says_what_is_missing(self) -> None:
        self.assertEqual((_telegram_row({"chat": False, "running": True, "error": None}) or {})["state"], "missing")
        self.assertIn("TELEGRAM_ALLOWED_CHAT_ID", str((_telegram_row({"chat": False}) or {})["next"]))
        self.assertEqual((_telegram_row({"chat": True, "running": False}) or {})["state"], "off")


if __name__ == "__main__":
    unittest.main()
