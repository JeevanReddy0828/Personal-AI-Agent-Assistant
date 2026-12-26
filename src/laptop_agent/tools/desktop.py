from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from laptop_agent.failures import record_failure
from laptop_agent.safety import ApprovalGate, ApprovalRequest, RiskLevel
from laptop_agent.tools.base import ToolResult, reserve_new_path

# A screenshot backend captures the current screen and writes it to the given path. It may
# return the title of the one window it captured instead of the whole screen.
ScreenshotBackend = Callable[[Path], object]

_OUR_TITLE = "J.A.R.V.I.S"
_SHELL_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"}


@dataclass(frozen=True)
class WindowInfo:
    handle: int
    title: str
    class_name: str = ""
    visible: bool = True
    minimized: bool = False
    cloaked: bool = False
    tool_window: bool = False
    width: int = 800
    height: int = 600


def is_our_window(title: str) -> bool:
    return title.strip().startswith(_OUR_TITLE)


def pick_window_behind(windows: list[WindowInfo]) -> WindowInfo | None:
    """The window the user was looking at before they turned to the app.

    `windows` is in z-order, top first. Asked from the app, the app is in front, so a screen
    capture showed only the app (it answered "that dark window is me"). When our window is on
    top, the first real window beneath it is what "my screen" means."""
    if not windows or not is_our_window(windows[0].title):
        return None
    for window in windows[1:]:
        if (
            not window.visible
            or window.minimized
            or window.cloaked
            or window.tool_window
            or not window.title.strip()
            or is_our_window(window.title)
            or window.class_name in _SHELL_CLASSES
            or window.width < 120
            or window.height < 120
        ):
            continue
        return window
    return None


def _windows_in_z_order() -> list[WindowInfo]:
    import ctypes
    from ctypes import wintypes

    user32, dwmapi = ctypes.windll.user32, ctypes.windll.dwmapi  # type: ignore[attr-defined]
    found: list[WindowInfo] = []
    handle = user32.GetForegroundWindow()
    while handle and len(found) < 400:
        length = user32.GetWindowTextLengthW(handle)
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, title, length + 1)
        klass = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(handle, klass, 256)
        rect = wintypes.RECT()
        user32.GetWindowRect(handle, ctypes.byref(rect))
        cloaked = ctypes.c_int(0)
        dwmapi.DwmGetWindowAttribute(handle, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))  # DWMWA_CLOAKED
        found.append(
            WindowInfo(
                handle=int(handle),
                title=title.value,
                class_name=klass.value,
                visible=bool(user32.IsWindowVisible(handle)),
                minimized=bool(user32.IsIconic(handle)),
                cloaked=bool(cloaked.value),
                tool_window=bool(user32.GetWindowLongW(handle, -20) & 0x80),  # WS_EX_TOOLWINDOW
                width=rect.right - rect.left,
                height=rect.bottom - rect.top,
            )
        )
        handle = user32.GetWindow(handle, 2)  # GW_HWNDNEXT: the window beneath
    return found


def _capture_window(handle: int, path: Path) -> bool:
    """Render one window even where another covers it (PrintWindow, PW_RENDERFULLCONTENT)."""
    import ctypes
    from ctypes import wintypes

    from PIL import Image  # type: ignore

    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32  # type: ignore[attr-defined]
    rect = wintypes.RECT()
    user32.GetWindowRect(handle, ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0:
        return False
    window_dc = user32.GetWindowDC(handle)
    memory_dc = gdi32.CreateCompatibleDC(window_dc)
    bitmap = gdi32.CreateCompatibleBitmap(window_dc, width, height)
    old = gdi32.SelectObject(memory_dc, bitmap)
    try:
        if not user32.PrintWindow(handle, memory_dc, 2):
            return False

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", ctypes.c_uint32),
                ("biWidth", ctypes.c_int32),
                ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16),
                ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32),
                ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32),
                ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32),
            ]

        header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        buffer = ctypes.create_string_buffer(width * height * 4)
        if not gdi32.GetDIBits(memory_dc, bitmap, 0, height, buffer, ctypes.byref(header), 0):
            return False
        image = Image.frombuffer("RGB", (width, height), buffer.raw, "raw", "BGRX", 0, 1)
        if not image.getbbox():  # all black: the window would not render itself
            return False
        image.save(str(path))
        return True
    finally:
        gdi32.SelectObject(memory_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory_dc)
        user32.ReleaseDC(handle, window_dc)


def _capture_what_the_user_sees(path: Path) -> str | None:
    """The window behind the app when the app is in front, otherwise every screen."""
    from PIL import ImageGrab  # type: ignore

    if sys.platform.startswith("win"):
        import ctypes

        try:
            behind = pick_window_behind(_windows_in_z_order())
            if behind is not None:
                if _capture_window(behind.handle, path):
                    return behind.title
                # A window that will not render itself (protected or GPU-drawn) becomes a capture of
                # every screen below; say so, or the wider capture looks like the one asked for.
                record_failure(
                    "desktop/capture-window",
                    RuntimeError(f"'{behind.title[:60]}' would not render; captured every screen instead"),
                )
        except (OSError, AttributeError, ValueError, ctypes.ArgumentError) as exc:
            record_failure("desktop/capture-window", exc)
    ImageGrab.grab(all_screens=True).save(str(path))
    return None


class DesktopTool:
    def __init__(self, approval_gate: ApprovalGate, screenshot_backend: ScreenshotBackend | None = None) -> None:
        self.approval_gate = approval_gate
        self._screenshot_backend = screenshot_backend

    def open_app_or_file(self, target: str) -> ToolResult:
        self.approval_gate.require(
            ApprovalRequest(
                action=f"Open app or file: {target}",
                risk=RiskLevel.HIGH,
                reason="Launching apps/files may execute local programs or reveal private content.",
            )
        )
        try:
            if sys.platform.startswith("win"):
                os.startfile(target)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", target])
            else:
                subprocess.Popen(["xdg-open", target])
        except OSError as exc:
            # An app that is not installed is an answer, not a crash.
            return ToolResult.failure(f"I couldn't open {target!r}: {exc.strerror or exc}. Is it installed?")
        return ToolResult.success(f"Opened: {target}")

    def screenshot(self, output_path: str) -> ToolResult:
        backend = self._screenshot_backend
        if backend is None:
            try:
                import PIL  # type: ignore  # noqa: F401
            except ImportError:
                return ToolResult.failure("Screenshot support requires: pip install pillow", missing="pillow")
            backend = _capture_what_the_user_sees

        target = Path(output_path).expanduser().resolve()
        if target.suffix.lower() not in {".png", ".jpg", ".jpeg", ".bmp", ".gif"}:
            target = target.with_name(target.name + ".png")
        self.approval_gate.require(
            ApprovalRequest(
                action=f"Take screenshot: {target}",
                risk=RiskLevel.MEDIUM,
                reason="Screenshots can contain private information.",
            )
        )
        # Never over an existing file. MEDIUM runs without a click in the web app, and
        # `screenshot report.docx` wrote a picture over the user's document without asking.
        target = reserve_new_path(target.parent, target.stem, target.suffix)
        try:
            seen = backend(target)
        except Exception:
            target.unlink(missing_ok=True)  # the claimed name, left empty, is not a screenshot
            raise
        window = seen if isinstance(seen, str) and seen.strip() else None
        what = f"screenshot of the '{window}' window" if window else "screenshot"
        return ToolResult.success(f"Saved {what}: {target}", path=str(target), window=window)
