"""A photo of a real thing from Wikimedia Commons, kept locally so a reply can show it.

The page's CSP allows images from itself only, so the server fetches the picture and serves it
from the images folder like a generated one. Only Wikimedia is ever contacted: the Commons API
at a fixed address, and its two media hosts for the file the API names. Any other URL in an API
reply is refused, so no query can steer the server to another address. A query already fetched
is answered from disk without the network.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from laptop_agent.failures import record_failure
from laptop_agent.safety import ApprovalGate, ApprovalRequest, RiskLevel
from laptop_agent.tools.base import ToolResult

API = "https://commons.wikimedia.org/w/api.php"
# Thumbnails are served from thumb.wikimedia.org (measured 2026-12-06), originals from upload.
MEDIA_HOSTS = frozenset({"thumb.wikimedia.org", "upload.wikimedia.org"})
PAGE_HOST = "commons.wikimedia.org"
MAX_BYTES = 4_000_000
WIDTH = 800
# Wikimedia asks automated clients to name themselves; no personal contact goes out.
USER_AGENT = "laptop-agent/1.0 (personal assistant; Wikimedia Commons pictures)"
_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
_MAGIC = {".jpg": (b"\xff\xd8\xff",), ".png": (b"\x89PNG\r\n\x1a\n",), ".webp": (b"RIFF",)}

HttpJson = Callable[[str], dict]
# Returns the response's content type and at most MAX_BYTES + 1 bytes of its body.
HttpBytes = Callable[[str], tuple[str, bytes]]


def _urllib_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


def _urllib_bytes(url: str) -> tuple[str, bytes]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=20) as response:
        return str(response.headers.get("Content-Type", "")), response.read(MAX_BYTES + 1)


def _plain(value: object, limit: int) -> str:
    """Commons metadata is HTML ("<a href=...>Name</a>"): keep the words only."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _https_on(url: str, hosts: frozenset[str]) -> bool:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and parts.hostname in hosts and parts.port is None


class WebPictureTool:
    """Find a photo on Wikimedia Commons, save it under the images folder, and credit it."""

    def __init__(
        self,
        images_dir: Path,
        transport: HttpJson | None = None,
        fetch: HttpBytes | None = None,
        approval_gate: ApprovalGate | None = None,
    ) -> None:
        self._dir = Path(images_dir)
        self._get = transport or _urllib_json
        self._fetch = fetch or _urllib_bytes
        self._gate = approval_gate

    def find(self, query: str) -> ToolResult:
        query = " ".join(str(query or "").split())[:120]
        if not query:
            return ToolResult.failure("A picture of what?")
        stem = "web-" + hashlib.sha1(query.lower().encode("utf-8")).hexdigest()[:16]
        cached = self._cached(stem)
        if cached is not None:
            return ToolResult.success(f"Picture of {query}.", **cached)
        if self._gate is not None:  # network read -> MEDIUM, like web search and weather
            self._gate.require(
                ApprovalRequest(
                    action=f"Find a picture of {query} on Wikimedia Commons",
                    risk=RiskLevel.MEDIUM,
                    reason="A picture lookup calls Wikimedia Commons over the network.",
                )
            )
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrnamespace": "6",
            "gsrsearch": f"{query} filetype:bitmap",
            "gsrlimit": "6",
            "prop": "imageinfo",
            "iiprop": "url|mime|extmetadata",
            "iiurlwidth": str(WIDTH),
            "iiextmetadatafilter": "Artist|LicenseShortName",
        }
        try:
            reply = self._get(f"{API}?{urllib.parse.urlencode(params)}")
        except Exception as exc:
            record_failure("webpicture.search", exc)
            return ToolResult.failure(f"Couldn't reach Wikimedia Commons: {exc}")
        pages = (reply.get("query") or {}).get("pages") or {}
        ranked = sorted(pages.values(), key=lambda page: page.get("index", 0)) if isinstance(pages, dict) else []
        for page in ranked:
            picture = self._save(stem, page)
            if picture is not None:
                return ToolResult.success(f"Picture of {query}.", **picture)
        return ToolResult.failure(f"No picture of {query} on Wikimedia Commons.")

    def _cached(self, stem: str) -> dict | None:
        meta = self._dir / f"{stem}.json"
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not (self._dir / str(data.get("name", ""))).is_file():
            return None
        return data

    def _save(self, stem: str, page: dict) -> dict | None:
        info = (page.get("imageinfo") or [{}])[0]
        ext = _TYPES.get(str(info.get("mime", "")))
        url = str(info.get("thumburl") or info.get("url") or "")
        if ext is None or not _https_on(url, MEDIA_HOSTS):
            return None
        try:
            kind, body = self._fetch(url)
        except Exception as exc:
            record_failure("webpicture.fetch", exc, url=url)
            return None
        # A thumbnail can come back in another format than the original's (a PNG for a TIFF).
        ext = _TYPES.get(kind.split(";")[0].strip().lower(), "")
        if not ext or len(body) > MAX_BYTES or not body.startswith(_MAGIC[ext]):
            return None
        meta = info.get("extmetadata") or {}
        title = re.sub(r"\.[A-Za-z0-9]+$", "", str(page.get("title", "")).removeprefix("File:")).replace("_", " ")
        source = str(info.get("descriptionurl") or "")
        picture = {
            "name": stem + ext,
            "title": _plain(title, 120),
            "credit": _plain((meta.get("Artist") or {}).get("value"), 80),
            "license": _plain((meta.get("LicenseShortName") or {}).get("value"), 40),
            "source": source if _https_on(source, frozenset({PAGE_HOST})) else "",
        }
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            for name, data in ((picture["name"], body), (f"{stem}.json", json.dumps(picture).encode("utf-8"))):
                partial = self._dir / f".{name}.part"
                partial.write_bytes(data)
                os.replace(partial, self._dir / name)
        except OSError as exc:
            record_failure("webpicture.save", exc)
            return None
        return picture
