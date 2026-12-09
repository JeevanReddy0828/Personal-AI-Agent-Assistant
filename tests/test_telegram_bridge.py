from __future__ import annotations

import threading
import time
import unittest
from typing import Any

from laptop_agent.safety import ApprovalDenied, ApprovalGate, ApprovalRequest, RiskLevel
from laptop_agent.telegram_bridge import CHUNK, Bridge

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


if __name__ == "__main__":
    unittest.main()
