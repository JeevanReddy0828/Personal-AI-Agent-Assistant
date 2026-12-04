"""Real texts through Surge: sending, one-time codes, and the command that reaches them.

`surge-sdk` is an optional extra, so every test hands the tool a fake client: nothing here
touches the network, and the suite runs on a machine without the SDK installed. A missing
key is exercised for real, because that path must fail before any approval card.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from laptop_agent.safety import ApprovalDenied, ApprovalGate, RiskLevel
from laptop_agent.tools import surge_sms
from laptop_agent.tools.surge_sms import MAX_TEXT, SurgeSMSTool, phone_number

import test_orchestrator


class _Messages:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.error: BaseException | None = None

    def create(self, account_id: str, *, to: str, body: str):
        self.calls.append((account_id, to, body))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(id="msg_01test", status="queued")


class _Verifications:
    def __init__(self) -> None:
        self.created: list[str] = []
        self.checked: list[tuple[str, str]] = []
        self.result = "ok"
        self.error: BaseException | None = None

    # The SDK's own signature (docs.surge.app, "Send and verify a code"): a verification
    # belongs to the key, not to an account, so it takes no account_id.
    def create(self, *, phone_number: str):
        self.created.append(phone_number)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(id="vfn_01test", status="pending", phone_number=phone_number, attempt_count=0)

    def check(self, id: str, *, code: str):
        self.checked.append((id, code))
        if self.error is not None:
            raise self.error
        status = "verified" if self.result == "ok" else "pending"
        return SimpleNamespace(result=self.result, verification=SimpleNamespace(id=id, status=status, attempt_count=1))


class _FakeSurge:
    """The two SDK resources the tool calls, recording what it was asked to do."""

    def __init__(self) -> None:
        self.messages = _Messages()
        self.verifications = _Verifications()


class SurgeSMSToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cards: list = []
        self.approve = True

        def ask(request) -> bool:
            self.cards.append(request)
            return self.approve

        self.gate = ApprovalGate(ask=ask)
        self.client = _FakeSurge()
        self.tool = SurgeSMSTool(self.gate, client_factory=lambda: self.client)
        env = patch.dict(os.environ, {"SURGE_API_KEY": "sk_test", "SURGE_ACCOUNT_ID": "acct_test"})
        env.start()
        self.addCleanup(env.stop)

    def test_a_text_asks_high_and_reaches_surge(self) -> None:
        result = self.tool.send("+1 (801) 555-1234", "  your table is ready  ")
        self.assertTrue(result.ok, result.message)
        self.assertIs(self.cards[0].risk, RiskLevel.HIGH)
        self.assertEqual(self.cards[0].preview, "your table is ready")
        self.assertEqual(self.client.messages.calls, [("acct_test", "+18015551234", "your table is ready")])
        self.assertEqual(result.data["message_id"], "msg_01test")

    def test_a_denied_card_sends_nothing(self) -> None:
        self.approve = False
        with self.assertRaises(ApprovalDenied):
            self.tool.send("+18015551234", "hi")
        self.assertEqual(self.client.messages.calls, [])

    def test_numbers_are_refused_unless_they_are_e164(self) -> None:
        for number in ("", "8015551234", "+0123456789", "mom"):
            with self.subTest(number):
                self.assertFalse(self.tool.send(number, "hi").ok)
        self.assertEqual((self.cards, self.client.messages.calls), ([], []))
        self.assertEqual(phone_number("+1 (801) 555-1234"), "+18015551234")
        self.assertEqual(phone_number("mom"), "")

    def test_empty_and_overlong_texts_are_refused_before_a_card(self) -> None:
        for body in ("   ", "x" * (MAX_TEXT + 1)):
            with self.subTest(body[:10]):
                self.assertFalse(self.tool.send("+18015551234", body).ok)
        self.assertEqual(self.cards, [])

    def test_a_send_failure_is_reported_and_recorded(self) -> None:
        self.client.messages.error = RuntimeError("surge is down")
        with patch.object(surge_sms, "record_failure") as recorded:
            result = self.tool.send("+18015551234", "hi")
        self.assertFalse(result.ok)
        self.assertIn("surge is down", result.message)
        recorded.assert_called_once()

    def test_a_missing_key_asks_for_it_before_any_card(self) -> None:
        with patch.dict(os.environ, {"SURGE_API_KEY": ""}):
            tool = SurgeSMSTool(self.gate)      # the real factory reads the environment
            result = tool.send("+18015551234", "hi")
        self.assertFalse(result.ok)
        self.assertIn("SURGE_API_KEY", result.message)
        self.assertEqual(self.cards, [])

    def test_a_missing_account_is_named(self) -> None:
        with patch.dict(os.environ, {"SURGE_ACCOUNT_ID": ""}):
            result = self.tool.send("+18015551234", "hi")
        self.assertFalse(result.ok)
        self.assertIn("SURGE_ACCOUNT_ID", result.message)
        self.assertEqual(self.client.messages.calls, [])

    def test_a_code_is_sent_then_checked(self) -> None:
        started = self.tool.start_verification("+1 (801) 555-1234")
        self.assertTrue(started.ok, started.message)
        self.assertEqual(self.client.verifications.created, ["+18015551234"])
        self.assertIs(self.cards[0].risk, RiskLevel.HIGH)
        checked = self.tool.check_verification("123456")
        self.assertTrue(checked.ok, checked.message)
        self.assertEqual(self.client.verifications.checked, [("vfn_01test", "123456")])
        self.assertIs(self.cards[-1].risk, RiskLevel.MEDIUM)

    def test_a_wrong_code_leaves_the_verification_open_for_a_retry(self) -> None:
        self.tool.start_verification("+18015551234")
        self.client.verifications.result = "incorrect"
        wrong = self.tool.check_verification("000000")
        self.assertFalse(wrong.ok)
        self.assertIn("not right", wrong.message)
        self.client.verifications.result = "ok"
        self.assertTrue(self.tool.check_verification("123456").ok)

    def test_a_code_without_a_verification_is_refused(self) -> None:
        result = self.tool.check_verification("123456")
        self.assertFalse(result.ok)
        self.assertIn("sms code", result.message)
        self.assertEqual(self.client.verifications.checked, [])

    def test_the_code_must_be_six_digits(self) -> None:
        self.tool.start_verification("+18015551234")
        self.assertFalse(self.tool.check_verification("12345").ok)
        self.assertEqual(self.client.verifications.checked, [])


class SmsCommandTests(unittest.TestCase):
    build = test_orchestrator.OrchestratorTests.build
    config = test_orchestrator.OrchestratorTests.config

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.orch = self.build(Path(temp.name))
        self.client = _FakeSurge()
        env = patch.dict(os.environ, {"SURGE_API_KEY": "sk_test", "SURGE_ACCOUNT_ID": "acct_test"})
        env.start()
        self.addCleanup(env.stop)
        factory = patch.object(surge_sms, "surge_client", return_value=self.client)
        factory.start()
        self.addCleanup(factory.stop)

    def say(self, text: str):
        return asyncio.run(self.orch.handle(text, history=[]))

    def test_sms_sends_a_text(self) -> None:
        result = self.say("sms +18015551234 :: your table is ready")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.client.messages.calls, [("acct_test", "+18015551234", "your table is ready")])

    def test_a_code_and_its_check_reach_surge(self) -> None:
        started = self.say("sms code +18015551234")
        self.assertTrue(started.ok, started.message)
        checked = self.say("sms verify 123456")
        self.assertTrue(checked.ok, checked.message)
        self.assertEqual(self.client.verifications.checked, [("vfn_01test", "123456")])

    def test_sms_without_its_shape_gets_the_usage(self) -> None:
        result = self.say("sms")
        self.assertFalse(result.ok)
        self.assertIn("sms +18015551234 ::", result.message)
        self.assertEqual(self.client.messages.calls, [])


if __name__ == "__main__":
    unittest.main()
