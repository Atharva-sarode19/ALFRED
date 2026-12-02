"""
Desktop provider (Phase 7): screenshots with Pillow, mouse and keyboard with PyAutoGUI.

The desktop offers no structured element data here, so every element comes from screenshot understanding
(`vision.py`) and is an estimate; the permission policy treats it that way (estimated targets ask one level
sooner, keyboard input always asks). Only the primary display is used. PyAutoGUI's fail-safe stays on:
moving the pointer into a screen corner stops the current action immediately.

Opening applications is limited to `COMPUTER_ALLOWED_APPS`, by name, with a fixed command (`open -a <name>`
on macOS) and no shell -- it is not a way to run commands.
"""

from __future__ import annotations

import asyncio
import io
import logging
import subprocess
import sys
from collections.abc import Callable
from typing import Any

from app.computer.models import Observation
from app.computer.provider import (
    ActionNotPerformed,
    ActionRequest,
    ComputerProvider,
    ProviderError,
    ProviderResult,
    ProviderUnavailable,
)

logger = logging.getLogger("alfred.computer.desktop")

_TYPE_CHUNK = 20
_KEY_NAMES = {
    "Enter": "enter", "Tab": "tab", "Escape": "esc", "Space": "space", "Backspace": "backspace", "Delete": "delete",
    "ArrowUp": "up", "ArrowDown": "down", "ArrowLeft": "left", "ArrowRight": "right", "PageUp": "pageup",
    "PageDown": "pagedown", "Home": "home", "End": "end", "Shift": "shift", "Alt": "alt",
}


class DesktopProvider(ComputerProvider):
    environment = "desktop"
    name = "pyautogui"
    supported_actions = frozenset({"click", "double_click", "move", "scroll", "type", "press", "open_app", "wait"})

    def __init__(self, *, gui: Any = None, grab: Callable[[], Any] | None = None, platform: str = sys.platform):
        self._gui_module = gui
        self._grab = grab
        self._platform = platform

    def _gui(self) -> Any:
        if self._gui_module is None:
            try:
                import pyautogui  # type: ignore[import-not-found]
            except Exception as exc:  # noqa: BLE001 - ImportError, or no display available
                raise ProviderUnavailable(
                    "The desktop provider needs PyAutoGUI and a desktop session: pip install -r requirements-computer.txt. "
                    "On macOS, also allow Screen Recording and Accessibility for the app that runs ALFRED."
                ) from exc
            pyautogui.FAILSAFE = True
            pyautogui.PAUSE = 0.05
            self._gui_module = pyautogui
        return self._gui_module

    async def start(self) -> None:
        self._gui()

    def status(self) -> dict:
        return {"provider": self.name, "environment": self.environment, "started": self._gui_module is not None}

    # ---- observation -------------------------------------------------------------
    def _grab_png(self) -> bytes:
        try:
            if self._grab is not None:
                image = self._grab()
            else:
                from PIL import ImageGrab

                image = ImageGrab.grab()
            buffer = io.BytesIO()
            image.save(buffer, "PNG")
            return buffer.getvalue()
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(
                "The screen could not be captured (on macOS, allow Screen Recording for the app that runs ALFRED)."
            ) from exc

    async def observe(self, *, screenshot: bool) -> Observation:
        gui = self._gui()
        width, height = gui.size()
        png = await asyncio.to_thread(self._grab_png)
        return Observation(id="", environment="desktop", screen_size=(int(width), int(height)), screenshot_png=png)

    # ---- actions -------------------------------------------------------------------
    async def perform(self, request: ActionRequest) -> ProviderResult:
        gui = self._gui()
        try:
            return await self._dispatch(gui, request)
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            if type(exc).__name__ == "FailSafeException":
                raise ProviderError("Stopped by the fail-safe: the pointer was moved into a screen corner.") from exc
            logger.warning("Desktop action '%s' failed: %s", request.kind, exc)
            raise ProviderError("The desktop action could not be carried out.") from exc

    def _keys(self, keys: str) -> list[str]:
        mac = self._platform == "darwin"
        names = []
        for part in keys.split("+"):
            if part in ("Control", "Meta"):
                names.append("command" if mac else ("ctrl" if part == "Control" else "win"))
            else:
                names.append(_KEY_NAMES.get(part, part.lower()))
        return names

    async def _dispatch(self, gui: Any, request: ActionRequest) -> ProviderResult:
        kind = request.kind
        point = request.target.point if request.target is not None else None
        if kind in ("click", "double_click", "move") and point is None:
            raise ActionNotPerformed("A screen position is needed on the desktop.")
        if kind in ("click", "double_click"):
            await asyncio.to_thread(gui.click, point[0], point[1], clicks=2 if kind == "double_click" else 1, interval=0.1)
            return ProviderResult()
        if kind == "move":
            await asyncio.to_thread(gui.moveTo, point[0], point[1], duration=0.15)
            x, y = gui.position()
            return ProviderResult(confirmed=abs(x - point[0]) <= 2 and abs(y - point[1]) <= 2)
        if kind == "scroll":
            if point is not None:
                await asyncio.to_thread(gui.moveTo, point[0], point[1], duration=0.1)
            clicks = request.amount * 5
            if request.direction in ("up", "down"):
                await asyncio.to_thread(gui.scroll, clicks if request.direction == "up" else -clicks)
            else:
                await asyncio.to_thread(gui.hscroll, clicks if request.direction == "right" else -clicks)
            return ProviderResult()
        if kind == "type":
            if point is not None:
                await asyncio.to_thread(gui.click, point[0], point[1])
                if request.clear:
                    await asyncio.to_thread(gui.hotkey, *self._keys("Control+a"))
            text = request.text or ""
            for start in range(0, len(text), _TYPE_CHUNK):  # chunks, so a cancellation stops typing between them
                await asyncio.to_thread(gui.write, text[start : start + _TYPE_CHUNK], interval=0.02)
            return ProviderResult()
        if kind == "press":
            names = self._keys(request.keys or "")
            if len(names) > 1:
                await asyncio.to_thread(gui.hotkey, *names)
            else:
                await asyncio.to_thread(gui.press, names[0])
            return ProviderResult()
        if kind == "open_app":
            return await self._open_app(request.app or "")
        if kind == "wait":
            await asyncio.sleep(request.seconds)
            return ProviderResult()
        raise ActionNotPerformed(f"'{kind}' is not supported on the desktop.")

    async def _open_app(self, app: str) -> ProviderResult:
        if self._platform != "darwin":
            raise ActionNotPerformed("Opening applications is only supported on macOS.")
        process = await asyncio.create_subprocess_exec(
            "open", "-a", app, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        try:
            code = await asyncio.wait_for(process.wait(), 10)
        except TimeoutError as exc:
            process.kill()
            raise ActionNotPerformed("The application did not open in time.") from exc
        if code != 0:
            raise ActionNotPerformed("That application could not be opened.")
        return ProviderResult(detail=f"Opened {app}")
