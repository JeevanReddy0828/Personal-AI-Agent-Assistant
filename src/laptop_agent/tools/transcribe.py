from __future__ import annotations

import atexit
import importlib.util
import math
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from laptop_agent import nvcf
from laptop_agent.access import is_own_upload, is_personal
from laptop_agent.cancellation import check_cancelled
from laptop_agent.failures import record_failure
from laptop_agent.safety import ApprovalDenied, ApprovalGate, ApprovalRequest, RiskLevel
from laptop_agent.tools.base import ToolResult

NL = chr(10)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tiff", ".tif", ".webp"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".opus", ".wma"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"}
MEDIA_EXTENSIONS = AUDIO_EXTENSIONS | VIDEO_EXTENSIONS


class MissingDependencyError(RuntimeError):
    """Raised by a backend when its optional engine is not installed."""


# An OCR backend turns an image path into extracted text.
OcrBackend = Callable[[Path], str]
# An ASR backend turns a media path into a dict with at least a "text" key.
AsrBackend = Callable[[Path], dict[str, object]]

# Set while a file the user named is being read, so the engine chooser can ask just before a
# hosted engine would receive it. A backend's signature stays a bare path, and the live voice
# input, which never sets this, is not asked about every utterance.
_BEFORE_UPLOAD: ContextVar[Callable[[Path, str], None] | None] = ContextVar("before_upload", default=None)


def _confirm_upload(target: Path, provider: str) -> None:
    confirm = _BEFORE_UPLOAD.get()
    if confirm is not None:
        confirm(target, provider)


def _describe_extraction(name: str, text: str, max_chars: int, limit: int = 4000) -> str:
    """Show the text, not a count of it.

    OCR answered "Extracted 804 character(s) of text from mobile.png." and left the text
    in `data`, which the chat page never renders - so reading an image gave you a number
    and nothing you could read.
    """
    if not text:
        return f"No readable text in {name}."
    body = text[:limit]
    suffix = "" if len(text) <= limit else f"{NL}{NL}_…{len(text) - limit:,} more characters._"
    return f"**Text from {name}** ({len(text):,} characters){NL}{NL}{body}{suffix}"


class TranscribeTool:
    """Extract text from images (OCR) and audio/video (speech-to-text).

    Both operations are read-only. The local engines (Tesseract, Vosk, Whisper) never
    leave the laptop and do not ask. The hosted ones (nemotron-parse, Riva) upload the
    file, so a file the request names (`ask=True`) asks at HIGH, a card in the web app,
    just before it would be sent. The live voice input leaves `ask` off: it is speech the
    user is saying to J.A.R.V.I.S, not a file on the disk. The heavy engines are optional:
    when an engine is missing the tool returns a clear failure with an install hint
    instead of raising. The actual engine call sits behind an injectable backend so the
    success path can be exercised without the engine installed.
    """

    def __init__(
        self,
        ocr_backend: OcrBackend | None = None,
        asr_backend: AsrBackend | None = None,
        approval_gate: ApprovalGate | None = None,
    ) -> None:
        self._ocr_backend = ocr_backend or _default_ocr_backend
        self._asr_backend = asr_backend or _default_asr_backend
        self._gate = approval_gate

    @contextmanager
    def _asking(self, ask: bool, what: str, target: Path) -> Iterator[None]:
        if not ask or self._gate is None:
            yield
            return
        gate = self._gate
        preview = f"{target.name} ({target.stat().st_size // 1024} KB)"
        # Everyday: a personal account may have a file on this laptop read (the owner's call), but
        # only with a card, so it asks here whichever engine reads it, and once. A file it attached
        # itself is already its own: only a hosted engine asks, below.
        if is_personal() and not is_own_upload(target):
            gate.require(
                ApprovalRequest(
                    action=f"Read {what}: {target.name}",
                    risk=RiskLevel.HIGH,
                    reason="Reading a file on this laptop; a hosted engine sends it to NVIDIA.",
                    preview=preview,
                    everyday=True,
                )
            )
            yield
            return

        def confirm(target: Path, provider: str) -> None:
            gate.require(
                ApprovalRequest(
                    action=f"Send {what} to {provider}: {target.name}",
                    risk=RiskLevel.HIGH,
                    reason=f"Reading it uses {provider}, so the file leaves this laptop.",
                    preview=preview,
                    everyday=True,
                )
            )

        token = _BEFORE_UPLOAD.set(confirm)
        try:
            yield
        finally:
            _BEFORE_UPLOAD.reset(token)

    def ocr_image(self, path: str, max_chars: int = 20000, *, ask: bool = False) -> ToolResult:
        target = Path(path).expanduser().resolve()
        if not target.exists() or not target.is_file():
            return ToolResult.failure(f"Image does not exist: {target}")
        if target.suffix.lower() not in IMAGE_EXTENSIONS:
            return ToolResult.failure(
                f"OCR supports image files, not {target.suffix or 'unknown'}.",
                supported=sorted(IMAGE_EXTENSIONS),
            )
        try:
            with self._asking(ask, "an image", target):
                text = self._ocr_backend(target)
        except ApprovalDenied:
            raise
        except MissingDependencyError as exc:
            return ToolResult.failure(str(exc))
        except Exception as exc:  # pragma: no cover - depends on the live engine.
            return ToolResult.failure(f"OCR failed: {exc}")

        cleaned = text.strip()
        return ToolResult.success(
            _describe_extraction(target.name, cleaned, max_chars),
            path=str(target),
            text=cleaned[:max_chars],
            char_count=len(cleaned),
            truncated=len(cleaned) > max_chars,
        )

    def transcribe_media(self, path: str, max_chars: int = 40000, *, ask: bool = False) -> ToolResult:
        target = Path(path).expanduser().resolve()
        if not target.exists() or not target.is_file():
            return ToolResult.failure(f"Media file does not exist: {target}")
        if target.suffix.lower() not in MEDIA_EXTENSIONS:
            return ToolResult.failure(
                f"Transcription supports audio/video files, not {target.suffix or 'unknown'}.",
                supported=sorted(MEDIA_EXTENSIONS),
            )
        try:
            kind = "a video" if target.suffix.lower() in VIDEO_EXTENSIONS else "an audio file"
            with self._asking(ask, kind, target):
                result = self._asr_backend(target)
        except ApprovalDenied:
            raise
        except MissingDependencyError as exc:
            return ToolResult.failure(str(exc))
        except Exception as exc:
            record_failure("transcribe", exc, file=target.name)
            return ToolResult.failure(
                nvcf.describe(exc, "NVIDIA's speech recognition") or f"Transcription failed: {exc}"
            )

        text = str(result.get("text", "")).strip()
        segments = result.get("segments") or []
        return ToolResult.success(
            _describe_extraction(target.name, text, max_chars),
            path=str(target),
            kind="video" if target.suffix.lower() in VIDEO_EXTENSIONS else "audio",
            text=text[:max_chars],
            char_count=len(text),
            truncated=len(text) > max_chars,
            language=result.get("language"),
            engine=result.get("engine"),
            segment_count=len(segments) if isinstance(segments, list) else 0,
        )


# Nemotron Parse reads a page rather than a line of characters: it returns typed,
# positioned regions, so a heading stays a heading. `nvidia/nemotron-parse` reached its end
# of life on 2026-11-16 (HTTP 410); its successor answers on its own multipart endpoint
# rather than chat completions. Measured 2026-12-04: a three-line PNG page, 1.0s.
_PARSE_MODEL = "nvidia/nemotron-3.5-parse"
_PARSE_URL = f"https://ai.api.nvidia.com/v1/retrieval/{_PARSE_MODEL}/parse"
_PARSE_PROVIDER = "NVIDIA's hosted document reader"
# A rendered page is far under this; anything bigger is not one page.
_PARSE_MAX_BYTES = 6_000_000
# The endpoint takes a PNG or JPEG page and nothing else: a WebP was refused (HTTP 422,
# measured 2026-12-04), so another format goes to the local engine without being sent.
_PARSE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
# How a region type becomes Markdown. Anything unlisted is emitted as a plain line.
_PARSE_PREFIX = {"Title": "# ", "Section-header": "## ", "List-item": "- "}
# Furniture that repeats on every page and adds nothing to the extracted text.
# "Caption" is dropped for a different reason: the model invents them. A 453KB
# screenshot of this app's own home view returned 37 caption regions for 2 pictures,
# one of which read "Figure 1: The S-color image of the alpha-ray diffraction
# pattern..." - fabricated from a paper it was trained on. A caption without its
# figure adds nothing here even when it is real.
_PARSE_SKIP = {"Page-header", "Page-footer", "Picture", "Caption"}
# One region: `<x_0.05><y_0.09>text<x_0.37><y_0.19><class_Title>`, regions apart by a blank line.
_PARSE_REGION = re.compile(r"<x_[\d.]+><y_[\d.]+>(.*?)<x_[\d.]+><y_[\d.]+><class_([\w-]+)>", re.DOTALL)
_PARSE_TOKEN = re.compile(r"<(?:x|y)_[\d.]+>|<class_[\w-]+>")
_PARSE_HTTP = {
    401: "refused the API key (HTTP 401); check OPENAI_API_KEY",
    403: "refused the API key (HTTP 403); check OPENAI_API_KEY",
    404: "no longer has this model (HTTP 404)",
    410: "no longer has this model (HTTP 410)",
    429: "is rate-limiting this key (HTTP 429); try again in a minute",
}


def _parse_available() -> bool:
    return bool(_riva_key())


def _parse_accepts(target: Path) -> bool:
    return target.suffix.lower() in _PARSE_MIME


def _nemotron_parse_ocr_backend(target: Path) -> str:
    """Hosted NVIDIA document parsing, the OCR counterpart to Riva for speech.

    Tesseract returns characters; this returns a laid-out page, which is what makes an
    extracted document readable afterwards. It needs the network, so the caller falls
    back to the local engine - losing the network should cost quality, not the feature.
    """
    import json
    import urllib.request
    import uuid

    key = _riva_key()
    if not key:
        raise MissingDependencyError("Hosted OCR needs an NVIDIA API key (OPENAI_API_KEY in .env).")
    if not _parse_accepts(target):
        raise MissingDependencyError(f"Hosted OCR reads PNG or JPEG pages, not {target.suffix or 'this file'}.")
    raw = target.read_bytes()
    if len(raw) > _PARSE_MAX_BYTES:
        raise MissingDependencyError(
            f"{target.name} is {len(raw) // 1_000_000}MB; hosted OCR takes images under "
            f"{_PARSE_MAX_BYTES // 1_000_000}MB."
        )
    boundary = uuid.uuid4().hex
    options = json.dumps({"decoding": {"max_output_tokens": 4000}}).encode("utf-8")
    body = b"".join(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="page{target.suffix.lower()}"\r\n'
            f"Content-Type: {_PARSE_MIME[target.suffix.lower()]}\r\n\r\n".encode("ascii"),
            raw,
            f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="options"\r\n'
            "Content-Type: application/json\r\n\r\n".encode("ascii"),
            options,
            f"\r\n--{boundary}--\r\n".encode("ascii"),
        )
    )
    request = urllib.request.Request(
        _PARSE_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        payload = json.load(response)
    return _parse_regions_to_markdown(payload)


def _parse_table(latex: str) -> str:
    """A `tabular` block as one line per row, cells apart by a bar."""
    inner = re.sub(r"\\(?:begin|end)\{tabular\}(?:\{[^}]*\})?", "", latex)
    rows = [" | ".join(cell.strip() for cell in row.split("&")) for row in inner.split("\\\\")]
    return NL.join(row for row in rows if row.strip(" |"))


def _parse_regions_to_markdown(payload: dict) -> str:
    """Turn the model's regions into Markdown, in the reading order it gives them.

    The result is one `content` string of regions, each wrapped in its normalised
    coordinates and closed by its type.
    """
    content = str(payload.get("content") or "")
    lines: list[str] = []
    for chunk in content.split(NL + NL):
        match = _PARSE_REGION.fullmatch(chunk.strip())
        if match is None:
            text = " ".join(_PARSE_TOKEN.sub(" ", chunk).split())
            if text:
                lines.append(text)
            continue
        text, kind = match.group(1), match.group(2)
        if kind in _PARSE_SKIP:
            continue
        if kind == "Table":
            text = _parse_table(text)
        else:
            text = " ".join(text.split())
            if kind in _PARSE_PREFIX:
                text = _PARSE_PREFIX[kind] + text.strip("*").strip()
        if text:
            lines.append(text)
    return (NL + NL).join(lines)


def _hosted_ocr_reason(error: object) -> str:
    """Why the hosted reader gave nothing, as a sentence. The HTTP body is not shown: an
    NVIDIA error can carry account details, and `failures` keeps the whole error."""
    import urllib.error

    if isinstance(error, urllib.error.HTTPError):
        what = _PARSE_HTTP.get(error.code)
        if what is None:
            what = (
                f"is unavailable right now (HTTP {error.code})"
                if error.code >= 500
                else f"refused the image (HTTP {error.code})"
            )
    elif isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError)):
        what = "could not be reached"
    elif isinstance(error, MissingDependencyError):
        return str(error)
    elif isinstance(error, str):
        what = error
    else:
        what = f"failed ({type(error).__name__})"
    return f"{_PARSE_PROVIDER} {what}."


def _default_ocr_backend(target: Path) -> str:
    """Hosted parsing when a key is present, the local engine otherwise.

    Same shape as the speech path: prefer the accurate hosted engine, fall through to
    local on any failure so an offline laptop still reads its own screenshots. When both
    fail, the error names both reasons: a retired hosted model behind a missing Tesseract
    used to read as "Tesseract OCR binary not found" alone.
    """
    engine = os.environ.get("LAPTOP_AGENT_OCR", "auto").strip().lower()
    if engine == "tesseract":
        return _builtin_ocr_backend(target)
    if engine == "parse":
        if not _parse_accepts(target):
            raise MissingDependencyError(f"Hosted OCR reads PNG or JPEG pages, not {target.suffix or 'this file'}.")
        _confirm_upload(target, _PARSE_PROVIDER)
        return _nemotron_parse_ocr_backend(target)
    hosted_failure: object = None
    if _parse_available() and _parse_accepts(target):
        # Outside the try: "no" ends the reading here rather than becoming a fallback.
        _confirm_upload(target, _PARSE_PROVIDER)
        try:
            text = _nemotron_parse_ocr_backend(target)
            if text.strip():
                return text
            hosted_failure = "found no text"
            record_failure("ocr/hosted", "empty extraction", file=target.name)
        except Exception as exc:
            # Falling back is right; falling back silently means a persistently broken
            # hosted engine looks exactly like Tesseract being the configured choice.
            hosted_failure = exc
            record_failure("ocr/hosted", exc, file=target.name)
    if hosted_failure is None:
        return _builtin_ocr_backend(target)
    try:
        return _builtin_ocr_backend(target)
    except Exception as exc:
        raise MissingDependencyError(f"{_hosted_ocr_reason(hosted_failure)} {exc}") from exc


def ocr_engine_name() -> str | None:
    """Which OCR engine an image would actually reach, for /api/health."""
    engine = os.environ.get("LAPTOP_AGENT_OCR", "auto").strip().lower()
    if engine == "parse":
        return "nemotron-parse" if _parse_available() else None
    if engine == "tesseract":
        return "tesseract" if importlib.util.find_spec("pytesseract") is not None else None
    if _parse_available():
        return "nemotron-parse"
    return "tesseract" if importlib.util.find_spec("pytesseract") is not None else None


def _builtin_ocr_backend(target: Path) -> str:
    try:
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore
    except ImportError as exc:
        raise MissingDependencyError(
            "Image OCR requires: pip install pytesseract pillow (and the Tesseract OCR binary on PATH), "
            "or set an NVIDIA API key in .env to use hosted OCR instead."
        ) from exc
    try:
        with Image.open(target) as image:
            return pytesseract.image_to_string(image)
    except pytesseract.TesseractNotFoundError as exc:  # type: ignore[attr-defined]
        raise MissingDependencyError(
            "Tesseract OCR binary not found. Install it and ensure it is on PATH "
            "(Windows: https://github.com/UB-Mannheim/tesseract/wiki)."
        ) from exc


# Whisper models are expensive to load (hundreds of MB from disk). Cache by name so
# the voice loop loads once and stays warm — otherwise every utterance reloads it.
_WHISPER_MODELS: dict[str, object] = {}
# Python hung at exit on Windows (past 110 s) when it shut down while a daemon thread was still
# loading torch's DLLs. Taking this at exit waits for an import under way and lets no new one start.
_WHISPER_IMPORT = threading.Lock()
atexit.register(_WHISPER_IMPORT.acquire)


def _load_whisper_model(model_name: str):
    model = _WHISPER_MODELS.get(model_name)
    if model is None:
        with _WHISPER_IMPORT:
            import whisper  # type: ignore

        model = whisper.load_model(model_name)
        _WHISPER_MODELS[model_name] = model
    return model


def warm_whisper() -> bool:
    """Pre-load the speech model so the first voice turn isn't slow. Returns False
    (no-op) when Whisper isn't installed, so callers can warm it best-effort."""
    if importlib.util.find_spec("whisper") is None:
        return False
    try:
        _load_whisper_model(os.environ.get("LAPTOP_AGENT_WHISPER_MODEL", "base"))
        return True
    except Exception as exc:  # pragma: no cover - depends on the live engine/model download.
        record_failure("stt/warm-whisper", exc)
        return False


# --- Vosk: lightweight offline speech-to-text (~50MB model, no PyTorch, no ffmpeg).
# Reads 16-bit mono PCM WAV with the stdlib `wave` module, so the packaged app can
# stay small. Whisper remains available for higher accuracy.
_VOSK_MODELS: dict[str, object] = {}


def _resolve_vosk_model_path() -> str | None:
    explicit = os.environ.get("VOSK_MODEL") or os.environ.get("LAPTOP_AGENT_VOSK_MODEL")
    if explicit and Path(explicit).exists():
        return explicit
    bases = []
    if getattr(sys, "frozen", False):
        # A model the user dropped beside the .exe wins over the bundled one.
        bases.append(Path(sys.executable).parent)
        # ...but `--onefile` extracts `--add-data "models;models"` into _MEIPASS, not next
        # to the executable, so without this the packaged app cannot see the model it
        # ships with. `build_app_small.ps1` bundles Vosk *instead of* Whisper/PyTorch, so
        # missing it left the small build with no working speech-to-text at all.
        bundled = getattr(sys, "_MEIPASS", None)
        if bundled:
            bases.append(Path(bundled))
    bases.append(Path.cwd())
    bases.append(Path(__file__).resolve().parents[3])  # repo root (src/laptop_agent/tools/..)
    for base in bases:
        models = base / "models"
        if models.is_dir():
            for child in sorted(models.iterdir()):
                if child.is_dir() and "vosk" in child.name.lower():
                    return str(child)
    return None


def _load_vosk_model(path: str):
    model = _VOSK_MODELS.get(path)
    if model is None:
        from vosk import Model  # type: ignore

        model = Model(path)
        _VOSK_MODELS[path] = model
    return model


def _vosk_available() -> bool:
    if importlib.util.find_spec("vosk") is None:
        return False
    return _resolve_vosk_model_path() is not None


def _vosk_asr_backend(target: Path) -> dict[str, object]:
    import json as _json
    import wave

    try:
        from vosk import KaldiRecognizer  # type: ignore
    except ImportError as exc:
        raise MissingDependencyError(
            "Lightweight speech needs: pip install vosk, plus a model in a 'models' folder "
            "(e.g. vosk-model-small-en-us-0.15 from https://alphacephei.com/vosk/models)."
        ) from exc
    model_path = _resolve_vosk_model_path()
    if not model_path:
        raise MissingDependencyError(
            "No Vosk model found. Put one in a 'models' folder next to the app "
            "(e.g. vosk-model-small-en-us-0.15) or set VOSK_MODEL to its path."
        )
    model = _load_vosk_model(model_path)
    try:
        wf = wave.open(str(target), "rb")
    except (wave.Error, EOFError) as exc:
        raise RuntimeError(f"Vosk needs 16-bit mono PCM WAV audio: {exc}") from exc
    with wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2:
            raise RuntimeError("Vosk needs 16-bit mono PCM WAV audio.")
        recognizer = KaldiRecognizer(model, wf.getframerate())
        parts: list[str] = []
        while True:
            frames = wf.readframes(4000)
            if not frames:
                break
            if recognizer.AcceptWaveform(frames):
                parts.append(str(_json.loads(recognizer.Result()).get("text", "")))
        parts.append(str(_json.loads(recognizer.FinalResult()).get("text", "")))
    text = " ".join(part for part in parts if part).strip()
    return {"text": text, "segments": [], "language": "en", "engine": f"vosk:{Path(model_path).name}"}


# NVIDIA's hosted speech models are Riva gRPC, not the REST catalog: /v1/audio/transcriptions
# returns 404 on both API hosts. Server and function id are overridable because the id
# identifies the model (this one is parakeet-tdt-0.6b-v2).
RIVA_SERVER = "grpc.nvcf.nvidia.com:443"
RIVA_ASR_FUNCTION_ID = "d3fe9151-442b-4204-a70d-5fcc597fd610"
RIVA_ASR_NAME = "ai-parakeet-tdt-0_6b-v2"
_RIVA_PROVIDER = "NVIDIA's hosted speech recognition"


def _riva_key() -> str:
    for name in ("RIVA_API_KEY", "NVIDIA_API_KEY", "OPENAI_API_KEY"):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    # The key normally arrives from .env, which only load_config() reads. Anything that
    # reaches this tool without having loaded the config would otherwise fall back to a
    # slower local engine for no reason.
    try:
        from laptop_agent.config import load_config

        return (load_config().llm_api_key or "").strip()
    except Exception:  # pragma: no cover - config is optional for this tool
        return ""


def _riva_available() -> bool:
    return importlib.util.find_spec("riva") is not None and bool(_riva_key())


def _riva_timeout(audio_seconds: float) -> float:
    configured = os.environ.get("RIVA_ASR_TIMEOUT_SECONDS", "").strip()
    if configured:
        try:
            seconds = float(configured)
        except ValueError as exc:
            raise RuntimeError("RIVA_ASR_TIMEOUT_SECONDS must be a number greater than 0 and at most 600.") from exc
        if not math.isfinite(seconds) or not 0 < seconds <= 600:
            raise RuntimeError("RIVA_ASR_TIMEOUT_SECONDS must be a number greater than 0 and at most 600.")
        return seconds
    return min(120.0, max(10.0, 5.0 + audio_seconds / 2))


def _riva_asr_backend(target: Path) -> dict[str, object]:
    """Hosted NVIDIA Parakeet over Riva gRPC: the most accurate engine here, and the
    fastest (~1s), but it needs the network and only takes PCM WAV."""
    import wave

    try:
        import grpc  # type: ignore
        import riva.client  # type: ignore
    except ImportError as exc:
        raise MissingDependencyError(
            "Cloud speech recognition needs: pip install nvidia-riva-client (or install this app's 'riva' extra)."
        ) from exc
    key = _riva_key()
    if not key:
        raise MissingDependencyError(
            "Cloud speech recognition needs an NVIDIA API key in RIVA_API_KEY or OPENAI_API_KEY."
        )
    try:
        wf = wave.open(str(target), "rb")
    except (wave.Error, EOFError) as exc:
        raise RuntimeError(f"Cloud speech recognition needs PCM WAV audio: {exc}") from exc
    with wf:
        if wf.getsampwidth() != 2:
            raise RuntimeError("Cloud speech recognition needs 16-bit PCM WAV audio.")
        channels, rate = wf.getnchannels(), wf.getframerate()
        budget = _riva_timeout(wf.getnframes() / rate)
        audio = wf.readframes(wf.getnframes())
    if not audio:
        raise RuntimeError("That audio file is empty.")

    server = os.environ.get("RIVA_SERVER", RIVA_SERVER).strip() or RIVA_SERVER
    language = os.environ.get("RIVA_ASR_LANGUAGE", "en-US").strip() or "en-US"
    check_cancelled()
    # One deadline for the call and any retry on a looked-up id, so the wait stays bounded.
    deadline = time.monotonic() + budget

    def attempt(function_id: str):
        auth = riva.client.Auth(
            uri=server,
            use_ssl=True,
            metadata_args=[["function-id", function_id], ["authorization", f"Bearer {key}"]],
        )
        pending = None
        try:
            config = riva.client.RecognitionConfig(
                encoding=riva.client.AudioEncoding.LINEAR_PCM,
                language_code=language,
                max_alternatives=1,
                enable_automatic_punctuation=True,
                sample_rate_hertz=rate,
                audio_channel_count=channels,
            )
            check_cancelled()
            # The SDK's blocking helper has no timeout parameter. Its future supports bounded
            # waits and cancellation; cancel the RPC itself, not just a waiting Python thread.
            pending = riva.client.ASRService(auth).offline_recognize(audio, config, future=True)
            while True:
                check_cancelled()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    error = TimeoutError(f"Riva speech recognition exceeded its {budget:g}-second deadline.")
                    record_failure("transcribe/riva-timeout", error)
                    raise error
                try:
                    response = pending.result(timeout=min(0.1, remaining))
                    check_cancelled()
                    return response
                except grpc.FutureTimeoutError:
                    continue
        except Exception:
            check_cancelled()  # Stop racing an RPC error must not start a local fallback.
            raise
        finally:
            try:
                if pending is not None:
                    pending.cancel()
            finally:
                auth.channel.close()

    response = nvcf.call(
        RIVA_ASR_NAME,
        RIVA_ASR_FUNCTION_ID,
        "RIVA_ASR_FUNCTION_ID",
        key,
        attempt,
        deadline=deadline,
        check_cancelled=check_cancelled,
    )
    text = " ".join(result.alternatives[0].transcript for result in response.results if result.alternatives).strip()
    return {"text": text, "segments": [], "language": language, "engine": "riva:parakeet"}


def _hosted_failures() -> tuple[type[BaseException], ...]:
    """What a hosted call raises when it fails. The SDK's own errors are `grpc.RpcError` - a
    502, a retired model id, a rejected key - which is none of the others, so it used to end
    the transcription instead of reaching the local engine."""
    failures: tuple[type[BaseException], ...] = (MissingDependencyError, RuntimeError, OSError)
    try:
        import grpc  # type: ignore
    except ImportError:
        return failures
    rpc_error = getattr(grpc, "RpcError", None)
    return (*failures, rpc_error) if isinstance(rpc_error, type) else failures


def _default_asr_backend(target: Path) -> dict[str, object]:
    """Pick the STT engine: LAPTOP_AGENT_STT=riva|vosk|whisper, or 'auto' (default),
    which prefers hosted Parakeet when it is usable, then the lightweight Vosk when a
    model is present, else Whisper.

    Riva only accepts PCM WAV, so 'auto' skips it for other media, and a failed cloud
    call falls through to a local engine rather than losing the transcription — the
    point of a local-first app is that the network is optional."""
    engine = os.environ.get("LAPTOP_AGENT_STT", "auto").strip().lower()
    if engine == "riva":
        _confirm_upload(target, _RIVA_PROVIDER)
        return _riva_asr_backend(target)
    if engine == "vosk":
        return _vosk_asr_backend(target)
    if engine == "whisper":
        return _builtin_asr_backend(target)
    if target.suffix.lower() == ".wav" and _riva_available():
        # Outside the try: a denial is a RuntimeError, which would otherwise read as a failed
        # hosted call and carry on with a local engine the user did not choose.
        _confirm_upload(target, _RIVA_PROVIDER)
        try:
            return _riva_asr_backend(target)
        except _hosted_failures() as exc:
            record_failure("transcribe/riva", exc)
    if _vosk_available():
        return _vosk_asr_backend(target)
    return _builtin_asr_backend(target)


def stt_engine_name() -> str | None:
    """Which speech engine a recording would actually reach, or None if there is none.

    The web page uses this to decide whether to record and post audio to the server
    instead of trusting the browser's own recognizer."""
    engine = os.environ.get("LAPTOP_AGENT_STT", "auto").strip().lower()
    if engine == "riva":
        return "riva:parakeet" if _riva_available() else None
    if engine == "vosk":
        return "vosk" if _vosk_available() else None
    if engine == "whisper":
        return "whisper" if importlib.util.find_spec("whisper") is not None else None
    if _riva_available():
        return "riva:parakeet"
    if _vosk_available():
        return "vosk"
    return "whisper" if importlib.util.find_spec("whisper") is not None else None


def warm_stt() -> bool:
    """Pre-load whichever STT engine is selected so the first voice turn isn't slow."""
    engine = os.environ.get("LAPTOP_AGENT_STT", "auto").strip().lower()
    # Riva is a network call with nothing to pre-load, and it is what 'auto' reaches for
    # first, so there is no local model to warm in that case.
    if engine == "riva":
        return _riva_available()
    if engine in ("vosk", "auto") and _vosk_available():
        try:
            _load_vosk_model(_resolve_vosk_model_path())  # type: ignore[arg-type]
            return True
        except Exception as exc:  # pragma: no cover - depends on the model files.
            record_failure("stt/warm-vosk", exc)
    if engine == "vosk":
        return False
    if engine == "auto" and _riva_available():
        return True
    return warm_whisper()


def _builtin_asr_backend(target: Path) -> dict[str, object]:
    if importlib.util.find_spec("whisper") is None:
        raise MissingDependencyError("Media transcription requires: pip install openai-whisper (and ffmpeg on PATH).")
    model_name = os.environ.get("LAPTOP_AGENT_WHISPER_MODEL", "base")
    model = _load_whisper_model(model_name)
    # Pin the language (default English). Without this, Whisper auto-detects per clip
    # and on short utterances often guesses wrong, transcribing English speech as
    # garbled Turkish/French/etc. Set LAPTOP_AGENT_WHISPER_LANG=auto to re-enable
    # detection, or to another code (e.g. "es") for a different language.
    lang = os.environ.get("LAPTOP_AGENT_WHISPER_LANG", "en").strip().lower()
    options: dict[str, object] = {"fp16": False}
    if lang and lang != "auto":
        options["language"] = lang
    result = model.transcribe(str(target), **options)
    segments = [
        {"start": segment.get("start"), "end": segment.get("end"), "text": str(segment.get("text", "")).strip()}
        for segment in result.get("segments", [])
        if isinstance(segment, dict)
    ]
    return {
        "text": result.get("text", ""),
        "segments": segments,
        "language": result.get("language"),
        "engine": f"openai-whisper:{model_name}",
    }
