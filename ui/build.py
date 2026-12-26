"""Assemble the web pages from ui/src into the Python package.

    python ui/build.py            write the built pages
    python ui/build.py --check    change nothing; exit 1 if the built pages are out of date

The result is committed, so running, installing or packaging the app never needs this step.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "ui" / "src"
OUTPUT = ROOT / "src" / "laptop_agent" / "webui_assets"


def build() -> dict[str, str]:
    """Each built page by file name. The server still fills in {{NONCE}}, {{API_TOKEN}} and the
    model labels when it serves them."""

    def read(name: str) -> str:
        return (SOURCE / name).read_text(encoding="utf-8")

    return {
        "page.html": read("app.html")
        .replace("{{STYLE}}", read("app.css"))
        .replace("{{SCRIPT}}", read("google_auth.js") + "\n" + read("app.js")),
        "signin.html": read("signin.html").replace("{{GOOGLE_SCRIPT}}", read("google_auth.js")),
    }


def stale(output: Path = OUTPUT) -> list[str]:
    """The built pages that are missing or differ from what ui/src gives now."""
    return [
        name
        for name, text in build().items()
        if not (output / name).is_file() or (output / name).read_text(encoding="utf-8") != text
    ]


def main() -> int:
    outdated = stale()
    if "--check" in sys.argv[1:]:
        if outdated:
            print(f"Out of date: {', '.join(outdated)}. Run: python ui/build.py")
        return 1 if outdated else 0
    for name, text in build().items():
        (OUTPUT / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"Updated: {', '.join(outdated)}" if outdated else "Already up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
