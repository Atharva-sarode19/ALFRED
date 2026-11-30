"""Phase 7: the desktop provider, with PyAutoGUI and the screen grabber replaced by fakes (nothing is moved)."""

import asyncio

import pytest
from PIL import Image

from app.computer.desktop import DesktopProvider
from app.computer.provider import ActionNotPerformed, ActionRequest, ProviderError, ProviderUnavailable, Target


class FailSafeException(Exception):
    pass


class FakeGui:
    FailSafeException = FailSafeException

    def __init__(self):
        self.calls: list[tuple] = []
        self.pos = (0, 0)
        self.fail = False

    def size(self):
        return (1440, 900)

    def position(self):
        return self.pos

    def _record(self, *call):
        if self.fail:
            raise FailSafeException("corner")
        self.calls.append(call)

    def click(self, x, y, clicks=1, interval=0.0):
        self._record("click", x, y, clicks)

    def moveTo(self, x, y, duration=0.0):  # noqa: N802 - PyAutoGUI's name
        self.pos = (x, y)
        self._record("moveTo", x, y)

    def scroll(self, clicks):
        self._record("scroll", clicks)

    def hscroll(self, clicks):
        self._record("hscroll", clicks)

    def write(self, text, interval=0.0):
        self._record("write", text)

    def hotkey(self, *keys):
        self._record("hotkey", *keys)

    def press(self, key):
        self._record("press", key)


def provider(platform="darwin"):
    gui = FakeGui()
    return DesktopProvider(gui=gui, grab=lambda: Image.new("RGB", (2880, 1800), (10, 20, 30)), platform=platform), gui


async def test_observation_is_a_screenshot_in_screen_points():
    desktop, _ = provider()
    observation = await desktop.observe(screenshot=True)
    assert observation.environment == "desktop" and observation.screen_size == (1440, 900)
    assert observation.screenshot_png.startswith(b"\x89PNG") and observation.elements == []


async def test_clicks_moves_and_scrolls_use_points():
    desktop, gui = provider()
    await desktop.perform(ActionRequest("double_click", target=Target(point=(100, 200))))
    moved = await desktop.perform(ActionRequest("move", target=Target(point=(5, 6))))
    await desktop.perform(ActionRequest("scroll", direction="down", amount=2))
    assert gui.calls == [("click", 100, 200, 2), ("moveTo", 5, 6), ("scroll", -10)] and moved.confirmed
    with pytest.raises(ActionNotPerformed):
        await desktop.perform(ActionRequest("click"))


async def test_typing_is_chunked_and_shortcuts_follow_the_platform():
    desktop, gui = provider("darwin")
    await desktop.perform(ActionRequest("type", text="a" * 45, target=Target(point=(1, 1))))
    assert [c[0] for c in gui.calls] == ["click", "hotkey", "write", "write", "write"]
    assert gui.calls[1] == ("hotkey", "command", "a")
    await desktop.perform(ActionRequest("press", keys="Control+c"))
    await desktop.perform(ActionRequest("press", keys="Enter"))
    assert gui.calls[-2:] == [("hotkey", "command", "c"), ("press", "enter")]
    windows, wgui = provider("win32")
    await windows.perform(ActionRequest("press", keys="Control+Shift+z"))
    assert wgui.calls == [("hotkey", "ctrl", "shift", "z")]


async def test_the_fail_safe_stops_an_action():
    desktop, gui = provider()
    gui.fail = True
    with pytest.raises(ProviderError, match="fail-safe"):
        await desktop.perform(ActionRequest("click", target=Target(point=(1, 1))))


async def test_open_app_uses_a_fixed_command_without_a_shell(monkeypatch):
    seen = {}

    class Process:
        async def wait(self):
            return 0

    async def fake_exec(*argv, **kwargs):
        seen["argv"], seen["kwargs"] = argv, kwargs
        return Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    desktop, _ = provider("darwin")
    result = await desktop.perform(ActionRequest("open_app", app="Safari"))
    assert seen["argv"] == ("open", "-a", "Safari") and "shell" not in seen["kwargs"] and result.detail == "Opened Safari"
    linux, _ = provider("linux")
    with pytest.raises(ActionNotPerformed, match="only supported on macOS"):
        await linux.perform(ActionRequest("open_app", app="Safari"))


async def test_a_missing_pyautogui_is_reported_clearly(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_pyautogui(name, *args, **kwargs):
        if name == "pyautogui":
            raise ImportError("No module named 'pyautogui'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pyautogui)
    with pytest.raises(ProviderUnavailable, match="requirements-computer.txt"):
        await DesktopProvider().observe(screenshot=True)
