"""Shared fakes for the Phase 7 computer tests: a scripted UI provider and helpers (no browser, no network)."""

from __future__ import annotations

import asyncio
import copy
import json

from app.computer.controller import ComputerConfig, ComputerController
from app.computer.models import Certainty, Observation, UIElement
from app.computer.policy import DomainPolicy
from app.computer.provider import ActionNotPerformed, ActionRequest, ComputerProvider, ProviderResult
from app.services.llm import GenerationResult
from app.tools.computer_tool import ComputerInput, ComputerTool
from app.tools.registry import ToolRegistry
from tests.vision_helpers import image_bytes

_ELEMENT_FIELDS = {
    "role", "label", "value", "checked", "disabled", "focused", "input_type", "sensitive", "in_form", "submits",
    "region", "href_host", "options",
}

SHOP = "https://shop.example.com/"
CART = "https://shop.example.com/cart"
DONE = "https://shop.example.com/done"


def shop_pages() -> dict:
    """A tiny shop: a home page with links, a search form, a checkbox and a newsletter field; a cart page."""
    return {
        SHOP: {
            "title": "Example Shop",
            "text": "Welcome to the shop. Free delivery on orders over 50.",
            "elements": [
                {"role": "link", "label": "Cart", "region": "navigation", "href_host": "shop.example.com", "on_click": {"goto": CART}},
                {"role": "link", "label": "Help", "region": "navigation", "on_click": {"text": "Help centre opened"}},
                {"role": "textbox", "label": "Search", "in_form": True},
                {"role": "button", "label": "Search", "in_form": True, "submits": True, "on_click": {"text": "3 results"}},
                {"role": "checkbox", "label": "Gift wrap", "checked": False},
                {"role": "textbox", "label": "Password", "input_type": "password", "sensitive": True, "in_form": True},
                {"role": "combobox", "label": "Size", "options": ["Small", "Large"], "value": "Small"},
                {"role": "button", "label": "Refresh offers"},
            ],
        },
        CART: {
            "title": "Your cart",
            "text": "1 item in your cart. Total 42.00",
            "elements": [
                {"role": "button", "label": "Place order", "in_form": True, "submits": True, "on_click": {"goto": DONE}},
                {"role": "button", "label": "Remove item", "on_click": {"text": "Cart is empty"}},
                {"role": "link", "label": "Continue shopping", "on_click": {"goto": SHOP}},
            ],
        },
        DONE: {"title": "Thank you", "text": "Order placed. Confirmation number 1234.", "elements": []},
    }


class FakeProvider(ComputerProvider):
    """A scripted interface. `errors` are raised by the next `perform` calls (None = no error); `gate`, when
    set, makes `perform` wait for it (to test timeouts and cancellation)."""

    name = "fake"
    supported_actions = frozenset(
        {"click", "double_click", "move", "scroll", "type", "press", "select", "navigate", "back", "forward",
         "reload", "switch_tab", "wait", "open_app"}
    )

    def __init__(self, pages: dict | None = None, start: str = SHOP, *, environment: str = "browser"):
        self.environment = environment
        self.pages = copy.deepcopy(pages if pages is not None else shop_pages())
        self.url = start
        self.history: list[str] = []
        self.scroll_y = 0
        self.performed: list[ActionRequest] = []
        self.errors: list[Exception | None] = []
        self.observe_errors: list[Exception] = []
        self.gate: asyncio.Event | None = None
        self.started_action = asyncio.Event()
        self.observations = 0
        self.screenshots = 0
        self.closed = False
        self.pixel = 0

    def _page(self) -> dict:
        return self.pages.setdefault(self.url, {"title": "Blank", "text": "", "elements": []})

    async def observe(self, *, screenshot: bool) -> Observation:
        self.observations += 1
        if self.observe_errors:
            raise self.observe_errors.pop(0)
        page = self._page()
        elements = [
            UIElement(ref=f"e{i + 1}", source="dom", certainty=Certainty.CLEAR, box=(10, 40 * i, 100, 30),
                      **{k: v for k, v in spec.items() if k in _ELEMENT_FIELDS})
            for i, spec in enumerate(page["elements"])
        ]
        png = None
        if screenshot:
            self.screenshots += 1
            png = image_bytes("PNG", (200, 160), color=(self.pixel, self.pixel, self.pixel))
        is_browser = self.environment == "browser"
        return Observation(
            id="", environment=self.environment, elements=elements if is_browser else [],
            url=self.url if is_browser else None, title=page.get("title") if is_browser else None,
            text=page.get("text", "") if is_browser else "", scroll=(0, self.scroll_y) if is_browser else None,
            screen_size=(1000, 800), screenshot_png=png, app=None if is_browser else "Finder",
        )

    async def perform(self, request: ActionRequest) -> ProviderResult:
        self.performed.append(request)
        self.started_action.set()
        if self.errors:
            error = self.errors.pop(0)
            if error is not None:
                raise error
        if self.gate is not None:
            await self.gate.wait()
        page = self._page()
        spec = None
        if request.target is not None and request.target.ref:
            index = int(request.target.ref[1:]) - 1
            if index >= len(page["elements"]):
                raise ActionNotPerformed("The element is no longer on the page.")
            spec = page["elements"][index]
        kind = request.kind
        if kind in ("click", "double_click"):
            self.pixel = (self.pixel + 60) % 255
            effect = (spec or {}).get("on_click") or {}
            if spec is not None and spec.get("role") == "checkbox":
                spec["checked"] = not spec.get("checked")
                return ProviderResult(checked_after=spec["checked"])
            if "goto" in effect:
                self.history.append(self.url)
                self.url = effect["goto"]
            if "text" in effect:
                page["text"] = f"{page['text']} {effect['text']}"
            return ProviderResult()
        if kind == "type":
            target = spec if spec is not None else next((e for e in page["elements"] if e.get("focused")), None)
            if target is None:
                return ProviderResult()
            target["value"] = request.text if request.clear else (target.get("value") or "") + (request.text or "")
            return ProviderResult(value_after=target["value"])
        if kind == "select":
            if request.option in spec.get("options", []):
                spec["value"] = request.option
            return ProviderResult(value_after=spec.get("value"))
        if kind == "navigate":
            self.history.append(self.url)
            self.url = request.url
            return ProviderResult()
        if kind == "back":
            if self.history:
                self.url = self.history.pop()
            return ProviderResult()
        if kind == "scroll":
            self.scroll_y += 600 if request.direction == "down" else -600
            self.scroll_y = max(0, self.scroll_y)
            return ProviderResult()
        if kind == "press":
            if request.keys == "Enter":
                page["text"] = f"{page['text']} submitted"
            return ProviderResult()
        if kind == "move":
            return ProviderResult(confirmed=True)
        return ProviderResult()

    async def close(self) -> None:
        self.closed = True


def make_controller(provider: FakeProvider | None = None, llm=None, *, domains=("shop.example.com",), pending=None, **config):
    config.setdefault("settle_seconds", 0)
    config.setdefault("action_timeout", 2)
    provider = provider or FakeProvider()
    controller = ComputerController(
        provider, llm, ComputerConfig(**config), domains=DomainPolicy.from_list(list(domains)),
        approval_pending=pending,
    )
    return controller, provider


def computer_registry(controller: ComputerController, *extra) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(ComputerTool(controller))
    for tool in extra:
        registry.register(tool)
    return registry


def act(controller: ComputerController, **arguments):
    """Validate, assess (as the permission check does) and run one computer call."""
    args = ComputerInput.model_validate(arguments)
    controller.assess(args)
    return controller.run(args)


def vision_reply(elements: list[dict], summary: str = "A desktop with a window.", **extra) -> GenerationResult:
    return GenerationResult(text=json.dumps({"summary": summary, "elements": elements, **extra}))


def screen_of(data: dict) -> dict:
    """The (untrusted-wrapped) screen view in a result, parsed back."""
    raw = data["screen"]
    body = raw.split(">>>\n", 1)[1].rsplit("\n<<<END_UNTRUSTED_CONTENT>>>", 1)[0]
    return json.loads(body)
