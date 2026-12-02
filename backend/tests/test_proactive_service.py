"""Phase 8: the proactive service with the real workflow engine (fake LLM, in-memory stores)."""

import asyncio
from datetime import timedelta

import pytest

from app.proactive.models import (
    Condition,
    ExecutionDraft,
    ExecutionStatus,
    Permissions,
    RunMode,
    Schedule,
    TaskKind,
    TaskPatch,
    TaskSpec,
    TaskState,
    Trigger,
)
from app.proactive.service import ProactiveConflict, ProactiveNotFound, ProactiveValidationError
from app.services.llm import LLMAuthenticationError
from app.tools.base import BaseTool, PermissionLevel, ToolResult
from app.workflow.models import TaskStatus, WorkflowStatus
from app.workflow.store import InMemoryWorkflowStore
from tests.proactive_helpers import Clock, FlagCondition, InMemoryProactiveStore, make_service, settle
from tests.workflow_helpers import EchoInput, FakeLLM, SaveTool, build_registry, call, chain_plan, make_engine, plan_json, text

S = ExecutionStatus


def once_spec(clock: Clock, minutes: float = 1, **kw) -> TaskSpec:
    kw.setdefault("instructions", "Summarise the news")
    return TaskSpec(name=kw.pop("name", "Briefing"), schedule=Schedule(kind="once", at=clock.now + timedelta(minutes=minutes)), **kw)


def monitor_spec(flag: str, **kw) -> TaskSpec:
    kw.setdefault("mode", RunMode.NOTIFY)
    kw.setdefault("check_interval_minutes", 1)
    return TaskSpec(name=kw.pop("name", f"Watch {flag}"), kind=TaskKind.MONITOR,
                    condition=Condition(type=kw.pop("type", "test_flag"), params={"name": flag}), **kw)


@pytest.fixture(autouse=True)
def reset_flags():
    FlagCondition.values.clear()
    FlagCondition.calls.clear()
    yield
    FlagCondition.values.clear()


# ---------------------------------------------------------------- creation and validation
async def test_create_validates_and_computes_the_first_run():
    service, store, clock = make_service()
    task = await service.create_task(TaskSpec(name="  Morning  brief ", instructions="weather", timezone="Asia/Kolkata",
                                              schedule=Schedule(kind="daily", time="08:00")))
    assert task.name == "Morning brief" and task.kind == TaskKind.SCHEDULED and task.enabled
    assert task.next_run_at > clock.now and task.permissions.read_only and not task.permissions.allow_computer
    assert service.describe(task) == "Daily at 08:00 (Asia/Kolkata)"

    for spec, message in [
        (TaskSpec(name="x", instructions="y"), "needs a schedule"),
        (TaskSpec(name="x", kind=TaskKind.MONITOR, instructions="y"), "needs a condition"),
        (TaskSpec(name="x", schedule=Schedule(kind="daily", time="08:00")), "instructions"),
        (TaskSpec(name="x", instructions="y", timezone="Nowhere/City", schedule=Schedule(kind="daily", time="08:00")), "Unknown timezone"),
        (TaskSpec(name="x", instructions="y", schedule=Schedule(kind="interval", every_minutes=2)), "every 5 minutes"),
        (TaskSpec(name="x", instructions="y", permissions=Permissions(read_only=True, allow_computer=True),
                  schedule=Schedule(kind="daily", time="08:00")), "read-only task cannot use the computer"),
        (monitor_spec("a", type="test_flag_external"), "at most every 5 minutes"),
        (monitor_spec("a", type="nope"), "Unknown condition type"),
    ]:
        with pytest.raises(ProactiveValidationError, match=message):
            await service.create_task(spec)
    notify = await service.create_task(TaskSpec(name="Stand up", mode=RunMode.NOTIFY, schedule=Schedule(kind="daily", time="10:00")))
    assert notify.mode == RunMode.NOTIFY


async def test_task_limit():
    service, _, clock = make_service(max_tasks=1)
    await service.create_task(once_spec(clock))
    with pytest.raises(ProactiveValidationError, match="already have 1"):
        await service.create_task(once_spec(clock))


# ---------------------------------------------------------------- scheduled execution through the workflow engine
async def test_due_task_runs_once_through_the_workflow_engine_and_notifies():
    llm = FakeLLM()
    service, store, clock = make_service(llm)
    task = await service.create_task(once_spec(clock, minutes=1))
    assert (await service.tick())["started"] == 0  # not due yet
    clock.advance(minutes=2)
    report = await service.tick()
    assert report["started"] == 1
    await settle(service)

    [execution] = await service.executions(task.id)
    assert execution.status == S.COMPLETED and execution.trigger == Trigger.SCHEDULE
    assert execution.result == "done t1" and execution.duration_ms is not None and execution.workflow_id
    wf = await service._engine.get(execution.workflow_id)  # noqa: SLF001
    assert wf.status == WorkflowStatus.COMPLETED
    assert wf.origin.kind == "proactive" and wf.origin.task_id == task.id and wf.origin.strict
    assert {"workflow", "proactive", "computer"} <= set(wf.origin.excluded_tools)
    assert any(e.kind == "proactive_started" and "Briefing" in e.message for e in wf.events)
    stored = await service.get_task(task.id)
    assert stored.state == TaskState.COMPLETED and stored.next_run_at is None and stored.run_count == 1
    assert stored.last_status == "completed" and stored.failure_count == 0
    assert store.kinds() == ["task_completed"]

    clock.advance(minutes=5)
    assert (await service.tick())["started"] == 0  # a one-time task never runs again


async def test_the_same_occurrence_is_never_run_twice():
    service, store, clock = make_service()
    task = await service.create_task(TaskSpec(name="d", instructions="x", schedule=Schedule(kind="daily", time="00:00")))
    clock.now = task.next_run_at + timedelta(seconds=5)
    await service.tick()
    await service.tick()
    await settle(service)
    executions = await service.executions(task.id)
    assert [e.status for e in executions] == [S.COMPLETED]
    # replaying the same occurrence is refused by the unique trigger key (even as a non-active record)
    again = await store.insert_execution(
        task.id, ExecutionDraft(trigger=Trigger.SCHEDULE, trigger_key=executions[0].trigger_key, status=S.SKIPPED)
    )
    assert again is None
    nxt = (await service.get_task(task.id)).next_run_at
    assert nxt == task.next_run_at + timedelta(days=1)


class SlowTool(BaseTool):
    name = "slow"
    description = "Read-only and slow."
    permission_level = PermissionLevel.LOW
    input_model = EchoInput

    def __init__(self, delay: float = 0.3):
        self.delay = delay
        self.calls = 0

    async def execute(self, arguments):
        self.calls += 1
        await asyncio.sleep(self.delay)
        return ToolResult.ok({"slow": True})


async def test_a_task_never_runs_concurrently_with_itself():
    slow = SlowTool(0.3)
    llm = FakeLLM(scripts={"t1": [call("slow"), text("one"), call("slow"), text("two")]})
    service, store, clock = make_service(llm, slow)
    task = await service.create_task(TaskSpec(name="i", instructions="x", schedule=Schedule(kind="interval", every_minutes=5)))
    clock.now = task.next_run_at
    await service.tick()
    await asyncio.sleep(0.05)
    clock.advance(minutes=5)  # the next occurrence arrives while the first run is still going
    await service.tick()
    await settle(service)
    statuses = [e.status for e in reversed(await service.executions(task.id))]
    assert statuses == [S.COMPLETED, S.SKIPPED]
    skipped = (await service.executions(task.id))[0]
    assert "still in progress" in skipped.detail
    assert slow.calls == 1
    with pytest.raises(ProactiveConflict):  # nothing is running any more
        await service.cancel(task.id)


async def test_missed_runs_are_skipped_not_replayed_after_downtime():
    service, store, clock = make_service(misfire_grace_minutes=60)
    task = await service.create_task(TaskSpec(name="d", instructions="x", schedule=Schedule(kind="daily", time="07:00")))
    first = task.next_run_at
    clock.now = first + timedelta(days=3, hours=1)  # ALFRED was off for three days
    report = await service.tick()
    assert report["started"] == 0
    [skipped] = await service.executions(task.id)
    assert skipped.status == S.SKIPPED and skipped.detail.startswith("Missed")
    assert store.kinds() == ["task_missed"]
    nxt = (await service.get_task(task.id)).next_run_at
    assert nxt > clock.now and nxt - clock.now < timedelta(days=1)


async def test_recurring_task_advances_and_respects_max_runs():
    service, _, clock = make_service()
    task = await service.create_task(TaskSpec(name="i", instructions="x", max_runs=2,
                                              schedule=Schedule(kind="interval", every_minutes=10)))
    for _ in range(3):
        clock.now = (await service.get_task(task.id)).next_run_at or clock.now + timedelta(minutes=10)
        await service.tick()
        await settle(service)
    stored = await service.get_task(task.id)
    assert stored.run_count == 2 and stored.state == TaskState.COMPLETED and stored.next_run_at is None
    assert [e.status for e in await service.executions(task.id)] == [S.COMPLETED, S.COMPLETED]


async def test_planned_workflow_mode_uses_the_planner():
    llm = FakeLLM(plan_replies=[plan_json(chain_plan(2))])
    service, _, clock = make_service(llm)
    task = await service.create_task(once_spec(clock, mode=RunMode.WORKFLOW))
    clock.advance(minutes=2)
    await service.tick()
    await settle(service)
    [execution] = await service.executions(task.id)
    wf = await service._engine.get(execution.workflow_id)  # noqa: SLF001
    assert llm.plan_calls == 1 and wf.total_tasks == 2 and execution.status == S.COMPLETED


async def test_notify_only_tasks_never_call_the_model():
    llm = FakeLLM()
    service, store, clock = make_service(llm)
    task = await service.create_task(TaskSpec(name="Stretch", instructions="Time to stretch", mode=RunMode.NOTIFY,
                                              schedule=Schedule(kind="once", at=clock.now)))
    await service.tick()
    await settle(service)
    [execution] = await service.executions(task.id)
    assert execution.status == S.COMPLETED and execution.workflow_id is None
    assert llm.task_calls == {} and llm.plan_calls == 0
    [note] = await service.notifications()
    assert note.kind == "task_notice" and note.title == "Stretch" and note.body == "Time to stretch"


# ---------------------------------------------------------------- permissions
async def test_unattended_runs_ask_before_any_medium_action_even_when_medium_confirmation_is_off():
    save = SaveTool()
    llm = FakeLLM(scripts={"t1": [call("save", text="from schedule"), text("saved it")]})
    service, store, clock = make_service(llm, save, engine_config={"confirm_medium": False})
    task = await service.create_task(once_spec(clock, permissions=Permissions(read_only=False)))
    clock.advance(minutes=2)
    await service.tick()
    await settle(service)
    [execution] = await service.executions(task.id)
    assert execution.status == S.WAITING_FOR_APPROVAL and save.saved == []
    assert store.kinds() == ["approval_required"]
    assert "save 'from schedule'" in store.notes[1].body and store.notes[1].workflow_id == execution.workflow_id
    assert service._engine.has_pending_approvals()  # noqa: SLF001 - Phase 7: computer actions pause meanwhile

    await service.reconcile()  # still waiting: no duplicate notification
    assert store.kinds() == ["approval_required"]

    engine = service._engine  # noqa: SLF001 - the user approves in the existing workflow panel
    await engine.approve(execution.workflow_id)
    await engine.run(execution.workflow_id)
    await service.reconcile()
    await settle(service)
    assert save.saved == ["from schedule"]
    done = (await service.executions(task.id))[0]
    assert done.status == S.COMPLETED and done.result == "saved it"
    assert store.kinds() == ["approval_required", "task_completed"]


async def test_read_only_tasks_cannot_even_see_tools_that_change_things():
    save = SaveTool()
    llm = FakeLLM(scripts={"t1": [call("save", text="sneaky"), text("could not")]})
    service, store, clock = make_service(llm, save)
    task = await service.create_task(once_spec(clock))  # read-only by default
    assert "save" in service.excluded_tools(task) and "computer" in service.excluded_tools(task)
    assert "echo" not in service.excluded_tools(task)
    clock.advance(minutes=2)
    await service.tick()
    await settle(service)
    [execution] = await service.executions(task.id)
    wf = await service._engine.get(execution.workflow_id)  # noqa: SLF001
    assert save.saved == [] and execution.status == S.COMPLETED
    assert any("not permitted" in e.message for e in wf.events)


async def test_computer_is_excluded_unless_explicitly_allowed():
    service, _, clock = make_service()
    allowed = await service.create_task(once_spec(clock, permissions=Permissions(read_only=False, allow_computer=True)))
    plain = await service.create_task(once_spec(clock, permissions=Permissions(read_only=False)))
    assert "computer" not in service.excluded_tools(allowed)
    assert "computer" in service.excluded_tools(plain)
    assert {"workflow", "proactive"} <= set(service.excluded_tools(allowed))


async def test_unanswered_approval_is_cancelled_after_the_timeout_and_nothing_runs():
    save = SaveTool()
    llm = FakeLLM(scripts={"t1": [call("save", text="late"), text("x")]})
    service, store, clock = make_service(llm, save, approval_timeout_hours=24)
    task = await service.create_task(once_spec(clock, permissions=Permissions(read_only=False)))
    clock.advance(minutes=2)
    await service.tick()
    await settle(service)
    clock.advance(hours=25)
    await service.tick()
    [execution] = await service.executions(task.id)
    assert execution.status == S.CANCELLED and "No approval within 24 hours" in execution.error
    assert (await service._engine.get(execution.workflow_id)).status == WorkflowStatus.CANCELLED  # noqa: SLF001
    assert save.saved == [] and store.kinds() == ["approval_required", "task_stopped"]


# ---------------------------------------------------------------- failures, retries limits, cancellation, timeouts
async def test_consecutive_failures_disable_the_task():
    llm = FakeLLM(scripts={"t1": [LLMAuthenticationError("bad key")] * 10})
    service, store, clock = make_service(llm, max_failures=2)
    task = await service.create_task(TaskSpec(name="f", instructions="x", schedule=Schedule(kind="interval", every_minutes=5)))
    for _ in range(2):
        clock.now = (await service.get_task(task.id)).next_run_at
        await service.tick()
        await settle(service)
    stored = await service.get_task(task.id)
    assert stored.failure_count == 2 and not stored.enabled and stored.state == TaskState.FAILED
    assert [e.status for e in await service.executions(task.id)] == [S.FAILED, S.FAILED]
    assert "credentials" in (await service.executions(task.id))[0].error
    assert store.kinds() == ["task_failed", "task_failed", "task_disabled"]
    clock.advance(hours=1)
    assert (await service.tick())["claimed"] == 0

    llm.scripts["t1"] = []
    revived = await service.set_enabled(task.id, True)
    assert revived.state == TaskState.ACTIVE and revived.failure_count == 0 and revived.next_run_at > clock.now


async def test_cancel_stops_a_running_execution():
    slow = SlowTool(5)
    llm = FakeLLM(scripts={"t1": [call("slow"), text("never")]})
    service, store, clock = make_service(llm, slow)
    task = await service.create_task(once_spec(clock))
    clock.advance(minutes=2)
    await service.tick()
    await asyncio.sleep(0.1)
    cancelled = await service.cancel(task.id)
    assert cancelled.status == S.CANCELLED and cancelled.error == "Cancelled by you."
    await settle(service)
    wf = await service._engine.get(cancelled.workflow_id)  # noqa: SLF001
    assert wf.status == WorkflowStatus.CANCELLED
    assert (await service.executions(task.id))[0].status == S.CANCELLED
    assert store.kinds() == []  # the user did it: no notification
    with pytest.raises(ProactiveConflict):
        await service.cancel(task.id)


async def test_runs_that_take_too_long_are_cancelled():
    slow = SlowTool(5)
    llm = FakeLLM(scripts={"t1": [call("slow"), text("never")]})
    service, store, clock = make_service(llm, slow, execution_timeout=0.2)
    task = await service.create_task(once_spec(clock))
    clock.advance(minutes=2)
    await service.tick()
    await settle(service)
    [execution] = await service.executions(task.id)
    assert execution.status == S.TIMED_OUT and "Stopped after" in execution.error
    assert (await service._engine.get(execution.workflow_id)).status == WorkflowStatus.CANCELLED  # noqa: SLF001
    assert "task_failed" in store.kinds()


async def test_run_now_and_conflicts():
    slow = SlowTool(0.3)
    llm = FakeLLM(scripts={"t1": [call("slow"), text("ok")]})
    service, _, clock = make_service(llm, slow)
    task = await service.create_task(TaskSpec(name="w", instructions="x", schedule=Schedule(kind="weekly", time="09:00", days=[0])))
    execution = await service.run_now(task.id)
    assert execution.trigger == Trigger.MANUAL
    with pytest.raises(ProactiveConflict, match="already running"):
        await service.run_now(task.id)
    await settle(service)
    assert (await service.executions(task.id))[0].status == S.COMPLETED
    with pytest.raises(ProactiveNotFound):
        await service.run_now("0" * 32)


async def test_concurrency_limit_holds_back_further_claims():
    slow = SlowTool(0.3)
    llm = FakeLLM(scripts={"t1": [call("slow"), text("a")]})
    service, store, clock = make_service(llm, slow, max_concurrent=1)
    a = await service.create_task(once_spec(clock, name="a", minutes=0))
    b = await service.create_task(once_spec(clock, name="b", minutes=0))
    await service.tick()
    await asyncio.sleep(0.05)
    assert service.running_count == 1
    assert (await service.tick())["claimed"] == 0
    await settle(service)
    await service.tick()
    await settle(service)
    assert {len(await service.executions(a.id)), len(await service.executions(b.id))} == {1}


# ---------------------------------------------------------------- monitors and condition triggering
async def test_monitor_fires_on_the_transition_not_on_every_check():
    service, store, clock = make_service()
    task = await service.create_task(monitor_spec("door"))
    assert task.next_run_at == clock.now and task.check_interval_seconds == 60

    async def check(value):
        FlagCondition.values["door"] = value
        clock.now = (await service.get_task(task.id)).next_run_at
        await service.tick()
        await settle(service)

    await check(False)
    await check(True)
    await check(True)  # still true: no repeat
    await check(False)
    await check(True)  # became true again: fires again
    executions = await service.executions(task.id)
    assert [e.trigger for e in executions] == [Trigger.CONDITION, Trigger.CONDITION]
    assert all(e.status == S.COMPLETED for e in executions)
    assert FlagCondition.calls["door"] == 5
    assert store.kinds() == ["condition_triggered", "condition_triggered"]
    assert "flag door is on" in store.notes[1].body and "outside text" in store.notes[1].body


async def test_fingerprint_changes_fire_while_the_condition_stays_true_and_cooldown_defers():
    service, store, clock = make_service()
    task = await service.create_task(monitor_spec("feed", cooldown_minutes=10))

    async def check(value, minutes=1):
        FlagCondition.values["feed"] = value
        clock.advance(minutes=minutes)
        await service.tick()
        await settle(service)

    await check((True, "a"), minutes=0)
    await check((True, "b"))  # new occurrence, but inside the cooldown: deferred
    assert len(await service.executions(task.id)) == 1
    await check((True, "b"), minutes=10)  # cooldown over: the deferred occurrence fires once
    await check((True, "b"))
    assert len(await service.executions(task.id)) == 2


async def test_one_shot_condition_completes_the_task():
    service, _, clock = make_service()
    task = await service.create_task(monitor_spec("done", type="test_flag_once"))
    FlagCondition.values["done"] = True
    await service.tick()
    await settle(service)
    stored = await service.get_task(task.id)
    assert stored.state == TaskState.COMPLETED and stored.next_run_at is None
    clock.advance(minutes=5)
    await service.tick()
    assert len(await service.executions(task.id)) == 1


async def test_monitor_with_instructions_runs_a_workflow_with_a_safe_trigger_summary():
    llm = FakeLLM()
    service, _, clock = make_service(llm)
    task = await service.create_task(monitor_spec("rain", mode=RunMode.AGENT, instructions="Tell me to take an umbrella"))
    FlagCondition.values["rain"] = True
    await service.tick()
    await settle(service)
    [execution] = await service.executions(task.id)
    wf = await service._engine.get(execution.workflow_id)  # noqa: SLF001
    assert "umbrella" in wf.request and "flag rain is on" in wf.request
    assert "outside text" not in wf.request  # details (outside text) never become instructions
    assert wf.origin.trigger == "condition" and execution.status == S.COMPLETED


async def test_failing_checks_are_limited_then_the_monitor_is_disabled():
    service, store, clock = make_service(max_failures=3)
    task = await service.create_task(monitor_spec("broken"))
    from app.proactive.conditions import ConditionError

    FlagCondition.values["broken"] = ConditionError("sensor offline")
    for _ in range(3):
        await service.tick()
        clock.advance(minutes=1)
    stored = await service.get_task(task.id)
    assert stored.failure_count == 3 and not stored.enabled and stored.state == TaskState.FAILED
    assert stored.last_error == "sensor offline"
    assert store.kinds() == ["monitor_check_failed", "monitor_disabled"]
    await service.tick()
    assert FlagCondition.calls["broken"] == 3


async def test_check_now_on_a_monitor():
    service, _, _ = make_service()
    task = await service.create_task(monitor_spec("now"))
    assert await service.run_now(task.id) is None  # not met: nothing runs
    FlagCondition.values["now"] = True
    execution = await service.run_now(task.id)
    assert execution is not None and execution.trigger == Trigger.CONDITION
    await settle(service)


# ---------------------------------------------------------------- editing
async def test_editing_and_disabling():
    service, _, clock = make_service()
    task = await service.create_task(TaskSpec(name="d", instructions="x", schedule=Schedule(kind="daily", time="06:00")))
    edited = await service.update_task(task.id, TaskPatch(name="Dawn", schedule=Schedule(kind="weekly", time="07:30", days=[5, 6])))
    assert edited.name == "Dawn" and edited.schedule.kind == "weekly" and edited.next_run_at.weekday() in (5, 6)
    off = await service.set_enabled(task.id, False)
    assert not off.enabled
    clock.now = off.next_run_at + timedelta(minutes=1)
    assert (await service.tick())["claimed"] == 0
    with pytest.raises(ProactiveValidationError, match="no condition"):
        await service.update_task(task.id, TaskPatch(condition=Condition(type="test_flag")))
    with pytest.raises(ProactiveNotFound):
        await service.update_task("a" * 32, TaskPatch(name="x"))
    await service.delete_task(task.id)
    with pytest.raises(ProactiveNotFound):
        await service.get_task(task.id)


async def test_deleting_a_task_cancels_its_active_run():
    slow = SlowTool(5)
    service, store, clock = make_service(FakeLLM(scripts={"t1": [call("slow"), text("x")]}), slow)
    task = await service.create_task(once_spec(clock, minutes=0))
    await service.tick()
    await asyncio.sleep(0.05)
    execution = (await service.executions(task.id))[0]
    await service.delete_task(task.id)
    await settle(service)
    assert (await service._engine.get(execution.workflow_id)).status == WorkflowStatus.CANCELLED  # noqa: SLF001
    assert store.executions == {}


# ---------------------------------------------------------------- restart recovery
async def test_restart_mid_run_marks_the_execution_interrupted_and_never_repeats_it():
    workflows = InMemoryWorkflowStore()
    registry = build_registry()
    engine1 = make_engine(FakeLLM(), registry, store=workflows)
    service1, store, clock = make_service(engine=engine1)
    task = await service1.create_task(once_spec(clock, minutes=0))
    # simulate the first process: the execution started a workflow that was mid-run when the process died
    wf = await engine1.create_from_plan("x", chain_plan(1))
    stuck = await workflows.get(wf.id)
    stuck.transition(WorkflowStatus.RUNNING)
    stuck.tasks[0].transition(TaskStatus.RUNNING)
    await workflows.save(stuck)
    from app.proactive.models import ExecutionDraft

    execution = await store.insert_execution(task.id, ExecutionDraft(trigger=Trigger.SCHEDULE, trigger_key="schedule:x", status=S.RUNNING))
    await store.update_execution(execution.id, workflow_id=wf.id, started_at=clock.now)

    engine2 = make_engine(FakeLLM(), registry, store=workflows)  # the new process
    service2, _, _ = make_service(engine=engine2, store=store, clock=clock)
    clock.advance(minutes=5)
    await service2.reconcile()
    done = await store.get_execution(execution.id)
    assert done.status == S.INTERRUPTED and "restarted" in done.error
    assert (await engine2.get(wf.id)).status == WorkflowStatus.CANCELLED
    assert "task_stopped" in store.kinds()


async def test_restart_keeps_waiting_approvals_answerable():
    save = SaveTool()
    workflows = InMemoryWorkflowStore()
    engine1 = make_engine(FakeLLM(scripts={"t1": [call("save", text="kept")]}), build_registry(save), store=workflows)
    service1, store, clock = make_service(engine=engine1)
    task = await service1.create_task(once_spec(clock, minutes=0, permissions=Permissions(read_only=False)))
    await service1.tick()
    await settle(service1)
    execution = (await service1.executions(task.id))[0]
    assert execution.status == S.WAITING_FOR_APPROVAL

    engine2 = make_engine(FakeLLM(scripts={"t1": [text("finished after restart")]}), build_registry(save), store=workflows)
    service2, _, _ = make_service(engine=engine2, store=store, clock=clock)
    await service2.reconcile()
    assert (await store.get_execution(execution.id)).status == S.WAITING_FOR_APPROVAL
    await engine2.approve(execution.workflow_id)
    await engine2.run(execution.workflow_id)
    await service2.reconcile()
    assert save.saved == ["kept"]
    assert (await store.get_execution(execution.id)).status == S.COMPLETED


async def test_pending_notify_execution_is_delivered_after_a_restart():
    service, store, clock = make_service()
    task = await service.create_task(TaskSpec(name="n", mode=RunMode.NOTIFY, schedule=Schedule(kind="once", at=clock.now)))
    from app.proactive.models import ExecutionDraft

    execution = await store.insert_execution(task.id, ExecutionDraft(trigger=Trigger.SCHEDULE, trigger_key="k", status=S.PENDING))
    await service.reconcile()
    await settle(service)
    assert (await store.get_execution(execution.id)).status == S.COMPLETED
    assert store.kinds() == ["task_notice"]


# ---------------------------------------------------------------- notifications
async def test_notifications_are_deduplicated_and_acknowledged():
    service, store, clock = make_service()
    task = await service.create_task(once_spec(clock, minutes=0))
    first = await service._notify("x", "info", "t", "b", task, None, dedupe="same")  # noqa: SLF001
    second = await service._notify("x", "info", "t", "b", task, None, dedupe="same")  # noqa: SLF001
    assert first is not None and second is None
    await service._notify("y", "info", "t2", "b", task, None, dedupe="other")  # noqa: SLF001
    assert len(await service.notifications(unread_only=True)) == 2
    assert await service.acknowledge([first.id]) == 1
    assert [n.dedupe_key for n in await service.notifications(unread_only=True)] == ["other"]
    assert await service.acknowledge(None) == 1
    assert await service.notifications(unread_only=True) == []
    status = await service.status()
    assert status["counts"]["unread"] == 0 and status["counts"]["tasks"] == 1
    assert any(c["type"] == "weather" for c in status["conditions"])


async def test_delivery_cursor_returns_only_newer_notifications_oldest_first():
    service, store, clock = make_service()
    reminder = await service.create_task(TaskSpec(name="Stretch", instructions="Time to stretch", mode=RunMode.NOTIFY,
                                                  schedule=Schedule(kind="once", at=clock.now)))
    await service.tick()
    await settle(service)
    [created] = await service.notifications(after_id=0)
    assert created.kind == "task_notice" and created.task_id == reminder.id
    assert (await service.status())["counts"]["latest_notification"] == created.id  # what the frontend polls

    # created while the frontend was away: all of them come back, in order, from its cursor
    for i in range(3):
        await service._notify("task_completed", "success", f"Done {i}", "", None, None, dedupe=f"away:{i}")  # noqa: SLF001
    missed = await service.notifications(after_id=created.id)
    assert [n.title for n in missed] == ["Done 0", "Done 1", "Done 2"]
    assert await service.notifications(after_id=missed[-1].id) == []
    assert [n.id for n in await service.notifications(after_id=created.id, limit=2)] == [missed[0].id, missed[1].id]

    # acknowledged ones are not delivered again, but stay in the history
    await service.acknowledge([missed[0].id])
    assert [n.title for n in await service.notifications(after_id=created.id, unread_only=True)] == ["Done 1", "Done 2"]
    assert [n.title for n in await service.notifications()] == ["Done 2", "Done 1", "Done 0", "Stretch"]
