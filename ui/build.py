"""Assemble the web pages from ui/src into the Python package.

    python ui/build.py            write the built pages
    python ui/build.py --check    change nothing; exit 1 if the built pages are out of date
    python ui/build.py --watch    rebuild after every save, until Ctrl+C

The result is committed, so running, installing or packaging the app never needs this step.
"""

from __future__ import annotations

import sys
import time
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


def update(output: Path = OUTPUT) -> list[str]:
    """Write the pages that are out of date, and say which they were."""
    outdated = stale(output)
    pages = build()
    for name in outdated:
        (output / name).write_text(pages[name], encoding="utf-8", newline="\n")
    return outdated


def watch() -> None:
    print("Watching ui/src. Ctrl+C to stop.")
    while True:
        try:
            if updated := update():
                print(f"{time.strftime('%H:%M:%S')} updated {', '.join(updated)}", flush=True)
        except (OSError, UnicodeDecodeError) as exc:  # an editor is part way through a save
            print(f"Trying again: {exc}", flush=True)
        time.sleep(0.5)


def main() -> int:
    if "--check" in sys.argv[1:]:
        if outdated := stale():
            print(f"Out of date: {', '.join(outdated)}. Run: python ui/build.py")
            return 1
        return 0
    if "--watch" in sys.argv[1:]:
        try:
            watch()
        except KeyboardInterrupt:
            return 0
    updated = update()
    print(f"Updated: {', '.join(updated)}" if updated else "Already up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
