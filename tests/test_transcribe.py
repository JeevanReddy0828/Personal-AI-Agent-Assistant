from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import laptop_agent.tools.transcribe as transcribe_module
from laptop_agent.cancellation import OperationCancelled
from laptop_agent.tools.transcribe import MissingDependencyError, TranscribeTool, warm_stt, warm_whisper


def raise_missing(_path: Path):
    raise MissingDependencyError("engine not installed: pip install something")


class SttEngineSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._saved_env = os.environ.get("LAPTOP_AGENT_STT")
        self._saved_vosk = transcribe_module._vosk_asr_backend
        self._saved_whisper = transcribe_module._builtin_asr_backend
        self._saved_riva = transcribe_module._riva_asr_backend
        self._saved_riva_available = transcribe_module._riva_available
        self.calls: list[str] = []
        transcribe_module._vosk_asr_backend = lambda t: (self.calls.append("vosk"), {"text": "v"})[1]
        transcribe_module._builtin_asr_backend = lambda t: (self.calls.append("whisper"), {"text": "w"})[1]
        transcribe_module._riva_asr_backend = lambda t: (self.calls.append("riva"), {"text": "r"})[1]
        # Riva is a network engine: off unless a test asks for it, so nothing here dials out.
        transcribe_module._riva_available = lambda: False

    def tearDown(self) -> None:
        transcribe_module._vosk_asr_backend = self._saved_vosk
        transcribe_module._builtin_asr_backend = self._saved_whisper
        transcribe_module._riva_asr_backend = self._saved_riva
        transcribe_module._riva_available = self._saved_riva_available
        if self._saved_env is None:
            os.environ.pop("LAPTOP_AGENT_STT", None)
        else:
            os.environ["LAPTOP_AGENT_STT"] = self._saved_env

    def test_explicit_whisper(self) -> None:
        os.environ["LAPTOP_AGENT_STT"] = "whisper"
        transcribe_module._default_asr_backend(Path("clip.wav"))
        self.assertEqual(self.calls, ["whisper"])

    def test_explicit_vosk(self) -> None:
        os.environ["LAPTOP_AGENT_STT"] = "vosk"
        transcribe_module._default_asr_backend(Path("clip.wav"))
        self.assertEqual(self.calls, ["vosk"])

    def test_auto_prefers_vosk_when_available(self) -> None:
        os.environ["LAPTOP_AGENT_STT"] = "auto"
        saved = transcribe_module._vosk_available
        transcribe_module._vosk_available = lambda: True
        try:
            transcribe_module._default_asr_backend(Path("clip.wav"))
        finally:
            transcribe_module._vosk_available = saved
        self.assertEqual(self.calls, ["vosk"])

    def test_auto_falls_back_to_whisper(self) -> None:
        os.environ["LAPTOP_AGENT_STT"] = "auto"
        saved = transcribe_module._vosk_available
        transcribe_module._vosk_available = lambda: False
        try:
            transcribe_module._default_asr_backend(Path("clip.wav"))
        finally:
            transcribe_module._vosk_available = saved
        self.assertEqual(self.calls, ["whisper"])

    def test_explicit_riva(self) -> None:
        os.environ["LAPTOP_AGENT_STT"] = "riva"
        transcribe_module._default_asr_backend(Path("clip.wav"))
        self.assertEqual(self.calls, ["riva"])

    def test_auto_prefers_riva_for_wav_when_it_is_usable(self) -> None:
        os.environ["LAPTOP_AGENT_STT"] = "auto"
        transcribe_module._riva_available = lambda: True
        transcribe_module._default_asr_backend(Path("clip.wav"))
        self.assertEqual(self.calls, ["riva"])

    def test_auto_skips_riva_for_media_it_cannot_take(self) -> None:
        # Riva accepts PCM WAV only, so an mp4 goes straight to a local engine.
        os.environ["LAPTOP_AGENT_STT"] = "auto"
        transcribe_module._riva_available = lambda: True
        saved = transcribe_module._vosk_available
        transcribe_module._vosk_available = lambda: True
        try:
            transcribe_module._default_asr_backend(Path("clip.mp4"))
        finally:
            transcribe_module._vosk_available = saved
        self.assertEqual(self.calls, ["vosk"])

    def test_a_failed_cloud_call_falls_back_to_a_local_engine(self) -> None:
        # The point of a local-first app is that losing the network costs quality, not the
        # transcription itself.
        os.environ["LAPTOP_AGENT_STT"] = "auto"
        transcribe_module._riva_available = lambda: True

        def dead(target):
            self.calls.append("riva")
            raise RuntimeError("no route to host")

        transcribe_module._riva_asr_backend = dead
        saved = transcribe_module._vosk_available
        transcribe_module._vosk_available = lambda: True
        try:
            transcribe_module._default_asr_backend(Path("clip.wav"))
        finally:
            transcribe_module._vosk_available = saved
        self.assertEqual(self.calls, ["riva", "vosk"])

    def test_the_sdks_own_error_falls_back_too_and_is_recorded(self) -> None:
        # The test above fakes a RuntimeError, which the real SDK never raises: its errors are
        # grpc.RpcError, and a 502 or a retired model id ended the transcription.
        grpc = types.ModuleType("grpc")

        class RpcError(Exception):
            pass

        grpc.RpcError = RpcError
        os.environ["LAPTOP_AGENT_STT"] = "auto"
        transcribe_module._riva_available = lambda: True

        def dead(target):
            self.calls.append("riva")
            raise RpcError("NOT_FOUND: Function not found")

        transcribe_module._riva_asr_backend = dead
        with (
            patch.dict(sys.modules, {"grpc": grpc}),
            patch.object(transcribe_module, "_vosk_available", lambda: True),
            patch.object(transcribe_module, "record_failure") as record,
        ):
            transcribe_module._default_asr_backend(Path("clip.wav"))
        self.assertEqual(self.calls, ["riva", "vosk"])
        self.assertEqual(record.call_args[0][0], "transcribe/riva")

    def test_a_stop_during_the_cloud_call_is_not_turned_into_a_fallback(self) -> None:
        os.environ["LAPTOP_AGENT_STT"] = "auto"
        transcribe_module._riva_available = lambda: True

        def stopped(target):
            self.calls.append("riva")
            raise OperationCancelled()

        transcribe_module._riva_asr_backend = stopped
        with patch.object(transcribe_module, "_vosk_available", lambda: True):
            with self.assertRaises(OperationCancelled):
                transcribe_module._default_asr_backend(Path("clip.wav"))
        self.assertEqual(self.calls, ["riva"])

    def test_a_hosted_failure_is_told_plainly_and_recorded(self) -> None:
        class Rendezvous(Exception):
            def code(self):
                return types.SimpleNamespace(name="PERMISSION_DENIED")

            def __str__(self):
                return "<_MultiThreadedRendezvous of RPC that terminated with:\n\tstatus = ...>"

        def refused(target):
            raise Rendezvous()

        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder) / "clip.wav"
            clip.write_bytes(b"RIFF")
            with patch.object(transcribe_module, "record_failure") as record:
                result = TranscribeTool(asr_backend=refused).transcribe_media(str(clip))
        self.assertFalse(result.ok)
        self.assertNotIn("Rendezvous", result.message)
        self.assertIn("refused the API key (PERMISSION_DENIED)", result.message)
        self.assertEqual(record.call_args[0][0], "transcribe")

    def test_riva_without_a_key_or_client_explains_itself(self) -> None:
        saved_key = {name: os.environ.pop(name, None) for name in ("RIVA_API_KEY", "NVIDIA_API_KEY", "OPENAI_API_KEY")}
        try:
            with self.assertRaises(MissingDependencyError):
                self._saved_riva(Path("clip.wav"))
        finally:
            for name, value in saved_key.items():
                if value is not None:
                    os.environ[name] = value

    def test_vosk_missing_dependency_message(self) -> None:
        # Vosk isn't a test dependency, so the real backend raises a clear install hint.
        with self.assertRaises(MissingDependencyError):
            self._saved_vosk(Path("clip.wav"))

    def test_warm_stt_is_safe(self) -> None:
        os.environ["LAPTOP_AGENT_STT"] = "vosk"  # avoids touching/downloading Whisper
        self.assertFalse(warm_stt())


class WhisperCacheTests(unittest.TestCase):
    def test_model_is_cached_by_name(self) -> None:
        sentinel = object()
        transcribe_module._WHISPER_MODELS["unit-test-model"] = sentinel
        try:
            # Returns the cached model without importing whisper.
            self.assertIs(transcribe_module._load_whisper_model("unit-test-model"), sentinel)
        finally:
            transcribe_module._WHISPER_MODELS.pop("unit-test-model", None)

    def test_warm_whisper_is_safe_without_engine(self) -> None:
        # With Whisper unavailable, warming is a graceful no-op (False), never an
        # exception. Force the import to fail so the test is deterministic and never
        # downloads/loads a model.
        import sys

        saved = sys.modules.get("whisper", "absent")
        sys.modules["whisper"] = None  # makes `import whisper` raise ImportError
        try:
            self.assertFalse(warm_whisper())
        finally:
            if saved == "absent":
                sys.modules.pop("whisper", None)
            else:
                sys.modules["whisper"] = saved


class OcrTests(unittest.TestCase):
    def test_extracts_text_with_backend(self) -> None:
        tool = TranscribeTool(ocr_backend=lambda path: "  Hello world  ")
        with tempfile.TemporaryDirectory() as raw:
            image = Path(raw) / "a.png"
            image.write_bytes(b"x")
            result = tool.ocr_image(str(image))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["text"], "Hello world")
            self.assertEqual(result.data["char_count"], 11)

    def test_rejects_non_image(self) -> None:
        tool = TranscribeTool(ocr_backend=lambda path: "x")
        with tempfile.TemporaryDirectory() as raw:
            doc = Path(raw) / "a.txt"
            doc.write_text("x", encoding="utf-8")
            result = tool.ocr_image(str(doc))
            self.assertFalse(result.ok)

    def test_missing_file(self) -> None:
        tool = TranscribeTool(ocr_backend=lambda path: "x")
        result = tool.ocr_image("nope.png")
        self.assertFalse(result.ok)

    def test_missing_dependency_is_clean_failure(self) -> None:
        tool = TranscribeTool(ocr_backend=raise_missing)
        with tempfile.TemporaryDirectory() as raw:
            image = Path(raw) / "a.jpg"
            image.write_bytes(b"x")
            result = tool.ocr_image(str(image))
            self.assertFalse(result.ok)
            self.assertIn("pip install", result.message)


class TranscribeMediaTests(unittest.TestCase):
    def test_transcribes_with_backend(self) -> None:
        tool = TranscribeTool(
            asr_backend=lambda path: {
                "text": " spoken words ",
                "language": "en",
                "engine": "fake",
                "segments": [{"start": 0, "end": 1, "text": "spoken words"}],
            }
        )
        with tempfile.TemporaryDirectory() as raw:
            clip = Path(raw) / "clip.mp4"
            clip.write_bytes(b"x")
            result = tool.transcribe_media(str(clip))
            self.assertTrue(result.ok)
            self.assertEqual(result.data["text"], "spoken words")
            self.assertEqual(result.data["kind"], "video")
            self.assertEqual(result.data["language"], "en")
            self.assertEqual(result.data["segment_count"], 1)

    def test_rejects_non_media(self) -> None:
        tool = TranscribeTool(asr_backend=lambda path: {"text": "x"})
        with tempfile.TemporaryDirectory() as raw:
            doc = Path(raw) / "a.png"
            doc.write_bytes(b"x")
            result = tool.transcribe_media(str(doc))
            self.assertFalse(result.ok)

    def test_missing_dependency_is_clean_failure(self) -> None:
        tool = TranscribeTool(asr_backend=raise_missing)
        with tempfile.TemporaryDirectory() as raw:
            clip = Path(raw) / "a.mp3"
            clip.write_bytes(b"x")
            result = tool.transcribe_media(str(clip))
            self.assertFalse(result.ok)
            self.assertIn("pip install", result.message)


def _payload(regions):
    """The shape nemotron-parse actually returns: a markdown_bbox tool call, with
    message content null."""
    import json

    return {
        "choices": [
            {
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "function": {
                                "name": "markdown_bbox",
                                "arguments": json.dumps([regions]),
                            }
                        }
                    ],
                }
            }
        ]
    }


def _region(text, kind, ymin, xmin=0.0):
    return {"text": text, "type": kind, "bbox": {"ymin": ymin, "xmin": xmin}}


class HostedOcrTests(unittest.TestCase):
    """nemotron-parse reads a laid-out page rather than a line of characters."""

    def markdown(self, regions):
        from laptop_agent.tools.transcribe import _parse_regions_to_markdown

        return _parse_regions_to_markdown(_payload(regions))

    def test_regions_are_ordered_top_to_bottom_then_left_to_right(self) -> None:
        out = self.markdown(
            [
                _region("second", "Text", 0.5),
                _region("first", "Text", 0.1),
                _region("third-left", "Text", 0.8, xmin=0.1),
                _region("third-right", "Text", 0.8, xmin=0.6),
            ]
        )
        self.assertEqual(out.split("\n\n"), ["first", "second", "third-left", "third-right"])

    def test_region_types_become_markdown(self) -> None:
        out = self.markdown(
            [
                _region("The title", "Title", 0.1),
                _region("A section", "Section-header", 0.2),
                _region("a bullet", "List-item", 0.3),
                _region("plain words", "Text", 0.4),
            ]
        )
        self.assertIn("# The title", out)
        self.assertIn("## A section", out)
        self.assertIn("- a bullet", out)
        self.assertIn("plain words", out)

    def test_invented_captions_are_dropped(self) -> None:
        # Measured: a screenshot of this app's own home view returned 37 caption
        # regions for 2 pictures, one reading "Figure 1: The S-color image of the
        # alpha-ray diffraction pattern..." — fabricated from training data.
        out = self.markdown(
            [
                _region("Real body text", "Text", 0.2),
                _region("Figure 1: The S-color image of the alpha-ray pattern.", "Caption", 0.3),
                _region("J.A.R.V.I.S YOUR LOCAL ASSISTANT", "Page-header", 0.01),
                _region("READY", "Page-footer", 0.99),
            ]
        )
        self.assertEqual(out, "Real body text")

    def test_a_response_without_tool_calls_falls_back_to_content(self) -> None:
        from laptop_agent.tools.transcribe import _parse_regions_to_markdown

        self.assertEqual(
            _parse_regions_to_markdown({"choices": [{"message": {"content": "plain"}}]}),
            "plain",
        )

    def test_malformed_arguments_yield_nothing_rather_than_raising(self) -> None:
        from laptop_agent.tools.transcribe import _parse_regions_to_markdown

        broken = {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [{"function": {"name": "markdown_bbox", "arguments": "{not json"}}],
                    }
                }
            ]
        }
        self.assertEqual(_parse_regions_to_markdown(broken), "")


class OcrEngineSelectionTests(unittest.TestCase):
    """Same shape as the speech path: prefer the hosted engine, fall through to local
    so an offline laptop still reads its own screenshots."""

    def setUp(self) -> None:
        from laptop_agent.tools import transcribe

        self.module = transcribe
        self._env = os.environ.get("LAPTOP_AGENT_OCR")
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        if self._env is None:
            os.environ.pop("LAPTOP_AGENT_OCR", None)
        else:
            os.environ["LAPTOP_AGENT_OCR"] = self._env

    def test_a_failing_hosted_call_falls_back_to_the_local_engine(self) -> None:
        os.environ["LAPTOP_AGENT_OCR"] = "auto"
        calls: list[str] = []
        original_hosted = self.module._nemotron_parse_ocr_backend
        original_local = self.module._builtin_ocr_backend
        original_available = self.module._parse_available

        def dead(target):
            calls.append("hosted")
            raise TimeoutError("offline")

        self.module._parse_available = lambda: True
        self.module._nemotron_parse_ocr_backend = dead
        self.module._builtin_ocr_backend = lambda target: calls.append("local") or "local text"
        try:
            self.assertEqual(self.module._default_ocr_backend(Path("x.png")), "local text")
            self.assertEqual(calls, ["hosted", "local"])
        finally:
            self.module._nemotron_parse_ocr_backend = original_hosted
            self.module._builtin_ocr_backend = original_local
            self.module._parse_available = original_available

    def test_an_empty_hosted_result_also_falls_back(self) -> None:
        # A blank extraction is a failure wearing a success's clothes.
        os.environ["LAPTOP_AGENT_OCR"] = "auto"
        original_hosted = self.module._nemotron_parse_ocr_backend
        original_local = self.module._builtin_ocr_backend
        original_available = self.module._parse_available
        self.module._parse_available = lambda: True
        self.module._nemotron_parse_ocr_backend = lambda target: "   "
        self.module._builtin_ocr_backend = lambda target: "local text"
        try:
            self.assertEqual(self.module._default_ocr_backend(Path("x.png")), "local text")
        finally:
            self.module._nemotron_parse_ocr_backend = original_hosted
            self.module._builtin_ocr_backend = original_local
            self.module._parse_available = original_available

    def test_the_env_var_pins_an_engine(self) -> None:
        original_local = self.module._builtin_ocr_backend
        original_available = self.module._parse_available
        self.module._parse_available = lambda: True
        self.module._builtin_ocr_backend = lambda target: "local text"
        try:
            os.environ["LAPTOP_AGENT_OCR"] = "tesseract"
            self.assertEqual(self.module._default_ocr_backend(Path("x.png")), "local text")
            self.assertEqual(
                self.module.ocr_engine_name(), "tesseract" if importlib.util.find_spec("pytesseract") else None
            )
            os.environ["LAPTOP_AGENT_OCR"] = "parse"
            self.assertEqual(self.module.ocr_engine_name(), "nemotron-parse")
        finally:
            self.module._builtin_ocr_backend = original_local
            self.module._parse_available = original_available


if __name__ == "__main__":
    unittest.main()


class ExtractionMessageTests(unittest.TestCase):
    """OCR answered "Extracted 804 character(s) of text from mobile.png." and left the
    text in `data`, which the chat page never renders — so reading an image gave you a
    number and nothing you could read."""

    def image(self, tmp):
        path = Path(tmp) / "page.png"
        path.write_bytes(b"x")
        return path

    def test_ocr_shows_the_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tool = TranscribeTool(ocr_backend=lambda p: "Invoice 12345\nTotal due: 40.00")
            message = tool.ocr_image(str(self.image(tmp))).message
            self.assertIn("Invoice 12345", message)
            self.assertIn("Total due", message)
            self.assertIn("page.png", message)

    def test_an_empty_extraction_says_so(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tool = TranscribeTool(ocr_backend=lambda p: "   ")
            self.assertIn("No readable text", tool.ocr_image(str(self.image(tmp))).message)

    def test_a_very_long_extraction_is_trimmed_visibly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tool = TranscribeTool(ocr_backend=lambda p: "z" * 9000)
            message = tool.ocr_image(str(self.image(tmp))).message
            self.assertIn("more characters", message)
            self.assertLess(len(message), 4400)

    def test_the_text_is_still_in_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tool = TranscribeTool(ocr_backend=lambda p: "hello")
            self.assertEqual(tool.ocr_image(str(self.image(tmp))).data["text"], "hello")

    def test_transcription_shows_the_words_too(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "a.mp3"
            clip.write_bytes(b"x")
            tool = TranscribeTool(asr_backend=lambda p: {"text": "the meeting starts at nine"})
            message = tool.transcribe_media(str(clip)).message
            self.assertIn("meeting starts at nine", message)


class HostedUploadAsksFirstTests(unittest.TestCase):
    """`transcribe <file>` and `ocr <file>` uploaded the file to NVIDIA with no card: MEDIUM
    runs straight through in the web app, and nothing asked at all. A named file now asks at
    HIGH just before a hosted engine would get it; a local engine never asks, and "no" ends
    the reading without bytes sent or a quiet local fallback."""

    def setUp(self) -> None:
        from laptop_agent.safety import ApprovalGate

        self.asked: list = []
        self.calls: list[str] = []
        self.answer = False
        self.gate = ApprovalGate(lambda request: (self.asked.append(request), self.answer)[1])
        self.tool = TranscribeTool(approval_gate=self.gate)
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.folder, True)
        for name, value in (
            ("_riva_available", lambda: True),
            ("_riva_asr_backend", lambda t: self.calls.append("riva") or {"text": "hosted words"}),
            ("_vosk_available", lambda: True),
            ("_vosk_asr_backend", lambda t: self.calls.append("vosk") or {"text": "local words"}),
            ("_builtin_asr_backend", lambda t: self.calls.append("whisper") or {"text": "local words"}),
            ("_parse_available", lambda: True),
            ("_nemotron_parse_ocr_backend", lambda t: self.calls.append("parse") or "hosted text"),
            ("_builtin_ocr_backend", lambda t: self.calls.append("tesseract") or "local text"),
        ):
            patcher = patch.object(transcribe_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for var in ("LAPTOP_AGENT_STT", "LAPTOP_AGENT_OCR"):
            patcher = patch.dict(os.environ, {var: "auto"})
            patcher.start()
            self.addCleanup(patcher.stop)

    def file(self, name: str) -> str:
        path = self.folder / name
        path.write_bytes(b"x" * 3000)
        return str(path)

    def test_a_named_recording_asks_before_it_reaches_riva(self) -> None:
        from laptop_agent.safety import ApprovalDenied, RiskLevel

        with self.assertRaises(ApprovalDenied):
            self.tool.transcribe_media(self.file("memo.wav"), ask=True)
        self.assertEqual(self.calls, [], "a denied upload was sent, or fell back to a local engine")
        (request,) = self.asked
        self.assertEqual(request.risk, RiskLevel.HIGH)
        self.assertEqual(request.action, "Send an audio file to NVIDIA's hosted speech recognition: memo.wav")
        self.assertEqual(request.preview, "memo.wav (2 KB)")
        # Everyday: a personal account may send its own file, with this card (the owner's call).
        self.assertTrue(request.everyday)

    def test_an_approved_recording_is_transcribed_by_riva(self) -> None:
        self.answer = True
        result = self.tool.transcribe_media(self.file("memo.wav"), ask=True)
        self.assertTrue(result.ok)
        self.assertEqual(self.calls, ["riva"])

    def test_a_pinned_riva_engine_asks_too(self) -> None:
        from laptop_agent.safety import ApprovalDenied

        os.environ["LAPTOP_AGENT_STT"] = "riva"
        with self.assertRaises(ApprovalDenied):
            self.tool.transcribe_media(self.file("memo.wav"), ask=True)
        self.assertEqual(self.calls, [])

    def test_a_local_speech_engine_never_asks(self) -> None:
        # Riva only takes WAV, so an MP3 goes to the local engine and stays on the laptop.
        result = self.tool.transcribe_media(self.file("memo.mp3"), ask=True)
        self.assertTrue(result.ok)
        self.assertEqual((self.asked, self.calls), ([], ["vosk"]))

    def test_a_named_image_asks_before_it_reaches_the_hosted_reader(self) -> None:
        from laptop_agent.safety import ApprovalDenied, RiskLevel

        with self.assertRaises(ApprovalDenied):
            self.tool.ocr_image(self.file("scan.png"), ask=True)
        self.assertEqual(self.calls, [], "a denied upload was sent, or fell back to Tesseract")
        (request,) = self.asked
        self.assertEqual(request.risk, RiskLevel.HIGH)
        self.assertEqual(request.action, "Send an image to NVIDIA's hosted document reader: scan.png")
        os.environ["LAPTOP_AGENT_OCR"] = "parse"
        with self.assertRaises(ApprovalDenied):
            self.tool.ocr_image(self.file("scan.png"), ask=True)
        self.assertEqual(self.calls, [])

    def test_tesseract_never_asks(self) -> None:
        os.environ["LAPTOP_AGENT_OCR"] = "tesseract"
        self.assertTrue(self.tool.ocr_image(self.file("scan.png"), ask=True).ok)
        self.assertEqual((self.asked, self.calls), ([], ["tesseract"]))

    def test_a_personal_account_gets_one_card_whichever_engine_reads(self) -> None:
        # A local engine never asks the owner, but a personal account reads a file on this
        # laptop only with a card; a hosted engine then does not ask a second time.
        from laptop_agent.access import acting_as
        from laptop_agent.accounts import Principal
        from laptop_agent.safety import RiskLevel

        self.answer = True
        personal = Principal("p1", "family", "personal")
        for engine, expected in (("tesseract", "tesseract"), ("auto", "parse")):
            os.environ["LAPTOP_AGENT_OCR"] = engine
            self.asked.clear()
            self.calls.clear()
            with self.subTest(engine), acting_as(personal):
                self.assertTrue(self.tool.ocr_image(self.file("scan.png"), ask=True).ok)
                (request,) = self.asked
                self.assertEqual((request.risk, request.everyday), (RiskLevel.HIGH, True))
                self.assertEqual(self.calls, [expected])
        self.asked.clear()
        with acting_as(personal):
            self.assertTrue(self.tool.transcribe_media(self.file("memo.mp3"), ask=True).ok)
        self.assertEqual(len(self.asked), 1)

    def test_a_personal_accounts_own_attachment_asks_only_before_an_upload(self) -> None:
        # Its own attachment is already its own, so a local engine reads it with no card; a
        # hosted engine still asks, and anyone else's upload, or one with no owner, still asks.
        from laptop_agent import access
        from laptop_agent.access import acting_as
        from laptop_agent.accounts import Principal

        self.answer = True
        patcher = patch.object(access, "UPLOAD_DIR", self.folder)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, owner in (("upload_mine", "p1"), ("upload_theirs", "p2"), ("upload_unowned", None)):
            (self.folder / name).mkdir()
            if owner:
                (self.folder / name / access.UPLOAD_OWNER).write_text(owner, encoding="utf-8")
        personal = Principal("p1", "family", "personal")

        def read(folder: str, engine: str) -> list[str]:
            os.environ["LAPTOP_AGENT_OCR"] = engine
            self.asked.clear()
            with acting_as(personal):
                self.assertTrue(self.tool.ocr_image(self.file(f"{folder}/scan.png"), ask=True).ok)
            return [request.action for request in self.asked]

        self.assertEqual(read("upload_mine", "tesseract"), [])
        self.assertEqual(read("upload_mine", "auto"), ["Send an image to NVIDIA's hosted document reader: scan.png"])
        self.assertEqual(read("upload_theirs", "tesseract"), ["Read an image: scan.png"])
        self.assertEqual(read("upload_unowned", "tesseract"), ["Read an image: scan.png"])
        os.environ["LAPTOP_AGENT_OCR"] = "tesseract"
        self.asked.clear()
        with acting_as(personal):
            self.assertTrue(self.tool.transcribe_media(self.file("upload_mine/memo.mp3"), ask=True).ok)
        self.assertEqual(self.asked, [])

    def test_the_live_voice_input_does_not_ask(self) -> None:
        # The voice path calls with no `ask`: every utterance must not raise a card.
        self.assertTrue(self.tool.transcribe_media(self.file("voice.wav")).ok)
        self.assertEqual((self.asked, self.calls), ([], ["riva"]))
