"""Phase 7: permitted websites, permitted keys and the risk of each computer action (pure rules)."""

import pytest

from app.computer.models import Certainty, UIElement
from app.computer.policy import DomainPolicy, URLNotAllowed, classify, normalize_keys, normalize_url
from app.tools.base import PermissionLevel

LOW, MEDIUM, HIGH = PermissionLevel.LOW, PermissionLevel.MEDIUM, PermissionLevel.HIGH


def el(role="button", label="OK", **kw) -> UIElement:
    return UIElement(ref="e1", role=role, label=label, **kw)


# ---------------------------------------------------------------- websites
def test_nothing_is_permitted_by_default():
    policy = DomainPolicy.from_list([])
    assert not policy.allows("https://example.com")
    with pytest.raises(URLNotAllowed, match="No websites are permitted"):
        policy.check("example.com")


def test_listed_domains_and_their_subdomains_are_permitted():
    policy = DomainPolicy.from_list(["example.com", "*.wikipedia.org", "https://docs.python.org/3/"])
    assert policy.allows("https://example.com/a") and policy.allows("http://www.example.com")
    assert policy.allows("https://en.wikipedia.org/wiki/X") and policy.allows("https://docs.python.org/3/library")
    assert not policy.allows("https://example.com.evil.net") and not policy.allows("https://notexample.com")
    assert policy.check("example.com/path") == "https://example.com/path"


def test_only_http_and_https_are_ever_opened():
    policy = DomainPolicy.from_list(["*"])
    for bad in ("javascript:alert(1)", "file:///etc/passwd", "data:text/html,hi", "chrome://settings", "about:blank", "ftp://example.com"):
        assert not policy.allows(bad)
        with pytest.raises(URLNotAllowed):
            normalize_url(bad)
    with pytest.raises(URLNotAllowed, match="embedded"):
        normalize_url("https://user:pass@example.com")


def test_wildcard_never_reaches_local_or_private_addresses():
    policy = DomainPolicy.from_list(["*"])
    assert policy.allows("https://example.org")
    for local in ("http://localhost:8000/api/chat/confirm", "http://127.0.0.1:8000", "http://10.0.0.5", "http://192.168.1.1",
                  "http://[::1]:8000", "http://printer.local", "http://169.254.169.254/latest/meta-data"):
        assert not policy.allows(local), local
        assert not policy.allows_subresource(local), local
    assert policy.allows_subresource("https://cdn.example.net/app.js") and policy.allows_subresource("data:image/png;base64,AA")


def test_a_local_address_is_reachable_only_when_listed_exactly():
    policy = DomainPolicy.from_list(["localhost:5173"])
    assert policy.allows("http://localhost:5173/") and policy.allows_subresource("http://localhost:5173/main.js")
    assert not policy.allows("http://localhost:8000/") and not policy.allows_subresource("http://localhost:8000/api/chat/confirm")


# ---------------------------------------------------------------- keys
@pytest.mark.parametrize(
    "raw, expected",
    [("enter", "Enter"), ("Return", "Enter"), ("TAB", "Tab"), ("shift+tab", "Shift+Tab"), ("ctrl+a", "Control+a"),
     ("Cmd+C", "Meta+c"), ("Control+V", "Control+v"), ("esc", "Escape"), ("down", "ArrowDown"), ("ctrl+shift+z", "Control+Shift+z")],
)
def test_permitted_keys_are_normalised(raw, expected):
    assert normalize_keys(raw) == expected


@pytest.mark.parametrize("raw", ["alt+f4", "cmd+q", "ctrl+w", "ctrl+alt+delete", "F5", "a", "meta+space", "ctrl+t", "", "ctrl+"])
def test_other_keys_and_shortcuts_are_refused(raw):
    with pytest.raises(ValueError, match="not"):
        normalize_keys(raw)


# ---------------------------------------------------------------- risk
def test_looking_scrolling_and_navigating_are_low_risk():
    for kind in ("observe", "wait", "scroll", "move", "back", "forward", "switch_tab", "navigate"):
        assert classify(kind, None, environment="browser")[0] == LOW


def test_opening_non_sensitive_elements_is_low_and_ordinary_controls_are_medium():
    assert classify("click", el("link", "Pricing"), environment="browser")[0] == LOW
    assert classify("click", el("tab", "Details"), environment="browser")[0] == LOW
    assert classify("click", el("button", "Show more"), environment="browser")[0] == MEDIUM
    assert classify("click", el("checkbox", "Dark mode"), environment="browser")[0] == MEDIUM
    assert classify("type", el("textbox", "Name"), environment="browser")[0] == MEDIUM
    assert classify("select", el("combobox", "Size"), environment="browser", option="Large")[0] == MEDIUM


@pytest.mark.parametrize(
    "label", ["Send", "Post", "Publish now", "Buy now", "Place order", "Checkout", "Pay 42.00", "Delete account",
              "Remove", "Transfer funds", "Change password", "Sign out", "Confirm purchase", "Allow access", "Unsubscribe"],
)
def test_sending_buying_deleting_and_account_or_security_changes_are_high(label):
    assert classify("click", el("button", label), environment="browser")[0] == HIGH
    assert classify("click", el("link", label), environment="browser")[0] == HIGH  # the label wins over the role


def test_submitting_a_form_is_high_unless_it_is_a_search():
    assert classify("click", el("button", "Continue", in_form=True, submits=True), environment="browser")[0] == HIGH
    assert classify("click", el("button", "Search", in_form=True, submits=True), environment="browser")[0] == MEDIUM


def test_password_and_payment_fields_are_high():
    secret = el("textbox", "Password", sensitive=True, input_type="password")
    assert classify("type", secret, environment="browser")[0] == HIGH
    assert classify("type", None, environment="browser", focused=secret)[0] == HIGH


def test_keys():
    form_field = el("textbox", "Message", in_form=True)
    assert classify("press", None, environment="browser", keys="Tab")[0] == LOW
    assert classify("press", None, environment="browser", keys="Control+a")[0] == MEDIUM
    assert classify("press", None, environment="browser", keys="Enter")[0] == MEDIUM
    assert classify("press", None, environment="browser", keys="Enter", focused=form_field)[0] == HIGH


def test_desktop_keyboard_input_always_asks():
    assert classify("type", None, environment="desktop")[0] == HIGH
    assert classify("press", None, environment="desktop", keys="Enter")[0] == HIGH
    assert classify("press", None, environment="desktop", keys="PageDown")[0] == LOW


def test_an_estimated_position_raises_the_level_one_step():
    link = el("link", "Docs", source="vision", certainty=Certainty.ESTIMATED)
    assert classify("click", link, environment="desktop", estimated=True)[0] == MEDIUM
    assert classify("click", el("button", "Apply"), environment="desktop", estimated=True)[0] == HIGH
    assert classify("click", None, environment="desktop", estimated=True)[0] == HIGH  # unknown point
    assert classify("scroll", None, environment="desktop", estimated=True)[0] == LOW  # looking never escalates


def test_the_model_can_raise_a_level_but_never_lower_one():
    assert classify("click", el("link", "Pricing"), environment="browser", consequential=True)[0] == HIGH
    assert classify("click", el("button", "Delete"), environment="browser", consequential=False)[0] == HIGH


def test_confirm_all_makes_everything_but_looking_ask():
    assert classify("scroll", None, environment="browser", confirm_all=True)[0] == HIGH
    assert classify("click", el("link", "Pricing"), environment="browser", confirm_all=True)[0] == HIGH
    assert classify("observe", None, environment="browser", confirm_all=True)[0] == LOW
