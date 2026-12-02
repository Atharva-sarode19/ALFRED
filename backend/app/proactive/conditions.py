"""
Monitored conditions for proactive tasks (Phase 8).

Each condition type is a `ConditionEvaluator`: a typed parameter model, a human description, and an `evaluate()`
that looks at the world once and says whether the condition holds. The scheduler never needs to change to add one:
subclass `ConditionEvaluator` and call `register_condition()`.

Evaluators never call the language model. Those that need outside data go through the existing `ToolRegistry`
(so the allowlist, argument validation and error handling apply) and may only use read-only (LOW) tool calls.
Edge triggering, cooldowns and failure limits are the service's job, not the evaluator's.

Implemented: `workflow_status`, `task_status` (Phase 4 tracked tasks), `weather` (Open-Meteo via the `weather`
tool), `web_results` (new results for a web search via the `web_search` tool) and `reminder_due` (Phase 3
reminders coming due).
"""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import BaseModel, Field, ValidationError

from app.tools.base import PermissionLevel

if TYPE_CHECKING:  # pragma: no cover
    from app.database.sqlite_store import SQLiteStore
    from app.memory.coordinator import MemoryCoordinator
    from app.tools.registry import ToolRegistry
    from app.workflow.engine import WorkflowEngine


class ConditionError(RuntimeError):
    """A check could not be completed (message is safe to show). Counts as a monitoring failure."""


class ConditionConfigError(ValueError):
    """The condition's type or parameters are invalid (message is safe to show)."""


@dataclass
class ConditionContext:
    """What evaluators may read. Everything is optional: an evaluator that needs a missing part fails clearly."""

    tools: "ToolRegistry | None" = None
    engine: "WorkflowEngine | None" = None
    memory: "MemoryCoordinator | None" = None
    store: "SQLiteStore | None" = None


@dataclass
class ConditionResult:
    met: bool
    #: Written by ALFRED from numbers and its own labels: safe to put into a workflow request.
    summary: str
    #: May contain outside text (result titles, reminder titles): shown to the user, never sent as instructions.
    details: str = ""
    #: Changes when a *new* occurrence happens while the condition stays true (e.g. a different set of new results).
    fingerprint: str | None = None
    #: Remembered for the next check (baselines).
    data: dict[str, Any] = field(default_factory=dict)


class ConditionEvaluator(ABC):
    type: ClassVar[str]
    label: ClassVar[str]
    description: ClassVar[str]
    params_model: ClassVar[type[BaseModel]]
    #: Calls an outside service: the minimum check interval is PROACTIVE_MIN_INTERVAL_MINUTES.
    external: ClassVar[bool] = False
    #: Fires once, then the task is complete (e.g. "when this workflow finishes").
    one_shot: ClassVar[bool] = False

    def parse(self, params: dict[str, Any]) -> BaseModel:
        try:
            return self.params_model.model_validate(params or {})
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'params'}: {e['msg']}" for e in exc.errors())
            raise ConditionConfigError(f"Invalid parameters for '{self.type}': {problems}") from exc

    @abstractmethod
    def describe(self, params: BaseModel) -> str: ...

    @abstractmethod
    async def evaluate(self, params: BaseModel, previous: dict[str, Any], ctx: ConditionContext, now: datetime) -> ConditionResult: ...

    def info(self) -> dict[str, Any]:
        schema = self.params_model.model_json_schema()
        schema.pop("title", None)
        return {
            "type": self.type, "label": self.label, "description": self.description,
            "external": self.external, "one_shot": self.one_shot, "params": schema,
        }


async def _read_only_tool(ctx: ConditionContext, name: str, arguments: dict[str, Any]) -> Any:
    """Run a tool for a check: registered, validated, and LOW permission only. Returns its data or raises ConditionError."""
    tools = ctx.tools
    if tools is None or not tools.is_allowed(name):
        raise ConditionError(f"The '{name}' tool is not available.")
    if tools.permission_for_call(name, arguments) != PermissionLevel.LOW:
        raise ConditionError(f"Checks may only use read-only tools; '{name}' is not read-only for this call.")
    result = await tools.execute(name, arguments)
    if not result.success:
        raise ConditionError(result.error or f"The '{name}' check failed.")
    return result.data


# ---- workflow_status --------------------------------------------------------------------------------------


class WorkflowStatusParams(BaseModel):
    workflow_id: str = Field(..., pattern=r"^[0-9a-f]{32}$", description="The workflow to watch.")
    statuses: list[Literal["completed", "failed", "cancelled", "waiting_for_approval"]] = Field(
        default_factory=lambda: ["completed"], min_length=1, description="Fire when the workflow reaches one of these."
    )


class WorkflowStatusCondition(ConditionEvaluator):
    type = "workflow_status"
    label = "Workflow reaches a status"
    description = "Fires once when a workflow completes, fails, is cancelled or waits for approval."
    params_model = WorkflowStatusParams
    one_shot = True

    def describe(self, params: WorkflowStatusParams) -> str:  # type: ignore[override]
        return f"Workflow {params.workflow_id[:8]} is {' or '.join(s.replace('_', ' ') for s in params.statuses)}"

    async def evaluate(self, params: WorkflowStatusParams, previous, ctx, now) -> ConditionResult:  # type: ignore[override]
        from app.workflow.engine import WorkflowNotFound

        if ctx.engine is None:
            raise ConditionError("The workflow engine is not available.")
        try:
            wf = await ctx.engine.get(params.workflow_id)
        except WorkflowNotFound as exc:
            raise ConditionError("That workflow no longer exists.") from exc
        status = wf.status.value
        met = status in params.statuses
        summary = f"Workflow '{wf.title or wf.id[:8]}' is {status.replace('_', ' ')}"
        return ConditionResult(met=met, summary=summary, fingerprint=status if met else None, data={"status": status})


# ---- task_status (Phase 4 tracked tasks) -------------------------------------------------------------------


class TaskStatusParams(BaseModel):
    task_id: int = Field(..., ge=1, description="The tracked task (Phase 4 task memory) to watch.")
    statuses: list[Literal["pending", "in_progress", "blocked", "completed", "cancelled"]] = Field(
        default_factory=lambda: ["completed"], min_length=1
    )


class TaskStatusCondition(ConditionEvaluator):
    type = "task_status"
    label = "Tracked task reaches a status"
    description = "Fires once when one of your tracked tasks becomes completed, blocked, cancelled, ..."
    params_model = TaskStatusParams
    one_shot = True

    def describe(self, params: TaskStatusParams) -> str:  # type: ignore[override]
        return f"Tracked task #{params.task_id} is {' or '.join(s.replace('_', ' ') for s in params.statuses)}"

    async def evaluate(self, params: TaskStatusParams, previous, ctx, now) -> ConditionResult:  # type: ignore[override]
        if ctx.memory is None:
            raise ConditionError("Task memory needs PostgreSQL.")
        task = await ctx.memory.db.run(ctx.memory.tasks.get, params.task_id, with_updates=False)
        if task is None:
            raise ConditionError(f"Tracked task #{params.task_id} no longer exists.")
        status = task["status"]
        met = status in params.statuses
        return ConditionResult(
            met=met, summary=f"Tracked task #{params.task_id} is {status.replace('_', ' ')}",
            details=f"{task['title']}: {status.replace('_', ' ')}", fingerprint=status if met else None,
            data={"status": status},
        )


# ---- weather --------------------------------------------------------------------------------------------------

_WEATHER_LABELS = {
    "temperature": "Temperature",
    "feels_like": "Feels-like temperature",
    "wind_speed": "Wind speed",
    "humidity_percent": "Humidity",
    "precipitation": "Precipitation",
    "precipitation_probability": "Chance of precipitation today",
}


class WeatherParams(BaseModel):
    location: str = Field(..., min_length=1, max_length=100, description="City or place, e.g. 'Pune, India'.")
    metric: Literal[
        "temperature", "feels_like", "wind_speed", "humidity_percent", "precipitation", "precipitation_probability"
    ] = "temperature"
    operator: Literal["above", "below"] = "below"
    threshold: float = Field(..., ge=-100, le=1000)
    units: Literal["metric", "imperial"] = "metric"


class WeatherCondition(ConditionEvaluator):
    type = "weather"
    label = "Weather crosses a threshold"
    description = "Checks the weather (Open-Meteo) and fires when a value goes above or below your threshold."
    params_model = WeatherParams
    external = True

    def describe(self, params: WeatherParams) -> str:  # type: ignore[override]
        return f"{_WEATHER_LABELS[params.metric]} in {params.location} {params.operator} {params.threshold:g}"

    async def evaluate(self, params: WeatherParams, previous, ctx, now) -> ConditionResult:  # type: ignore[override]
        forecast = params.metric == "precipitation_probability"
        data = await _read_only_tool(
            ctx, "weather", {"location": params.location, "forecast_days": 1 if forecast else 0, "units": params.units}
        )
        try:
            if forecast:
                value, unit = (data.get("forecast") or [{}])[0].get("precipitation_probability_percent"), "%"
            else:
                current = data["current"]
                units = current.get("units") or {}
                value = current.get(params.metric)
                unit = {
                    "temperature": units.get("temperature", ""), "feels_like": units.get("temperature", ""),
                    "wind_speed": units.get("wind_speed", ""), "humidity_percent": "%",
                    "precipitation": "in" if params.units == "imperial" else "mm",
                }[params.metric]
        except (KeyError, TypeError, AttributeError, IndexError) as exc:
            raise ConditionError("The weather service returned an unexpected answer.") from exc
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConditionError(f"The weather service did not report {_WEATHER_LABELS[params.metric].lower()}.")
        met = value > params.threshold if params.operator == "above" else value < params.threshold
        place = str(data.get("location") or params.location)[:100]
        shown = f"{value:g}{'' if unit in ('%', '') else ' '}{unit}"
        summary = f"{_WEATHER_LABELS[params.metric]} in {place} is {shown} ({params.operator} {params.threshold:g}: {'yes' if met else 'no'})"
        return ConditionResult(met=met, summary=summary, data={"value": value})


# ---- web_results ----------------------------------------------------------------------------------------------


class WebResultsParams(BaseModel):
    query: str = Field(..., min_length=1, max_length=300, description="The web search to repeat.")
    max_results: int = Field(default=5, ge=1, le=10)


class WebResultsCondition(ConditionEvaluator):
    type = "web_results"
    label = "New web search results"
    description = "Repeats a web search and fires when results appear that were not there before (the first check sets the baseline)."
    params_model = WebResultsParams
    external = True

    def describe(self, params: WebResultsParams) -> str:  # type: ignore[override]
        return f"New web results for '{params.query}'"

    async def evaluate(self, params: WebResultsParams, previous, ctx, now) -> ConditionResult:  # type: ignore[override]
        data = await _read_only_tool(ctx, "web_search", {"query": params.query, "max_results": params.max_results})
        results = [r for r in (data or {}).get("results", []) if isinstance(r, dict) and r.get("url")]
        urls = [str(r["url"])[:500] for r in results]
        known = previous.get("urls")
        if known is None:  # first check: remember what is there now, never fire for it
            return ConditionResult(met=False, summary=f"Baseline recorded: {len(urls)} results for '{params.query}'",
                                   data={"urls": urls})
        new = [r for r in results if str(r["url"])[:500] not in set(known)]
        seen = list(dict.fromkeys([*urls, *known]))[:200]
        if not new:
            return ConditionResult(met=False, summary=f"No new results for '{params.query}'", data={"urls": seen})
        fingerprint = hashlib.sha256("\n".join(sorted(str(r["url"]) for r in new)).encode()).hexdigest()[:16]
        details = "; ".join(f"{str(r.get('title') or r['url'])[:120]} ({str(r['url'])[:200]})" for r in new[:5])
        return ConditionResult(
            met=True, summary=f"{len(new)} new result{'s' if len(new) != 1 else ''} for '{params.query}'",
            details=details, fingerprint=fingerprint, data={"urls": seen},
        )


# ---- reminder_due (Phase 3 reminders) -------------------------------------------------------------------------


class ReminderDueParams(BaseModel):
    pass


class ReminderDueCondition(ConditionEvaluator):
    type = "reminder_due"
    label = "A reminder comes due"
    description = "Fires when one of your reminders reaches its time (the first check ignores reminders already past)."
    params_model = ReminderDueParams

    def describe(self, params: BaseModel) -> str:
        return "A reminder comes due"

    async def evaluate(self, params, previous, ctx, now) -> ConditionResult:  # type: ignore[override]
        store = ctx.store
        if store is None:
            raise ConditionError("Reminders are not available.")
        now_iso = now.astimezone(timezone.utc).isoformat(timespec="seconds")
        since = previous.get("since")
        if since is None:
            return ConditionResult(met=False, summary="Watching for reminders from now on", data={"since": now_iso})
        rows = await store.run(store.list_reminders, "past", now_iso, 100)
        due = [r for r in rows if since < r["due_at"] <= now_iso]
        if not due:
            return ConditionResult(met=False, summary="No reminder came due", data={"since": now_iso})
        due.sort(key=lambda r: r["due_at"])
        return ConditionResult(
            met=True, summary=f"{len(due)} reminder{'s' if len(due) != 1 else ''} came due",
            details="; ".join(str(r["title"])[:120] for r in due[:5]),
            fingerprint=",".join(str(r["id"]) for r in due), data={"since": now_iso},
        )


# ---- registry ----------------------------------------------------------------------------------------------------

_CONDITIONS: dict[str, ConditionEvaluator] = {}


def register_condition(evaluator: ConditionEvaluator) -> None:
    if evaluator.type in _CONDITIONS:
        raise ValueError(f"Condition type '{evaluator.type}' is already registered")
    _CONDITIONS[evaluator.type] = evaluator


def get_condition(condition_type: str) -> ConditionEvaluator:
    try:
        return _CONDITIONS[condition_type]
    except KeyError as exc:
        raise ConditionConfigError(
            f"Unknown condition type '{condition_type}'. Available: {', '.join(sorted(_CONDITIONS))}."
        ) from exc


def condition_types() -> list[ConditionEvaluator]:
    return list(_CONDITIONS.values())


for _evaluator in (WorkflowStatusCondition(), TaskStatusCondition(), WeatherCondition(), WebResultsCondition(), ReminderDueCondition()):
    register_condition(_evaluator)
