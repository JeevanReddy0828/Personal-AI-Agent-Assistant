"""Local chat app for the laptop agent.

A stdlib-only HTTP server that serves a workstation-style chat interface and
wires it to the same AgentOrchestrator the CLI uses. It binds to localhost only.
Read/search/research actions run straight through. High-risk actions (sending email,
moving/overwriting files, downloads, launching apps, shell, browser form fills) put an
approval card in front of the user and wait for an answer; no answer means no.

Panes: chat sessions, a Markdown-rendered conversation with file upload and
voice, live system metrics (CPU/GPU/RAM), and the Obsidian memory vault.

Run:  python -m laptop_agent.webui                 (browser tab)
      python -m laptop_agent.webui --desktop       (frameless desktop app window)
      laptop-agent-deck                            (same desktop window, installed command)
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import io
import ipaddress
import json
import math
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import wave
import webbrowser
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from laptop_agent import telegram_bridge
from laptop_agent.access import UPLOAD_DIR, UPLOAD_OWNER, SignedOut, acting_as, developer_only, hosted
from laptop_agent.accounts import MAX_PASSWORD, Account, AccountError, AccountStore, HashingBusy, Principal
from laptop_agent.app import build_orchestrator
from laptop_agent.approvals import ApprovalBroker
from laptop_agent.cancellation import OperationCancelled, cancel, check_cancelled, operation
from laptop_agent.cli import _json_safe
from laptop_agent.config import load_config
from laptop_agent.course import course_payload
from laptop_agent.course_visuals import run_learner_sql
from laptop_agent.failures import FAILURES, record_failure
from laptop_agent.google_oidc import FLOW_COOKIE, PROOF_COOKIE, GoogleError, GoogleFlows
from laptop_agent.google_oidc import cookie as google_cookie
from laptop_agent.health import setup_report, system_health
from laptop_agent.hotkey import GlobalHotkey
from laptop_agent.metrics import system_metrics
from laptop_agent.previews import document_preview
from laptop_agent.progress import progress_listener
from laptop_agent.reminders import RemindersUnreadable
from laptop_agent.retention import sweep, sweep_uploads
from laptop_agent.safety import ApprovalDenied, ApprovalRequest, RiskLevel
from laptop_agent.sessions import ABSOLUTE_SECONDS, SessionStore
from laptop_agent.spoken import SpokenBudget, greeting, spoken_turn
from laptop_agent.storage import StorageDamaged, file_lock
from laptop_agent.timeparse import describe
from laptop_agent.tools.webpicture import WebPictureTool
from laptop_agent.tracing import step_listener
from laptop_agent.voice import SpeechChunker, clean_for_speech, synthesize_wav, tts_engine_name
from laptop_agent.wake import SAMPLE_RATE, WakeDetector, whisper_recognizer
from laptop_agent.webui_page import PAGE, SIGNIN_PAGE, read_page
from laptop_agent.window_fx import apply_window_effects

# Local single-user interface: origin checks and a per-process token protect mutations.
_CONFIG = load_config()
HOST = os.environ.get("LAPTOP_AGENT_HOST", "127.0.0.1")
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# Reaching the app from a phone means binding to the network — and the page carries the
# API token, which is shell, files and mail on this laptop. So a non-loopback bind is
# refused outright unless a passcode is set, and every request that does not come from
# this machine has to present it before it is served anything at all.
# Accounts switch sign-in on. With none, this is the single-user loopback service it always
# was; once one exists, every request needs a session, this machine's included.
ACCOUNTS = AccountStore(_CONFIG.data_dir / "accounts.json")
SESSIONS = SessionStore(_CONFIG.data_dir / "sessions.json")
_SESSION_COOKIE = "jarvis_session"
_GOOGLE = GoogleFlows(_CONFIG.google_client_id or "", _CONFIG.google_client_secret or "")
LAN_PASSCODE = os.environ.get("LAPTOP_AGENT_LAN_PASSCODE", "").strip()
LAN_MODE = HOST not in _LOOPBACK
_HOSTNAME = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def _allowed_hosts() -> frozenset[str]:
    """The names a hosted copy answers to (`LAPTOP_AGENT_ALLOWED_HOSTS`, comma separated).

    Exact names only: no scheme, no port, no wildcard, so a rebinding page on another name
    reaches nothing. An entry that is not a plain hostname is dropped, never guessed at."""
    names = (part.strip().lower() for part in os.environ.get("LAPTOP_AGENT_ALLOWED_HOSTS", "").split(","))
    return frozenset(name for name in names if _HOSTNAME.fullmatch(name))


def _exposure_problem(
    host: str, passcode: str, has_accounts: bool, is_hosted: bool, allowed: frozenset[str]
) -> str | None:
    """Why this process must not start as configured, or None. Called once, at import."""
    if is_hosted:
        if host in _LOOPBACK:
            return (
                "LAPTOP_AGENT_HOSTED is on but LAPTOP_AGENT_HOST is loopback: a hosted copy is reached "
                "through the platform's proxy, so bind 0.0.0.0."
            )
        if not allowed:
            return (
                "LAPTOP_AGENT_HOSTED needs LAPTOP_AGENT_ALLOWED_HOSTS: the hostname this copy is "
                "served under (for example yourapp.fly.dev), or every request is refused as untrusted."
            )
        return None
    if host not in _LOOPBACK and len(passcode) < 8 and not has_accounts:
        return (
            "To reach J.A.R.V.I.S from another device on your network, set "
            "LAPTOP_AGENT_LAN_PASSCODE (8+ characters), or create an account with "
            "`python -m laptop_agent.accounts create <name> --role dev`, as well as "
            "LAPTOP_AGENT_HOST — without either, anyone on the same wifi gets a page that can run "
            "shell commands on this laptop."
        )
    return None


_PROBLEM = _exposure_problem(HOST, LAN_PASSCODE, ACCOUNTS.exists(), hosted(), _allowed_hosts())
if _PROBLEM:
    raise ValueError(_PROBLEM)
# Sessions that have presented the passcode, as token -> (created, last seen) on the
# monotonic clock. Per process, so restarting asks again.
_LAN_SESSIONS: dict[str, tuple[float, float]] = {}
_LAN_SESSION_LIFETIME = 30 * 24 * 3600
_LAN_SESSION_IDLE = 7 * 24 * 3600
_LAN_MAX_SESSIONS = 64
_LAN_FAILURES: dict[str, int] = {}
_LAN_LOCK = threading.Lock()
_LAN_MAX_TRACKED = 256


def _lan_session_valid(token: str) -> bool:
    """Whether a passcode session still stands, refreshing its last-seen time if it does."""
    now = time.monotonic()
    with _LAN_LOCK:
        stamps = _LAN_SESSIONS.get(token)
        if stamps is None:
            return False
        created, seen = stamps
        if now - created > _LAN_SESSION_LIFETIME or now - seen > _LAN_SESSION_IDLE:
            del _LAN_SESSIONS[token]
            return False
        _LAN_SESSIONS[token] = (created, now)
        return True


def _add_lan_session(token: str) -> None:
    now = time.monotonic()
    with _LAN_LOCK:
        for old, (created, seen) in list(_LAN_SESSIONS.items()):
            if now - created > _LAN_SESSION_LIFETIME or now - seen > _LAN_SESSION_IDLE:
                del _LAN_SESSIONS[old]
        # Pairing needs the passcode, so a full table evicts the least recently used device
        # rather than refusing the one holding it.
        while len(_LAN_SESSIONS) >= _LAN_MAX_SESSIONS:
            del _LAN_SESSIONS[min(_LAN_SESSIONS, key=lambda t: _LAN_SESSIONS[t][1])]
        _LAN_SESSIONS[token] = (now, now)


class _SignInLimit:
    """Failed sign-ins, counted per client and per username. From the fifth, the next
    attempt waits 30 seconds, doubling to a 15-minute ceiling; a success clears both. The
    table is bounded and drops its stalest entry, so a flood of made-up usernames cannot
    grow it without limit."""

    FREE, FIRST_WAIT, CEILING, TRACKED = 5, 30.0, 900.0, 1024

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self._failures: OrderedDict[str, tuple[int, float]] = OrderedDict()

    def wait(self, *keys: str) -> int:
        """Whole seconds before any of `keys` may try again; 0 means now."""
        now = self.clock()
        longest = 0.0
        with self._lock:
            for key in keys:
                count, last = self._failures.get(key, (0, 0.0))
                if count >= self.FREE:
                    delay = min(self.CEILING, self.FIRST_WAIT * 2 ** (count - self.FREE))
                    longest = max(longest, last + delay - now)
        return math.ceil(longest) if longest > 0 else 0

    def fail(self, *keys: str) -> None:
        now = self.clock()
        with self._lock:
            for key in keys:
                count, _last = self._failures.pop(key, (0, 0.0))
                self._failures[key] = (count + 1, now)
            while len(self._failures) > self.TRACKED:
                self._failures.popitem(last=False)

    def clear(self, *keys: str) -> None:
        with self._lock:
            for key in keys:
                self._failures.pop(key, None)


_SIGNIN_LIMIT = _SignInLimit()
# The only routes a `personal` account may use; everything else is a developer's, so a route
# added later is closed to it until someone decides otherwise. Left out on purpose: the
# owner's notes, job search and resume loader (which reads any path), scheduled jobs, the
# agent and the app's internals. Uploads are on it for a picture or a clip only, checked in
# `_handle_upload`: `describe image` / `describe video` ask with a card, and any other file
# could only reach a developer's command. A refusal carries
# `X-Jarvis-Denied`, because the page reloads on a bare 403 (a stale token after a restart)
# and would loop on a final one.
_PERSONAL_ROUTES = frozenset(
    {
        "/",
        "/index.html",
        "/api/me",
        "/api/health",
        "/api/metrics",
        "/api/reminders",
        "/api/approvals",
        "/api/image",
        "/api/document",
        "/api/document/preview",
        "/api/upload",
        "/auth/logout",
        "/auth/password",
        "/auth/bootstrap",
        "/api/approve",
        "/auth/google/status",
        "/auth/google/launch",
        "/auth/google/callback",
        "/api/cancel",
        "/api/command",
        "/api/stream",
        # The code playground's Explain is a chat answer and runs nothing; the code runs in the page.
        "/api/explain",
        # The typed course's lessons: fixed text, nothing of the owner's. Its practice SQL runs on a
        # fresh in-memory copy of the course database that cannot reach a file, and its review is a
        # chat answer about the learner's code that runs nothing.
        "/api/course",
        "/api/course/sql",
        "/api/course/review",
        "/api/map",
        # A photo for a reply from Wikimedia Commons: a network read, like the map.
        "/api/picture",
        "/api/trip",
        "/api/transcribe",
        "/api/tts",
        "/api/wake",
        "/api/voice-timing",
        "/api/greeting",
        "/api/hotkey",
    }
)


def _account_for_session(token: str | None) -> Account | None:
    """The account a session token belongs to, read as it is now, or None.

    The one definition of "signed in": requests ask it on arrival, the Google routes need the
    whole account rather than a principal (the copy of this check they first carried missed
    the epoch), and work already running asks it again before every command it dispatches."""
    session = SESSIONS.resolve(token)
    account = ACCOUNTS.get(session.account_id) if session else None
    # A session is good only for the credentials it was granted under: a new password or
    # a disable moves the account's epoch on, and ends a session its revoke arrived too
    # early to catch (a sign-in checked just before, still finishing its hash).
    if account is None or account.disabled or session.epoch != account.epoch:
        return None
    return account


def _effective_role(account: Account) -> str:
    """The role a request acts under. A hosted copy has no developer: every account, the
    owner's included, is the everyday assistant and never the server it runs on."""
    return "personal" if hosted() else account.role


def _session_cookie(token: str) -> str:
    # Max-Age keeps the desktop window signed in across restarts, HttpOnly keeps the token
    # from the page's own script, and Strict keeps it off every cross-site request.
    # Hosted, the page is only ever served over HTTPS, so the cookie is never sent over HTTP.
    secure = "; Secure" if hosted() else ""
    return f"{_SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={int(ABSOLUTE_SECONDS)}{secure}"


def _expired_session_cookie() -> str:
    secure = "; Secure" if hosted() else ""
    return f"{_SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0{secure}"


try:
    PORT = int(os.environ.get("LAPTOP_AGENT_PORT", "8770"))
except ValueError:
    PORT = 8770
MAX_UPLOAD_BYTES = 35 * 1024 * 1024
MAX_REQUEST_BYTES = ((MAX_UPLOAD_BYTES + 2) // 3) * 4 + 65536
_API_TOKEN = secrets.token_urlsafe(32)
_SCRIPT_NONCE = secrets.token_urlsafe(24)
_HOTKEY_CHANNEL = secrets.token_urlsafe(24)
_HOTKEY_CONDITION = threading.Condition()
_HOTKEY_SEQUENCE = 0
_LLM_STATUS: dict[str, object] = {"reachable": None}  # cached, updated by warm-up cycle
# True only when serving the dedicated desktop window (run_desktop), so the HUD's
# real window effects (opacity / always-on-top) never touch a normal browser window.
_DESKTOP_MODE = False


def _same_secret(supplied: str, expected: str) -> bool:
    """Constant-time, as bytes: compare_digest raises TypeError on a non-ASCII str, so a guess
    with an accent in it killed the thread unanswered and uncounted, and a passcode with one
    could never be entered at all."""
    return secrets.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def _signal_hotkey() -> None:
    global _HOTKEY_SEQUENCE
    with _HOTKEY_CONDITION:
        _HOTKEY_SEQUENCE += 1
        _HOTKEY_CONDITION.notify_all()


def _wait_hotkey(after: int | None) -> int:
    with _HOTKEY_CONDITION:
        if after is not None:
            _HOTKEY_CONDITION.wait_for(lambda: _HOTKEY_SEQUENCE > after, timeout=15)
        return _HOTKEY_SEQUENCE


# Only the formats the image tool writes are servable, so the route can never be used
# to read an arbitrary file that happens to sit in the images directory.
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
# Same rule for written documents: only the formats the document tool writes are servable.
DOCUMENT_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".md": "text/markdown; charset=utf-8",
}


def _is_address_literal(host_header: str) -> bool:
    """True when the Host header is a bare IP address, which is what a phone on the
    network sends.

    Only an IP is accepted, never a name. DNS rebinding needs a domain the attacker
    controls, so refusing names is what makes widening this safe — a rebind cannot point
    at an IP literal the browser will still send as the Host.
    """
    host = (host_header or "").strip()
    if host.startswith("["):  # [::1]:8770
        host = host[1 : host.find("]")] if "]" in host else host[1:]
    elif host.count(":") == 1:
        host = host.rsplit(":", 1)[0]
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


# Shown to a device on the network before anything else is served. Deliberately plain:
# it must not leak what the app is or what is on the machine to whoever loaded it.
_UNLOCK_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Locked</title><style>
:root{color-scheme:dark}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0e1116;color:#e6edf3;
     font:16px/1.5 -apple-system,'Segoe UI Variable','Segoe UI',system-ui,sans-serif}
form{width:min(22rem,86vw);padding:1.6rem;background:#161b22;border:1px solid #263040;border-radius:14px}
h1{margin:0 0 .3rem;font-size:1.05rem}
p{margin:0 0 1.1rem;color:#8b98a9;font-size:.85rem}
input,button{width:100%;box-sizing:border-box;font:inherit;border-radius:9px}
input{padding:.7rem .8rem;background:#0e1116;border:1px solid #2d3748;color:inherit;margin-bottom:.7rem}
button{padding:.7rem;border:0;background:#2dd4bf;color:#06232b;font-weight:600}
.err{color:#f87171;font-size:.82rem;min-height:1.2em;margin:.6rem 0 0}
</style></head><body>
<form id="f" autocomplete="off"><h1>Passcode</h1>
<p>This device is not this computer, so it needs the passcode.</p>
<input id="p" type="password" inputmode="text" placeholder="Passcode" aria-label="Passcode" autofocus>
<button type="submit">Unlock</button><div class="err" id="e"></div></form>
<script nonce="{{NONCE}}">
document.getElementById('f').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const err = document.getElementById('e'); err.textContent = '';
  try{
    const r = await fetch('/api/pair', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({passcode: document.getElementById('p').value})});
    if (r.ok) { location.replace('/'); return; }
    // Never assert a cause this does not know. A fallback of "Wrong passcode." reported
    // exactly that for a 429 and for a non-JSON body, and sent me looking in the wrong
    // place for an hour. Say what the server actually said, or its status.
    const d = await r.json().catch(() => ({}));
    err.textContent = d.message || ('Could not unlock (HTTP ' + r.status + ').');
  }catch(e){ err.textContent = 'Could not reach the app.'; }
});
</script></body></html>
"""


_PAGE_RENDERED: tuple[bytes, str] | None = None
_PAGE_LOCK = threading.Lock()


def _ui_dev() -> bool:
    """`LAPTOP_AGENT_UI_DEV=1`: read the built page again on every load, so an edit shows on refresh.
    For the laptop it is edited on only, never a server anyone else can reach."""
    return os.environ.get("LAPTOP_AGENT_UI_DEV", "").strip() == "1" and not LAN_MODE and not hosted()


def _rendered_page() -> tuple[bytes, str]:
    """The page bytes and their ETag, built once.

    Every placeholder in it is fixed for the life of the process — the model labels come
    from config, the nonce and API token are generated at import — so rendering six
    string replacements over 179KB on each load bought nothing.
    """
    global _PAGE_RENDERED
    with _PAGE_LOCK:
        fresh = _ui_dev()
        if _PAGE_RENDERED is None or fresh:
            body = (
                (read_page("page.html") if fresh else PAGE)
                .replace("{{PLANNER}}", _planner_label())
                .replace("{{SMART}}", _smart_label())
                .replace("{{ULTRA}}", _ultra_label())
                .replace("{{VISION}}", _vision_label())
                .replace("{{NONCE}}", _SCRIPT_NONCE)
                .replace("{{API_TOKEN}}", _API_TOKEN)
            ).encode("utf-8")
            _PAGE_RENDERED = (body, '"' + hashlib.sha256(body).hexdigest()[:24] + '"')
        return _PAGE_RENDERED


def _compose_command(command: str, attachments: object, *, personal: bool = False) -> str:
    """Fold uploaded file paths into the command the orchestrator runs.

    A bare upload (no typed message) goes straight through the universal file
    processor, which auto-detects the type and picks the best action. When the
    user typed something, the paths are appended as context so the LLM/heuristic
    router can target them for whatever the message asks.
    """
    command = (command or "").strip()
    paths = [str(p) for p in attachments if p] if isinstance(attachments, list) else []
    if not paths:
        return command
    if not command:
        if len(paths) == 1:
            return _bare_attachment_command(paths[0], personal)
        return "multi " + " ;; ".join(_bare_attachment_command(path, personal) for path in paths)
    # A personal account's question about its one picture or clip goes to the model that looks at
    # it: routed, "what is the total" picked `extract text`, a developer's, and was refused.
    if personal and len(paths) == 1:
        bare = _bare_attachment_command(paths[0], personal)
        if not bare.startswith("process file "):
            return f"{bare} :: {command}"
    listing = "; ".join(paths)
    return (
        f"{command}\n\n[The user attached file(s) saved at: {listing}. "
        "Use the path(s) as the target for any file, image, audio, document, or indexing action.]"
    )


def _bare_attachment_command(path: str, personal: bool = False) -> str:
    """Best default command for a bare (no-message) upload. Images go through the
    vision-first ``describe image`` path (which itself falls back to OCR) so an attached
    photo is read by the configured vision model instead of dead-ending when the optional
    Tesseract binary is absent."""
    from laptop_agent.tools.transcribe import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS

    suffix = Path(path).suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return f"describe image {path}"
    # `process file` is a developer's; a personal account's clip goes to the video model.
    if personal and suffix in VIDEO_EXTENSIONS:
        return f"describe video {path}"
    return f"process file {path}"


def _stt_engine() -> str | None:
    """Name of the speech engine a recording would reach, cached after the first look:
    importing Whisper to answer a health poll is far too slow to do every time."""
    if "stt" not in _LLM_STATUS:
        from laptop_agent.tools.transcribe import stt_engine_name

        try:
            _LLM_STATUS["stt"] = stt_engine_name()
        except Exception as exc:  # a broken engine must not break health
            record_failure("stt/probe", exc)
            _LLM_STATUS["stt"] = None
    return _LLM_STATUS["stt"]  # type: ignore[return-value]


def _ocr_engine() -> str | None:
    """Name of the OCR engine an image would reach. Cached for the same reason."""
    if "ocr" not in _LLM_STATUS:
        from laptop_agent.tools.transcribe import ocr_engine_name

        try:
            _LLM_STATUS["ocr"] = ocr_engine_name()
        except Exception as exc:  # a broken engine must not break health
            record_failure("ocr/probe", exc)
            _LLM_STATUS["ocr"] = None
    return _LLM_STATUS["ocr"]  # type: ignore[return-value]


def _tts_engine() -> str | None:
    """Name of the voice /api/tts would use. Cached like the others."""
    if "tts" not in _LLM_STATUS:
        try:
            _LLM_STATUS["tts"] = tts_engine_name()
        except Exception as exc:  # a broken engine must not break setup
            record_failure("tts/probe", exc)
            _LLM_STATUS["tts"] = None
    return _LLM_STATUS["tts"]  # type: ignore[return-value]


def _safe_artifact(name: str, folder: str, types: dict[str, str]) -> Path | None:
    """Resolve a generated file by bare filename, or None if it is not one of ours.

    The name must be a plain filename in that folder with a format we write, so a route
    can never be walked into an arbitrary file on disk."""
    if not name or name != Path(name).name or name.startswith("."):
        return None
    if Path(name).suffix.lower() not in types:
        return None
    directory = (_CONFIG.data_dir / folder).resolve()
    target = (directory / name).resolve()
    if target.parent != directory or not target.is_file():
        return None
    return target


def _document_path(name: str) -> Path | None:
    return _safe_artifact(name, "documents", DOCUMENT_TYPES)


def _image_path(name: str) -> Path | None:
    """Resolve a generated image by bare filename, or None if it is not one of ours.

    The name must be a plain filename in the images directory with a format the image
    tool writes, so the route can never be walked into an arbitrary file on disk.
    """
    return _safe_artifact(name, "images", IMAGE_TYPES)


_PICTURES: WebPictureTool | None = None


def _picture_tool() -> WebPictureTool:
    """The Commons picture lookup, saving into the images folder `/api/image` already serves."""
    global _PICTURES
    if _PICTURES is None:
        _PICTURES = WebPictureTool(_CONFIG.data_dir / "images", approval_gate=_orchestrator.context.web.approval_gate)
    return _PICTURES


def _schedule_snapshot() -> dict:
    """Current scheduled jobs as plain JSON for the web panel."""
    result = asyncio.run(_orchestrator.handle("schedule list"))
    return {"ok": result.ok, "message": result.message, "jobs": _json_safe(result.data.get("jobs", []))}


def _skills_snapshot() -> dict:
    """Saved skills and their steps for the web panel."""
    result = asyncio.run(_orchestrator.handle("skills"))
    return {"ok": result.ok, "message": result.message, "skills": _json_safe(result.data.get("details", []))}


def _reminders_snapshot() -> dict:
    """What is due now and what comes next, for the page to deliver.

    Nothing ever read `due()` on its own: a reminder was stored, confirmed and then never
    reminded anyone. The page polls this and raises a card, a chime, a browser notification
    and - in voice mode - speech. `next_in` says how soon to look again, so a 30-second timer
    goes off on time without polling every second for the rest of the day.

    Read straight from the store, never through `handle()`: every turn there writes a
    latency trace, and a poll every half minute would push the real turns out of the ring.
    """
    now = datetime.now().astimezone()
    due: list[dict] = []
    upcoming: list[dict] = []
    try:
        active = _orchestrator.context.reminders.list()
    except RemindersUnreadable as exc:  # recorded as reminders.load by the store
        return {"ok": False, "message": str(exc), "now": now.isoformat(), "due": [], "upcoming": [], "next_in": None}
    for item in active:
        try:
            at = datetime.fromisoformat(str(item.get("due_at", "")))
        except ValueError:
            continue
        entry = {
            "id": item.get("id"),
            "message": item.get("message"),
            "due_at": at.isoformat(),
            "due_spoken": describe(at, now, local=True),
        }
        (due if at <= now else upcoming).append(entry)
    next_in = None
    if upcoming:
        next_in = round(max(0.0, (datetime.fromisoformat(upcoming[0]["due_at"]) - now).total_seconds()), 1)
    return {"ok": True, "now": now.isoformat(), "due": due, "upcoming": upcoming[:10], "next_in": next_in}


# Injectable so tests exercise the /api/tts success path without a speech engine.
_TTS_BACKEND = None


def _render_tts(text: str) -> bytes | None:
    return synthesize_wav(text, _TTS_BACKEND)


def _agent_runs_snapshot() -> dict:
    """Autonomous agent run history as plain JSON for the web panel."""
    result = asyncio.run(_orchestrator.handle("agent runs"))
    return {"ok": result.ok, "runs": _json_safe(result.data.get("agent_runs", []))}


def _jobs_snapshot() -> dict:
    """Job pipeline (records + chart-ready stats) as plain JSON for the dashboard."""
    jobs = _orchestrator.context.jobs
    return {"ok": True, "jobs": _json_safe(jobs.list()), "stats": _json_safe(jobs.stats())}


def _pipeline_snapshot() -> dict:
    """Pipeline view: jobs annotated with live ATS scores + base-resume status."""
    return _json_safe(_orchestrator.pipeline_snapshot())


def _model_label(provider) -> str:
    model = getattr(provider, "model", "") or ""
    return model.split("/")[-1][:20] if model else "llm"


def _planner_label() -> str:
    provider = getattr(_orchestrator.planner, "provider", None)
    if provider and "OpenAI" in type(provider).__name__:
        return _model_label(provider)
    return "heuristic"


def _smart_label() -> str:
    planner = getattr(_orchestrator, "smart_planner", None)
    provider = getattr(planner, "provider", None) if planner else None
    if provider and "OpenAI" in type(provider).__name__:
        return _model_label(provider)
    return "—"


def _ultra_label() -> str:
    planner = getattr(_orchestrator, "ultra_planner", None)
    provider = getattr(planner, "provider", None) if planner else None
    if provider and "OpenAI" in type(provider).__name__:
        return _model_label(provider)
    return "—"


def _vision_label() -> str:
    planner = getattr(_orchestrator, "vision_planner", None)
    provider = getattr(planner, "provider", None) if planner else None
    if provider and "OpenAI" in type(provider).__name__:
        return _model_label(provider)
    return "—"


# Reading is waved through; anything that changes the outside world is put to the user.
# Before this, the browser could not answer the gate at all, so every HIGH/CRITICAL action
# was auto-denied and downloads, shell commands and sending mail did not work in the app's
# main interface.
_APPROVALS = ApprovalBroker()


def _guarded_approval(request: ApprovalRequest) -> bool:
    if request.risk == RiskLevel.MEDIUM:
        return True
    return _APPROVALS.request(
        action=request.action,
        risk=request.risk.value,
        reason=request.reason,
        preview=request.preview,
    )


_orchestrator = build_orchestrator(approval_callback=telegram_bridge.routed(_guarded_approval), recording_enabled=True)


def _probe_llm(ping: Callable[[], bool], attempts: int = 2, delay: float = 1.5) -> bool:
    """True if any ping succeeds. The free hosted endpoints refuse an occasional
    request, and one refusal used to mark the model unreachable in the header for the
    whole 200s until the next warm cycle — so give it a second chance, as the web
    search path already does for its flaky endpoint."""
    for attempt in range(attempts):
        try:
            if ping():
                return True
        except (OSError, TimeoutError):
            pass
        if attempt + 1 < attempts:
            time.sleep(delay)
    return False


def _refresh_llm_status() -> None:
    """Ping the model and cache reachability (also keeps it warm)."""
    provider = getattr(_orchestrator.planner, "provider", None)
    ping = getattr(provider, "ping", None)
    if ping is None:
        _LLM_STATUS["reachable"] = None  # heuristic planner — not applicable
        return
    # Recorded without its reason, a failed ping counted as "busy" and overwrote a tier
    # already known to be broken - retried after 60s instead of 900, and forgotten on
    # restart.
    why: list[tuple[str, str]] = []
    reachable = _probe_llm(lambda: ping(on_failure=lambda *reason: why.append(reason)))
    _LLM_STATUS["reachable"] = reachable
    reason, detail = why[-1] if why and not reachable else ("", "")
    _orchestrator.model_status.record("fast", reachable, reason=reason, detail=detail)


def _warmup() -> None:
    threading.Thread(target=_refresh_llm_status, daemon=True).start()


# "Hey Jarvis" is heard on this laptop only (wake.py): local Whisper, never the hosted engine.
_WAKE = WakeDetector(whisper_recognizer())


def _warm_wake() -> None:
    """Load the wake model in the background: the page listens from the start, and the first
    clip otherwise waited ~9 s for Whisper to load."""
    if not _WAKE.available:
        return
    silence = io.BytesIO()
    with wave.open(silence, "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(SAMPLE_RATE)
        clip.writeframes(bytes(SAMPLE_RATE))  # half a second of silence
    threading.Thread(target=_WAKE.check, args=(silence.getvalue(),), daemon=True).start()


def _setup_items() -> list[dict[str, object]]:
    """The Setup rows, for the Setup panel and for `diagnose`, which reads them through
    `setup_source`: only the server knows sign-in, phone access and its cached engines."""
    return setup_report(
        _orchestrator,
        _CONFIG,
        llm_reachable=_LLM_STATUS.get("reachable"),
        stt_engine=_stt_engine(),
        tts_engine=_tts_engine(),
        ocr_engine=_ocr_engine(),
        sign_in=ACCOUNTS.exists(),
        lan_mode=LAN_MODE,
    )


_orchestrator.setup_source = _setup_items


def _keep_warm(interval: float = 200.0) -> None:
    """Ping the fast model periodically so it does not go cold between messages,
    and refresh the cached reachability used by the health check."""
    if getattr(getattr(_orchestrator.planner, "provider", None), "ping", None) is None:
        return

    def loop() -> None:
        stop = threading.Event()
        while not stop.wait(interval):
            _refresh_llm_status()

    threading.Thread(target=loop, daemon=True).start()


# Generated artifacts and upload scratch folders were never cleaned: one day of use left
# 7.1MB of images and a temp directory with one folder per attachment, forever.
_LAST_SWEEP = [0.0]
_SWEEP_EVERY = 3600.0


def _housekeeping() -> None:
    """Trim generated artifacts, at most once an hour, on the ticker thread."""
    now = time.time()
    if now - _LAST_SWEEP[0] < _SWEEP_EVERY:
        return
    _LAST_SWEEP[0] = now
    try:
        outcome = sweep(_CONFIG.data_dir)
        stale = sweep_uploads(UPLOAD_DIR)
        if outcome.get("removed") or stale:
            record_failure(
                "retention/swept",
                f"removed {outcome.get('removed')} artifacts and {stale} upload folder(s)",
            )
    except Exception as exc:  # housekeeping must never take the ticker down
        record_failure("retention/sweep", exc)


def _schedule_ticker(interval: float = 60.0) -> None:
    """Fire any due scheduled jobs once a minute. Daemon thread so it stops with the app."""

    def loop() -> None:
        stop = threading.Event()
        while not stop.wait(interval):
            try:
                asyncio.run(_orchestrator.run_due_schedules())
            except Exception as exc:
                # Never let one scheduled run take down the ticker - but a ticker that
                # swallows failures silently means scheduled jobs can stop working and
                # nobody finds out until they are missed.
                record_failure("scheduler/tick", exc)
            try:  # apart: a scheduling error skipped that minute's housekeeping too
                _housekeeping()
            except Exception as exc:
                record_failure("housekeeping", exc)

    threading.Thread(target=loop, daemon=True).start()


class _Server(ThreadingHTTPServer):
    """ThreadingHTTPServer with a realistic listen backlog.

    The stdlib default is 5 pending connections, and anything past that is refused by the
    OS before Python ever sees it - measured: 30 simultaneous requests produced one hard
    ECONNREFUSED. The page itself opens several at once (the SSE stream, health polls,
    images), so two tabs can reach this.
    """

    request_queue_size = 128
    daemon_threads = True
    # A socket left in TIME_WAIT should not stop a restart from binding the same port.
    allow_reuse_address = True


def _already_serving(host: str, port: int) -> bool:
    """Is a J.A.R.V.I.S already answering on this port?

    `allow_reuse_address` is needed so a restart is not blocked by TIME_WAIT, but on
    Windows it also lets a second process bind a port that is already being served. Two
    instances then ran at once and which one answered a given request was luck — and they
    hold separate approval state and LAN passcode sessions, so it presented as random
    flakiness (a phone unlocking and then being asked again). This happened twice.
    """
    target = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
    probe = socket.socket()
    probe.settimeout(0.4)
    try:
        return probe.connect_ex((target, port)) == 0
    except OSError:
        return False
    finally:
        probe.close()


def _refuse_if_running() -> None:
    if _already_serving(HOST, PORT):
        raise SystemExit(
            f"J.A.R.V.I.S is already serving port {PORT}. Stop that one first, or set "
            f"LAPTOP_AGENT_PORT to a free port. Two instances share the port on Windows "
            f"and answer requests at random."
        )


class Handler(BaseHTTPRequestHandler):
    # Bounds the wait for a request line and headers, so a client that sends half a request
    # cannot hold a thread forever. parse_request lifts it once the headers are in, so a
    # large response to a slow client is not cut off; body reads set their own 15 s or 5 s.
    timeout = 30
    # Set by a response that chooses its own caching. `end_headers` fills in `no-store`
    # for everything else, which is every dynamic API answer. It used to send that
    # unconditionally, so it landed on top of the deliberate choices too and a response
    # went out carrying two Cache-Control headers — `no-store` wins when they are folded,
    # which silently killed both of them: a browser never stored the page, so it never
    # sent If-None-Match and the ETag/304 path could not fire (measured on a warm reload:
    # no If-None-Match, 200, the full 196KB), and a generated image was re-fetched on
    # every render despite asking for a day of caching.
    _chose_cache: bool = False

    # A generated PDF shown in the page's own Quick look frame: only that response may be framed,
    # and only by this origin. Every other response stays unframeable.
    _frameable: bool = False

    def send_response(self, code, message=None) -> None:
        self._chose_cache = False  # one response, one choice; reset before it is made
        self._frameable = False
        super().send_response(code, message)

    def _cache(self, value: str) -> None:
        self.send_header("Cache-Control", value)
        self._chose_cache = True

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN" if self._frameable else "DENY")
        if hosted():
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        if not self._chose_cache:
            self.send_header("Cache-Control", "no-store")
        frame_ancestors = "'self'" if self._frameable else "'none'"
        self.send_header(
            "Content-Security-Policy",
            (
                f"default-src 'self'; script-src 'nonce-{_SCRIPT_NONCE}'; "
                "style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data: blob:; "
                "media-src 'self' blob:; connect-src 'self'; "
                "frame-src 'self' blob: https://www.openstreetmap.org; "
                f"object-src 'none'; base-uri 'none'; frame-ancestors {frame_ancestors}; form-action 'none'"
            ),
        )
        super().end_headers()

    def _trusted_request(self, mutation: bool = False) -> bool:
        host = self.headers.get("Host", "")
        allowed = {
            f"{h}:{self.server.server_port}" for h in ("127.0.0.1", "localhost", HOST, self.server.server_address[0])
        }
        origin = self.headers.get("Origin")
        if hosted():
            # Only the configured names, reached over HTTPS (the platform ends TLS in front of
            # this process): neither a loopback name nor an IP literal is ever a way in.
            known = host.rsplit(":", 1)[0].lower() if host.count(":") == 1 else host.lower()
            trusted, scheme = known in _allowed_hosts(), "https"
        else:
            trusted, scheme = host in allowed or (LAN_MODE and _is_address_literal(host)), "http"
        if not trusted:
            self._json(403, {"ok": False, "message": "Untrusted request origin."})
            return False
        if origin and origin != f"{scheme}://{host}":
            self._json(403, {"ok": False, "message": "Untrusted request origin."})
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            self._json(403, {"ok": False, "message": "Cross-site requests are blocked."})
            return False
        if mutation and not _same_secret(self.headers.get("X-Jarvis-Token", ""), _API_TOKEN):
            self._json(403, {"ok": False, "message": "Reload J.A.R.V.I.S before retrying."})
            return False
        return True

    def _client_is_local(self) -> bool:
        # Hosted, nothing is this machine: a proxy on the same host would otherwise look
        # like the owner at the keyboard, and "this machine" skips sign-in and bootstrap.
        if hosted():
            return False
        return (self.client_address[0] if self.client_address else "") in {"127.0.0.1", "::1"}

    def _cookie(self, wanted: str) -> str:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == wanted:
                return value.strip()
        return ""

    def _lan_session(self) -> str:
        return self._cookie("jarvis_lan")

    _who_checked = False
    _who: Principal | None = None

    def _signed_in_account(self) -> Account | None:
        """The account this request's session belongs to, read as it is now, or None."""
        return _account_for_session(self._cookie(_SESSION_COOKIE))

    def _still_signed_in(self) -> Callable[[], bool]:
        """Whether this request's own session still stands, asked again before every command
        the request dispatches: an agent run outlives many of them."""
        token = self._cookie(_SESSION_COOKIE)
        return lambda: _account_for_session(token) is not None

    def _principal(self) -> Principal | None:
        """Who is signed in on this request, read from the account as it is now, so a
        disabled account or a changed role applies to the very next request."""
        if not self._who_checked:
            self._who_checked = True
            account = self._signed_in_account()
            self._who = Principal(account.id, account.username, _effective_role(account)) if account else None
        return self._who

    def _personal(self) -> bool:
        principal = self._principal()
        return principal is not None and principal.role != "dev"

    def _authorized(self) -> bool:
        """Whether this request may be served anything. With accounts, only a signed-in
        request may, this machine's included; without, this machine always may and a device
        on the network needs the passcode. Hosted, only a signed-in account ever may: with no
        account yet nothing is served, and a passcode cannot stand in for one."""
        if hosted():
            return ACCOUNTS.exists() and self._principal() is not None
        if ACCOUNTS.exists():
            return self._principal() is not None
        if not LAN_MODE or self._client_is_local():
            return True
        return _lan_session_valid(self._lan_session())

    def _may_use(self, route: str) -> bool:
        if not ACCOUNTS.exists():
            return True
        principal = self._principal()
        return principal is not None and (principal.role == "dev" or route in _PERSONAL_ROUTES)

    def _signin_page(self) -> None:
        # The default `no-store`, like the unlock page: it carries this process's nonce.
        page = read_page("signin.html") if _ui_dev() else SIGNIN_PAGE
        self._send(401, page.replace("{{NONCE}}", _SCRIPT_NONCE).encode("utf-8"), "text/html; charset=utf-8")

    def _unlock_page(self) -> None:
        # Takes the default `no-store`, and must: this page carries a per-process script
        # nonce, so a cached copy outlives the process and after a restart every script on
        # it is silently blocked by the CSP — the unlock form just stopped responding to
        # Enter, with nothing in the console but the request that never happened. The main
        # page solves the same problem with an ETag that changes on restart; this one is
        # small and rarely fetched, so it does not need to.
        self._send(401, _UNLOCK_PAGE.replace("{{NONCE}}", _SCRIPT_NONCE).encode("utf-8"), "text/html; charset=utf-8")

    def _client(self) -> str:
        peer = self.client_address[0] if self.client_address else "?"
        header = os.environ.get("LAPTOP_AGENT_CLIENT_IP_HEADER", "").strip()
        if hosted() and header:
            # Every request reaches this process from the proxy, so the peer is one address
            # for everybody and the sign-in limit would lock all users out together. The
            # header must be one the proxy sets itself, over any a client sent (Fly-Client-IP
            # on Fly; X-Real-IP, set by header_up, in the Caddyfile). Unset, the peer is used,
            # which fails toward locking people out together, never toward missing an attacker.
            forwarded = (self.headers.get(header) or "").strip()
            try:
                return str(ipaddress.ip_address(forwarded))
            except ValueError:
                pass
        return peer

    def _me(self) -> dict[str, object]:
        principal = self._principal()
        return {
            "ok": True,
            "accounts": ACCOUNTS.exists(),
            "local": self._client_is_local(),
            "user": None
            if principal is None
            else {"id": principal.account_id, "username": principal.username, "role": principal.role},
        }

    def _audit(self, event: str, **payload: object) -> None:
        try:
            _orchestrator.context.audit.record(event, client=self._client(), **payload)
        except Exception as exc:  # an audit write must never decide a sign-in
            record_failure("auth/audit", exc)

    def _limit_keys(self, username: str) -> tuple[str, str]:
        # Scoped by where the attempt comes from, so failures from another device can lock a
        # username out on the network without locking its owner out of this laptop.
        where = "local" if self._client_is_local() else "lan"
        return f"client:{self._client()}", f"user:{where}:{(username or '').strip().lower()[:64]}"

    def _read_small_json(self, limit: int = 4096) -> dict:
        """A body read before anyone has signed in: capped small, so an anonymous client
        cannot make this process hold megabytes."""
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Content-Type must be application/json")
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > limit:
            raise ValueError("payload too large")
        self.connection.settimeout(15)
        self._body_read += length
        payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        if not isinstance(payload, dict):
            raise ValueError("expected a JSON object")
        return payload

    def _busy(self, exc: HashingBusy) -> None:
        # Nothing was checked, so this is not a failed attempt and must not count toward a wait.
        self._json(503, {"ok": False, "message": str(exc)}, headers=(("Retry-After", "5"),))

    def _start_session(self, account, method: str) -> None:
        # A new token every time, and whatever this browser held before is ended: a session
        # id is never carried across a sign-in.
        SESSIONS.revoke(self._cookie(_SESSION_COOKIE))
        token = SESSIONS.create(account.id, method, epoch=account.epoch)
        self._audit("signin", username=account.username, role=_effective_role(account), method=method)
        self._json(
            200,
            {"ok": True, "user": {"username": account.username, "role": _effective_role(account)}},
            headers=(("Set-Cookie", _session_cookie(token)),),
        )

    def _google_local(self, canonical: bool = False) -> bool:
        hosts = {f"127.0.0.1:{self.server.server_port}"}
        if not canonical:
            hosts.add(f"localhost:{self.server.server_port}")
        if not self._client_is_local() or self.headers.get("Host") not in hosts:
            self._json(
                403,
                {
                    "ok": False,
                    "message": "Use Google sign-in on this computer at http://127.0.0.1:"
                    f"{self.server.server_port}. On a phone, sign in with your password.",
                },
                headers=(("X-Jarvis-Denied", "local"),),
            )
            return False
        return True

    def _google_get(self, path: str) -> None:
        if not self._google_local(canonical=path != "/auth/google/status"):
            return
        try:
            if path == "/auth/google/status":
                account = self._signed_in_account()
                self._json(
                    200,
                    {
                        "ok": True,
                        "configured": _GOOGLE.configured,
                        "accounts": ACCOUNTS.exists(),
                        "linked": bool(account and account.google_sub),
                        "email": account.google_email if account else None,
                        "has_password": bool(account and account.password_hash),
                    },
                )
                return
            # Only these two fixed loopback GETs accept the return from another site.
            # The launch ticket is single-use; callback also needs state + its Lax cookie.
            ACCOUNTS.exists()  # damaged storage remains fail-closed on these routes too
            query = parse_qs(urlsplit(self.path).query, keep_blank_values=True, max_num_fields=12)
            if any(len(values) != 1 for values in query.values()):
                raise GoogleError("Invalid Google sign-in response. Start again.")
            if path == "/auth/google/launch":
                url, binding = _GOOGLE.launch(query.get("ticket", [""])[0])
                self._send(
                    303,
                    b"",
                    "text/plain",
                    headers=(("Location", url), ("Set-Cookie", google_cookie(FLOW_COOKIE, binding, lax=True))),
                )
            else:
                _GOOGLE.callback(
                    query.get("state", [""])[0], self._cookie(FLOW_COOKIE), query.get("code", [""])[0], "error" in query
                )
                body = (
                    '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'
                    "<title>Google sign-in</title><p>Return to the window where you started sign-in. "
                    'You can close this tab.</p><script nonce="' + _SCRIPT_NONCE + '">'
                    'history.replaceState(null,"","/auth/google/finished");</script>'
                )
                self._send(
                    200,
                    body.encode(),
                    "text/html; charset=utf-8",
                    headers=(("Set-Cookie", google_cookie(FLOW_COOKIE, "", lax=True)),),
                )
        except (GoogleError, ValueError) as exc:
            message = str(exc) if isinstance(exc, GoogleError) else "Invalid Google sign-in response. Start again."
            self._json(400, {"ok": False, "message": message})

    def _google_step_up(self, account, payload) -> bool:
        if account is None:
            self._json(401, {"ok": False, "message": "Sign in before linking Google."})
            return False
        if not account.password_hash:
            self._json(
                409,
                {
                    "ok": False,
                    "message": "Set a local password before changing your Google link. "
                    "Ask the owner to run: python -m laptop_agent.accounts password " + account.username,
                },
            )
            return False
        keys = self._limit_keys(account.username)
        wait = _SIGNIN_LIMIT.wait(*keys)
        if wait:
            self._json(429, {"ok": False, "message": f"Too many attempts. Try again in {wait} seconds."})
            return False
        known = ACCOUNTS.authenticate(account.username, str(payload.get("current") or "")[:MAX_PASSWORD])
        if known is None or known != account:
            _SIGNIN_LIMIT.fail(*keys)
            self._json(
                403, {"ok": False, "message": "Your password is not right."}, headers=(("X-Jarvis-Denied", "password"),)
            )
            return False
        _SIGNIN_LIMIT.clear(*keys)
        return True

    def _google_post(self, path: str) -> None:
        if not self._google_local():
            return
        try:
            payload = self._read_small_json()
            if not ACCOUNTS.exists():
                raise GoogleError("Set up a local account before using Google sign-in.")
            session = self._cookie(_SESSION_COOKIE)
            proof = self._cookie(PROOF_COOKIE)
            flow_id = str(payload.get("flow") or "")
            account = self._signed_in_account()
            if path in {"/auth/google/start", "/auth/google/unlink"}:
                purpose = payload.get("purpose", "signin")
                if purpose not in {"signin", "link"}:
                    raise GoogleError("Unknown Google sign-in action.")
                if path.endswith("unlink") or purpose == "link":
                    if not self._google_step_up(account, payload):
                        return
                elif account is not None:
                    raise GoogleError("Sign out before signing in as another account.")
                with file_lock(ACCOUNTS.path):
                    if self._signed_in_account() != account:
                        raise GoogleError("Your signed-in account changed. Start again.")
                    if path.endswith("unlink"):
                        account = ACCOUNTS.unlink_google(account.id)
                        SESSIONS.revoke_account(account.id)
                        self._audit("google_unlinked", username=account.username)
                        self._start_session(account, "password")
                        return
                    if purpose == "link" and account.google_sub:
                        raise GoogleError("Unlink the existing Google identity before linking another.")
                    redirect = f"http://127.0.0.1:{self.server.server_port}/auth/google/callback"
                    flow, new_proof = _GOOGLE.start(redirect, session, account, purpose)
                launch_url = f"http://127.0.0.1:{self.server.server_port}/auth/google/launch?ticket={flow.launch}"
                native = payload.get("native") is True and _DESKTOP_MODE
                if native:
                    try:
                        opened = webbrowser.open(launch_url)
                    except Exception as exc:
                        # By type only: the launch URL carries a one-time ticket.
                        record_failure("google/browser", f"system browser did not open: {type(exc).__name__}")
                        opened = False
                    if not opened:
                        _GOOGLE.cancel(flow.id, new_proof)
                        raise GoogleError("Could not open your system browser. Try signing in from a browser tab.")
                self._json(
                    200,
                    {"ok": True, "flow": flow.id, "launch": None if native else launch_url},
                    headers=(("Set-Cookie", google_cookie(PROOF_COOKIE, new_proof)),),
                )
                return
            if path == "/auth/google/cancel":
                cancelled = _GOOGLE.cancel(flow_id, proof)
                headers = (("Set-Cookie", google_cookie(PROOF_COOKIE, "")),) if cancelled else ()
                self._json(200, {"ok": True}, headers=headers)
                return
            with file_lock(ACCOUNTS.path):
                account = self._signed_in_account()
                flow = _GOOGLE.complete(flow_id, proof, session, account)
                if flow is None:
                    self._json(202, {"ok": True, "pending": True})
                    return
                if flow.purpose == "link":
                    # Account and initiating session are rechecked under the account lock.
                    account = ACCOUNTS.link_google(account.id, flow.result.sub, flow.result.email)
                    SESSIONS.revoke_account(account.id)
                    self._audit("google_linked", username=account.username)
                else:
                    account = ACCOUNTS.find_by_google_sub(flow.result.sub)
                    if account is None or account.disabled:
                        raise GoogleError(
                            "This Google identity is not linked to an enabled account. Sign in with your local password and choose Link Google first."
                        )
                self._start_session(account, "google")
        except HashingBusy as exc:
            self._busy(exc)
        except (GoogleError, AccountError) as exc:
            self._json(400, {"ok": False, "message": str(exc)}, headers=(("X-Jarvis-Denied", "google"),))
        except (ValueError, TypeError, UnicodeError):
            self._json(400, {"ok": False, "message": "Invalid Google sign-in request."})

    def _login(self) -> None:
        payload = self._read_small_json()
        username = str(payload.get("username") or "")[:64]
        password = str(payload.get("password") or "")[:MAX_PASSWORD]
        if not ACCOUNTS.exists():
            where = (
                "on the server (see Hosting online in the README)" if hosted() else "on the computer running the app"
            )
            self._json(409, {"ok": False, "message": f"Sign-in is not set up yet. Set it up {where}."})
            return
        keys = self._limit_keys(username)
        wait = _SIGNIN_LIMIT.wait(*keys)
        if wait:
            self._json(429, {"ok": False, "message": f"Too many attempts. Try again in {wait} seconds."})
            return
        try:
            account = ACCOUNTS.authenticate(username, password)
        except HashingBusy as exc:
            self._busy(exc)
            return
        if account is None:
            _SIGNIN_LIMIT.fail(*keys)
            self._audit("signin_failed", username=username.strip().lower()[:64])
            self._json(401, {"ok": False, "message": "Wrong username or password."})
            return
        _SIGNIN_LIMIT.clear(*keys)
        self._start_session(account, "password")

    def _bootstrap(self) -> None:
        """The first account, from this machine only. Always `dev`: whoever sets the app up
        owns it, and a device on the network never sees this form."""
        if not self._client_is_local():
            self._json(403, {"ok": False, "message": "Set up sign-in on the computer running the app."})
            return
        payload = self._read_json()
        try:
            account = ACCOUNTS.create(
                str(payload.get("username") or ""), "dev", str(payload.get("password") or ""), first=True
            )
        except AccountError as exc:
            self._json(400, {"ok": False, "message": str(exc)})
            return
        except HashingBusy as exc:
            self._busy(exc)
            return
        self._start_session(account, "bootstrap")

    def _logout(self) -> None:
        principal = self._principal()
        SESSIONS.revoke(self._cookie(_SESSION_COOKIE))
        if principal is not None:
            self._audit("signout", username=principal.username)
        self._json(200, {"ok": True}, headers=(("Set-Cookie", _expired_session_cookie()),))

    def _change_password(self) -> None:
        principal = self._principal()
        if principal is None:
            self._json(401, {"ok": False, "signin": True, "message": "Sign in first."})
            return
        payload = self._read_json()
        keys = self._limit_keys(principal.username)
        wait = _SIGNIN_LIMIT.wait(*keys)
        if wait:
            self._json(429, {"ok": False, "message": f"Too many attempts. Try again in {wait} seconds."})
            return
        try:
            known = ACCOUNTS.authenticate(principal.username, str(payload.get("current") or "")[:MAX_PASSWORD])
        except HashingBusy as exc:
            self._busy(exc)
            return
        if known is None:
            _SIGNIN_LIMIT.fail(*keys)
            self._json(
                403,
                {"ok": False, "message": "Your current password is not right."},
                headers=(("X-Jarvis-Denied", "password"),),
            )
            return
        try:
            updated = ACCOUNTS.set_password(principal.account_id, str(payload.get("new") or ""))
        except AccountError as exc:
            self._json(400, {"ok": False, "message": str(exc)})
            return
        except HashingBusy as exc:
            self._busy(exc)
            return
        _SIGNIN_LIMIT.clear(*keys)
        SESSIONS.rebind(self._cookie(_SESSION_COOKIE), updated.epoch)
        ended = SESSIONS.revoke_account(principal.account_id, keep=self._cookie(_SESSION_COOKIE))
        self._audit("password_changed", username=principal.username, sessions_ended=ended)
        self._json(200, {"ok": True, "message": "Password changed. Any other signed-in device was signed out."})

    # --- managing accounts, from this computer only
    _ACCOUNT_ACTIONS = frozenset({"create", "password", "role", "disable", "enable", "delete"})

    def _account_admin(self) -> Principal | None:
        """The developer at this computer, or None once the refusal is sent. Accounts are managed
        here and nowhere else, like setting sign-in up: a session carried to a phone, or taken
        from one, cannot add a developer."""
        principal = self._principal()
        if principal is None or principal.role != "dev":
            self._json(
                403, {"ok": False, "message": f"That {developer_only()}."}, headers=(("X-Jarvis-Denied", "role"),)
            )
            return None
        if not self._client_is_local():
            self._json(
                403,
                {"ok": False, "message": "Manage accounts on the computer running J.A.R.V.I.S."},
                headers=(("X-Jarvis-Denied", "local"),),
            )
            return None
        return principal

    def _account_listing(self, principal: Principal) -> dict[str, object]:
        return {"ok": True, "me": principal.account_id, "accounts": [account.public() for account in ACCOUNTS.list()]}

    def _list_accounts(self) -> None:
        principal = self._account_admin()
        if principal is not None:
            self._json(200, self._account_listing(principal))

    def _manage_account(self) -> None:
        """Add, reset, re-role, disable, enable or delete an account. Each change asks for the
        developer's own password again, so a session left signed in cannot mint another one."""
        principal = self._account_admin()
        if principal is None:
            return
        payload = self._read_json()
        action = str(payload.get("action") or "")
        if action not in self._ACCOUNT_ACTIONS:
            self._json(400, {"ok": False, "message": "Unknown account action."})
            return
        keys = self._limit_keys(principal.username)
        wait = _SIGNIN_LIMIT.wait(*keys)
        if wait:
            self._json(429, {"ok": False, "message": f"Too many attempts. Try again in {wait} seconds."})
            return
        try:
            if ACCOUNTS.authenticate(principal.username, str(payload.get("current") or "")[:MAX_PASSWORD]) is None:
                _SIGNIN_LIMIT.fail(*keys)
                self._json(
                    403,
                    {"ok": False, "message": "Your password is not right."},
                    headers=(("X-Jarvis-Denied", "password"),),
                )
                return
            _SIGNIN_LIMIT.clear(*keys)
            message = self._apply_account_action(principal, action, payload)
        except AccountError as exc:
            self._json(400, {"ok": False, "message": str(exc)})
            return
        except HashingBusy as exc:
            self._busy(exc)
            return
        self._json(200, {**self._account_listing(principal), "message": message})

    def _apply_account_action(self, principal: Principal, action: str, payload: dict) -> str:
        username = str(payload.get("username") or "").strip().lower()[:64]
        if action == "create":
            account = ACCOUNTS.create(username, str(payload.get("role") or ""), str(payload.get("password") or ""))
            self._audit("account_created", username=account.username, role=account.role, by=principal.username)
            return f"Added {account.username} as a {'developer' if account.role == 'dev' else 'personal'} account."
        target = ACCOUNTS.find(username)
        if target is None:
            raise AccountError(f"No account called {username or 'that'}.")
        if target.id == principal.account_id:
            # Your own password has Change password; your own role and existence have the
            # command line, so nobody demotes or deletes themselves out of the app by a click.
            raise AccountError("Change your own account with Change password, or from the command line.")
        if action == "password":
            ACCOUNTS.set_password(target.id, str(payload.get("password") or ""))
            SESSIONS.revoke_account(target.id)
            message = f"New password set for {target.username}; they were signed out everywhere."
        elif action == "role":
            role = str(payload.get("role") or "")
            ACCOUNTS.set_role(target.id, role, keep_developer=True)
            message = f"{target.username} is now a {'developer' if role == 'dev' else 'personal'} account."
        elif action == "disable":
            ACCOUNTS.set_disabled(target.id, True, keep_developer=True)
            SESSIONS.revoke_account(target.id)
            message = f"{target.username} is disabled and was signed out."
        elif action == "enable":
            ACCOUNTS.set_disabled(target.id, False)
            message = f"{target.username} can sign in again."
        else:
            ACCOUNTS.delete(target.id, keep_developer=True)
            SESSIONS.revoke_account(target.id)
            message = f"Deleted {target.username}."
        self._audit(f"account_{action}", username=target.username, by=principal.username)
        return message

    def _pair(self) -> None:
        """Exchange the passcode for a session cookie. The one endpoint that runs before
        the API-token check, because a new device cannot have the token until it has the
        page, and it cannot have the page until it has passed this."""
        client = self.client_address[0] if self.client_address else "?"
        with _LAN_LOCK:
            # Fail closed once the table is full rather than growing it without limit:
            # a flood from spoofed sources could otherwise use this dict as free memory.
            crowded = len(_LAN_FAILURES) >= _LAN_MAX_TRACKED and client not in _LAN_FAILURES
            attempts = _LAN_FAILURES.get(client, 0)
            allowed = not crowded and attempts < 10
            # Count the guess before comparing it, in the same critical section as the
            # check: counted only after a failure, a concurrent burst all read zero and
            # each got a free guess past the limit.
            if allowed:
                _LAN_FAILURES[client] = attempts + 1
        if not allowed:
            self._json(429, {"ok": False, "message": "Too many attempts. Restart J.A.R.V.I.S to try again."})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            taken = max(0, min(length, 4096))
            self._body_read += taken
            payload = json.loads(self.rfile.read(taken) or b"{}")
            # A body of `[]` is valid JSON with no .get: it killed this thread with no answer.
            supplied = str(payload.get("passcode") or "") if isinstance(payload, dict) else ""
        except (ValueError, TypeError, UnicodeError):
            supplied = ""
        if not LAN_PASSCODE or not _same_secret(supplied, LAN_PASSCODE):
            time.sleep(1)  # a passcode is short: make guessing it cost real time
            self._json(403, {"ok": False, "message": "Wrong passcode."})
            return
        with _LAN_LOCK:
            _LAN_FAILURES.pop(client, None)
        session = secrets.token_urlsafe(32)
        _add_lan_session(session)
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header(
            "Set-Cookie",
            f"jarvis_lan={session}; Path=/; Max-Age={_LAN_SESSION_LIFETIME}; HttpOnly; SameSite=Strict",
        )
        self.end_headers()
        try:
            self.wfile.write(body)
        except ConnectionError:
            pass

    def log_message(self, *args: object) -> None:
        return

    def handle_one_request(self) -> None:
        self._body_read = 0  # per request, so keep-alive re-arms the drain
        self._who_checked = False  # likewise: one connection can carry two users' requests
        self.connection.settimeout(self.timeout)  # an idle keep-alive wait is bounded again
        super().handle_one_request()

    def parse_request(self) -> bool:
        parsed = super().parse_request()
        if parsed:
            # The request line and headers are in. `sendall` counts a timeout over the whole
            # buffer, so leaving it set would cut a slow phone off mid-download.
            self.connection.settimeout(None)
        return parsed

    def _drain_request_body(self) -> None:
        """Read and discard a request body nobody read, before answering.

        Every rejection - 403 untrusted, 401 locked, 404 unknown path, 429 too many
        attempts - answers without touching the body the client already sent. Closing a
        socket that still holds unread data makes the OS reset the connection, and the
        client's pending read then fails instead of seeing the status we chose. Measured
        on Windows: a 1MB POST to an unknown path returned ConnectionAbortedError half the
        time rather than the 404, and a bad token 3 times in 12. The status only arrives
        if we take the body first.

        This is why it matters beyond a flaky test: a phone typing the LAN passcode is on
        one of these paths, and "Wrong passcode." that arrives as a connection reset is
        indistinguishable from the laptop being off.
        """
        if self.command not in ("POST", "PUT", "PATCH"):
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return
        # A counter, not a flag: _pair reads only the first 4096 bytes of a passcode POST,
        # and a flag would call the rest consumed and reset the connection on exactly the
        # path where the client most needs to be told why it was refused.
        remaining = min(length, MAX_REQUEST_BYTES) - self._body_read
        if remaining <= 0:
            return
        self._body_read += remaining
        if length > MAX_REQUEST_BYTES:
            self.close_connection = True  # too big to swallow; do not pretend to
        try:
            self.connection.settimeout(5)  # a body that never arrives must not hold a thread
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError as exc:
            # The peer may already be gone. Record it rather than swallowing the reason:
            # a boundary that loses its cause turns a loud failure into a silent one.
            record_failure("webui/drain", exc, path=self.path)

    def _send(
        self,
        code: int,
        body: bytes,
        content_type: str,
        etag: str | None = None,
        headers: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self._drain_request_body()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers:
            self.send_header(name, value)
        if etag:
            self.send_header("ETag", etag)
            # `private`, not bare `no-cache`: the page embeds the per-process API token,
            # which authorises shell, file writes and mail. Until this response actually
            # became cacheable the point was moot — the blanket `no-store` suppressed it —
            # but now a shared cache would be allowed to hold it, and LAN mode is plain
            # HTTP. `private` keeps the browser's own cache and the 304 saving, and keeps
            # the token off every cache but the one that asked for it.
            self._cache("private, no-cache")  # revalidate, but reuse on 304
        self.end_headers()
        try:
            self.wfile.write(body)
        except ConnectionError:
            pass  # The client closed a completed, non-streaming response.

    def _json(self, code: int, obj: dict, headers: tuple[tuple[str, str], ...] = ()) -> None:
        self._send(code, json.dumps(obj, default=str).encode("utf-8"), "application/json", headers=headers)

    def do_GET(self) -> None:
        # Everything this request does, down to the approval gate, acts for whoever signed in.
        # Outside `acting_as`: finding out who that is reads the account store, which may be damaged.
        try:
            with acting_as(self._principal(), self._still_signed_in()):
                self._do_get()
        except StorageDamaged as exc:
            self._storage_damaged(exc)
        except SignedOut as exc:
            # A GET that dispatches a command (/api/schedule, /api/agent-runs, /api/vault): with
            # no answer here the worker thread died and the client got nothing at all.
            self._json(401, {"ok": False, "message": str(exc)})

    def do_POST(self) -> None:
        try:
            with acting_as(self._principal(), self._still_signed_in()):
                self._do_post()
        except StorageDamaged as exc:
            self._storage_damaged(exc)

    def _storage_damaged(self, exc: StorageDamaged) -> None:
        """Sign-in storage exists but cannot be read. Refuse everything: read as "no accounts"
        it would switch sign-in off and hand the app, and its API token, to anyone."""
        record_failure("auth.storage", exc)
        message = (
            "Sign-in cannot be checked because its storage is damaged, so nobody can use "
            "J.A.R.V.I.S until it is repaired on the computer running it. See "
            "python -m laptop_agent.accounts list."
        )
        if self.path.split("?", 1)[0] in {"/", "/index.html"}:
            self._send(
                503,
                f"<!doctype html><title>J.A.R.V.I.S</title><p>{message}</p>".encode(),
                "text/html; charset=utf-8",
            )
        else:
            self._json(503, {"ok": False, "message": message})

    def _do_get(self) -> None:
        google_path = self.path.split("?", 1)[0]
        if google_path in {"/auth/google/launch", "/auth/google/callback"}:
            self._google_get(google_path)
            return
        if not self._trusted_request():
            return
        path = self.path.split("?", 1)[0]  # ignore query (the native window loads /?app=1)
        if path == "/auth/google/status":
            self._google_get(path)
            return
        if not self._authorized():
            if not ACCOUNTS.exists() and not hosted():
                self._unlock_page()
            elif path in {"/", "/index.html"}:
                self._signin_page()
            else:
                self._json(401, {"ok": False, "signin": True, "message": "Sign in first."})
            return
        if not self._may_use(path):
            self._json(
                403, {"ok": False, "message": f"That {developer_only()}."}, headers=(("X-Jarvis-Denied", "role"),)
            )
            return
        if path in {"/", "/index.html"}:
            body, etag = _rendered_page()
            # `no-store` (added so a cached page could not outlive its script nonce) meant
            # 179KB on the wire for every single load — painful on a phone. `no-cache` plus
            # an ETag keeps the correctness and costs one 304 instead: the nonce and token
            # are fixed for the life of the process, so the ETag changes exactly when a
            # restart makes the cached copy unusable.
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                self._cache("private, no-cache")
                self.end_headers()
                return
            self._send(200, body, "text/html; charset=utf-8", etag=etag)
        elif path == "/api/me":
            self._json(200, self._me())
        elif path == "/api/greeting":
            name = str(_orchestrator.context.memory.get_profile().get("name") or "").strip().title() or None
            self._json(200, {"ok": True, "text": greeting(name, datetime.now())})
        elif path == "/api/course":
            self._json(200, {"ok": True, **course_payload()})
        elif path == "/api/accounts":
            self._list_accounts()
        elif path == "/api/health":
            report = system_health(_orchestrator, _LLM_STATUS.get("reachable"), _CONFIG)
            # The page decides between its own recognizer and posting audio here.
            report["stt"] = {"engine": _stt_engine()}
            report["ocr"] = {"engine": _ocr_engine()}
            # And between its own voice and /api/tts: a tab speaks through Magpie when it is here.
            report["tts"] = {"engine": _tts_engine()}
            self._json(200, report)
        elif path == "/api/hotkey":
            query = parse_qs(urlsplit(self.path).query)
            channel = query.get("channel", [""])[0]
            if not _DESKTOP_MODE or not _same_secret(channel, _HOTKEY_CHANNEL):
                self._json(404, {"ok": False, "message": "No desktop hotkey channel."})
                return
            try:
                after = int(query["after"][0]) if "after" in query else None
                if after is not None and after < 0:
                    raise ValueError("negative sequence")
            except (ValueError, IndexError):
                self._json(400, {"ok": False, "message": "Invalid hotkey sequence."})
                return
            self._json(200, {"sequence": _wait_hotkey(after)})
        elif path == "/api/setup":
            # Developer-only by the route allow-list: it describes this installation.
            self._json(200, {"ok": True, "items": _setup_items()})
        elif path == "/api/metrics":
            self._json(200, system_metrics())
        elif path == "/api/agents":
            self._json(200, {"ok": True, "control_room": _json_safe(_orchestrator.control_room.snapshot())})
        elif path == "/api/vault":
            status = asyncio.run(_orchestrator.handle("notes status"))
            listing = asyncio.run(_orchestrator.handle("notes list"))
            self._json(
                200,
                {
                    "ok": status.ok,
                    "message": status.message,
                    "status": _json_safe(status.data),
                    "notes": listing.data.get("notes", []),
                },
            )
        elif path == "/api/schedule":
            self._json(200, _schedule_snapshot())
        elif path == "/api/skills":
            self._json(200, _skills_snapshot())
        elif path == "/api/reminders":
            snapshot = _reminders_snapshot()
            self._json(200 if snapshot["ok"] else 503, snapshot)
        elif path == "/api/failures":
            self._json(200, {"ok": True, "summary": FAILURES.summary(), "recent": FAILURES.recent(40)})
        elif path == "/api/approvals":
            self._json(200, {"ok": True, "pending": _APPROVALS.pending()})
        elif path == "/api/traces":
            self._json(
                200, {"ok": True, "summary": _orchestrator.traces.summary(), "recent": _orchestrator.traces.recent(40)}
            )
        elif path == "/api/agent-runs":
            self._json(200, _agent_runs_snapshot())
        elif path == "/api/jobs":
            self._json(200, _jobs_snapshot())
        elif path == "/api/pipeline":
            self._json(200, _pipeline_snapshot())
        elif path == "/api/resume-pdf":
            self._serve_resume_pdf()
        elif path == "/api/image":
            self._serve_image()
        elif path == "/api/recording":
            self._serve_recording()
        elif path == "/api/document":
            self._serve_document()
        elif path == "/api/document/preview":
            self._serve_document_preview()
        else:
            self._send(404, b"not found", "text/plain")

    def _read_json(self) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Content-Type must be application/json")
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length < 0 or length > MAX_REQUEST_BYTES:
            raise ValueError("payload too large")
        self.connection.settimeout(15)
        self._body_read += length
        payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        for key in (
            "command",
            "goal",
            "action",
            "name",
            "path",
            "text",
            "query",
            "data",
            "audio",
            "ext",
            "resume_text",
            "job_text",
            "company",
            "role",
            "stage",
            "when",
            "spec",
            "kind",
        ):
            if key in payload and not isinstance(payload[key], str):
                raise ValueError(f"{key} must be text")
        for key in ("attachments", "stops"):
            if key in payload and (
                not isinstance(payload[key], list) or any(not isinstance(x, str) for x in payload[key])
            ):
                raise ValueError(f"{key} must be a list of text values")
        if "history" in payload:
            history = payload["history"]
            if (
                not isinstance(history, list)
                or len(history) > 100
                or any(
                    not isinstance(turn, dict)
                    or turn.get("role") not in {"user", "assistant"}
                    or not isinstance(turn.get("text", ""), str)
                    for turn in history
                )
            ):
                raise ValueError("Invalid chat history")
        return payload

    def _do_post(self) -> None:
        if self.path in {"/auth/google/start", "/auth/google/complete", "/auth/google/cancel", "/auth/google/unlink"}:
            if self._trusted_request():
                self._google_post(self.path)
            return
        if self.path.split("?", 1)[0] == "/api/pair":
            if self._trusted_request():  # origin checks, but no API token yet
                if hosted():
                    self._json(403, {"ok": False, "message": "Sign in with an account."})
                else:
                    self._pair()
            return
        if self.path.split("?", 1)[0] == "/auth/login":
            if self._trusted_request():  # likewise: signing in comes before the page
                try:
                    self._login()
                except (ValueError, TypeError, UnicodeError):
                    self._json(400, {"ok": False, "message": "Invalid request values."})
            return
        if not self._trusted_request(mutation=True):
            return
        if not self._authorized():
            if ACCOUNTS.exists() or hosted():
                self._json(401, {"ok": False, "signin": True, "message": "Sign in first."})
            else:
                self._json(401, {"ok": False, "message": "Enter the passcode to use J.A.R.V.I.S from this device."})
            return
        if not self._may_use(self.path.split("?", 1)[0]):
            self._json(
                403, {"ok": False, "message": f"That {developer_only()}."}, headers=(("X-Jarvis-Denied", "role"),)
            )
            return
        try:
            if self.path in {"/api/stream", "/api/agent", "/api/command", "/api/explain", "/api/course/review"}:
                request_id = self.headers.get("X-Jarvis-Request", secrets.token_hex(16))
                if not re.fullmatch(r"[A-Za-z0-9-]{1,80}", request_id):
                    raise ValueError("Invalid request ID")
                with operation(request_id):
                    self._dispatch_post()
            else:
                self._dispatch_post()
        except SignedOut as exc:
            # The session ended while this ran; a 401 sends the page back to sign-in.
            self._json(401, {"ok": False, "message": str(exc)})
        except OperationCancelled:
            pass
        except (ValueError, TypeError, UnicodeError):
            self._json(400, {"ok": False, "message": "Invalid request values."})
        except OSError:
            self._json(500, {"ok": False, "message": "Could not access local data. Check disk space and permissions."})

    def _dispatch_post(self) -> None:
        if self.path == "/auth/logout":
            self._logout()
            return
        if self.path == "/auth/password":
            self._change_password()
            return
        if self.path == "/auth/bootstrap":
            self._bootstrap()
            return
        if self.path == "/api/accounts":
            self._manage_account()
            return
        if self.path == "/api/approve":
            self._handle_approve()
            return
        if self.path == "/api/cancel":
            payload = self._read_json()
            request_id = payload.get("request_id", "")
            if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,80}", request_id):
                raise ValueError("Invalid request ID")
            active = cancel(request_id)
            self._json(200, {"ok": True, "active": active, "message": "Stop requested; no further steps will run."})
        elif self.path == "/api/upload":
            self._handle_upload()
        elif self.path == "/api/command":
            self._handle_command()
        elif self.path == "/api/stream":
            self._handle_stream()
        elif self.path == "/api/agent":
            self._handle_agent()
        elif self.path == "/api/explain":
            self._handle_explain()
        elif self.path == "/api/course/review":
            self._handle_course_review()
        elif self.path == "/api/course/sql":
            self._handle_course_sql()
        elif self.path == "/api/schedule":
            self._handle_schedule()
        elif self.path == "/api/diagnose":
            # Developer-only by the route allow-list, like /api/setup. A POST, because it makes
            # a live call to every configured model tier and a web search.
            result = _orchestrator.diagnose()
            # The chat model's answer is fresher than the keep-warm ping's, which the Setup panel
            # the page reloads next would otherwise contradict for up to 200 s.
            fast = next((probe for probe in result.data.get("probes") or [] if probe.get("key") == "fast"), None)
            if fast is not None and fast.get("state") != "slow":
                _LLM_STATUS["reachable"] = fast.get("state") == "ok"
            self._json(200, {"ok": True, "message": result.message, **_json_safe(result.data)})
        elif self.path == "/api/reminders":
            self._handle_reminders()
        elif self.path == "/api/jobs":
            self._handle_jobs()
        elif self.path == "/api/copilot":
            self._handle_copilot()
        elif self.path == "/api/pipeline":
            self._handle_pipeline()
        elif self.path == "/api/map":
            self._handle_map()
        elif self.path == "/api/picture":
            self._handle_picture()
        elif self.path == "/api/window":
            self._handle_window()
        elif self.path == "/api/notes":
            self._handle_notes()
        elif self.path == "/api/trip":
            self._handle_trip()
        elif self.path == "/api/recordings":
            self._handle_recording()
        elif self.path == "/api/recordings/transcribe":
            self._transcribe_recording()
        elif self.path == "/api/transcribe":
            self._handle_transcribe()
        elif self.path == "/api/tts":
            self._handle_tts()
        elif self.path == "/api/wake":
            self._handle_wake()
        elif self.path == "/api/voice-timing":
            self._handle_voice_timing()
        else:
            self._send(404, b"not found", "text/plain")

    def _command_with_attachments(self, payload: dict) -> tuple[str, list]:
        command = _compose_command(
            str(payload.get("command", "")), payload.get("attachments") or [], personal=self._personal()
        )
        history = payload.get("history") or []
        return command, history if isinstance(history, list) else []

    def _handle_stream(self) -> None:
        try:
            payload = self._read_json()
            command, history = self._command_with_attachments(payload)
            voice = bool(payload.get("voice"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self._cache("private, no-cache")  # the stream is this user's conversation
        self.end_headers()

        def emit(obj: dict) -> None:
            check_cancelled()
            try:
                self.wfile.write(("data: " + json.dumps(obj, default=str) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                raise OperationCancelled("Client disconnected") from exc

        # In voice mode, split the streamed reply into sentences and push each as a
        # `tts` event the moment it completes, so the browser starts speaking the
        # first sentence instead of waiting for the whole reply (low time-to-audio).
        chunker = SpeechChunker() if voice else None
        streamed_tokens = False
        # Said aloud: about SPOKEN_WORDS, then "The rest is on screen." once (spoken.py).
        budget = SpokenBudget()

        def say(text: str) -> None:
            kept = budget.take(text)
            if kept:
                emit({"type": "tts", "text": kept})

        def on_token(token: str) -> None:
            nonlocal streamed_tokens
            if token:
                streamed_tokens = True
            emit({"type": "token", "text": token})
            if chunker is not None:
                for sentence in chunker.feed(token):
                    say(clean_for_speech(sentence))

        def reset_tokens():
            nonlocal streamed_tokens, budget
            streamed_tokens = False
            budget = SpokenBudget()
            if chunker is not None:
                chunker.flush()
            emit({"type": "reset"})

        on_token.reset = reset_tokens
        # The model's reasoning, shown in the page's Thinking block and never spoken.
        on_token.thoughts = lambda text: emit({"type": "reasoning", "text": text})

        # A risky action asks the user mid-turn: push the request down this stream so the
        # page can show it while the worker thread waits on the answer.
        def on_approval(request: dict) -> None:
            emit({"type": "approval", "request": request})

        _APPROVALS.add_listener(on_approval)
        agent_id = _orchestrator.control_room.start(command)
        try:
            # A slow tool names what it is doing, so the page is not a silent spinner for 20-40 s.
            with (
                spoken_turn(voice),
                progress_listener(lambda status: emit({"type": "status", "text": status})),
                step_listener(lambda step: emit({"type": "route", "step": step})),
            ):
                result = asyncio.run(_orchestrator.handle(command, history=history, on_token=on_token))
            if chunker is not None:
                say(clean_for_speech(chunker.flush() or ""))
                if not streamed_tokens:
                    spoken = clean_for_speech(result.message)
                    if spoken:
                        # A short tool result stays one utterance. A long one is said sentence by
                        # sentence until the spoken budget runs out; the screen has all of it.
                        if len(spoken) <= 240:
                            say(spoken)
                        else:
                            final_chunker = SpeechChunker(max_chars=240)
                            pieces = [*final_chunker.feed(spoken), final_chunker.flush() or ""]
                            if result.ok:
                                for sentence in pieces:
                                    say(sentence)
                            else:
                                # A failure says why at its end, after any progress: say that part.
                                for sentence in budget.take_last(pieces):
                                    emit({"type": "tts", "text": sentence})
                closing = budget.closing()
                if closing:
                    emit({"type": "tts", "text": closing})
            _orchestrator.control_room.finish(agent_id, result.message, ok=result.ok)
            emit({"type": "done", "ok": result.ok, "message": result.message, "data": _json_safe(result.data)})
        except SignedOut as exc:
            _orchestrator.control_room.finish(agent_id, "Stopped: the session ended", ok=False)
            emit({"type": "done", "ok": False, "message": str(exc), "data": {}})
        except OperationCancelled:
            _orchestrator.control_room.finish(agent_id, "Stopped by user", ok=False)
        except ApprovalDenied as exc:
            _orchestrator.control_room.finish(agent_id, str(exc), ok=False)
            emit({"type": "done", "ok": False, "message": f"Not approved — {exc}", "data": {}})
        except Exception as exc:  # pragma: no cover - defensive for the preview server.
            _orchestrator.control_room.finish(agent_id, str(exc), ok=False)
            emit({"type": "done", "ok": False, "message": f"Error: {exc}", "data": {}})
        finally:
            _APPROVALS.remove_listener(on_approval)

    @staticmethod
    @contextlib.contextmanager
    def _approval_bridge(emit: Callable[[dict], None]):
        """Push approval requests down an open SSE stream for as long as it lasts.

        Every streaming handler needs this, not just chat: without it the broker sees no
        listener and denies immediately, which meant `agent run` could not perform a
        single risky step even though the user was sitting there watching it.
        """

        def on_approval(request: dict) -> None:
            emit({"type": "approval", "request": request})

        _APPROVALS.add_listener(on_approval)
        try:
            yield
        finally:
            _APPROVALS.remove_listener(on_approval)

    def _handle_agent(self) -> None:
        """Run the autonomous agent, streaming each plan/act/observe step over SSE."""
        try:
            payload = self._read_json()
            goal = str(payload.get("goal", "")).strip()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        if not goal:
            self._json(400, {"ok": False, "message": "no goal"})
            return
        # A team run (`/team` on the page): run_agent applies the same limits, kill switch and
        # one-run-at-a-time rule to it as to a single agent.
        team = payload.get("team") is True

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self._cache("private, no-cache")  # the stream is this user's conversation
        self.end_headers()

        def emit(obj: dict) -> None:
            check_cancelled()
            try:
                self.wfile.write(("data: " + json.dumps(obj, default=str) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                raise OperationCancelled("Client disconnected") from exc

        emit({"type": "start", "goal": goal, "team": team})
        history = payload.get("history") or []  # validated by _read_json
        try:
            with self._approval_bridge(emit):
                result = asyncio.run(
                    _orchestrator.run_agent(
                        goal,
                        on_step=lambda step: emit({"type": "step", "step": step.__dict__}),
                        history=history,
                        team=team,
                    )
                )
            emit({"type": "done", "ok": result.ok, "message": result.message, "data": _json_safe(result.data)})
        except SignedOut as exc:
            emit({"type": "done", "ok": False, "message": str(exc), "data": {}})
        except OperationCancelled:
            return
        except ApprovalDenied as exc:
            emit({"type": "done", "ok": False, "message": f"Not approved — {exc}", "data": {}})
        except Exception as exc:
            record_failure("api/agent", exc, goal=goal[:120])
            emit({"type": "done", "ok": False, "message": f"Error: {exc}", "data": {}})

    def _handle_explain(self) -> None:
        """The code playground's Explain: the chat model walks through the code, streamed over SSE.
        Nothing here runs the code; it runs in the page's sandboxed frame."""
        try:
            payload = self._read_json()
            code, error = payload.get("code", ""), payload.get("error", "")
            language, stuck = payload.get("language", "javascript"), payload.get("stuck", "")
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        if not all(isinstance(value, str) for value in (code, error, language, stuck)):
            self._json(400, {"ok": False, "message": "bad request"})
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self._cache("private, no-cache")
        self.end_headers()

        def emit(obj: dict) -> None:
            check_cancelled()
            try:
                self.wfile.write(("data: " + json.dumps(obj, default=str) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                raise OperationCancelled("Client disconnected") from exc

        def on_token(token: str) -> None:
            emit({"type": "token", "text": token})

        on_token.reset = lambda: emit({"type": "reset"})
        on_token.thoughts = lambda text: emit({"type": "reasoning", "text": text})
        try:
            result = _orchestrator.explain_code(code, error, on_token=on_token, language=language, stuck=stuck)
            emit({"type": "done", "ok": result.ok, "message": result.message, "data": _json_safe(result.data)})
        except SignedOut as exc:
            emit({"type": "done", "ok": False, "message": str(exc), "data": {}})
        except OperationCancelled:
            return
        except Exception as exc:
            record_failure("api/explain", exc)
            emit({"type": "done", "ok": False, "message": f"Error: {exc}", "data": {}})

    def _handle_course_sql(self) -> None:
        """Run a learner's practice SQL on a fresh in-memory course database (course_visuals.run_learner_sql)."""
        payload = self._read_json()
        code = payload.get("code", "")
        if not isinstance(code, str):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        self._json(200, run_learner_sql(code))

    def _handle_course_review(self) -> None:
        """J.A.R.V.I.S reading a learner's attempt at a course challenge, streamed like Explain."""
        payload = self._read_json()
        lesson, code, final = payload.get("lesson", ""), payload.get("code", ""), payload.get("final", False)
        if not isinstance(lesson, str) or not isinstance(code, str) or not isinstance(final, bool):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self._cache("private, no-cache")
        self.end_headers()

        def emit(obj: dict) -> None:
            check_cancelled()
            try:
                self.wfile.write(("data: " + json.dumps(obj, default=str) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                raise OperationCancelled("Client disconnected") from exc

        def on_token(token: str) -> None:
            emit({"type": "token", "text": token})

        on_token.reset = lambda: emit({"type": "reset"})
        try:
            result = _orchestrator.review_course_code(lesson, code, final=final, on_token=on_token)
            emit({"type": "done", "ok": result.ok, "message": result.message, "data": _json_safe(result.data)})
        except SignedOut as exc:
            emit({"type": "done", "ok": False, "message": str(exc), "data": {}})
        except OperationCancelled:
            return
        except Exception as exc:
            record_failure("api/course/review", exc)
            emit({"type": "done", "ok": False, "message": f"Error: {exc}", "data": {}})

    def _handle_upload(self) -> None:
        try:
            payload = self._read_json()
            name = Path(str(payload.get("name", "upload.bin"))).name or "upload.bin"
            data = str(payload.get("data", ""))
            if data.startswith("data:") and "," in data:
                data = data.split(",", 1)[1]
            raw = base64.b64decode(data, validate=True)
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "could not read upload"})
            return
        if len(raw) > MAX_UPLOAD_BYTES:
            self._json(413, {"ok": False, "message": "file too large (max 35MB)"})
            return
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:180] or "upload.bin"
        principal = self._principal()
        if principal is not None and principal.role != "dev":
            from laptop_agent.tools.transcribe import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS

            if Path(name).suffix.lower() not in IMAGE_EXTENSIONS | VIDEO_EXTENSIONS:
                self._json(
                    403,
                    {
                        "ok": False,
                        "message": f"Only a picture or a video can be attached; anything else {developer_only()}.",
                    },
                    headers=(("X-Jarvis-Denied", "role"),),
                )
                return
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        dest = Path(tempfile.mkdtemp(prefix="upload_", dir=UPLOAD_DIR)) / name
        if principal is not None:
            (dest.parent / UPLOAD_OWNER).write_text(principal.account_id, encoding="utf-8")
        dest.write_bytes(raw)
        self._json(200, {"ok": True, "path": str(dest), "name": name, "size": len(raw)})

    def _handle_recording(self) -> None:
        from laptop_agent.recordings import MAX_WAV_BYTES, save_recording

        payload = self._read_json()
        encoded = payload.get("audio", "")
        if encoded.startswith("data:audio/wav;base64,"):
            encoded = encoded.split(",", 1)[1]
        if len(encoded) > ((min(MAX_WAV_BYTES, MAX_UPLOAD_BYTES) + 2) // 3) * 4:
            self._json(413, {"ok": False, "message": "Recording exceeds the upload limit."})
            return
        try:
            raw = base64.b64decode(encoded, validate=True)
            if len(raw) > MAX_UPLOAD_BYTES:
                raise ValueError("Recording exceeds the upload limit.")
            recording = save_recording(_CONFIG.data_dir, raw)
        except ValueError as exc:
            self._json(400, {"ok": False, "message": str(exc)})
            return
        self._json(200, {"ok": True, "recording": recording})

    def _transcribe_recording(self) -> None:
        payload = self._read_json()
        target = _safe_artifact(payload.get("name", ""), "recordings", {".wav": "audio/wav"})
        if target is None:
            self._json(404, {"ok": False, "message": "Recording not found."})
            return
        result = _orchestrator.context.transcribe.transcribe_media(str(target))
        text = str(result.data.get("text", "")).strip() if result.ok else ""
        self._json(200, {"ok": result.ok and bool(text), "text": text, "message": result.message})

    def _serve_recording(self) -> None:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        target = _safe_artifact(query.get("name", [""])[0], "recordings", {".wav": "audio/wav"})
        if target is None:
            self._send(404, b"Recording not found.", "text/plain")
            return
        raw = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(raw)))
        if query.get("download") == ["1"]:
            self.send_header("Content-Disposition", f'attachment; filename="{target.name}"')
        self._cache("private, no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _handle_transcribe(self) -> None:
        """Speech-to-text for the native app's voice loop: accept a recorded audio
        clip and return the transcript via the local TranscribeTool. This replaces
        the browser Web Speech API so voice works in a non-browser (webview) window."""
        try:
            payload = self._read_json()
            data = str(payload.get("audio", ""))
            if data.startswith("data:") and "," in data:
                data = data.split(",", 1)[1]
            raw = base64.b64decode(data, validate=True)
            suffix = str(payload.get("ext", "webm")).lstrip(".").lower()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "could not read audio"})
            return
        if not raw:
            self._json(400, {"ok": False, "message": "empty audio"})
            return
        if len(raw) > MAX_UPLOAD_BYTES:
            self._json(413, {"ok": False, "message": "audio too large"})
            return
        if suffix not in {"webm", "ogg", "wav", "m4a", "mp4", "mp3"}:
            suffix = "webm"
        # Believe the bytes, not the label. The extension decides the engine - Riva takes
        # PCM WAV only, so `auto` skips it for anything else - and it arrives as a client
        # field with a silent default. A WAV posted without `ext` was written as .webm and
        # quietly transcribed by the slower local engine: measured, the same clip gave
        # "Kernoal" through Riva and "Cornule" through Whisper, with no sign anything had
        # been downgraded.
        if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
            suffix = "wav"
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(prefix="voice_", suffix="." + suffix, dir=UPLOAD_DIR, delete=False) as handle:
            clip = Path(handle.name)
            handle.write(raw)
        try:
            result = _orchestrator.context.transcribe.transcribe_media(str(clip))
        finally:
            clip.unlink(missing_ok=True)
        text = str(result.data.get("text", "")).strip() if result.ok else ""
        # `ok` is false both when the engine failed and when it heard nothing, and the page
        # must tell those apart: a broken engine is worth a notice, silence is not.
        self._json(
            200, {"ok": result.ok and bool(text), "text": text, "message": result.message, "failed": not result.ok}
        )

    def _handle_wake(self) -> None:
        """Whether a clip of speech opens with "Hey Jarvis", decided locally (wake.py)."""
        try:
            data = str(self._read_json().get("audio", ""))
            if data.startswith("data:") and "," in data:
                data = data.split(",", 1)[1]
            raw = base64.b64decode(data, validate=True)
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "could not read audio"})
            return
        self._json(200, {"ok": True, **_WAKE.check(raw)})

    def _handle_voice_timing(self) -> None:
        """The page's marks for one voice turn, into the timings log (tracing.TraceStore.log_voice)."""
        try:
            marks = self._read_json().get("marks")
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        try:
            stored = _orchestrator.traces.log_voice(marks)
        except OSError as exc:
            record_failure("webui/voice-timing", exc)
            stored = False
        self._json(200, {"ok": stored})

    def _handle_tts(self) -> None:
        """Text-to-speech for the native app's voice loop: render a sentence to WAV
        audio server-side (hosted Magpie, or the offline engine) so the page can play it without the
        browser's speechSynthesis, which is unavailable in a webview window."""
        try:
            payload = self._read_json()
            text = str(payload.get("text", ""))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        wav = _render_tts(text)
        if not wav:
            self._json(
                503,
                {
                    "ok": False,
                    "message": "Text-to-speech needs pyttsx3, or nvidia-riva-client "
                    "with an NVIDIA API key for the hosted voice.",
                },
            )
            return
        self._send(200, wav, "audio/wav")

    def _handle_copilot(self) -> None:
        """Tailor a resume to a job description (ATS score + grounded bullets / cover
        letter / interview pack). Ported Job-CoPilot logic on this app's LLM provider."""
        try:
            payload = self._read_json()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        result = _orchestrator.tailor_application(
            str(payload.get("resume_text", "")),
            str(payload.get("job_text", "")),
            company=str(payload.get("company", "")),
            role=str(payload.get("role", "")),
        )
        self._json(200, {"ok": result.ok, "message": result.message, **_json_safe(result.data or {})})

    def _serve_document(self) -> None:
        """Hand back a written document as a download."""
        from urllib.parse import parse_qs, urlparse

        name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
        target = _document_path(name)
        if target is None:
            self._send(404, b"no such document", "text/plain")
            return
        data = target.read_bytes()
        view = parse_qs(urlparse(self.path).query).get("view", [""])[0] == "1" and target.suffix.lower() == ".pdf"
        self.send_response(200)
        self._frameable = view
        self.send_header("Content-Type", DOCUMENT_TYPES[target.suffix.lower()])
        self.send_header("Content-Disposition", f'{"inline" if view else "attachment"}; filename="{target.name}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _serve_document_preview(self) -> None:
        """The text of a generated Word or PowerPoint file, for Quick look before downloading."""
        from urllib.parse import parse_qs, urlparse

        target = _document_path(parse_qs(urlparse(self.path).query).get("name", [""])[0])
        if target is None:
            self._json(404, {"ok": False, "message": "no such document"})
            return
        self._json(200, {"ok": True, "name": target.name, **document_preview(target)})

    def _serve_image(self) -> None:
        """Serve a generated picture so the chat can embed it (CSP allows img-src 'self')."""
        from urllib.parse import parse_qs, urlparse

        name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
        target = _image_path(name)
        if target is None:
            self._send(404, b"no such image", "text/plain")
            return
        kind = IMAGE_TYPES[target.suffix.lower()]
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self._cache("private, max-age=86400")
        self.end_headers()
        self.wfile.write(data)

    def _serve_resume_pdf(self) -> None:
        """Stream a job's tailored resume PDF as a download."""
        from urllib.parse import parse_qs, urlparse

        qs = parse_qs(urlparse(self.path).query)
        try:
            job_id = int((qs.get("id", ["0"])[0]).lstrip("#") or 0)
        except ValueError:
            self._send(400, b"bad id", "text/plain")
            return
        job = _orchestrator.context.jobs.get(job_id)
        pdf = (job or {}).get("tailored_pdf")
        if not pdf or not Path(pdf).exists():
            self._send(404, b"No PDF yet for this job. Tailor it first.", "text/plain")
            return
        data = Path(pdf).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Disposition", f'attachment; filename="resume_{job_id}.pdf"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle_pipeline(self) -> None:
        """Drive the live pipeline page: pull Jobright leads, set the base resume (pasted or
        from a file), tailor a job on demand, or change a job's stage. Each action returns the
        refreshed pipeline snapshot so the board re-renders from one round-trip."""
        try:
            payload = self._read_json()
            action = str(payload.get("action", "")).strip().lower()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        ok, message = True, ""
        try:
            if action == "pull":
                result = asyncio.run(_orchestrator.handle("jobright pull"))
                ok, message = result.ok, result.message
            elif action == "tailor":
                job_id = int(str(payload.get("id", "0")).lstrip("#") or 0)
                result = _orchestrator.tailor_job(job_id)
                if result.ok:
                    pdf = asyncio.run(_orchestrator.render_job_pdf(job_id))
                    ok = True
                    message = (
                        "Tailored and exported to PDF." if pdf.ok else f"Tailored (PDF export failed: {pdf.message})"
                    )
                else:
                    ok, message = False, result.message
            elif action == "profile":
                profile = payload.get("profile")
                if not isinstance(profile, dict) or any(not isinstance(v, str) for v in profile.values()):
                    raise ValueError("Profile fields must be text")
                allowed = {"contact_links", "cert_links", "github_user"}
                _orchestrator.context.jobs.set_resume_profile(
                    {k: v.strip()[:2000] for k, v in profile.items() if k in allowed}
                )
                message = "Resume profile saved. Re-tailor existing resumes to apply it."
            elif action == "resume":
                result = _orchestrator.set_resume_text(str(payload.get("text", "")), source="pasted")
                ok, message = result.ok, result.message
            elif action == "resume_file":
                result = _orchestrator.set_resume_from_file(str(payload.get("path", "")))
                ok, message = result.ok, result.message
            elif action == "clear_leads":
                removed = _orchestrator.context.jobs.clear_leads()
                ok, message = True, f"Cleared {removed} lead(s)."
            elif action == "stage":
                updated = _orchestrator.context.jobs.update(
                    int(str(payload.get("id", "0")).lstrip("#") or 0), stage=str(payload.get("stage", ""))
                )
                ok = updated is not None
                message = "Updated." if ok else "No such job."
            elif action == "remove":
                ok = _orchestrator.context.jobs.remove(int(str(payload.get("id", "0")).lstrip("#") or 0))
                message = "Removed." if ok else "No such job."
            else:
                self._json(400, {"ok": False, "message": "Unknown action."})
                return
        except ApprovalDenied as exc:
            ok, message = False, f"Not approved — {exc}"
        except (ValueError, TypeError) as exc:
            ok, message = False, str(exc)
        snap = _pipeline_snapshot()
        snap["ok"], snap["message"] = ok, message
        self._json(200, snap)

    def _handle_jobs(self) -> None:
        """Add / update-stage / edit / remove a tracked job application, then return the
        refreshed pipeline + stats so the dashboard re-renders from one round-trip.
        Local JSON only (not approval gated), like reminders/tasks."""
        try:
            payload = self._read_json()
            action = str(payload.get("action", "")).strip().lower()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        jobs = _orchestrator.context.jobs
        ok, message = True, ""
        try:
            if action == "add":
                job = jobs.add(
                    str(payload.get("company", "")),
                    role=str(payload.get("role", "")),
                    stage=str(payload.get("stage", "applied")),
                    recruiter=str(payload.get("recruiter", "")),
                    next_date=str(payload.get("next_date", "")),
                    notes=str(payload.get("notes", "")),
                )
                message = f"Added {job['company']}."
            elif action == "update":
                job_id = int(str(payload.get("id", "0")).lstrip("#") or 0)
                fields = {
                    k: payload[k]
                    for k in ("company", "role", "stage", "recruiter", "next_date", "notes")
                    if k in payload
                }
                ok = jobs.update(job_id, **fields) is not None
                message = "Updated." if ok else f"No job #{job_id}."
            elif action == "remove":
                job_id = int(str(payload.get("id", "0")).lstrip("#") or 0)
                ok = jobs.remove(job_id)
                message = "Removed." if ok else f"No job #{job_id}."
            else:
                self._json(400, {"ok": False, "message": "Unknown action."})
                return
        except (ValueError, TypeError) as exc:
            ok, message = False, str(exc)
        snap = _jobs_snapshot()
        self._json(200, {"ok": ok, "message": message, "jobs": snap["jobs"], "stats": snap["stats"]})

    def _handle_reminders(self) -> None:
        """Done / snooze / cancel from a delivered reminder's card, then the fresh snapshot.

        Routed through the same commands a spoken "snooze" or "cancel that reminder" uses,
        so the card and the voice cannot disagree about what those words do.
        """
        payload = self._read_json()
        action = str(payload.get("action", "")).strip().lower()
        reminder_id = payload.get("id")
        if (
            action not in {"done", "snooze", "delete"}
            or not isinstance(reminder_id, int)
            or isinstance(reminder_id, bool)
        ):
            self._json(400, {"ok": False, "message": "Use action done|snooze|delete with a reminder id."})
            return
        command = f"reminder {action} {reminder_id}"
        if action == "snooze":
            minutes = payload.get("minutes", 10)
            minutes = minutes if isinstance(minutes, int) and not isinstance(minutes, bool) else 10
            command += f" {max(1, min(minutes, 1440))}m"
        result = asyncio.run(_orchestrator.handle(command))
        snapshot = _reminders_snapshot()
        if not snapshot["ok"]:
            self._json(503, snapshot)
            return
        self._json(200, {**snapshot, "ok": result.ok, "message": result.message})

    def _handle_schedule(self) -> None:
        """Add / remove / toggle a scheduled job, then return the refreshed list.

        Mutations route through the same orchestrator commands the CLI uses, so the
        parsing/validation and approval semantics stay identical; the response always
        carries the current job list so the panel re-renders from one round-trip.
        """
        try:
            payload = self._read_json()
            action = str(payload.get("action", "")).strip().lower()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return

        message = ""
        ok = True
        if action == "add":
            kind = "agent" if str(payload.get("kind", "command")).strip().lower() == "agent" else "command"
            when = str(payload.get("when", "")).strip()
            spec = str(payload.get("spec", "")).strip()
            if not when or not spec:
                self._json(400, {"ok": False, "message": "Provide both a schedule and a command/goal.", "jobs": []})
                return
            prefix = "schedule agent " if kind == "agent" else "schedule "
            result = asyncio.run(_orchestrator.handle(f"{prefix}{when} :: {spec}"))
            ok, message = result.ok, result.message
        elif action == "remove":
            try:
                job_id = int(str(payload.get("id", "")).lstrip("#"))
            except ValueError:
                self._json(400, {"ok": False, "message": "Invalid job id.", "jobs": []})
                return
            result = asyncio.run(_orchestrator.handle(f"schedule remove {job_id}"))
            ok, message = result.ok, result.message
        elif action in {"enable", "disable"}:
            try:
                job_id = int(str(payload.get("id", "")).lstrip("#"))
            except ValueError:
                self._json(400, {"ok": False, "message": "Invalid job id.", "jobs": []})
                return
            changed = _orchestrator.context.scheduler.set_enabled(job_id, action == "enable")
            ok = changed
            message = f"Job #{job_id} {action}d." if changed else f"No scheduled job #{job_id}."
        else:
            self._json(400, {"ok": False, "message": "Unknown action.", "jobs": []})
            return

        snapshot = _schedule_snapshot()
        self._json(200, {"ok": ok, "message": message, "jobs": snapshot["jobs"]})

    def _handle_map(self) -> None:
        """Resolve a place or 'A to B' route to map coordinates for the Map panel.

        Routes through the same 'map …' orchestrator command the CLI uses, so the
        geocoding/approval semantics stay identical; the structured data (OSM embed
        URL, bbox, points, directions link) is folded into the JSON response.
        """
        try:
            payload = self._read_json()
            query = str(payload.get("query", "")).strip()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        if not query:
            self._json(200, {"ok": False, "message": "Enter a place, or 'origin to destination'."})
            return
        try:
            result = asyncio.run(_orchestrator.handle(f"map {query}"))
        except ApprovalDenied:
            self._json(200, {"ok": False, "message": "Map lookup was blocked."})
            return
        self._json(200, {"ok": result.ok, "message": result.message, **_json_safe(result.data or {})})

    def _handle_picture(self) -> None:
        """Find a photo for a reply's ```picture block; the page then shows it from /api/image."""
        try:
            query = str(self._read_json().get("query", "")).strip()
        except (ValueError, UnicodeDecodeError, AttributeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        try:
            result = _picture_tool().find(query)
        except ApprovalDenied:
            self._json(200, {"ok": False, "message": "Picture lookup was blocked."})
            return
        self._json(200, {"ok": result.ok, "message": result.message, **_json_safe(result.data or {})})

    def _handle_trip(self) -> None:
        """Multi-stop trip planner for the Trip panel: chains driving legs through the
        given stops (routed via the `trip …` orchestrator command) and returns the
        per-leg breakdown, totals, route geometry, bbox, and a directions link."""
        try:
            payload = self._read_json()
            raw_stops = payload.get("stops") or []
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        stops = [str(s).strip() for s in raw_stops if str(s).strip()]
        if len(stops) < 2:
            self._json(200, {"ok": False, "message": "Add at least two stops."})
            return
        try:
            result = asyncio.run(_orchestrator.handle("trip " + " | ".join(stops)))
        except ApprovalDenied:
            self._json(200, {"ok": False, "message": "Trip lookup was blocked."})
            return
        self._json(200, {"ok": result.ok, "message": result.message, **_json_safe(result.data or {})})

    def _handle_notes(self) -> None:
        """Vault browser backend: read a note (with backlinks/outlinks) or search.
        Reads local Markdown only — not approval gated, like the rest of the vault."""
        try:
            payload = self._read_json()
            action = str(payload.get("action", "read")).strip().lower()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        vault = _orchestrator.context.obsidian
        if action == "search":
            result = vault.search(str(payload.get("query", "")))
        else:
            result = vault.note_detail(str(payload.get("name", "")))
        self._json(200, {"ok": result.ok, "message": result.message, **_json_safe(result.data or {})})

    def _handle_window(self) -> None:
        """Adaptive-HUD window effects for the desktop app: translucency (opacity)
        and an always-on-top pin. A no-op (native=False) in a normal browser so we
        never make the user's whole browser see-through."""
        try:
            payload = self._read_json()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        if not _DESKTOP_MODE:
            self._json(200, {"ok": True, "native": False, "applied": {"opacity": None, "on_top": None}})
            return
        opacity = payload.get("opacity")
        on_top = payload.get("on_top")
        applied = apply_window_effects(
            opacity=float(opacity) if isinstance(opacity, (int, float)) else None,
            on_top=bool(on_top) if on_top is not None else None,
        )
        self._json(200, {"ok": True, "native": True, "applied": applied})

    def _handle_approve(self) -> None:
        """Answer one pending approval. The id must match exactly, and an id is single-use,
        so approving a download can never authorise the shell command behind it."""
        try:
            payload = self._read_json()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return
        request_id = payload.get("id", "")
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request_id):
            self._json(400, {"ok": False, "message": "Invalid approval id."})
            return
        approved = payload.get("approved") is True
        if _APPROVALS.resolve(request_id, approved):
            self._json(200, {"ok": True, "approved": approved})
        else:
            # Already answered, timed out, or never existed — all the same to the caller.
            self._json(409, {"ok": False, "message": "That approval is no longer pending."})

    def _handle_command(self) -> None:
        try:
            payload = self._read_json()
            command = _compose_command(
                str(payload.get("command", "")), payload.get("attachments") or [], personal=self._personal()
            )
            history = payload.get("history") or []
            if not isinstance(history, list):
                history = []
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "message": "bad request"})
            return

        # Light up the matching specialist in the control room while this runs,
        # so the agents panel reflects single commands, not just multi subtasks.
        agent_id = _orchestrator.control_room.start(command)
        try:
            result = asyncio.run(_orchestrator.handle(command, history=history))
            _orchestrator.control_room.finish(agent_id, result.message, ok=result.ok)
            body = {"ok": result.ok, "message": result.message, "data": _json_safe(result.data)}
        except OperationCancelled as exc:
            # Stop, or the session ending: the caller answers, but the specialist must not
            # be left showing as working.
            _orchestrator.control_room.finish(
                agent_id, "Stopped: the session ended" if isinstance(exc, SignedOut) else "Stopped by user", ok=False
            )
            raise
        except ApprovalDenied as exc:
            _orchestrator.control_room.finish(agent_id, str(exc), ok=False)
            body = {"ok": False, "message": f"Not approved — {exc}", "data": {}}
        except Exception as exc:  # pragma: no cover - defensive for the preview server.
            _orchestrator.control_room.finish(agent_id, str(exc), ok=False)
            body = {"ok": False, "message": f"Error: {exc}", "data": {}}
        self._json(200, body)


def main() -> None:
    _refuse_if_running()
    server = _Server((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}"
    _warmup()
    _warm_wake()
    _keep_warm()
    _schedule_ticker()
    telegram_bridge.start(_orchestrator)
    print(f"J.A.R.V.I.S chat running at {url}")
    if hosted():
        print(
            "Hosted: every account acts as personal; sign-in is the only way in, over "
            + ", ".join(sorted(_allowed_hosts()))
        )
        if not os.environ.get("LAPTOP_AGENT_CLIENT_IP_HEADER", "").strip():
            print(
                "LAPTOP_AGENT_CLIENT_IP_HEADER is not set, so the sign-in limit counts the proxy as one client: "
                "name the header your proxy sets to the real client address."
            )
        if not ACCOUNTS.exists():
            print(
                "No account exists, so nothing is served yet. Create the owner on this server: "
                "python -m laptop_agent.accounts create <name> --role dev"
            )
    if _ui_dev():
        print("LAPTOP_AGENT_UI_DEV: the page is read again on every load.")
    elif os.environ.get("LAPTOP_AGENT_UI_DEV", "").strip():
        print("LAPTOP_AGENT_UI_DEV is ignored: it needs the value 1 and a server only this laptop can reach.")
    print("Guarded mode: high-risk actions ask for approval; read/search/research run freely. Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


def _find_chromium() -> str | None:
    for name in ("msedge", "chrome", "chromium", "chromium-browser", "brave"):
        found = shutil.which(name)
        if found:
            return found
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    return next((path for path in candidates if os.path.exists(path)), None)


def _launch_app_window(url: str) -> subprocess.Popen | None:
    exe = _find_chromium()
    if not exe:
        return None
    profile = Path(tempfile.gettempdir()) / "laptop_agent_deck_profile"
    args = [
        exe,
        f"--app={url}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-size=1280,860",
    ]
    return subprocess.Popen(args)


def _push_to_talk(window) -> None:
    """Ctrl+Alt+J from any app: bring the window forward and start (or stop) listening."""
    window.restore()
    window.show()
    window.evaluate_js("window.jarvisHotkey&&window.jarvisHotkey()")


def _launch_webview(url: str) -> bool:
    try:
        import webview  # type: ignore
    except ImportError:
        return False
    # ?app=1 tells the page it is in a non-browser window, so voice uses the
    # server-side speech path (record -> /api/transcribe, play /api/tts) instead of
    # the Web Speech API, which is unavailable inside a webview.
    sep = "&" if "?" in url else "?"
    window = webview.create_window(
        "J.A.R.V.I.S", f"{url}{sep}app=1", width=1280, height=860, background_color="#08090d"
    )
    GlobalHotkey(lambda: _push_to_talk(window)).start()
    profile = _CONFIG.data_dir / "webview"
    profile.mkdir(parents=True, exist_ok=True)
    webview.start(private_mode=False, storage_path=str(profile))
    return True


def run_desktop() -> None:
    """Serve the chat and open it in a dedicated desktop window (no browser chrome)."""
    _refuse_if_running()
    global _DESKTOP_MODE
    _DESKTOP_MODE = True  # enable real HUD window effects (opacity / always-on-top)
    server = _Server((HOST, PORT), Handler)
    port = server.server_address[1]
    url = f"http://{HOST}:{port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _warmup()
    _warm_wake()
    _keep_warm()
    _schedule_ticker()
    telegram_bridge.start(_orchestrator)
    # Warm the speech model in the background so the first voice turn isn't slow
    # (no-op if no STT engine is installed).
    from laptop_agent.tools.transcribe import warm_stt

    threading.Thread(target=warm_stt, daemon=True).start()
    print(f"J.A.R.V.I.S chat serving at {url}")

    # Prefer a true native window (pywebview): no Edge, its own taskbar entry. Voice
    # works because speech is handled server-side (Whisper STT + offline TTS), not via
    # the browser's Web Speech API. This is the real "downloadable app" experience.
    if _launch_webview(url):
        print("Opened as a native app window.")
        server.shutdown()
        return

    # Fallback when pywebview isn't installed: a frameless Chrome/Edge --app window.
    # It looks like an app and keeps the (browser) Web Speech API for voice.
    process = _launch_app_window(f"{url}/?desktop_hotkey={_HOTKEY_CHANNEL}")
    if process is not None:
        print("pywebview not installed — opened a frameless Chrome/Edge app window instead.")
        hotkey = GlobalHotkey(_signal_hotkey)
        hotkey.start()
        try:
            process.wait()  # quit the app when the window is closed
        except KeyboardInterrupt:
            pass
        finally:
            if process.poll() is None:
                process.terminate()
            hotkey.stop()
            server.shutdown()
        return

    print("No app window backend found; opening in the default browser instead.")
    webbrowser.open(url)
    print("Running. Press Ctrl+C here to stop.")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


if __name__ == "__main__":
    import sys

    # `python -m laptop_agent.webui --desktop` opens a frameless desktop app window
    # (same as the `laptop-agent-deck` command); without it, serves a browser tab.
    if any(flag in sys.argv[1:] for flag in ("--desktop", "-d", "--app")):
        run_desktop()
    else:
        main()
