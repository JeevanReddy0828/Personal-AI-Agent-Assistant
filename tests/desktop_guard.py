"""Nothing run through the test harness may reach this desktop.

A URL handed to the OS is opened by the browser, not by this process, so no socket guard
sees it, and a media key is pressed on the real keyboard. The harness's fake YouTube lookup
once answered with a real song, and every probe or sweep that imported the harness outside
`run_tests.py` - which alone switched these off - opened it in the browser and pressed the
volume keys (2026-09-27, and again 2026-10-09). The laptop's own controls (lock, sleep, shut down,
brightness, wallpaper, processes) are switched off whole, so nothing run here can reach them. Each is now a stub that succeeds and does
nothing, switched off by importing the harness itself, whoever imports it.
The clipboard is one of its own in memory, so no test reads or overwrites the real one.
The desktop window's Edge or Chrome launcher (`webui._launch_app_window`) records its URL and
returns a window that is already closed.
"""

from __future__ import annotations

import ctypes
import importlib.abc
import os
import sys
import webbrowser
from importlib.machinery import ModuleSpec
from types import ModuleType


def inert(*args: object, **kwargs: object) -> bool:
    return True


LAUNCHED: list[str] = []


class _ClosedWindow:
    """Stands in for the app window's process, already closed, so `run_desktop` returns."""

    returncode = 0

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def poll(self) -> int:
        return 0

    def terminate(self) -> None:
        return None


def app_window(url: str) -> _ClosedWindow:
    LAUNCHED.append(url)
    return _ClosedWindow()


def _windows_inert(webui: ModuleType) -> None:
    webui._launch_app_window = app_window


class _WebuiGuard(importlib.abc.MetaPathFinder):
    """Re-applies the stub each time webui runs, since tests `importlib.reload` it. webui is
    not imported here: that builds an orchestrator before the runner sets the data dir."""

    def find_spec(self, name: str, path: object, target: object = None) -> ModuleSpec | None:
        if name != "laptop_agent.webui":
            return None
        for finder in sys.meta_path:
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is not None and spec.loader is not None:
                exec_module = spec.loader.exec_module

                def guarded(module: ModuleType) -> None:
                    exec_module(module)
                    _windows_inert(module)

                spec.loader.exec_module = guarded  # type: ignore[method-assign]
                return spec
        return None


def make_desktop_inert() -> None:
    webbrowser.open = inert
    from laptop_agent.tools import system

    system.system_backend = lambda: None
    if hasattr(os, "startfile"):
        os.startfile = inert
    from laptop_agent.tools import keys

    keys.keys_backend = lambda: None
    if hasattr(ctypes, "windll"):
        ctypes.windll.user32.keybd_event = inert
    from laptop_agent.tools import clipboard

    clipboard.system_clipboard = clipboard.MemoryClipboard
    if not any(isinstance(finder, _WebuiGuard) for finder in sys.meta_path):
        sys.meta_path.insert(0, _WebuiGuard())
    if "laptop_agent.webui" in sys.modules:
        _windows_inert(sys.modules["laptop_agent.webui"])
