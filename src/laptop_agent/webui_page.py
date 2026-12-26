"""The J.A.R.V.I.S web pages, read from ``webui_assets/``.

They are built there by ``ui/build.py`` from the source in ``ui/src/`` and committed, so the
app runs without a build step. Never edit the built pages: change ``ui/src/`` and rebuild.

Each page is served as **one inlined document** on purpose: the CSP is
``script-src 'nonce-...'`` with no ``'self'``, so a ``<script src>`` would be blocked
outright, and a second request would buy nothing.

``{{PLANNER}}``, ``{{SMART}}``, ``{{ULTRA}}``, ``{{VISION}}``, ``{{NONCE}}`` and
``{{API_TOKEN}}`` are substituted by ``webui._rendered_page()``. A rebuilt page needs a
restart, since it is read once at import, unless ``LAPTOP_AGENT_UI_DEV=1`` (see ``ui/README.md``).
"""

from __future__ import annotations

import sys
from pathlib import Path

_ASSET_DIR_NAME = "webui_assets"


def _asset_dir() -> Path:
    """Where the page's assets live, in a checkout and inside a packaged build.

    PyInstaller ``--onefile`` extracts ``--add-data`` into ``sys._MEIPASS`` and puts the
    package's own modules there too, so the ordinary lookup beside this file already
    resolves inside a bundle. The ``_MEIPASS`` branches cover a build that lands the data
    at the bundle root instead - the same trap that left the packaged app unable to find
    the Vosk model it shipped with.
    """
    beside = Path(__file__).resolve().parent / _ASSET_DIR_NAME
    if beside.is_dir():
        return beside
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        for candidate in (Path(bundled) / "laptop_agent" / _ASSET_DIR_NAME, Path(bundled) / _ASSET_DIR_NAME):
            if candidate.is_dir():
                return candidate
    return beside  # so the error below names the location that was expected


def read_page(name: str) -> str:
    """One built page as text.

    Universal newlines on purpose: git may check these out with CRLF, and the page has to
    read identically either way.
    """
    path = _asset_dir() / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(
            f"The web app cannot start: {name} is missing from {path.parent}. "
            f"In a checkout, run python ui/build.py. "
            f"A packaged build needs --add-data for {_ASSET_DIR_NAME} (see packaging/)."
        ) from exc


PAGE = read_page("page.html")
# Served instead of the page once accounts exist and a request is not signed in. A separate
# document, so the API token inside PAGE never reaches anyone who has not signed in.
SIGNIN_PAGE = read_page("signin.html")
