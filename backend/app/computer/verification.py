"""
Did a computer action take effect? (Phase 7)

The controller observes the interface again after every action and asks `verify` to compare the two
observations. The answer is one of five statuses, chosen conservatively -- an action is never called
successful just because no error was raised:

* verified            -- direct evidence: the field holds the typed text, the checkbox flipped, the expected
                         text is now visible, the requested page opened, the view scrolled.
* probably_successful -- the screen changed the way an action like this usually changes it, but nothing
                         confirms the specific outcome.
* unverified          -- no evidence either way (nothing visible changed, or the screen could not be read).
* failed              -- evidence that it did not work (wrong value, the expected text is absent and nothing
                         changed, the page was blocked).
* ambiguous           -- something changed, but not in the expected way.

Notes are ALFRED's own wording; they never quote screen content.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.computer.models import Observation, UIElement, Verification
from app.computer.provider import ProviderResult

V = Verification
#: Share of (downscaled, grey) pixels that must differ before a desktop screen counts as changed.
PIXEL_CHANGE_THRESHOLD = 0.001


@dataclass
class VerificationResult:
    status: Verification
    note: str


def _norm(text: str | None) -> str:
    return " ".join((text or "").split()).lower()


def text_visible(observation: Observation, expectation: str) -> bool:
    needle = _norm(expectation)
    if not needle:
        return False
    haystack = [observation.title, observation.url, observation.text, observation.summary, *observation.dialogs]
    for e in observation.elements:
        haystack.append(e.label)
        if not e.sensitive:
            haystack.append(e.value)
    return any(needle in _norm(part) for part in haystack if part)


def pixel_change(before: bytes | None, after: bytes | None) -> float | None:
    """Share of pixels that visibly differ between two screenshots (None when they cannot be compared)."""
    if not before or not after:
        return None
    from PIL import Image, ImageChops

    try:
        first, second = (Image.open(io.BytesIO(data)).convert("L") for data in (before, after))
    except Exception:  # noqa: BLE001 - an unreadable screenshot just means "cannot compare"
        return None
    if first.size != second.size:
        return 1.0
    if first.width > 640:
        size = (640, max(1, round(first.height * 640 / first.width)))
        first, second = first.resize(size), second.resize(size)
    diff = ImageChops.difference(first, second).point(lambda v: 255 if v > 24 else 0)
    return diff.histogram()[255] / (diff.width * diff.height)


def _screenshot_bytes(observation: Observation) -> bytes | None:
    if observation.screenshot_png:
        return observation.screenshot_png
    return observation.screenshot.data if observation.screenshot is not None and observation.screenshot.data else None


def screen_changed(before: Observation, after: Observation) -> bool:
    """Browser: the structured page content differs. Desktop: the screenshots differ visibly."""
    if before.environment == "browser":
        return before.signature() != after.signature()
    if (before.app, before.title) != (after.app, after.title):
        return True
    share = pixel_change(_screenshot_bytes(before), _screenshot_bytes(after))
    return share is not None and share > PIXEL_CHANGE_THRESHOLD


def _same_site(requested: str | None, actual: str | None) -> bool:
    if not requested or not actual:
        return False
    requested, actual = requested.lower(), actual.lower()
    return actual == requested or actual.endswith("." + requested) or requested.endswith("." + actual)


def verify(
    kind: str,
    before: Observation | None,
    after: Observation | None,
    result: ProviderResult,
    *,
    expect: str | None = None,
    expect_seen: bool | None = None,
    typed: str | None = None,
    clear: bool = True,
    option: str | None = None,
    element: UIElement | None = None,
    requested_url: str | None = None,
) -> VerificationResult:
    if result.blocked:
        return VerificationResult(V.FAILED, f"The browser stopped a page outside the permitted websites ({result.blocked}).")
    if after is None:
        return VerificationResult(V.UNVERIFIED, "The screen could not be observed afterwards, so the result is not known.")
    if expect and expect_seen is None and after.environment == "browser":
        expect_seen = text_visible(after, expect)
    changed = before is None or screen_changed(before, after)

    if kind == "wait":
        return VerificationResult(V.VERIFIED, "Waited, then observed the screen again.")
    if kind == "move":
        return (
            VerificationResult(V.VERIFIED, "The pointer is at the requested position.")
            if result.confirmed
            else VerificationResult(V.PROBABLY, "The pointer was moved.")
        )
    if kind == "switch_tab":
        return (
            VerificationResult(V.VERIFIED, "The requested tab is now active.")
            if result.confirmed
            else VerificationResult(V.UNVERIFIED, "Could not confirm which tab is active.")
        )
    if kind == "navigate":
        requested = urlsplit(requested_url).hostname if requested_url else None
        if not _same_site(requested, after.host):
            return VerificationResult(V.AMBIGUOUS, f"The browser ended up on a different site ({after.host or 'unknown'}).")
        if expect and not expect_seen:
            return VerificationResult(V.AMBIGUOUS, "The page opened, but the expected content was not found on it.")
        return VerificationResult(V.VERIFIED, "The requested page is open.")
    if kind == "type":
        if result.value_after is not None and typed is not None:
            value, wanted = _norm(result.value_after), _norm(typed)
            ok = value == wanted if clear else value.endswith(wanted)
            hidden = element is not None and element.sensitive
            if ok:
                return VerificationResult(V.VERIFIED, "The field was filled." if hidden else "The field now contains the typed text.")
            return VerificationResult(V.FAILED, "The field does not contain the typed text.")
        return _by_change(changed, "The screen changed after typing.", "Nothing visible changed after typing.")
    if kind == "select":
        if result.value_after is not None and option is not None:
            if _norm(result.value_after) == _norm(option):
                return VerificationResult(V.VERIFIED, "The option is selected.")
            return VerificationResult(V.FAILED, "A different option is selected.")
        return _by_change(changed, "The screen changed.", "Nothing visible changed.")
    if kind == "scroll":
        if after.environment == "browser" and before is not None and before.scroll is not None:
            if before.scroll != after.scroll:
                return VerificationResult(V.VERIFIED, "The view scrolled.")
            return VerificationResult(V.UNVERIFIED, "The view did not move; it may already be at the end.")
        return _by_change(changed, "The screen moved.", "Nothing visible changed; it may already be at the end.")
    if (
        kind == "click"
        and element is not None
        and element.checked is not None
        and result.checked_after is not None
        and element.role in ("checkbox", "radio", "switch")
    ):
        flipped = result.checked_after is True if element.role == "radio" else result.checked_after != element.checked
        if flipped:
            return VerificationResult(V.VERIFIED, f"It is now {'checked' if result.checked_after else 'unchecked'}.")
        return VerificationResult(V.FAILED, "Its state did not change.")
    # click, double_click, press, back, forward, reload, open_app
    if expect and expect_seen is True:
        return VerificationResult(V.VERIFIED, "The expected result is visible.")
    if expect and expect_seen is False:
        if changed:
            return VerificationResult(V.AMBIGUOUS, "The screen changed, but the expected result is not visible.")
        return VerificationResult(V.FAILED, "Nothing changed and the expected result is not visible.")
    return _by_change(
        changed, "The screen changed after the action.", "Nothing visible changed; the action may not have had an effect."
    )


def _by_change(changed: bool, yes: str, no: str) -> VerificationResult:
    return VerificationResult(V.PROBABLY, yes) if changed else VerificationResult(V.UNVERIFIED, no)
