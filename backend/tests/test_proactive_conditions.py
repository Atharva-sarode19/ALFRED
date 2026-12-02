"""Phase 8: the built-in condition evaluators, with fakes only (no network, no database)."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import BaseModel

from app.database.sqlite_store import SQLiteStore
from app.proactive.conditions import (
    ConditionConfigError,
    ConditionContext,
    ConditionError,
    condition_types,
    get_condition,
)
from app.tools.base import BaseTool, PermissionLevel, ToolResult
from app.tools.registry import ToolRegistry
from app.workflow.models import WorkflowStatus
from tests.workflow_helpers import FakeLLM, chain_plan, make_engine

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


class AnyInput(BaseModel):
    model_config = {"extra": "allow"}


class FakeTool(BaseTool):
    description = "fake"
    input_model = AnyInput

    def __init__(self, name: str, data, level=PermissionLevel.LOW, fail: str | None = None):
        self.name = name
        self.permission_level = level
        self.data = data
        self.fail = fail
        self.calls: list[dict] = []

    async def execute(self, arguments):
        self.calls.append(arguments.model_dump())
        if self.fail:
            return ToolResult.fail(self.fail)
        return ToolResult.ok(self.data(arguments.model_dump()) if callable(self.data) else self.data)


def ctx_with(*tools, **kw) -> ConditionContext:
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    return ConditionContext(tools=registry, **kw)


async def evaluate(type_: str, params: dict, ctx: ConditionContext, previous: dict | None = None):
    evaluator = get_condition(type_)
    return await evaluator.evaluate(evaluator.parse(params), previous or {}, ctx, NOW)


def test_registry_lists_the_implemented_types_and_rejects_unknown_ones():
    types = {e.type for e in condition_types()}
    assert {"workflow_status", "task_status", "weather", "web_results", "reminder_due"} <= types
    with pytest.raises(ConditionConfigError, match="Unknown condition type"):
        get_condition("stock_price")
    info = get_condition("weather").info()
    assert info["external"] is True and "threshold" in info["params"]["properties"]


def test_parameters_are_validated():
    with pytest.raises(ConditionConfigError, match="threshold"):
        get_condition("weather").parse({"location": "Pune"})
    with pytest.raises(ConditionConfigError, match="workflow_id"):
        get_condition("workflow_status").parse({"workflow_id": "nope"})


WEATHER = {
    "location": "Pune, Maharashtra, India",
    "current": {"temperature": 8.5, "feels_like": 7.0, "wind_speed": 12, "humidity_percent": 40, "precipitation": 0,
                "units": {"temperature": "°C", "wind_speed": "km/h"}},
    "forecast": [{"precipitation_probability_percent": 80}],
}


async def test_weather_threshold_through_the_read_only_weather_tool():
    tool = FakeTool("weather", WEATHER)
    ctx = ctx_with(tool)
    below = await evaluate("weather", {"location": "Pune", "metric": "temperature", "operator": "below", "threshold": 10}, ctx)
    assert below.met and "8.5 °C" in below.summary and "Pune, Maharashtra" in below.summary
    above = await evaluate("weather", {"location": "Pune", "metric": "temperature", "operator": "above", "threshold": 10}, ctx)
    assert not above.met
    rain = await evaluate("weather", {"location": "Pune", "metric": "precipitation_probability", "operator": "above", "threshold": 50}, ctx)
    assert rain.met and "80%" in rain.summary
    assert tool.calls[-1]["forecast_days"] == 1 and tool.calls[0]["forecast_days"] == 0


async def test_weather_failures_are_condition_errors():
    with pytest.raises(ConditionError, match="unavailable"):
        await evaluate("weather", {"location": "Pune", "threshold": 1}, ctx_with(FakeTool("weather", {}, fail="The weather service is unavailable right now.")))
    with pytest.raises(ConditionError, match="did not report"):
        await evaluate("weather", {"location": "Pune", "threshold": 1}, ctx_with(FakeTool("weather", {"current": {}})))
    with pytest.raises(ConditionError, match="not available"):
        await evaluate("weather", {"location": "Pune", "threshold": 1}, ctx_with())


async def test_checks_refuse_tools_that_are_not_read_only():
    with pytest.raises(ConditionError, match="read-only"):
        await evaluate("weather", {"location": "Pune", "threshold": 1}, ctx_with(FakeTool("weather", WEATHER, PermissionLevel.MEDIUM)))


async def test_web_results_baseline_then_only_new_results_fire():
    pages = {"urls": ["https://a", "https://b"]}
    tool = FakeTool("web_search", lambda args: {"results": [{"title": f"T {u}", "url": u, "snippet": ""} for u in pages["urls"]]})
    ctx = ctx_with(tool)
    params = {"query": "alfred release", "max_results": 5}
    first = await evaluate("web_results", params, ctx)
    assert not first.met and first.data["urls"] == ["https://a", "https://b"]
    same = await evaluate("web_results", params, ctx, first.data)
    assert not same.met
    pages["urls"] = ["https://c", "https://a"]
    new = await evaluate("web_results", params, ctx, same.data)
    assert new.met and new.summary == "1 new result for 'alfred release'"
    assert "https://c" in new.details and "T https://c" in new.details
    assert "https://c" not in new.summary  # outside text never goes into the safe summary
    again = await evaluate("web_results", params, ctx, new.data)
    assert not again.met


async def test_workflow_status_fires_when_the_workflow_reaches_the_status():
    engine = make_engine(FakeLLM())
    wf = await engine.create_from_plan("r", chain_plan(1))
    ctx = ConditionContext(engine=engine)
    params = {"workflow_id": wf.id, "statuses": ["completed"]}
    assert not (await evaluate("workflow_status", params, ctx)).met
    done = await engine.run(wf.id)
    assert done.status == WorkflowStatus.COMPLETED
    result = await evaluate("workflow_status", params, ctx)
    assert result.met and "completed" in result.summary
    assert get_condition("workflow_status").one_shot
    with pytest.raises(ConditionError, match="no longer exists"):
        await evaluate("workflow_status", {"workflow_id": "f" * 32}, ctx)


class FakeTasks:
    def __init__(self, rows):
        self.rows = rows

    def get(self, task_id, with_updates=True):
        return self.rows.get(task_id)


class FakeDB:
    async def run(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)


class FakeMemory:
    def __init__(self, rows):
        self.db = FakeDB()
        self.tasks = FakeTasks(rows)


async def test_task_status_reads_phase4_task_memory():
    memory = FakeMemory({7: {"id": 7, "title": "Ship 0.8", "status": "in_progress"}})
    ctx = ConditionContext(memory=memory)
    assert not (await evaluate("task_status", {"task_id": 7}, ctx)).met
    memory.tasks.rows[7]["status"] = "completed"
    result = await evaluate("task_status", {"task_id": 7}, ctx)
    assert result.met and result.details.startswith("Ship 0.8")
    with pytest.raises(ConditionError, match="no longer exists"):
        await evaluate("task_status", {"task_id": 8}, ctx)
    with pytest.raises(ConditionError, match="PostgreSQL"):
        await evaluate("task_status", {"task_id": 7}, ConditionContext())


async def test_reminder_due_ignores_old_reminders_and_reports_new_ones(tmp_path):
    store = SQLiteStore(tmp_path / "alfred.db")
    store.create_reminder("old one", (NOW - timedelta(days=1)).isoformat(), None)
    ctx = ConditionContext(store=store)
    first = await evaluate("reminder_due", {}, ctx)
    assert not first.met and first.data["since"] == NOW.isoformat(timespec="seconds")
    evaluator = get_condition("reminder_due")
    later = NOW + timedelta(minutes=10)
    store.create_reminder("Call the bank", (NOW + timedelta(minutes=5)).isoformat(), None)
    store.create_reminder("Not yet", (NOW + timedelta(hours=5)).isoformat(), None)
    result = await evaluator.evaluate(evaluator.parse({}), first.data, ctx, later)
    assert result.met and result.details == "Call the bank" and result.summary == "1 reminder came due"
    quiet = await evaluator.evaluate(evaluator.parse({}), result.data, ctx, later + timedelta(minutes=1))
    assert not quiet.met
