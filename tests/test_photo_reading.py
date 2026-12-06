"""A picture the vision model cannot look at says why, and shows the text in it.

Reported from the phone: one photo answered "Read 239 character(s) of text from the image."
and showed none of it; the next said "no vision model is configured and OCR is unavailable"
while a vision model was configured - NVIDIA had retired it, and it answered HTTP 410."""

from __future__ import annotations

import asyncio
import io
import json
import tempfile
import unittest
import urllib.error
from dataclasses import replace
from pathlib import Path

import test_orchestrator

import laptop_agent.tools.transcribe as transcribe_module
from laptop_agent.access import acting_as
from laptop_agent.accounts import Principal
from laptop_agent.agents.orchestrator import AgentOrchestrator
from laptop_agent.model_status import BROKEN
from laptop_agent.planner import Planner
from laptop_agent.planner.openai_compatible import OpenAICompatiblePlannerProvider
from laptop_agent.safety import ApprovalDenied, ApprovalRequest, RiskLevel
from laptop_agent.tools.transcribe import MissingDependencyError, TranscribeTool

RECEIPT = "TOTAL 12.40\nTHANK YOU"


def retired(payload: dict) -> str:
    raise urllib.error.HTTPError("u", 410, "Gone", {}, io.BytesIO(b"{}"))  # type: ignore[arg-type]


def no_tesseract(path: Path) -> str:
    raise MissingDependencyError("Tesseract OCR binary not found.")


class PhotoReadingTests(unittest.TestCase):
    build = test_orchestrator.OrchestratorTests.build
    config = test_orchestrator.OrchestratorTests.config

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.photo = self.root / "image.jpg"
        self.photo.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32)

    def orchestrator(self, ocr=lambda path: RECEIPT, vision=retired):
        o = self.build(self.root / "data")
        o.context = replace(o.context, transcribe=TranscribeTool(ocr_backend=ocr))
        o.vision_planner = (
            Planner(OpenAICompatiblePlannerProvider("k", "old/vision-model", transport=vision)) if vision else None
        )
        return o

    def look(self, o, command: str | None = None):
        return asyncio.run(o.handle(command or f"describe image {self.photo}"))

    def test_the_text_is_shown_with_the_reason_the_picture_was_not_seen(self) -> None:
        result = self.look(self.orchestrator())
        self.assertTrue(result.ok, result.message)
        self.assertIn("TOTAL 12.40", result.message)
        self.assertIn("retired", result.message)
        self.assertIn("old/vision-model", result.message)
        self.assertNotIn("character(s) of text from", result.message)
        self.assertEqual(result.data["ocr_text"], RECEIPT)

    def test_a_routed_reply_keeps_the_reason(self) -> None:
        result = self.look(self.orchestrator())
        self.assertEqual(AgentOrchestrator._humanize(result), result.message)

    def test_a_photo_without_text_names_the_retired_model_not_a_missing_one(self) -> None:
        result = self.look(self.orchestrator(ocr=lambda path: ""))
        self.assertFalse(result.ok)
        self.assertIn("retired", result.message)
        self.assertIn("no readable text", result.message)
        self.assertNotIn("no vision model is configured", result.message)

    def test_both_failing_gives_both_reasons(self) -> None:
        result = self.look(self.orchestrator(ocr=no_tesseract))
        self.assertFalse(result.ok)
        self.assertIn("retired", result.message)
        self.assertIn("Tesseract OCR binary not found", result.message)

    def test_without_a_vision_model_it_says_so(self) -> None:
        result = self.look(self.orchestrator(vision=None))
        self.assertTrue(result.ok, result.message)
        self.assertIn("no vision model is configured", result.message)
        self.assertIn("TOTAL 12.40", result.message)

    def test_a_busy_vision_model_is_not_called_broken(self) -> None:
        def busy(payload: dict) -> str:
            raise urllib.error.HTTPError("u", 503, "Busy", {}, io.BytesIO(b"{}"))  # type: ignore[arg-type]

        result = self.look(self.orchestrator(vision=busy))
        self.assertIn("unavailable right now", result.message)
        self.assertNotIn("OPENAI_VISION_MODEL", result.message)

    def test_a_provider_without_failure_reports_still_works(self) -> None:
        class OldVision:
            def describe_image(self, path, prompt, model=None):
                return None

        o = self.orchestrator()
        o.vision_planner = Planner(OldVision())
        result = self.look(o)
        self.assertTrue(result.ok, result.message)
        self.assertIn("gave no answer", result.message)

    def test_the_screen_shows_its_text_too(self) -> None:
        result = self.look(self.orchestrator(), "read screen")
        self.assertTrue(result.ok, result.message)
        self.assertIn("TOTAL 12.40", result.message)
        self.assertIn("retired", result.message)

    def test_the_webcam_shows_its_text_too(self) -> None:
        result = self.look(self.orchestrator(), "look at webcam")
        self.assertTrue(result.ok, result.message)
        self.assertIn("TOTAL 12.40", result.message)
        self.assertIn("retired", result.message)


class DescribeImageAsksFirstTests(unittest.TestCase):
    """A local picture leaves the laptop for the hosted vision model, so it is asked about at
    HIGH: the web app runs MEDIUM without a card, and `describe image` asked nothing at all."""

    build = test_orchestrator.OrchestratorTests.build
    config = test_orchestrator.OrchestratorTests.config

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.photo = self.root / "holiday.jpg"
        self.photo.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32)
        self.sent: list[dict] = []
        self.read: list[Path] = []
        self.asked: list[ApprovalRequest] = []
        self.approve = True
        self.o = self.build(self.root / "data")
        self.o.context = replace(
            self.o.context, transcribe=TranscribeTool(ocr_backend=lambda path: self.read.append(path) or RECEIPT)
        )
        self.o.vision_planner = Planner(
            OpenAICompatiblePlannerProvider(
                "k", "vision", transport=lambda payload: self.sent.append(payload) or "A beach."
            )
        )
        self.o.context.web.approval_gate._ask = lambda request: self.asked.append(request) or self.approve

    def test_a_local_picture_is_asked_about_at_high(self) -> None:
        result = asyncio.run(self.o.handle(f"describe image {self.photo}"))
        self.assertEqual(result.message, "A beach.")
        (request,) = self.asked
        self.assertEqual(request.risk, RiskLevel.HIGH)
        self.assertTrue(request.everyday)
        self.assertIn("holiday.jpg", request.action)
        self.assertEqual(len(self.sent), 1)

    def test_a_refused_upload_sends_nothing(self) -> None:
        self.approve = False
        with self.assertRaises(ApprovalDenied):
            self.o._describe_image(str(self.photo))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.read, [])

    def test_a_personal_account_is_asked_with_a_card(self) -> None:
        # The owner's decision: a personal account may describe a picture, with a card.
        with acting_as(Principal("p1", "family", "personal")):
            result = asyncio.run(self.o.handle(f"describe image {self.photo}"))
        self.assertEqual(result.message, "A beach.")
        (request,) = self.asked
        self.assertEqual((request.risk, request.everyday), (RiskLevel.HIGH, True))
        self.assertEqual(len(self.sent), 1)

    def test_a_question_after_the_path_is_what_the_vision_model_is_asked(self) -> None:
        # A personal account's typed question arrives as `describe image <path> :: <question>`.
        for verb in ("describe image", "look at image"):
            self.sent.clear()
            with self.subTest(verb), acting_as(Principal("p1", "family", "personal")):
                result = asyncio.run(self.o.handle(f"{verb} {self.photo} :: what is the total"))
                self.assertEqual(result.message, "A beach.")
                self.assertIn("what is the total", json.dumps(self.sent))

    def test_a_file_that_is_not_a_picture_is_refused_before_any_card(self) -> None:
        # One card used to send `~/.ssh/id_ed25519` to the vision model's provider.
        key = self.root / "id_ed25519"
        key.write_text("-----BEGIN OPENSSH PRIVATE KEY-----")
        for path in (key, self.root / "notes.txt"):
            path.touch()
            with self.subTest(path.name):
                result = self.o._describe_image(str(path))
                self.assertFalse(result.ok)
                self.assertIn("picture", result.message)
        self.assertEqual((self.asked, self.sent, self.read), ([], [], []))

    def test_without_a_vision_model_nothing_is_asked(self) -> None:
        self.o.vision_planner = None
        result = self.o._describe_image(str(self.photo))
        self.assertIn("TOTAL 12.40", result.message)
        self.assertEqual(self.asked, [])

    def hosted_reader(self) -> TranscribeTool:
        """An OCR engine that uploads, as NVIDIA's hosted reader does when a key is set."""
        return TranscribeTool(
            ocr_backend=lambda path: (
                transcribe_module._confirm_upload(path, "the hosted reader") or self.read.append(path) or RECEIPT
            ),
            approval_gate=self.o.context.web.approval_gate,
        )

    def test_without_a_vision_model_the_hosted_reader_asks_first(self) -> None:
        # The fallback read the picture through NVIDIA's hosted reader with no card at all.
        self.o.vision_planner = None
        self.o.context = replace(self.o.context, transcribe=self.hosted_reader())
        self.approve = False
        with self.assertRaises(ApprovalDenied):
            self.o._describe_image(str(self.photo))
        self.assertEqual(self.read, [])
        (request,) = self.asked
        self.assertEqual((request.risk, request.everyday), (RiskLevel.HIGH, True))
        self.assertIn("holiday.jpg", request.action)

    def test_after_the_vision_card_the_reader_does_not_ask_again(self) -> None:
        class Silent:
            def describe_image(self, path: str, prompt: str) -> None:
                return None

        self.o.vision_planner = Planner(Silent())
        self.o.context = replace(self.o.context, transcribe=self.hosted_reader())
        result = self.o._describe_image(str(self.photo))
        self.assertIn("TOTAL 12.40", result.message)
        self.assertEqual(len(self.asked), 1, [request.action for request in self.asked])
        self.assertIn("vision model", self.asked[0].action)

    def test_a_personal_account_with_a_local_reader_still_gets_a_card(self) -> None:
        # Tesseract never leaves the laptop, but a personal account reads a file only with a card.
        self.o.vision_planner = None
        self.o.context = replace(
            self.o.context,
            transcribe=TranscribeTool(
                ocr_backend=lambda path: self.read.append(path) or RECEIPT,
                approval_gate=self.o.context.web.approval_gate,
            ),
        )
        with acting_as(Principal("p1", "family", "personal")):
            result = self.o._describe_image(str(self.photo))
        self.assertIn("TOTAL 12.40", result.message)
        (request,) = self.asked
        self.assertEqual((request.risk, request.everyday), (RiskLevel.HIGH, True))

    def test_the_screen_keeps_its_own_level(self) -> None:
        asyncio.run(self.o.handle("read screen"))
        self.assertEqual([request.risk for request in self.asked], [RiskLevel.MEDIUM])
        self.assertEqual(len(self.sent), 1)


class DescribeImageFailureTests(unittest.TestCase):
    def test_a_retired_model_is_reported_as_broken(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            photo = Path(raw) / "p.png"
            photo.write_bytes(b"\x89PNG")
            heard: list[tuple[str, str]] = []
            provider = OpenAICompatiblePlannerProvider("k", "old/vision-model", transport=retired)
            reply = provider.describe_image(str(photo), "what is this", on_failure=lambda *why: heard.append(why))
        self.assertIsNone(reply)
        self.assertEqual(heard[0][0], BROKEN)
        self.assertIn("retired", heard[0][1])

    def test_an_unreadable_file_is_not_blamed_on_the_model(self) -> None:
        calls: list[dict] = []
        heard: list[tuple[str, str]] = []
        provider = OpenAICompatiblePlannerProvider("k", "m", transport=lambda payload: calls.append(payload) or "x")
        reply = provider.describe_image(
            "Z:/no/such/photo.jpg", "what is this", on_failure=lambda *why: heard.append(why)
        )
        self.assertIsNone(reply)
        self.assertEqual(calls, [])
        self.assertIn("could not be read", heard[0][1])


if __name__ == "__main__":
    unittest.main()
