"""The approval gate itself: a No stops the action, LOW is never asked, a cancel wins.

Tool tests reach the gate only by accident, so nothing exercised `ApprovalGate.require`
saying No on its own. These do, with a recorded `ask` and no tools at all.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from laptop_agent.access import acting_as
from laptop_agent.accounts import Principal
from laptop_agent.audit import AuditLogger
from laptop_agent.cancellation import OperationCancelled, cancel, operation
from laptop_agent.safety import ApprovalDenied, ApprovalGate, ApprovalRequest, RiskLevel

PERSONAL = Principal("p1", "family", "personal")
DEV = Principal("d1", "jeevan", "dev")
ASKED = (RiskLevel.MEDIUM, RiskLevel.HIGH, RiskLevel.CRITICAL)


def request(risk: RiskLevel) -> ApprovalRequest:
    return ApprovalRequest(action=f"a {risk.value} thing", risk=risk, reason="test")


class RecordingAsk:
    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.asked: list[str] = []

    def __call__(self, approval: ApprovalRequest) -> bool:
        self.asked.append(approval.action)
        return self.answer


class GateDecisionTests(unittest.TestCase):
    def test_a_no_raises_approval_denied_at_every_asked_level(self) -> None:
        for risk in ASKED:
            with self.subTest(risk):
                ask = RecordingAsk(False)
                with self.assertRaises(ApprovalDenied) as raised:
                    ApprovalGate(ask).require(request(risk))
                self.assertIn("Approval denied", str(raised.exception))
                self.assertEqual(ask.asked, [f"a {risk.value} thing"])

    def test_low_is_never_asked_for_anyone(self) -> None:
        for principal in (None, DEV, PERSONAL):
            with self.subTest(principal=principal):
                ask = RecordingAsk(False)
                with acting_as(principal):
                    ApprovalGate(ask).require(request(RiskLevel.LOW))
                self.assertEqual(ask.asked, [], "a LOW action must not raise an approval card")

    def test_every_asked_level_is_asked_exactly_once(self) -> None:
        for principal in (None, DEV):
            for risk in ASKED:
                with self.subTest(principal=principal, risk=risk):
                    ask = RecordingAsk(True)
                    with acting_as(principal):
                        ApprovalGate(ask).require(request(risk))
                    self.assertEqual(ask.asked, [f"a {risk.value} thing"])


class GateCancellationTests(unittest.TestCase):
    def test_a_yes_after_the_request_was_stopped_does_not_run_the_action(self) -> None:
        for risk in ASKED:
            with self.subTest(risk):
                request_id = f"gate-cancel-{risk.value}"

                def ask(approval: ApprovalRequest) -> bool:
                    cancel(request_id)
                    return True

                with operation(request_id):
                    with self.assertRaises(OperationCancelled):
                        ApprovalGate(ask).require(request(risk))


class GateAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "audit.jsonl"
        self.audit = AuditLogger(self.path)

    def approvals(self) -> list[dict[str, Any]]:
        lines = self.path.read_text(encoding="utf-8").splitlines() if self.path.exists() else []
        events = [json.loads(line) for line in lines]
        return [event["payload"] for event in events if event["event_type"] == "approval"]

    def test_a_denied_medium_is_recorded_as_asked_and_refused(self) -> None:
        with self.assertRaises(ApprovalDenied):
            ApprovalGate(RecordingAsk(False), audit=self.audit).require(request(RiskLevel.MEDIUM))
        records = self.approvals()
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0]["risk"], records[0]["approved"], records[0]["skipped"]), ("medium", False, False))

    def test_a_low_is_recorded_as_approved_without_asking(self) -> None:
        ApprovalGate(RecordingAsk(False), audit=self.audit).require(request(RiskLevel.LOW))
        records = self.approvals()
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0]["risk"], records[0]["approved"], records[0]["skipped"]), ("low", True, True))

    def test_a_personal_accounts_refused_high_is_recorded_as_refused_without_asking(self) -> None:
        ask = RecordingAsk(True)
        with acting_as(PERSONAL):
            with self.assertRaises(ApprovalDenied):
                ApprovalGate(ask, audit=self.audit).require(request(RiskLevel.HIGH))
        self.assertEqual(ask.asked, [])
        records = self.approvals()
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0]["risk"], records[0]["approved"], records[0]["skipped"]), ("high", False, True))


if __name__ == "__main__":
    unittest.main()
