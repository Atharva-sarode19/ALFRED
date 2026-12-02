"""
What computer actions are permitted, and how risky each one is (Phase 7).

Pure functions, so the rules can be tested exhaustively:

* `DomainPolicy` -- which websites the controlled browser may open (an allowlist; nothing by default).
  Loopback and private-network addresses are reachable only when listed explicitly, so a web page can
  never reach ALFRED's own API or other local services through the automation browser.
* `normalize_keys` -- the keyboard keys and shortcuts that may be pressed (an allowlist).
* `classify` -- the existing LOW / MEDIUM / HIGH permission level for one resolved action. The level
  feeds the existing confirmation system (`ToolRegistry.requires_confirmation`): HIGH always asks,
  MEDIUM asks unless REQUIRE_MEDIUM_CONFIRMATION=false. A target whose position is only estimated from a
  screenshot raises the level one step; the model can raise a level (`consequential`), never lower it.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.computer.models import UIElement
from app.tools.base import PermissionLevel

LOW, MEDIUM, HIGH = PermissionLevel.LOW, PermissionLevel.MEDIUM, PermissionLevel.HIGH


# ---------------------------------------------------------------- websites
class URLNotAllowed(ValueError):
    """The URL is malformed or outside the permitted sites. The message is safe to show."""


def normalize_url(raw: str) -> str:
    """An http(s) URL with a host and no embedded credentials; 'example.com' becomes 'https://example.com'."""
    text = (raw or "").strip()
    if not text:
        raise URLNotAllowed("No URL was given.")
    if "://" not in text and not text.lower().startswith(("javascript:", "data:", "file:", "about:", "chrome:", "blob:")):
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host = parts.hostname
        parts.port  # noqa: B018 - raises ValueError for an invalid port
    except ValueError as exc:
        raise URLNotAllowed("That URL is not valid.") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise URLNotAllowed("Only http and https addresses can be opened.")
    if not host:
        raise URLNotAllowed("That URL has no host name.")
    if parts.username or parts.password:
        raise URLNotAllowed("URLs with embedded user names or passwords are not opened.")
    return text


def _is_local(host: str) -> bool:
    host = host.strip("[]").lower()
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_link_local or address.is_reserved or address.is_unspecified


def _clean_entry(entry: str) -> str:
    entry = entry.strip().lower()
    if "://" in entry:
        entry = entry.split("://", 1)[1]
    return entry.split("/", 1)[0].strip()


@dataclass(frozen=True)
class DomainPolicy:
    """`patterns`: 'example.com' (and its subdomains), '*.example.com' (same), 'localhost:5173' (exact
    host and port), or '*' (any public website; never loopback or private addresses)."""

    patterns: tuple[str, ...] = ()

    @classmethod
    def from_list(cls, entries: list[str] | tuple[str, ...]) -> "DomainPolicy":
        return cls(tuple(p for p in (_clean_entry(e) for e in entries) if p))

    @property
    def configured(self) -> bool:
        return bool(self.patterns)

    def _explicit(self, host: str, port: int | None) -> bool:
        for pattern in self.patterns:
            if pattern == "*":
                continue
            name, _, pattern_port = pattern.partition(":")
            if pattern_port and (port is None or str(port) != pattern_port):
                continue
            name = name[2:] if name.startswith("*.") else name
            if host == name or (not _is_local(name) and host.endswith("." + name)):
                return True
        return False

    def allows(self, url: str) -> bool:
        """May the browser navigate its page to `url`?"""
        try:
            parts = urlsplit(normalize_url(url))
            host, port = (parts.hostname or "").lower(), parts.port
        except (URLNotAllowed, ValueError):
            return False
        if self._explicit(host, port):
            return True
        return "*" in self.patterns and not _is_local(host)

    def allows_subresource(self, url: str) -> bool:
        """Images, scripts and other requests a permitted page makes: anything but unlisted local addresses."""
        try:
            parts = urlsplit(url)
            host, port = (parts.hostname or "").lower(), parts.port
        except ValueError:
            return False
        if parts.scheme not in ("http", "https", "ws", "wss"):
            return parts.scheme in ("data", "blob")
        return not _is_local(host) or self._explicit(host, port)

    def check(self, url: str) -> str:
        """The normalised URL, or URLNotAllowed explaining why it may not be opened."""
        normalized = normalize_url(url)
        if not self.allows(normalized):
            host = urlsplit(normalized).hostname
            if not self.configured:
                raise URLNotAllowed(
                    "No websites are permitted yet. The user can list them in COMPUTER_ALLOWED_DOMAINS."
                )
            raise URLNotAllowed(f"'{host}' is not one of the permitted websites (COMPUTER_ALLOWED_DOMAINS).")
        return normalized


# ---------------------------------------------------------------- keys
_KEY_ALIASES = {
    "ctrl": "Control", "control": "Control", "cmd": "Meta", "command": "Meta", "meta": "Meta", "win": "Meta",
    "super": "Meta", "alt": "Alt", "option": "Alt", "shift": "Shift",
    "enter": "Enter", "return": "Enter", "tab": "Tab", "esc": "Escape", "escape": "Escape", "space": "Space",
    "spacebar": "Space", "backspace": "Backspace", "delete": "Delete", "del": "Delete",
    "up": "ArrowUp", "arrowup": "ArrowUp", "down": "ArrowDown", "arrowdown": "ArrowDown",
    "left": "ArrowLeft", "arrowleft": "ArrowLeft", "right": "ArrowRight", "arrowright": "ArrowRight",
    "pageup": "PageUp", "pagedown": "PageDown", "home": "Home", "end": "End",
}
NAVIGATION_KEYS = frozenset(
    {"Tab", "Shift+Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Escape", "PageUp", "PageDown", "Home", "End"}
)
EDITING_KEYS = frozenset({"Enter", "Space", "Backspace", "Delete"})
#: select all, copy, paste, cut, undo, redo, find
SHORTCUT_LETTERS = frozenset("acvxzyf")
ALLOWED_KEYS_TEXT = (
    "Tab, Shift+Tab, arrows, Escape, PageUp, PageDown, Home, End, Enter, Space, Backspace, Delete, and "
    "Control/Meta with A, C, V, X, Z, Y or F (Control+Shift+Z for redo)"
)


def normalize_keys(raw: str) -> str:
    """Canonical form ('ctrl+a' -> 'Control+a'); ValueError for anything outside the allowlist."""
    tokens = [t.strip() for t in (raw or "").replace(" ", "").split("+")]
    if not tokens or any(not t for t in tokens):
        raise ValueError(f"'{raw}' is not a key. Allowed: {ALLOWED_KEYS_TEXT}.")
    names = [_KEY_ALIASES.get(t.lower(), t.lower() if len(t) == 1 and t.isalpha() else t) for t in tokens]
    *modifiers, key = names
    combo = "+".join(names)
    if not modifiers and key in NAVIGATION_KEYS | EDITING_KEYS:
        return key
    if combo == "Shift+Tab":
        return combo
    mods = set(modifiers)
    if len(modifiers) == len(mods) and len(key) == 1 and key in SHORTCUT_LETTERS:
        if len(mods) == 1 and mods <= {"Control", "Meta"}:
            return combo
        if key == "z" and len(mods) == 2 and "Shift" in mods and mods & {"Control", "Meta"}:
            return f"{next(iter(mods - {'Shift'}))}+Shift+z"
    raise ValueError(f"The key '{raw}' is not permitted. Allowed: {ALLOWED_KEYS_TEXT}.")


# ---------------------------------------------------------------- risk
#: Words on a control that mean sending, publishing, paying, deleting, or changing an account or security.
HIGH_RISK_WORDS = re.compile(
    r"\b(send|submit|post|publish|tweet|buy|purchase|place\s+order|order\s+now|checkout|check\s+out|pay|payment|"
    r"donate|subscribe|unsubscribe|transfer|withdraw|deposit|delete|remove|erase|trash|destroy|wipe|discard|"
    r"reset|deactivate|close\s+account|cancel\s+(?:subscription|order|account|membership|plan)|sign\s*out|log\s*out|"
    r"password|security|two[-\s]factor|2fa|authori[sz]e|grant|allow|accept|agree|confirm|approve|install|"
    r"uninstall|upgrade|book|reserve)\b",
    re.IGNORECASE,
)
_SEARCH_WORDS = re.compile(r"\b(search|find|go|filter|look\s*up)\b", re.IGNORECASE)
#: Controls that only open or show something (navigation inside permitted sites).
NAVIGATIONAL_ROLES = frozenset({"link", "tab", "menuitem", "treeitem", "heading"})
READ_ONLY_KINDS = frozenset({"observe", "wait", "scroll", "move", "back", "forward", "switch_tab", "navigate"})
_ESCALATED_BY_ESTIMATE = frozenset({"click", "double_click", "type", "select", "press"})


def raise_level(level: PermissionLevel) -> PermissionLevel:
    return MEDIUM if level == LOW else HIGH


def high_risk_text(*texts: str | None) -> bool:
    return any(text and HIGH_RISK_WORDS.search(text) for text in texts)


def classify(
    kind: str,
    element: UIElement | None,
    *,
    environment: str,
    estimated: bool = False,
    focused: UIElement | None = None,
    keys: str | None = None,
    option: str | None = None,
    consequential: bool = False,
    confirm_all: bool = False,
) -> tuple[PermissionLevel, str]:
    """The permission level for one resolved action, and a short reason (shown in confirmations)."""
    level, reason = _base(kind, element, environment=environment, focused=focused, keys=keys, option=option)
    if estimated and kind in _ESCALATED_BY_ESTIMATE:
        level, reason = raise_level(level), "its position is estimated from a screenshot"
    if consequential and level != HIGH:
        level, reason = HIGH, "it may have consequences that are hard to undo"
    if confirm_all and kind not in ("observe", "wait") and level != HIGH:
        level, reason = HIGH, "every computer action asks first (COMPUTER_CONFIRM_ALL_ACTIONS)"
    return level, reason


def _base(
    kind: str,
    element: UIElement | None,
    *,
    environment: str,
    focused: UIElement | None,
    keys: str | None,
    option: str | None,
) -> tuple[PermissionLevel, str]:
    desktop = environment == "desktop"
    if kind in READ_ONLY_KINDS:
        return LOW, "it only looks or moves around"
    if kind == "reload":
        return MEDIUM, "reloading can resubmit a form"
    if kind == "open_app":
        return MEDIUM, "it opens or switches an application"
    if kind == "press":
        if keys in NAVIGATION_KEYS:
            return LOW, "it only moves focus or scrolls"
        if desktop:
            return HIGH, "keyboard input on the desktop goes to whatever has focus"
        if keys == "Enter" and focused is not None and focused.in_form:
            return HIGH, "pressing Enter here may submit a form"
        return MEDIUM, "it can change content"
    if kind == "type":
        field = element or focused
        if field is not None and field.sensitive:
            return HIGH, "it fills a password or payment field"
        if desktop:
            return HIGH, "keyboard input on the desktop goes to whatever has focus"
        return MEDIUM, "it fills in a form field"
    label = element.label if element else ""
    if kind == "select":
        if high_risk_text(label, option):
            return HIGH, "the option may change an account, payment or security setting"
        return MEDIUM, "it changes a setting or form value"
    # click / double_click
    if element is None:
        return MEDIUM, "what is at that position is not known"
    if high_risk_text(label):
        return HIGH, "it may send, buy, delete or change an account or security setting"
    if element.submits and not _SEARCH_WORDS.search(label):
        return HIGH, "it submits a form"
    if element.role in NAVIGATIONAL_ROLES:
        return LOW, "it only opens or shows something"
    return MEDIUM, "it can change something"
