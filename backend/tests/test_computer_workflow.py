"""Phase 7: computer interaction inside the existing Phase 5 workflow engine (planning, approvals, cancellation,
retries, activity trace), with no change to the engine's lifecycle rules."""

import asyncio

from app.services.llm import LLMUnavailableError
from app.workflow.models import TaskStatus, WorkflowStatus
from tests.computer_helpers import CART, DONE, FakeProvider, computer_registry, make_controller
from tests.workflow_helpers import EchoTool, FakeLLM, call, chain_plan, make_engine, text

W, T = WorkflowStatus, TaskStatus


def engine_for(controller, llm, **config):
    return make_engine(llm, computer_registry(controller, EchoTool()), **config)


async def test_the_planner_is_offered_the_computer_tool():
    controller, _ = make_controller()
    engine = engine_for(controller, FakeLLM())
    instruction = engine._planner._instruction(set())  # noqa: SLF001
    assert "- computer: Observe and operate the computer environment" in instruction


async def test_a_workflow_task_observes_acts_and_records_verified_activity():
    controller, provider = make_controller()
    llm = FakeLLM(scripts={"t1": [
        call("computer", action="observe"),
        call("computer", "c2", action="click", target="Cart", observation_id="o1", expect="your cart"),
        text("The cart holds one item."),
    ]})
    engine = engine_for(controller, llm)
    wf = await engine.create_from_plan("check my cart", chain_plan(2, {"t1": ["computer"]}))
    done = await engine.run(wf.id)
    assert done.status == W.COMPLETED and provider.url == CART
    activity = [e.message for e in done.events if e.kind == "tool_activity"]
    assert activity == [
        "t1: 'computer' Observe shop.example.com · 8 elements",
        "t1: 'computer' Click 'Cart' (link) · shop.example.com · low risk · Verified",
    ]
    assert "The cart holds one item." in llm.prompts["t2"] and "UNTRUSTED_CONTENT" in llm.prompts["t2"]


async def _at_cart(controller):
    from tests.computer_helpers import act

    await act(controller, action="observe")
    await act(controller, action="click", target="e1", observation_id="o1")


async def test_a_high_risk_action_pauses_the_workflow_until_the_user_approves_it():
    controller, provider = make_controller()
    await _at_cart(controller)
    llm = FakeLLM(scripts={"t1": [call("computer", action="click", target="Place order", observation_id="o2"), text("Ordered.")]})
    engine = engine_for(controller, llm)
    wf = await engine.create_from_plan("buy it", chain_plan(1, {"t1": ["computer"]}))
    waiting = await engine.run(wf.id)
    task = waiting.task("t1")
    assert waiting.status == W.WAITING_FOR_APPROVAL and task.pending_approval.tool_name == "computer"
    assert "Place order" in task.pending_approval.description and provider.url == CART
    assert engine.has_pending_approvals()
    await engine.approve(wf.id, task_id="t1", call_id=task.pending_approval.call_id)
    done = await engine.run(wf.id)
    assert done.status == W.COMPLETED and provider.url == DONE and not engine.has_pending_approvals()
    clicks = [r for r in provider.performed if r.kind == "click"]
    assert len(clicks) == 2  # the earlier link click and the approved order: exactly once


async def test_a_rejected_action_is_never_performed():
    controller, provider = make_controller()
    await _at_cart(controller)
    llm = FakeLLM(scripts={"t1": [call("computer", action="click", target="e1", observation_id="o2")]})
    engine = engine_for(controller, llm)
    wf = await engine.create_from_plan("buy it", chain_plan(2, {"t1": ["computer"]}))
    waiting = await engine.run(wf.id)
    rejected = await engine.reject(wf.id, task_id="t1", call_id=waiting.task("t1").pending_approval.call_id)
    assert rejected.task("t1").status == T.CANCELLED and rejected.task("t2").status == T.BLOCKED and provider.url == CART


async def test_while_a_workflow_approval_waits_no_computer_action_can_run_anywhere():
    controller, provider = make_controller()
    await _at_cart(controller)
    llm = FakeLLM(scripts={"t1": [call("computer", action="click", target="e1", observation_id="o2")]})
    engine = engine_for(controller, llm)
    controller._approval_pending = engine.has_pending_approvals  # what app.api.deps wires up
    wf = await engine.create_from_plan("buy it", chain_plan(1, {"t1": ["computer"]}))
    await engine.run(wf.id)
    from tests.computer_helpers import act

    # e.g. a desktop click on the workflow card's Approve button, or typing "yes" into ALFRED's own chat field
    report = await act(controller, action="click", target="e3", observation_id="o2")
    assert not report.success and "approval is waiting" in report.error and provider.url == CART


async def test_cancelling_a_workflow_stops_the_computer_action_in_flight():
    provider = FakeProvider()
    provider.gate = asyncio.Event()  # the click never finishes on its own
    controller, _ = make_controller(provider, action_timeout=30)
    llm = FakeLLM(scripts={"t1": [call("computer", action="observe"), call("computer", "c2", action="click", target="Help", observation_id="o1")]})
    engine = engine_for(controller, llm)
    wf = await engine.create_from_plan("open help", chain_plan(2, {"t1": ["computer"]}))
    engine.spawn(wf.id)
    await asyncio.wait_for(provider.started_action.wait(), 5)
    assert controller.busy
    cancelled = await engine.cancel(wf.id)
    assert cancelled.status == W.CANCELLED and cancelled.task("t1").status == T.CANCELLED
    assert "may have completed" in cancelled.task("t1").error and not controller.busy
    assert cancelled.task("t2").status == T.CANCELLED


async def test_a_task_that_already_acted_is_not_retried_automatically():
    controller, provider = make_controller()
    llm = FakeLLM(scripts={"t1": [
        call("computer", action="observe"),
        call("computer", "c2", action="click", target="Help", observation_id="o1"),
        LLMUnavailableError("overloaded"),
    ]})
    engine = engine_for(controller, llm, max_task_retries=3)
    wf = await engine.create_from_plan("help", chain_plan(1, {"t1": ["computer"]}))
    done = await engine.run(wf.id)
    assert done.status == W.FAILED and done.task("t1").attempts == 1
    assert len([r for r in provider.performed if r.kind == "click"]) == 1


async def test_computer_tasks_never_run_in_parallel():
    controller, _ = make_controller()
    engine = engine_for(controller, FakeLLM(), concurrency=3)
    plan = chain_plan(3, {"t1": ["computer"], "t2": ["computer"], "t3": ["echo"]})
    for task in plan.tasks:
        task.depends_on = []
    wf = await engine.create_from_plan("look at three things", plan)
    batch = engine._select_batch(await engine._load(wf.id))  # noqa: SLF001
    assert len(batch) == 1
