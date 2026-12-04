"""Importing the test harness switches the desktop off, outside the runner too.

`run_tests.py` alone made the browser, app launches and media keys inert, so a probe or review
script that imported the harness directly opened YouTube and pressed the volume keys on this
laptop, again and again (2026-09-27, 2026-10-09). Each import is checked in a fresh
interpreter, the way such a script runs.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = """
import ctypes, os, sys, webbrowser
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import {module}
from desktop_guard import inert
from laptop_agent.tools import system
assert system.system_backend() is None, "the laptop's controls are live"
assert webbrowser.open is inert, "webbrowser.open is live"
assert getattr(os, "startfile", inert) is inert, "os.startfile is live"
from laptop_agent.tools import keys
assert keys.keys_backend() is None, "keys to other apps are live"
assert not hasattr(ctypes, "windll") or ctypes.windll.user32.keybd_event is inert, "keybd_event is live"
from laptop_agent.tools import clipboard
assert isinstance(clipboard.system_clipboard(), clipboard.MemoryClipboard), "the clipboard is live"
print("inert")
"""


class HarnessImportTests(unittest.TestCase):
    def test_importing_the_harness_switches_the_desktop_off(self) -> None:
        for module in ("test_everyday_requests", "test_orchestrator"):
            with self.subTest(module):
                result = subprocess.run(
                    [sys.executable, "-B", "-c", CHECK.format(module=module), str(ROOT / "src"), str(ROOT / "tests")],
                    capture_output=True,
                    text=True,
                    timeout=180,
                    cwd=ROOT,
                )
                self.assertEqual(result.stdout.strip(), "inert", result.stderr[-2000:])


class AppWindowTests(unittest.TestCase):
    """`run_desktop` opens Edge or Chrome with `subprocess.Popen` when pywebview is missing, and
    the guard left that live: a test that called it without patching would open a window here.
    Identity is asserted before any call, so a live launcher fails the test without running."""

    def test_the_app_window_is_inert_after_a_reload_too(self) -> None:
        import importlib

        import desktop_guard

        import laptop_agent.webui as webui

        self.assertIs(webui._launch_app_window, desktop_guard.app_window)
        # Tests reload webui, which redefines the launcher; the guard must survive that.
        importlib.reload(webui)
        self.assertIs(webui._launch_app_window, desktop_guard.app_window)
        before = len(desktop_guard.LAUNCHED)
        window = webui._launch_app_window("http://127.0.0.1:1/")
        self.assertEqual(window.wait(), 0)
        self.assertEqual(window.poll(), 0)
        self.assertEqual(desktop_guard.LAUNCHED[before:], ["http://127.0.0.1:1/"])


if __name__ == "__main__":
    unittest.main()
