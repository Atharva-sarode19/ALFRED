"""
Controlled-browser provider (Phase 7), built on Playwright.

* An isolated browser: a fresh profile with no cookies, saved passwords or extensions of the user's own
  browser; downloads, service workers and permission prompts (camera, location, notifications) are off,
  file pickers are suppressed.
* Navigation is restricted: every main-frame navigation -- typed by ALFRED, triggered by a click, a redirect
  or a script -- is checked against the permitted websites (`DomainPolicy`) and stopped if it is outside them.
  Requests to loopback / private-network addresses are stopped unless explicitly permitted, so a page can
  never reach ALFRED's own API or other local services.
* Structured observation: interactive elements come from the DOM (role, label, state, form, region), each
  tagged with a `data-alfred-ref` attribute that actions use, so a click goes to exactly the element that
  was observed. Page JavaScript dialogs are dismissed (never accepted) and reported.
* Playwright runs on its own event loop in a background thread, so it works whatever loop the web server
  uses (including the selector loop uvicorn uses on Windows with --reload). Cancelling the awaiting call
  cancels the browser operation.

No CAPTCHA solving, no bypassing of logins, access controls or browser security.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
from collections.abc import Coroutine
from typing import Any, TypeVar

from app.computer.models import Certainty, Observation, UIElement
from app.computer.policy import DomainPolicy
from app.computer.provider import (
    ActionNotPerformed,
    ActionRequest,
    ActionUncertain,
    ComputerProvider,
    ProviderError,
    ProviderResult,
    ProviderUnavailable,
)

logger = logging.getLogger("alfred.computer.browser")
T = TypeVar("T")

REF_ATTRIBUTE = "data-alfred-ref"
INSTALL_HINT = (
    "Install it with: pip install -r requirements-computer.txt, then python -m playwright install chromium "
    "(or set COMPUTER_BROWSER_CHANNEL=chrome to use an installed Chrome)."
)

#: Runs inside the page. Tags the visible interactive elements and returns them with page facts.
EXTRACT_JS = r"""
(maxElements) => {
  const ATTR = "data-alfred-ref";
  document.querySelectorAll("[" + ATTR + "]").forEach((e) => e.removeAttribute(ATTR));
  const vw = window.innerWidth, vh = window.innerHeight;
  const clean = (s, n) => (s || "").replace(/\s+/g, " ").trim().slice(0, n);
  const INTERESTING = new Set(["button", "link", "textbox", "searchbox", "checkbox", "radio", "switch", "combobox",
    "listbox", "option", "tab", "menuitem", "menuitemcheckbox", "menuitemradio", "slider", "spinbutton", "treeitem"]);
  const implicitRole = (el) => {
    const tag = el.tagName.toLowerCase();
    if (tag === "a") return el.hasAttribute("href") ? "link" : null;
    if (tag === "button" || tag === "summary") return "button";
    if (tag === "select") return el.multiple ? "listbox" : "combobox";
    if (tag === "textarea") return "textbox";
    if (tag === "input") {
      const t = (el.getAttribute("type") || "text").toLowerCase();
      if (t === "hidden" || t === "file") return null;
      if (t === "checkbox" || t === "radio") return t;
      if (t === "range") return "slider";
      if (["submit", "button", "reset", "image"].includes(t)) return "button";
      if (t === "search") return "searchbox";
      return "textbox";
    }
    if (el.isContentEditable) return "textbox";
    return null;
  };
  const labelOf = (el) => {
    const tag = el.tagName.toLowerCase();
    const aria = el.getAttribute("aria-label");
    if (aria && aria.trim()) return aria;
    const by = el.getAttribute("aria-labelledby");
    if (by) {
      const t = by.split(/\s+/).map((id) => (document.getElementById(id) || {}).innerText || "").join(" ");
      if (t.trim()) return t;
    }
    if (el.labels && el.labels.length) {
      const t = Array.from(el.labels).map((l) => l.innerText).join(" ");
      if (t.trim()) return t;
    }
    if (tag === "input" && ["submit", "button", "reset"].includes((el.type || "").toLowerCase()) && el.value) return el.value;
    if (tag !== "select" && tag !== "textarea" && tag !== "input" && el.innerText && el.innerText.trim()) return el.innerText;
    for (const attr of ["placeholder", "title", "alt", "name"]) {
      const v = el.getAttribute(attr);
      if (v && v.trim()) return v;
    }
    const img = el.querySelector ? el.querySelector("img[alt]") : null;
    return img ? img.alt : "";
  };
  const regionOf = (el) => {
    const r = el.closest("nav,[role=navigation],header,[role=banner],footer,[role=contentinfo],aside,[role=complementary]," +
      "dialog,[role=dialog],[role=alertdialog],[role=search],form,main,[role=main]");
    if (!r) return null;
    const tag = r.tagName.toLowerCase(), role = r.getAttribute("role");
    if (tag === "nav" || role === "navigation") return "navigation";
    if (tag === "header" || role === "banner") return "header";
    if (tag === "footer" || role === "contentinfo") return "footer";
    if (tag === "aside" || role === "complementary") return "sidebar";
    if (tag === "dialog" || role === "dialog" || role === "alertdialog") return "dialog";
    if (role === "search") return "search";
    if (tag === "form") return "form";
    return "main";
  };
  const visible = (el, rect) => {
    if (rect.width < 2 || rect.height < 2) return false;
    if (rect.bottom < 0 || rect.right < 0 || rect.top > vh || rect.left > vw) return false;
    if (el.checkVisibility && !el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
    const st = getComputedStyle(el);
    return st.visibility !== "hidden" && st.display !== "none";
  };
  const box = (rect) => [Math.round(rect.left), Math.round(rect.top), Math.round(rect.width), Math.round(rect.height)];
  const out = [];
  let outside = 0;
  const nodes = document.querySelectorAll("a[href],button,input,textarea,select,summary,[role],[contenteditable='']," +
    "[contenteditable='true']");
  for (const el of nodes) {
    const role = (el.getAttribute("role") || "").toLowerCase().split(/\s+/)[0] || implicitRole(el);
    if (!role || !INTERESTING.has(role)) continue;
    const tag = el.tagName.toLowerCase();
    if (tag === "input" && (el.type || "").toLowerCase() === "file") continue;
    const rect = el.getBoundingClientRect();
    if (!visible(el, rect)) {
      if (rect.width >= 2 && rect.height >= 2 && (rect.top > vh || rect.bottom < 0)) outside++;
      continue;
    }
    if (out.length >= maxElements) { outside++; continue; }
    const type = tag === "input" ? (el.type || "text").toLowerCase() : null;
    const auto = (el.getAttribute("autocomplete") || "").toLowerCase();
    const sensitive = type === "password" || /cc-|current-password|new-password|one-time-code/.test(auto);
    let value = null;
    if (!sensitive) {
      if (tag === "select") value = Array.from(el.selectedOptions || []).map((o) => o.text).join(", ") || null;
      else if ((tag === "input" && !["checkbox", "radio", "submit", "button", "reset", "image"].includes(type)) || tag === "textarea") value = el.value || null;
      else if (el.isContentEditable) value = el.innerText || null;
    }
    let checked = null;
    if (type === "checkbox" || type === "radio") checked = !!el.checked;
    else if (el.hasAttribute("aria-checked")) checked = el.getAttribute("aria-checked") === "true";
    const form = el.form || el.closest("form");
    const btype = (el.getAttribute("type") || "").toLowerCase();
    const submits = !!form && ((tag === "button" && (!btype || btype === "submit")) || (tag === "input" && (type === "submit" || type === "image")));
    let host = null;
    if (tag === "a" && el.href) { try { host = new URL(el.href, location.href).host; } catch (e) { host = null; } }
    const ref = "e" + (out.length + 1);
    el.setAttribute(ATTR, ref);
    out.push({ ref, role, label: clean(labelOf(el), 120), value: value === null ? null : clean(value, 200), checked,
      disabled: !!el.disabled || el.getAttribute("aria-disabled") === "true", focused: el === document.activeElement,
      input_type: type, sensitive, in_form: !!form, submits, region: regionOf(el), href_host: host,
      options: tag === "select" ? Array.from(el.options).slice(0, 20).map((o) => clean(o.text, 60)) : [], box: box(rect) });
  }
  for (const d of document.querySelectorAll("dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true]")) {
    const rect = d.getBoundingClientRect();
    if (!visible(d, rect) || d.hasAttribute(ATTR)) continue;
    const ref = "e" + (out.length + 1);
    d.setAttribute(ATTR, ref);
    const heading = d.querySelector("h1,h2,h3,[role=heading]");
    out.push({ ref, role: "dialog", label: clean(d.getAttribute("aria-label") || (heading && heading.innerText) || d.innerText, 120),
      value: null, checked: null, disabled: false, focused: false, input_type: null, sensitive: false, in_form: false,
      submits: false, region: "dialog", href_host: null, options: [], box: box(rect) });
  }
  const layout = [];
  for (const [sel, name] of [["header,[role=banner]", "header"], ["nav,[role=navigation]", "navigation"],
    ["main,[role=main]", "main content"], ["aside,[role=complementary]", "sidebar"], ["footer,[role=contentinfo]", "footer"],
    ["[role=tablist]", "tab list"], ["[role=menu],[role=menubar]", "menu"]]) {
    if (document.querySelector(sel)) layout.push(name);
  }
  for (const f of Array.from(document.forms).slice(0, 5)) {
    const legend = f.querySelector("h1,h2,h3,legend");
    const name = f.getAttribute("aria-label") || (legend && legend.innerText) || f.getAttribute("name") || "";
    layout.push("form" + (name ? ": " + clean(name, 60) : ""));
  }
  for (const h of Array.from(document.querySelectorAll("h1,h2,h3")).slice(0, 12)) {
    if (visible(h, h.getBoundingClientRect())) layout.push(h.tagName.toLowerCase() + ": " + clean(h.innerText, 80));
  }
  const raw = document.body ? document.body.innerText || "" : "";
  const text = raw.replace(/[ \t\u00a0]+/g, " ").replace(/\s*\n\s*/g, "\n").trim().slice(0, 6000);
  return { url: location.href, title: document.title, elements: out, text, layout: Array.from(new Set(layout)),
    scroll: [Math.round(window.scrollX), Math.round(window.scrollY)], viewport: [vw, vh], outside };
}
"""

_CHECKED_JS = (
    "e => (e.type === 'checkbox' || e.type === 'radio') ? e.checked : "
    "(e.hasAttribute('aria-checked') ? e.getAttribute('aria-checked') === 'true' : null)"
)
_VALUE_JS = "e => e.isContentEditable ? e.innerText : (e.value === undefined ? null : e.value)"
_ACTIVE_VALUE_JS = "() => { const e = document.activeElement; return !e ? null : e.isContentEditable ? e.innerText : (e.value === undefined ? null : e.value); }"
_SELECTED_JS = "e => Array.from(e.selectedOptions || []).map(o => o.text).join(', ')"


class _LoopThread:
    """A private asyncio loop in a daemon thread (a Proactor loop on Windows, which Playwright needs)."""

    def __init__(self, name: str):
        self._name = name
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()

    def _ensure(self) -> asyncio.AbstractEventLoop:
        with self._guard:
            if self._loop is not None and self._thread is not None and self._thread.is_alive():
                return self._loop
            loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
            ready = threading.Event()

            def runner() -> None:
                asyncio.set_event_loop(loop)
                ready.set()
                loop.run_forever()

            thread = threading.Thread(target=runner, name=self._name, daemon=True)
            thread.start()
            ready.wait()
            self._loop, self._thread = loop, thread
            return loop

    async def run(self, coro: Coroutine[Any, Any, T]) -> T:
        future = asyncio.run_coroutine_threadsafe(coro, self._ensure())
        return await asyncio.wrap_future(future)

    def stop(self) -> None:
        with self._guard:
            loop, thread, self._loop, self._thread = self._loop, self._thread, None, None
        if loop is None or thread is None:
            return
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)
        if not thread.is_alive():
            loop.close()


def _short(exc: BaseException) -> str:
    text = str(exc).split("\n", 1)[0].replace("Error: ", "").strip()
    return (text[:157] + "...") if len(text) > 160 else text


class PlaywrightBrowserProvider(ComputerProvider):
    environment = "browser"
    name = "playwright"
    supported_actions = frozenset(
        {"click", "double_click", "move", "scroll", "type", "press", "select", "navigate", "back", "forward",
         "reload", "switch_tab", "wait"}
    )

    def __init__(
        self,
        *,
        domains: DomainPolicy,
        headless: bool = False,
        channel: str | None = None,
        viewport: tuple[int, int] = (1280, 800),
        start_url: str | None = None,
        max_elements: int = 60,
        timeout_ms: int = 10_000,
    ):
        self._domains = domains
        self._headless = headless
        self._channel = channel
        self._viewport = viewport
        self._start_url = start_url
        self._max_elements = max_elements
        self._timeout_ms = timeout_ms
        self._thread = _LoopThread("alfred-browser")
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._errors: tuple[type[BaseException], type[BaseException]] | None = None
        self._dialogs: list[str] = []
        self._notes: list[str] = []
        self._blocked: list[str] = []

    # ---- public (caller's loop) -------------------------------------------------
    async def start(self) -> None:
        await self._thread.run(self._ensure())

    async def observe(self, *, screenshot: bool) -> Observation:
        return await self._thread.run(self._observe(screenshot))

    async def perform(self, request: ActionRequest) -> ProviderResult:
        return await self._thread.run(self._perform(request))

    async def close(self) -> None:
        try:
            await self._thread.run(self._shutdown())
        except Exception:  # noqa: BLE001
            logger.warning("Browser shutdown failed", exc_info=True)
        finally:
            self._thread.stop()

    def status(self) -> dict:
        return {
            "provider": self.name, "environment": self.environment, "started": self._browser is not None,
            "headless": self._headless,
        }

    # ---- browser lifecycle (browser thread) -------------------------------------
    async def _ensure(self) -> Any:
        if self._page is not None and not self._page.is_closed() and self._browser is not None and self._browser.is_connected():
            return self._page
        if self._context is not None and self._browser is not None and self._browser.is_connected():
            pages = [p for p in self._context.pages if not p.is_closed()]
            if pages:
                self._page = pages[-1]
            else:
                self._page = None  # so the replacement tab is not reported as a tab the page opened
                self._page = await self._context.new_page()
                self._on_page(self._page)
                self._notes.append("The browser tab had been closed; a new one was opened.")
            return self._page
        try:
            from playwright.async_api import Error as PlaywrightError
            from playwright.async_api import TimeoutError as PlaywrightTimeout
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise ProviderUnavailable(f"The browser provider needs Playwright. {INSTALL_HINT}") from exc
        self._errors = (PlaywrightTimeout, PlaywrightError)
        restarted = self._browser is not None
        await self._shutdown(keep_playwright=True)
        try:
            if self._pw is None:
                self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(headless=self._headless, channel=self._channel)
            width, height = self._viewport
            self._context = await self._browser.new_context(
                viewport={"width": width, "height": height}, accept_downloads=False, service_workers="block"
            )
            await self._context.route("**/*", self._route)
            self._context.on("page", self._on_page)
            self._page = await self._context.new_page()
            self._on_page(self._page)
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001 - launch problems become a clear, actionable message
            logger.error("Could not start the controlled browser: %s", exc)
            await self._shutdown()
            raise ProviderUnavailable(f"The controlled browser could not be started ({_short(exc)}). {INSTALL_HINT}") from exc
        if restarted:
            self._notes.append("The browser had been closed; a new one was opened.")
        if self._start_url and self._domains.allows(self._start_url):
            try:
                await self._page.goto(self._start_url, wait_until="domcontentloaded", timeout=self._timeout_ms)
            except Exception as exc:  # noqa: BLE001 - an unreachable start page is not fatal
                self._notes.append(f"The start page could not be opened ({_short(exc)}).")
        return self._page

    async def _shutdown(self, *, keep_playwright: bool = False) -> None:
        for closer in (self._context, self._browser):
            if closer is not None:
                try:
                    await closer.close()
                except Exception:  # noqa: BLE001
                    pass
        self._context = self._browser = self._page = None
        if not keep_playwright and self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:  # noqa: BLE001
                pass
            self._pw = None

    def _on_page(self, page: Any) -> None:
        if getattr(page, "_alfred_hooked", False):
            return
        page._alfred_hooked = True
        page.on("dialog", self._on_dialog)
        page.on("filechooser", self._on_file_chooser)
        if self._page is not None and page is not self._page:
            self._notes.append("A new tab opened and is now the active tab.")
        self._page = page

    async def _on_dialog(self, dialog: Any) -> None:
        self._dialogs.append(f"A {dialog.type} dialog said: {dialog.message[:200]} (ALFRED dismissed it)")
        try:
            await dialog.dismiss()
        except Exception:  # noqa: BLE001
            pass

    def _on_file_chooser(self, _chooser: Any) -> None:
        self._notes.append("The page asked for a file; uploading files is not supported, so nothing was chosen.")

    async def _route(self, route: Any, request: Any) -> None:
        url = request.url
        try:
            main_frame = False
            if request.is_navigation_request():
                try:
                    main_frame = request.frame.parent_frame is None
                except Exception:  # noqa: BLE001 - a new tab's first navigation has no frame yet: it is top-level
                    main_frame = True
            allowed = self._domains.allows(url) if main_frame else self._domains.allows_subresource(url)
        except Exception:  # noqa: BLE001 - fail closed
            logger.warning("Could not check a browser request; it was blocked", exc_info=True)
            main_frame, allowed = True, False
        if allowed:
            await route.continue_()
            return
        if main_frame:
            from urllib.parse import urlsplit

            host = urlsplit(url).hostname or url[:60]
            self._blocked.append(host)
            logger.info("Blocked navigation to a site that is not permitted: %s", host)
        await route.abort("blockedbyclient")

    # ---- observation (browser thread) ---------------------------------------------
    async def _observe(self, screenshot: bool) -> Observation:
        page = await self._ensure()
        timeout_error, browser_error = self._errors or (TimeoutError, RuntimeError)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=self._timeout_ms)
        except timeout_error:
            self._notes.append("The page had not finished loading.")
        except browser_error as exc:
            raise ProviderError(f"The page could not be read ({_short(exc)}).") from exc
        data = None
        for _ in range(3):  # a navigation that is still committing destroys the script context; try again
            try:
                data = await page.evaluate(EXTRACT_JS, self._max_elements)
                break
            except browser_error as exc:
                if "closed" in str(exc).lower():
                    self._page = None
                    raise ProviderError("The browser window was closed.") from exc
                await asyncio.sleep(0.3)
        if data is None:
            raise ProviderError("The page could not be read (it kept changing).")
        png = None
        if screenshot:
            try:
                png = await page.screenshot(type="png", timeout=self._timeout_ms)
            except browser_error as exc:
                self._notes.append(f"No screenshot could be taken ({_short(exc)}).")
        pages = [p for p in self._context.pages if not p.is_closed()] if self._context is not None else [page]
        tabs = []
        for p in pages:
            try:
                tabs.append((await p.title()) or p.url)
            except browser_error:
                tabs.append(p.url)
        notes, self._notes = self._notes, []
        dialogs, self._dialogs = self._dialogs, []
        if data.get("outside"):
            notes.append(f"{data['outside']} more interactive elements are outside the visible area (scroll to reach them).")
        elements = [
            UIElement(
                ref=e["ref"], role=e["role"], label=e.get("label") or "", source="dom", certainty=Certainty.CLEAR,
                box=tuple(e["box"]) if e.get("box") else None, value=e.get("value"), checked=e.get("checked"),
                disabled=bool(e.get("disabled")), focused=bool(e.get("focused")), input_type=e.get("input_type"),
                sensitive=bool(e.get("sensitive")), in_form=bool(e.get("in_form")), submits=bool(e.get("submits")),
                region=e.get("region"), href_host=e.get("href_host"), options=list(e.get("options") or []),
            )
            for e in data.get("elements", [])
        ]
        return Observation(
            id="", environment="browser", elements=elements, url=data.get("url"), title=data.get("title"),
            tabs=tabs, active_tab=pages.index(page) if page in pages else 0, text=data.get("text") or "",
            layout=list(data.get("layout") or []), dialogs=dialogs, notes=notes,
            scroll=tuple(data["scroll"]) if data.get("scroll") else None,
            screen_size=tuple(data["viewport"]) if data.get("viewport") else self._viewport, screenshot_png=png,
        )

    # ---- actions (browser thread) ---------------------------------------------------
    async def _perform(self, request: ActionRequest) -> ProviderResult:
        page = await self._ensure()
        timeout_error, browser_error = self._errors or (TimeoutError, RuntimeError)
        self._blocked.clear()
        try:
            result = await self._dispatch(page, request)
        except timeout_error as exc:
            if request.kind in ("navigate", "back", "forward", "reload"):
                raise ActionUncertain("The page took too long to load") from exc
            raise ActionNotPerformed("The element did not become ready in time (it may be hidden or covered).") from exc
        except browser_error as exc:
            message = str(exc)
            if "ERR_BLOCKED_BY_CLIENT" in message:
                await self._leave_error_page(page)
                return ProviderResult(blocked=self._blocked[-1] if self._blocked else "a site that is not permitted")
            if "closed" in message.lower():
                self._page = None
                raise ProviderError("The browser window was closed.") from exc
            if "not attached" in message or "detached" in message or "not an <input>" in message:
                raise ActionNotPerformed("The element is no longer usable on the page.") from exc
            if request.kind == "navigate" and "net::ERR_" in message:
                raise ActionNotPerformed(f"The page could not be opened ({_short(exc)}).") from exc
            raise ActionUncertain(f"The browser reported a problem ({_short(exc)})") from exc
        if self._blocked:
            result.blocked = self._blocked[-1]
            await self._leave_error_page(page)
        return result

    async def _leave_error_page(self, page: Any) -> None:
        """A stopped navigation leaves the tab on the browser's error page: return to the page it came from."""
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=2000)
            if page.url.startswith("chrome-error://"):
                await page.go_back(wait_until="domcontentloaded", timeout=self._timeout_ms)
        except Exception:  # noqa: BLE001 - staying on the error page is harmless; the observation shows it
            logger.info("Could not return from the blocked-navigation error page")

    async def _dispatch(self, page: Any, request: ActionRequest) -> ProviderResult:
        t = self._timeout_ms
        target = request.target
        locator = None
        if target is not None and target.ref:
            locator = page.locator(f'[{REF_ATTRIBUTE}="{target.ref}"]')
            if await locator.count() == 0:
                raise ActionNotPerformed("The element is no longer on the page.")
        point = target.point if target is not None else None
        kind = request.kind

        if kind in ("click", "double_click"):
            if locator is not None:
                await (locator.dblclick(timeout=t) if kind == "double_click" else locator.click(timeout=t))
                return ProviderResult(checked_after=await self._read(locator, _CHECKED_JS))
            if point is None:
                raise ActionNotPerformed("There is nothing to click.")
            await (page.mouse.dblclick(*point) if kind == "double_click" else page.mouse.click(*point))
            return ProviderResult()
        if kind == "move":
            if locator is not None:
                await locator.hover(timeout=t)
                return ProviderResult(confirmed=True)
            await page.mouse.move(*point)
            return ProviderResult(confirmed=True)
        if kind == "scroll":
            width, height = self._viewport
            step = request.amount * (height if request.direction in ("up", "down") else width) * 0.8
            dx = step if request.direction == "right" else -step if request.direction == "left" else 0
            dy = step if request.direction == "down" else -step if request.direction == "up" else 0
            if locator is not None:
                await locator.hover(timeout=t)
            else:
                await page.mouse.move(*(point or (width // 2, height // 2)))
            await page.mouse.wheel(dx, dy)
            await asyncio.sleep(0.35)
            return ProviderResult()
        if kind == "type":
            text = request.text or ""
            if locator is not None:
                try:
                    if request.clear:
                        await locator.fill(text, timeout=t)
                    else:
                        await locator.click(timeout=t)
                        await page.keyboard.press("End")
                        await page.keyboard.type(text)
                except Exception as exc:  # noqa: BLE001 - a custom control that is not fillable: type into it
                    if self._errors and isinstance(exc, self._errors[0]):
                        raise
                    await locator.click(timeout=t)
                    if request.clear:
                        await page.keyboard.press("ControlOrMeta+a")
                    await page.keyboard.type(text)
                return ProviderResult(value_after=await self._read(locator, _VALUE_JS))
            if point is not None:
                await page.mouse.click(*point)
                if request.clear:
                    await page.keyboard.press("ControlOrMeta+a")
            await page.keyboard.type(text)
            return ProviderResult(value_after=await page.evaluate(_ACTIVE_VALUE_JS))
        if kind == "press":
            keys = _playwright_keys(request.keys or "")
            await (locator.press(keys, timeout=t) if locator is not None else page.keyboard.press(keys))
            return ProviderResult()
        if kind == "select":
            if locator is None or (await locator.evaluate("e => e.tagName.toLowerCase()")) != "select":
                raise ActionNotPerformed("That is not a standard drop-down; click it, then click the option instead.")
            option = request.option or ""
            try:
                await locator.select_option(label=option, timeout=t)
            except Exception:  # noqa: BLE001 - fall back to the option's value
                try:
                    await locator.select_option(value=option, timeout=t)
                except Exception as exc:  # noqa: BLE001
                    raise ActionNotPerformed("That option is not in the list.") from exc
            return ProviderResult(value_after=await self._read(locator, _SELECTED_JS))
        if kind == "navigate":
            await page.goto(request.url, wait_until="domcontentloaded", timeout=t)
            return ProviderResult()
        if kind in ("back", "forward"):
            response = await (page.go_back if kind == "back" else page.go_forward)(wait_until="domcontentloaded", timeout=t)
            if response is None and not self._blocked:
                return ProviderResult(detail=f"There was no page to go {kind} to.")
            return ProviderResult()
        if kind == "reload":
            await page.reload(wait_until="domcontentloaded", timeout=t)
            return ProviderResult()
        if kind == "switch_tab":
            pages = [p for p in self._context.pages if not p.is_closed()]
            if request.tab is None or not 0 <= request.tab < len(pages):
                raise ActionNotPerformed("There is no tab with that number.")
            self._page = pages[request.tab]
            await self._page.bring_to_front()
            return ProviderResult(confirmed=True)
        if kind == "wait":
            await asyncio.sleep(request.seconds)
            return ProviderResult()
        raise ActionNotPerformed(f"'{kind}' is not supported by the browser.")

    async def _read(self, locator: Any, script: str) -> Any:
        """Read a value back from the element; None if it has gone (for example after a navigation)."""
        try:
            return await locator.evaluate(script, timeout=2000)
        except Exception:  # noqa: BLE001
            return None


def _playwright_keys(keys: str) -> str:
    """Shortcuts work on every platform: Control+C / Meta+C both become ControlOrMeta+C."""
    parts = keys.split("+")
    if parts[0] in ("Control", "Meta") and len(parts[-1]) == 1:
        parts[0] = "ControlOrMeta"
    return "+".join(parts)
