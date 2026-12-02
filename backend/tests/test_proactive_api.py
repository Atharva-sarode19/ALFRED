"""HTTP-level tests for /api/proactive (fake LLM, in-memory store) and the 503 without PostgreSQL."""

import time
from datetime import timedelta
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from app.api import deps
from app.api import proactive as proactive_api
from app.main import app
from tests.proactive_helpers import FlagCondition, make_service
from tests.workflow_helpers import FakeLLM, SaveTool, call, text


@pytest.fixture
def api():
    save = SaveTool()
    llm = FakeLLM(scripts={"t1": [call("save", text="api"), text("saved")]})
    service, store, clock = make_service(llm, save)
    app.dependency_overrides[proactive_api.require_proactive] = lambda: service
    app.dependency_overrides[deps.get_workflow_engine] = lambda: service._engine  # noqa: SLF001
    with mock.patch.object(proactive_api, "get_proactive", return_value=service), TestClient(app) as client:
        yield client, service, store, clock, save
    app.dependency_overrides.clear()
    FlagCondition.values.clear()


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def daily(**extra):
    return {"name": "Morning brief", "instructions": "Weather in Pune", "timezone": "Asia/Kolkata",
            "schedule": {"kind": "daily", "time": "08:00"}, **extra}


def test_disabled_without_postgres():
    with mock.patch.object(deps, "_proactive", None), mock.patch.object(deps, "_proactive_built", True):
        client = TestClient(app)
        assert client.get("/api/proactive/status").json() == {"enabled": False, "detail": proactive_api._DISABLED}  # noqa: SLF001
        res = client.get("/api/proactive/tasks")
        assert res.status_code == 503 and "PostgreSQL" in res.json()["detail"]
        assert client.post("/api/proactive/tasks", json=daily()).status_code == 503
        # the condition catalogue is static and always available
        assert any(c["type"] == "weather" for c in client.get("/api/proactive/conditions").json())


def test_create_list_get_update_and_delete(api):
    client, _, _, _, _ = api
    res = client.post("/api/proactive/tasks", json=daily())
    assert res.status_code == 201, res.text
    task = res.json()
    assert task["description"] == "Daily at 08:00 (Asia/Kolkata)" and task["enabled"] is True
    assert task["permissions"] == {"read_only": True, "allow_computer": False} and task["next_run_at"]
    assert task["active_execution"] is None

    listed = client.get("/api/proactive/tasks").json()
    assert [t["id"] for t in listed] == [task["id"]]
    assert client.get("/api/proactive/tasks?kind=monitor").json() == []

    detail = client.get(f"/api/proactive/tasks/{task['id']}").json()
    assert detail["executions"] == [] and detail["name"] == "Morning brief"

    patched = client.patch(f"/api/proactive/tasks/{task['id']}", json={"name": "Brief", "schedule": {"kind": "weekly", "time": "07:00", "days": [0, 2]}})
    assert patched.status_code == 200 and patched.json()["description"] == "Every Mon, Wed at 07:00 (Asia/Kolkata)"
    off = client.post(f"/api/proactive/tasks/{task['id']}/disable").json()
    assert off["enabled"] is False
    assert client.post(f"/api/proactive/tasks/{task['id']}/enable").json()["enabled"] is True

    assert client.delete(f"/api/proactive/tasks/{task['id']}").status_code == 204
    assert client.get(f"/api/proactive/tasks/{task['id']}").status_code == 404


def test_validation_and_ids(api):
    client, *_ = api
    bad = client.post("/api/proactive/tasks", json=daily(schedule={"kind": "daily", "time": "25:00"}))
    assert bad.status_code == 422 and "08:30" in bad.json()["detail"]
    assert client.post("/api/proactive/tasks", json={"name": "x"}).status_code == 422
    assert client.post("/api/proactive/tasks", json=daily(name="")).status_code == 422  # schema validation
    assert client.get("/api/proactive/tasks/not-an-id").status_code == 422
    assert client.get(f"/api/proactive/tasks/{'0' * 32}").status_code == 404
    assert client.post(f"/api/proactive/tasks/{'0' * 32}/cancel").status_code == 404


def test_run_now_pauses_for_approval_then_the_existing_workflow_api_approves(api):
    client, service, store, _, save = api
    task = client.post("/api/proactive/tasks", json=daily(permissions={"read_only": False})).json()
    res = client.post(f"/api/proactive/tasks/{task['id']}/run")
    assert res.status_code == 200 and res.json()["execution"]["trigger"] == "manual"
    assert client.post(f"/api/proactive/tasks/{task['id']}/run").status_code == 409  # already running

    def waiting():
        return client.get(f"/api/proactive/tasks/{task['id']}").json()["executions"][0]["status"] == "waiting_for_approval"

    assert wait_for(waiting)
    execution = client.get(f"/api/proactive/tasks/{task['id']}/executions").json()[0]
    assert save.saved == []
    notes = client.get("/api/proactive/notifications?unread=true").json()
    assert [n["kind"] for n in notes] == ["approval_required"] and notes[0]["workflow_id"] == execution["workflow_id"]

    wf = client.get(f"/api/workflows/{execution['workflow_id']}").json()
    assert wf["origin"]["kind"] == "proactive" and wf["origin"]["task_id"] == task["id"] and wf["origin"]["strict"] is True
    pending = next(t for t in wf["tasks"] if t["pending_approval"])["pending_approval"]
    approved = client.post(f"/api/workflows/{wf['id']}/approve", json={"call_id": pending["call_id"], "wait": True})
    assert approved.json()["status"] == "completed" and save.saved == ["api"]

    status = client.get("/api/proactive/status").json()  # the status call reconciles nothing itself...
    assert status["enabled"] is True and "limits" in status
    client.portal.call(service.reconcile)  # ...the scheduler tick does
    assert wait_for(lambda: client.get(f"/api/proactive/tasks/{task['id']}/executions").json()[0]["status"] == "completed")
    kinds = [n["kind"] for n in client.get("/api/proactive/notifications").json()]
    assert kinds == ["task_completed", "approval_required"]
    assert client.post("/api/proactive/notifications/ack-all").json() == {"acknowledged": 2}
    assert client.get("/api/proactive/notifications?unread=true").json() == []
    failed = client.get("/api/proactive/executions?status=failed").json()
    assert failed == []


def test_cancel_and_acknowledge_one(api):
    client, service, store, _, _ = api
    task = client.post("/api/proactive/tasks", json=daily(permissions={"read_only": False})).json()
    client.post(f"/api/proactive/tasks/{task['id']}/run")
    assert wait_for(lambda: client.get(f"/api/proactive/tasks/{task['id']}").json()["active_execution"]
                    and client.get(f"/api/proactive/tasks/{task['id']}").json()["active_execution"]["status"] == "waiting_for_approval")
    cancelled = client.post(f"/api/proactive/tasks/{task['id']}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert client.post(f"/api/proactive/tasks/{task['id']}/cancel").status_code == 409
    [note] = client.get("/api/proactive/notifications").json()
    assert client.post(f"/api/proactive/notifications/{note['id']}/ack").json() == {"acknowledged": 1}
    assert client.post(f"/api/proactive/notifications/{note['id']}/ack").json() == {"acknowledged": 0}


def test_reminder_notification_is_delivered_through_the_cursor(api):
    client, service, _, clock, _ = api
    assert client.get("/api/proactive/notifications?after_id=0").json() == []
    reminder = {"name": "Call Mum", "instructions": "Time to call", "mode": "notify",
                "schedule": {"kind": "once", "at": clock.now.isoformat()}}
    task = client.post("/api/proactive/tasks", json=reminder).json()
    client.portal.call(service.tick)
    assert wait_for(lambda: client.get("/api/proactive/status").json()["counts"]["latest_notification"] > 0)
    latest = client.get("/api/proactive/status").json()["counts"]["latest_notification"]
    [note] = client.get("/api/proactive/notifications?unread=true&after_id=0&limit=50").json()
    assert note["id"] == latest and note["kind"] == "task_notice" and note["title"] == "Call Mum"
    assert note["body"] == "Time to call" and note["task_id"] == task["id"] and note["acknowledged_at"] is None
    assert client.get(f"/api/proactive/notifications?after_id={latest}").json() == []
    assert client.get("/api/proactive/notifications?after_id=-1").status_code == 422
    # still listed (Activity history) until acknowledged
    assert [n["id"] for n in client.get("/api/proactive/notifications?unread=true").json()] == [latest]


def test_reminder_chain_with_the_real_scheduler_loop_after_the_frontend_initialised(api, caplog):
    """Scheduled reminder -> scheduler loop -> execution -> notification row -> status -> after_id fetch, with the
    frontend's view taken *before* the reminder exists (as a page that is already open)."""
    from app.proactive.scheduler import ProactiveScheduler

    client, service, _, clock, _ = api
    caplog.set_level("INFO")
    # the frontend initialised: its first status poll gives the cursor
    cursor = client.get("/api/proactive/status").json()["counts"]["latest_notification"]
    task = client.post("/api/proactive/tasks", json={
        "name": "Stand up", "instructions": "Stretch your legs", "mode": "notify",
        "schedule": {"kind": "once", "at": (clock.now + timedelta(minutes=2)).isoformat()},
    }).json()
    scheduler = ProactiveScheduler(service, tick_seconds=60)
    scheduler._tick = 0.05  # noqa: SLF001 - the loop itself, just faster
    client.portal.call(scheduler.start)
    try:
        time.sleep(0.3)
        assert client.get("/api/proactive/status").json()["counts"]["latest_notification"] == cursor  # not due yet
        clock.advance(minutes=2)  # the reminder is due
        assert wait_for(lambda: client.get("/api/proactive/status").json()["counts"]["latest_notification"] > cursor)
    finally:
        client.portal.call(scheduler.stop)
    [execution] = client.get(f"/api/proactive/tasks/{task['id']}/executions").json()
    assert execution["status"] == "completed" and execution["trigger"] == "schedule"
    latest = client.get("/api/proactive/status").json()["counts"]["latest_notification"]
    [note] = client.get(f"/api/proactive/notifications?unread=true&after_id={cursor}&limit=50").json()
    assert note["id"] == latest and note["kind"] == "task_notice" and note["title"] == "Stand up"
    assert note["body"] == "Stretch your legs" and note["acknowledged_at"] is None and note["execution_id"] == execution["id"]
    logs = caplog.text
    for line in ("created (scheduled, notify); next run", "triggered by its schedule", f"Proactive execution {execution['id']} of task",
                 f"Notification {latest} created (task_notice)", f"Status reports latest notification {latest}"):
        assert line in logs, line


def test_monitor_through_the_api(api):
    client, *_ = api
    body = {"name": "Cold", "kind": "monitor", "mode": "notify", "check_interval_minutes": 1,
            "condition": {"type": "test_flag", "params": {"name": "api"}}}
    task = client.post("/api/proactive/tasks", json=body).json()
    assert task["kind"] == "monitor" and task["check_interval_seconds"] == 60 and "checked every 1 minute" in task["description"]
    assert client.post(f"/api/proactive/tasks/{task['id']}/run").json()["execution"] is None
    FlagCondition.values["api"] = True
    assert client.post(f"/api/proactive/tasks/{task['id']}/run").json()["execution"]["trigger"] == "condition"
    assert wait_for(lambda: any(n["kind"] == "condition_triggered" for n in client.get("/api/proactive/notifications").json()))
    weather = {**body, "condition": {"type": "weather", "params": {"location": "Pune", "threshold": 5}}}
    res = client.post("/api/proactive/tasks", json=weather)
    assert res.status_code == 422 and "at most every 5 minutes" in res.json()["detail"]
    ok = client.post("/api/proactive/tasks", json={**weather, "check_interval_minutes": 30})
    assert ok.status_code == 201 and ok.json()["condition"]["params"]["operator"] == "below"
