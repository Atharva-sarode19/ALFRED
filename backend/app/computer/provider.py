"""
The computer-control provider abstraction (Phase 7).

`ComputerController` (and through it the `computer` tool) depends only on this interface, never on a
control library. A provider does two things: report what is on screen (`observe`) and carry out one
already validated, permission-checked, structured request (`perform`). It never decides whether an
action is allowed -- that happens before `perform` is called -- and it never runs shell commands on the
model's behalf.

Errors tell the controller whether the action happened, which decides whether a retry is safe:

* `ActionNotPerformed` -- definitely did not happen (element missing, not ready): may be retried.
* `ActionUncertain`    -- may or may not have happened: never repeated automatically.
* `ProviderUnavailable`-- the environment cannot be used (dependency missing, cannot start).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.computer.models import Observation


class ProviderError(RuntimeError):
    """A provider problem whose message is safe to show to the user and the model."""


class ProviderUnavailable(ProviderError):
    pass


class ActionNotPerformed(ProviderError):
    pass


class ActionUncertain(ProviderError):
    pass


@dataclass
class Target:
    """Where an action goes: a structured element (`ref`) or a point in provider coordinates."""

    ref: str | None = None
    point: tuple[int, int] | None = None


@dataclass
class ActionRequest:
    """One validated provider command. `kind` is one of the provider's `supported_actions`."""

    kind: str
    target: Target | None = None
    text: str | None = None
    keys: str | None = None  # normalised, e.g. "Control+A" (see policy.normalize_keys)
    option: str | None = None
    url: str | None = None
    direction: str = "down"
    amount: int = 1
    clear: bool = True
    tab: int | None = None
    app: str | None = None
    seconds: float = 1.0


@dataclass
class ProviderResult:
    detail: str = ""
    #: Read back after `type` / `select` (None when the provider cannot read it).
    value_after: str | None = None
    #: Read back after clicking a checkbox, radio or switch.
    checked_after: bool | None = None
    #: The provider could confirm the effect directly (cursor position, active tab).
    confirmed: bool | None = None
    #: A navigation to a site outside the allowlist was stopped (the URL host).
    blocked: str | None = None


class ComputerProvider(ABC):
    #: "browser" or "desktop".
    environment: str
    name: str
    supported_actions: frozenset[str]

    async def start(self) -> None:
        """Prepare the environment (idempotent). Raise ProviderUnavailable when it cannot be used."""

    @abstractmethod
    async def observe(self, *, screenshot: bool) -> Observation:
        """A fresh snapshot. `id` is left empty (the controller assigns it); `screenshot_png` when asked."""

    @abstractmethod
    async def perform(self, request: ActionRequest) -> ProviderResult:
        """Carry out one validated request; raise one of the errors above when it does not work."""

    async def close(self) -> None:
        """Release the environment (browser, threads). Safe to call more than once."""

    def status(self) -> dict:
        return {"provider": self.name, "environment": self.environment}
