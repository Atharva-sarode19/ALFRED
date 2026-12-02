"""
The computer-interaction lifecycle (Phase 7).

`ComputerController` sits between the `computer` tool and a `ComputerProvider`. For every action it:

 1-2. receives a structured, schema-validated request from the agent (the tool's input model);
 3-4. resolves the target against the latest observation -- by element ref or exact visible label -- and
      refuses stale, missing, ambiguous, uncertain or disabled targets instead of guessing;
 5-7. validates the action (permitted site, permitted key, permitted application, limits) and classifies its
      risk for the existing permission system (`assess`, called through `BaseTool.permission_for` before
      anything runs; confirmation itself is the existing orchestrator / workflow approval flow);
   8. executes it through the provider, with a timeout, retrying only when the provider says it certainly
      did not happen;
9-10. observes the interface again and verifies the result (`verification.py`);
11-12. reports a structured result to the agent, which decides to continue, retry, ask or stop.

Safety rails: nothing runs while any approval is waiting anywhere in ALFRED (so an action can never click or
type an approval for itself); an identical consequential action is never repeated automatically when it may
already have taken effect; each request (one asyncio task: a chat turn or one workflow task) may perform at
most `max_actions_per_turn` actions; and `cancel()` stops the action in flight and refuses every further
action of the requests that were running.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import weakref
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Awaitable, TypeVar

from app.computer.models import (
    VERIFICATION_LABEL,
    Certainty,
    Observation,
    UIElement,
    Verification,
    clip,
)
from app.computer.policy import (
    READ_ONLY_KINDS,
    DomainPolicy,
    URLNotAllowed,
    classify,
    normalize_keys,
)
from app.computer.provider import (
    ActionNotPerformed,
    ActionRequest,
    ActionUncertain,
    ComputerProvider,
    ProviderError,
    ProviderResult,
    Target,
)
from app.computer.verification import VerificationResult, verify
from app.computer.vision import ScreenAnalysisError, analyse_screen, expectation_visible, looks_like_injection
from app.security.untrusted import wrap_untrusted
from app.services.llm import ImagePart, LLMProvider
from app.tools.base import PermissionLevel
from app.vision.images import ImageValidationError, prepare_image
from app.workflow.context import current_session_id

if TYPE_CHECKING:  # pragma: no cover
    from app.tools.computer_tool import ComputerInput

logger = logging.getLogger("alfred.computer")

T = TypeVar("T")
_RANK = {PermissionLevel.LOW: 0, PermissionLevel.MEDIUM: 1, PermissionLevel.HIGH: 2}
MAX_SCREENSHOT_BYTES = 40 * 1024 * 1024
MAX_SCREEN_CHARS = 12000
TARGETED_KINDS = frozenset({"click", "double_click", "move", "select"})

CANCELLED_MESSAGE = (
    "Cancelled by the user. Stop all computer actions for this request and tell the user the task was cancelled."
)
PAUSED_MESSAGE = (
    "Computer actions are paused because an approval is waiting for the user in ALFRED (in the conversation or a "
    "workflow). Nothing was done. Tell the user to answer or cancel that approval first."
)
_VERBS = {
    "observe": "Observe", "click": "Click", "double_click": "Double-click", "move": "Move to", "scroll": "Scroll",
    "type": "Type into", "press": "Press", "select": "Select", "navigate": "Open", "back": "Go back",
    "forward": "Go forward", "reload": "Reload", "switch_tab": "Switch to tab", "open_app": "Open app", "wait": "Wait",
}


@dataclass
class ComputerConfig:
    max_actions_per_turn: int = 20
    action_timeout: float = 15.0
    max_retries: int = 1
    settle_seconds: float = 0.6
    vision_mode: str = "auto"  # auto | always | never
    max_elements: int = 60
    confirm_all: bool = False
    allowed_apps: tuple[str, ...] = ()
    image_max_dimension: int = 3072


@dataclass
class Assessment:
    level: PermissionLevel
    description: str
    reason: str = ""


@dataclass
class Report:
    """What the tool hands back: `success` is False when nothing (effective) was done."""

    success: bool
    data: dict | None = None
    error: str | None = None
    activity: str | None = None


@dataclass
class _Resolved:
    element: UIElement | None = None
    target: Target | None = None
    estimated: bool = False
    problem: str | None = None


class _UserCancelled(Exception):
    pass


def _norm(text: str | None) -> str:
    return " ".join((text or "").split()).lower()


class ComputerController:
    def __init__(
        self,
        provider: ComputerProvider,
        llm: LLMProvider | None,
        config: ComputerConfig | None = None,
        *,
        domains: DomainPolicy | None = None,
        approval_pending: Callable[[], bool] | None = None,
    ):
        self.provider = provider
        self._llm = llm
        self.config = config or ComputerConfig()
        self.domains = domains or DomainPolicy()
        self._approval_pending = approval_pending or (lambda: False)
        self.observation: Observation | None = None
        self.last_error: str | None = None
        self._seq = itertools.count(1)
        self._lock: asyncio.Lock | None = None
        self._inflight: asyncio.Future | None = None
        # Per request (asyncio task): who is acting, who was cancelled, how many actions, the last action.
        self._active: weakref.WeakKeyDictionary[asyncio.Task, str] = weakref.WeakKeyDictionary()
        self._cancelled: weakref.WeakSet[asyncio.Task] = weakref.WeakSet()
        self._counts: weakref.WeakKeyDictionary[asyncio.Task, int] = weakref.WeakKeyDictionary()
        self._last: weakref.WeakKeyDictionary[asyncio.Task, tuple[tuple, Verification, int]] = weakref.WeakKeyDictionary()
        #: The permission level each call was checked at (approval is tied to exactly that level).
        self._assessed: OrderedDict[str, PermissionLevel] = OrderedDict()

    @property
    def environment(self) -> str:
        return self.provider.environment

    # ================================================================ permission side (sync, never raises)
    def assess(self, args: "ComputerInput") -> Assessment:
        """Risk and a speakable description of this exact call, against the current observation."""
        kind = args.action.value
        try:
            keys = normalize_keys(args.keys) if kind == "press" and args.keys else None
        except ValueError:
            keys = None
        resolved = self._resolve(args)
        if resolved.problem:
            # It cannot run as asked; execution refuses it without acting, so there is nothing to approve.
            assessment = Assessment(PermissionLevel.LOW, f"I can try to {_VERBS.get(kind, kind).lower()} on the screen")
        else:
            level, reason = self._classify(args, resolved, keys)
            assessment = Assessment(level, self._describe(args, resolved, keys, reason if level == PermissionLevel.HIGH else ""), reason)
        key = self._key(args)
        self._assessed[key] = assessment.level
        self._assessed.move_to_end(key)
        while len(self._assessed) > 256:
            self._assessed.popitem(last=False)
        return assessment

    def _classify(self, args: "ComputerInput", resolved: _Resolved, keys: str | None) -> tuple[PermissionLevel, str]:
        focused = self.observation.focused if self.observation is not None else None
        return classify(
            args.action.value,
            resolved.element,
            environment=self.environment,
            estimated=resolved.estimated,
            focused=focused,
            keys=keys,
            option=args.option,
            consequential=args.consequential,
            confirm_all=self.config.confirm_all,
        )

    @staticmethod
    def _key(args: "ComputerInput") -> str:
        return json.dumps(args.model_dump(mode="json"), sort_keys=True)

    def _describe(self, args: "ComputerInput", resolved: _Resolved, keys: str | None, reason: str) -> str:
        kind = args.action.value
        where = f" on {self.observation.context}" if self.observation is not None else ""
        el = resolved.element
        name = el.describe() if el is not None else "the marked point on the screen"
        if kind in ("click", "double_click"):
            text = f"I can {'double-click' if kind == 'double_click' else 'click'} {name}{where}"
        elif kind == "type":
            field = el or (self.observation.focused if self.observation else None)
            into = el.describe() if el is not None else "the focused field"
            if field is not None and field.sensitive:  # never repeat a password or card number aloud
                text = f"I can fill in {into}, a password or payment field,{where}"
            else:
                text = f"I can type \u201c{clip(args.text, 60)}\u201d into {into}{where}"
        elif kind == "press":
            text = f"I can press {keys or args.keys}{where}"
        elif kind == "select":
            text = f"I can choose \u201c{clip(args.option, 60)}\u201d in {name}{where}"
        elif kind == "navigate":
            text = f"I can open {clip(args.url, 120)}"
        elif kind == "open_app":
            text = f"I can open the application {clip(args.app, 60)}"
        elif kind == "reload":
            text = f"I can reload the page{where}"
        else:
            text = f"I can {_VERBS.get(kind, kind).lower()}{where}"
        if resolved.estimated and kind in ("click", "double_click", "type", "select"):
            text += " (its position is estimated from a screenshot)"
        return f"{text}; {reason}" if reason else text

    # ================================================================ target resolution
    def _stale(self, observation_id: str | None) -> str | None:
        obs = self.observation
        if obs is None:
            return "Nothing has been observed yet. Use the observe action first."
        if not observation_id:
            return f"An observation_id is required. Use the latest one ({obs.id}) and its element refs."
        if observation_id != obs.id:
            return (
                f"Observation {clip(observation_id, 16)} is out of date: the screen has been observed again since. "
                f"Use the element refs of the latest observation ({obs.id}), or observe again."
            )
        return None

    def _resolve(self, args: "ComputerInput") -> _Resolved:
        kind = args.action.value
        has_point = args.x is not None and args.y is not None
        targeted = kind in TARGETED_KINDS or bool(args.target) or has_point
        if not targeted:
            if kind in ("type", "press"):
                problem = self._stale(args.observation_id)
                if problem:
                    return _Resolved(problem=problem)
            return _Resolved()
        problem = self._stale(args.observation_id)
        if problem:
            return _Resolved(problem=problem)
        obs = self.observation
        assert obs is not None
        if has_point:
            if obs.screen_size is None:
                return _Resolved(problem="This observation has no screen geometry; use an element ref instead.")
            width, height = obs.screen_size
            point = (round(args.x / 1000 * width), round(args.y / 1000 * height))
            return _Resolved(element=self._element_at(obs, point), target=Target(point=point), estimated=True)
        if not args.target:
            return _Resolved(problem=f"'{kind}' needs a target: an element ref from the latest observation.")
        element = obs.element(args.target.strip())
        if element is None:
            candidates = self._matching(obs, args.target)
            if not candidates:
                return _Resolved(
                    problem="No element matching that target is on the screen. Observe again (scroll if needed), "
                    "or ask the user where it is."
                )
            if len(candidates) > 1:
                listing = wrap_untrusted("screen", "\n".join(c.line() for c in candidates[:8]), max_chars=2000)
                return _Resolved(
                    problem="That target is ambiguous: several elements match it. Use the ref of the intended one "
                    f"or ask the user which one they mean. Candidates:\n{listing}"
                )
            element = candidates[0]
        if element.certainty == Certainty.UNCERTAIN and kind not in ("move", "scroll"):
            return _Resolved(
                problem="That element was recognised with low confidence, so ALFRED will not act on it. Observe again "
                "with visual=true, or ask the user to point it out."
            )
        if element.disabled and kind in ("click", "double_click", "type", "select"):
            return _Resolved(problem="That element is disabled, so it cannot be used right now.")
        if element.source == "dom":
            return _Resolved(element=element, target=Target(ref=element.ref))
        if element.center is None:
            return _Resolved(problem="That element has no position; observe again.")
        return _Resolved(element=element, target=Target(point=element.center), estimated=True)

    @staticmethod
    def _matching(obs: Observation, target: str) -> list[UIElement]:
        wanted = _norm(target)
        if not wanted:
            return []
        exact = [e for e in obs.elements if _norm(e.label) == wanted]
        if exact or len(wanted) < 3:
            return exact
        return [e for e in obs.elements if wanted in _norm(e.label)]

    @staticmethod
    def _element_at(obs: Observation, point: tuple[int, int]) -> UIElement | None:
        x, y = point
        hits = [
            e for e in obs.elements
            if e.box is not None and e.box[0] <= x <= e.box[0] + e.box[2] and e.box[1] <= y <= e.box[1] + e.box[3]
        ]
        return min(hits, key=lambda e: e.box[2] * e.box[3]) if hits else None  # type: ignore[index]

    @staticmethod
    def _same_element(obs: Observation, original: UIElement) -> UIElement | None:
        """The element in a fresh observation that is unambiguously the one targeted before."""
        found = [e for e in obs.elements if e.signature() == original.signature() and e.certainty != Certainty.UNCERTAIN]
        return found[0] if len(found) == 1 else None

    # ================================================================ execution
    async def run(self, args: "ComputerInput") -> Report:
        task = asyncio.current_task()
        kind = args.action.value
        if task is not None:
            if task in self._cancelled:
                return self._cancelled_report(kind)
            self._active[task] = current_session_id.get() or ""
        try:
            if kind == "observe":
                return await self._observe_report(args.visual)
            return await self._act(args, task)
        except _UserCancelled:
            logger.info("Computer action '%s' cancelled by the user", kind)
            return self._cancelled_report(kind)

    async def _observe_report(self, visual: bool) -> Report:
        try:
            obs = await self._observe(visual=visual)
        except ProviderError as exc:
            return self._fail(f"The screen could not be observed: {exc}", f"Observe · {exc}")
        activity = f"Observe {obs.context} · {len(obs.elements)} elements"
        if obs.vision_used:
            activity += " · screenshot analysed"
        if obs.contains_instructions:
            activity += " · contains instructions addressed to an AI (ignored)"
        return Report(True, {"observation_id": obs.id, "screen": self._wrap(obs.view(max_elements=self.config.max_elements))}, activity=activity)

    async def _act(self, args: "ComputerInput", task: asyncio.Task | None) -> Report:
        kind = args.action.value
        verb = _VERBS.get(kind, kind)
        if kind not in self.provider.supported_actions:
            return self._fail(f"'{kind}' is not supported in the {self.environment} environment.", f"{verb} · not supported")
        if self._approval_pending():
            return self._fail(PAUSED_MESSAGE, f"{verb} · paused while an approval is waiting")
        if task is not None:
            count = self._counts.get(task, 0)
            if count >= self.config.max_actions_per_turn:
                return self._fail(
                    f"The limit of {self.config.max_actions_per_turn} computer actions for one request has been reached. "
                    "Stop here and tell the user what was done and what is left.",
                    f"{verb} · action limit reached",
                )
            self._counts[task] = count + 1

        url = keys = app = None
        try:
            if kind == "navigate":
                url = self.domains.check(args.url or "")
            if kind == "press":
                keys = normalize_keys(args.keys or "")
        except (URLNotAllowed, ValueError) as exc:
            return self._fail(f"Not done: {exc}", f"{verb} · not permitted")
        if kind == "open_app":
            app = next((a for a in self.config.allowed_apps if a.lower() == (args.app or "").strip().lower()), None)
            if app is None:
                return self._fail(
                    "That application is not one of the permitted applications (COMPUTER_ALLOWED_APPS).", f"{verb} · not permitted"
                )
        if kind == "type" and self.environment == "desktop" and not all(32 <= ord(c) < 127 for c in args.text or ""):
            return self._fail("On the desktop only plain single-line ASCII text can be typed.", f"{verb} · not permitted")

        resolved = self._resolve(args)
        if resolved.problem:
            return self._fail(resolved.problem, f"{verb} · not done: target not usable")
        level, _ = self._classify(args, resolved, keys)
        authorised = self._assessed.get(self._key(args), PermissionLevel.LOW)
        if _RANK[level] > _RANK[authorised]:
            return self._fail(
                "The screen changed since this action was checked, and it now needs a different approval. Observe "
                "again and request it again.",
                f"{verb} · not done: screen changed",
            )
        fingerprint = (
            kind, resolved.element.signature() if resolved.element else resolved.target and resolved.target.point,
            args.text, keys, args.option, url, app, self.observation.context if self.observation else None,
        )
        refusal = self._repeat_refusal(task, kind, fingerprint)
        if refusal:
            return self._fail(refusal, f"{verb} · not repeated")

        lock = self._lock = self._lock or asyncio.Lock()
        async with lock:
            return await self._perform(args, kind, resolved, url, keys, app, level, fingerprint, task)

    async def _perform(
        self,
        args: "ComputerInput",
        kind: str,
        resolved: _Resolved,
        url: str | None,
        keys: str | None,
        app: str | None,
        level: PermissionLevel,
        fingerprint: tuple,
        task: asyncio.Task | None,
    ) -> Report:
        before = self.observation
        summary = self._summary(kind, resolved, keys, url, app, args)
        request = ActionRequest(
            kind=kind, target=resolved.target, text=args.text, keys=keys, option=args.option, url=url,
            direction=args.direction.value, amount=args.amount, clear=args.clear, tab=args.tab, app=app,
            seconds=args.seconds,
        )
        uncertain: str | None = None
        result = ProviderResult()
        attempts = 0
        while True:
            self._check_cancelled()
            attempts += 1
            try:
                timeout = self.config.action_timeout + (args.seconds if kind == "wait" else 0)
                result = await self._call(self.provider.perform(request), timeout)
                break
            except _UserCancelled:
                return self._fail(
                    f"Cancelled by the user while the {kind} was in progress; it may or may not have happened. Stop all "
                    "computer actions for this request and tell the user the task was cancelled.",
                    f"{summary} · cancelled by you while in progress",
                )
            except ActionNotPerformed as exc:
                # It certainly did not happen, so trying again is safe -- within the retry limit and only when the
                # same element is still unambiguously there.
                if attempts > self.config.max_retries:
                    return self._fail(f"The action was not carried out: {exc}", f"{summary} · not done")
                logger.info("Computer action '%s' not performed (%s); retrying", kind, exc)
                try:
                    fresh = await self._observe()
                except ProviderError as observe_error:
                    return self._fail(f"The action was not carried out: {exc} ({observe_error})", f"{summary} · not done")
                if resolved.element is not None:
                    again = self._same_element(fresh, resolved.element)
                    if again is None:
                        return self._fail(
                            f"The action was not carried out: {exc} The element is no longer clearly identifiable; "
                            "check the new observation or ask the user.",
                            f"{summary} · not done",
                        )
                    resolved = _Resolved(
                        element=again,
                        target=Target(ref=again.ref) if again.source == "dom" else Target(point=again.center),
                        estimated=again.source != "dom",
                    )
                    if _RANK[self._classify(args, resolved, keys)[0]] > _RANK[level]:
                        return self._fail("The action was not carried out, and the screen changed; observe again.", f"{summary} · not done")
                    request.target = resolved.target
                await asyncio.sleep(min(1.0, self.config.settle_seconds))
            except ActionUncertain as exc:
                uncertain = str(exc)
                break
            except TimeoutError:
                if kind in READ_ONLY_KINDS:
                    return self._fail(f"The action timed out after {self.config.action_timeout:g} seconds.", f"{summary} · timed out")
                uncertain = f"It timed out after {self.config.action_timeout:g} seconds"
                break
            except ProviderError as exc:
                self.last_error = str(exc)
                return self._fail(f"The action could not be carried out: {exc}", f"{summary} · failed")

        # Observe again and verify (the result also becomes the new current observation).
        try:
            await asyncio.sleep(self.config.settle_seconds)
            self._check_cancelled()
            after: Observation | None = await self._observe()
        except ProviderError as exc:
            logger.warning("Observation after '%s' failed: %s", kind, exc)
            after = None
        except _UserCancelled:
            return self._fail(
                f"Cancelled by the user after the {kind} was carried out; its result was not checked. Stop all computer "
                "actions for this request and tell the user the task was cancelled.",
                f"{summary} · carried out, then cancelled by you",
            )
        if uncertain:
            outcome = VerificationResult(
                Verification.AMBIGUOUS, f"{uncertain}; it may or may not have happened. Check the new observation before doing anything else."
            )
        else:
            expect_seen = None
            if args.expect and after is not None and after.environment == "desktop" and after.screenshot and self._llm:
                expect_seen = await expectation_visible(self._llm, after.screenshot, args.expect)
            outcome = verify(
                kind, before, after, result, expect=args.expect, expect_seen=expect_seen, typed=args.text,
                clear=args.clear, option=args.option, element=resolved.element, requested_url=url,
            )
        if task is not None and kind not in READ_ONLY_KINDS:
            previous = self._last.get(task)
            repeats = previous[2] + 1 if previous and previous[0] == fingerprint else 0
            self._last[task] = (fingerprint, outcome.status, repeats)
        activity = f"{summary} · {self._context(after or before)} · {level.value} risk · {VERIFICATION_LABEL[outcome.status]}"
        data: dict = {
            "action": kind,
            "performed": True if not uncertain else "uncertain",
            "verification": outcome.status.value,
            "verification_note": outcome.note,
            "risk": level.value,
        }
        if result.detail:
            data["detail"] = result.detail
        if after is not None:
            data["observation_id"] = after.id
            view = after.view(max_elements=self.config.max_elements)
            if resolved.element is not None:
                view = {"acted_on": resolved.element.line(), **view}
            data["screen"] = self._wrap(view)
        if outcome.status == Verification.FAILED:
            return Report(
                False,
                error=(
                    f"The {kind} was carried out but did not take effect: {outcome.note} Do not repeat it blindly; "
                    f"reassess using the new observation or ask the user.\n{json.dumps(data, ensure_ascii=False)}"
                ),
                activity=activity,
            )
        return Report(True, data, activity=activity)

    def _repeat_refusal(self, task: asyncio.Task | None, kind: str, fingerprint: tuple) -> str | None:
        if task is None or kind in READ_ONLY_KINDS:
            return None
        previous = self._last.get(task)
        if previous is None or previous[0] != fingerprint:
            return None
        _, status, repeats = previous
        if status != Verification.FAILED:
            return (
                f"That exact action was just carried out (result: {VERIFICATION_LABEL[status].lower()}). It may already "
                "have taken effect, so it is not repeated automatically. Check the latest observation; if it really "
                "has to be done again, ask the user."
            )
        if repeats >= self.config.max_retries:
            return "That action has already been retried and still did not take effect. Stop and tell the user."
        return None

    # ================================================================ observation
    async def _observe(self, *, visual: bool = False) -> Observation:
        mode = self.config.vision_mode
        want_vision = self._llm is not None and mode != "never" and (
            visual or mode == "always" or self.environment == "desktop"
        )
        obs = await self._call(self.provider.observe(screenshot=want_vision or self.environment == "desktop"), self.config.action_timeout)
        if not want_vision and self._llm is not None and mode == "auto" and len(obs.elements) < 3:
            # Little structured information (a canvas app, an image-heavy page): look at the screenshot too.
            obs = await self._call(self.provider.observe(screenshot=True), self.config.action_timeout)
            want_vision = True
        obs.id = f"o{next(self._seq)}"
        if obs.screenshot_png:
            obs.screenshot = await asyncio.to_thread(self._image_part, obs.screenshot_png)
            if obs.screenshot is None:
                obs.notes.append("The screenshot could not be processed.")
        if want_vision and obs.screenshot is not None and obs.screen_size is not None and self._llm is not None:
            try:
                analysis = await analyse_screen(
                    self._llm, obs.screenshot, obs.screen_size, max_elements=min(40, self.config.max_elements)
                )
            except ScreenAnalysisError as exc:
                obs.notes.append(f"Visual analysis was not available: {exc}")
            else:
                obs.elements.extend(analysis.elements)
                obs.summary = analysis.summary or None
                obs.vision_used = True
                obs.contains_instructions = obs.contains_instructions or analysis.contains_instructions
                if analysis.elements:
                    obs.notes.append(
                        "Elements with refs starting 'v' were recognised in the screenshot: their positions are estimates."
                    )
        obs.contains_instructions = obs.contains_instructions or looks_like_injection(
            obs.title, obs.text, *(e.label for e in obs.elements)
        )
        self.observation = obs
        self.last_error = None
        return obs

    def _image_part(self, png: bytes) -> ImagePart | None:
        """The screenshot through the Phase 6 pipeline (validated, metadata-free, size-capped)."""
        try:
            image = prepare_image(png, "screenshot.png", max_bytes=MAX_SCREENSHOT_BYTES, max_dimension=self.config.image_max_dimension)
        except ImageValidationError as exc:
            logger.warning("Screenshot rejected by the image pipeline: %s", exc)
            return None
        return ImagePart(mime_type=image.mime_type, data=image.data)

    # ================================================================ cancellation
    async def _call(self, operation: Awaitable[T], timeout: float) -> T:
        """Run one provider operation with a timeout, so that `cancel()` can stop it while it is in flight."""
        self._check_cancelled()
        child = asyncio.ensure_future(asyncio.wait_for(operation, timeout))
        self._inflight = child
        try:
            return await child
        except asyncio.CancelledError:
            child.cancel()
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise  # the request itself is being cancelled (for example a workflow cancel): let it propagate
            raise _UserCancelled() from None
        finally:
            if self._inflight is child:
                self._inflight = None

    def _check_cancelled(self) -> None:
        task = asyncio.current_task()
        if task is not None and task in self._cancelled:
            raise _UserCancelled()

    def cancel(self) -> list[str]:
        """Stop the action in flight and refuse further actions of every request that was using the computer.

        Returns the conversation / workflow session ids that were stopped (a workflow's look like
        'workflow:<id>:<task>'). Requests that start afterwards are not affected."""
        owners: list[str] = []
        for task, owner in list(self._active.items()):
            if not task.done() and task not in self._cancelled:
                self._cancelled.add(task)
                owners.append(owner)
        inflight = self._inflight
        if inflight is not None and not inflight.done():
            inflight.cancel()
        return list(dict.fromkeys(owners))

    @property
    def busy(self) -> bool:
        return self._inflight is not None and not self._inflight.done()

    # ================================================================ reporting
    def _cancelled_report(self, kind: str) -> Report:
        return Report(False, error=CANCELLED_MESSAGE, activity=f"{_VERBS.get(kind, kind)} · cancelled by you")

    def _fail(self, message: str, activity: str) -> Report:
        return Report(False, error=message, activity=activity)

    @staticmethod
    def _wrap(view: dict) -> str:
        return wrap_untrusted("screen", json.dumps(view, ensure_ascii=False), max_chars=MAX_SCREEN_CHARS)

    def _context(self, obs: Observation | None) -> str:
        return obs.context if obs is not None else self.environment

    @staticmethod
    def _summary(kind: str, resolved: _Resolved, keys: str | None, url: str | None, app: str | None, args: "ComputerInput") -> str:
        verb = _VERBS.get(kind, kind)
        el = resolved.element
        name = el.describe() if el is not None else ("a point on the screen" if resolved.target and resolved.target.point else "")
        if kind in ("click", "double_click", "move", "type"):
            return f"{verb} {name or 'the focused element'}".rstrip()
        if kind == "select":
            return f"Select \u201c{clip(args.option, 30)}\u201d in {name}"
        if kind == "press":
            return f"Press {keys}"
        if kind == "navigate":
            return f"Open {clip(url, 80)}"
        if kind == "scroll":
            return f"Scroll {args.direction.value}" + (f" in {name}" if el is not None else "")
        if kind == "switch_tab":
            return f"Switch to tab {args.tab}"
        if kind == "open_app":
            return f"Open app {app}"
        if kind == "wait":
            return f"Wait {args.seconds:g}s"
        return verb

    def status(self) -> dict:
        obs = self.observation
        return {
            "enabled": True,
            **self.provider.status(),
            "busy": self.busy,
            "allowed_domains": list(self.domains.patterns),
            "allowed_apps": list(self.config.allowed_apps),
            "confirm_all_actions": self.config.confirm_all,
            "last_observation": {"id": obs.id, "context": obs.context} if obs is not None else None,
            "last_error": self.last_error,
        }

    async def close(self) -> None:
        try:
            await self.provider.close()
        except Exception:  # noqa: BLE001 - shutting down must not fail
            logger.warning("Closing the computer provider failed", exc_info=True)


def build_computer_controller(settings, llm: LLMProvider | None, *, approval_pending: Callable[[], bool] | None = None) -> ComputerController:
    """The controller for the configured provider (COMPUTER_PROVIDER). Nothing starts until the first action."""
    domains = DomainPolicy.from_list(settings.computer_allowed_domains)
    timeout = settings.computer_action_timeout
    if settings.computer_provider == "desktop":
        from app.computer.desktop import DesktopProvider

        provider: ComputerProvider = DesktopProvider()
    else:
        from app.computer.browser import PlaywrightBrowserProvider

        provider = PlaywrightBrowserProvider(
            domains=domains,
            headless=settings.computer_browser_headless,
            channel=settings.computer_browser_channel,
            viewport=settings.computer_viewport,
            start_url=settings.computer_start_url,
            max_elements=settings.computer_max_elements,
            timeout_ms=max(1000, (timeout - 1) * 1000),
        )
    config = ComputerConfig(
        max_actions_per_turn=settings.computer_max_actions_per_turn,
        action_timeout=float(timeout),
        max_retries=settings.computer_max_retries,
        settle_seconds=settings.computer_settle_ms / 1000,
        vision_mode=settings.computer_observation_vision,
        max_elements=settings.computer_max_elements,
        confirm_all=settings.computer_confirm_all_actions,
        allowed_apps=tuple(settings.computer_allowed_apps),
        image_max_dimension=settings.image_max_dimension,
    )
    return ComputerController(provider, llm, config, domains=domains, approval_pending=approval_pending)
