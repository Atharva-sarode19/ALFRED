"""
Phase 8 persistence against a real PostgreSQL database: migration 003, the proactive store's duplicate protection,
workflow origins, and message submission times.

Set TEST_DATABASE_URL to a *disposable* database (the proactive, workflow and conversation tables are emptied for
every test). Without it these tests are skipped.
"""

import os
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone

from app.database import migrator
from app.database.postgres import PostgresManager
from app.memory.conversations import ConversationManager
from app.proactive.models import (
    Condition,
    ExecutionDraft,
    ExecutionStatus,
    NotificationDraft,
    ProactiveTask,
    Schedule,
    TaskKind,
    TaskSpec,
    Trigger,
)
from app.proactive.store import Claim, PostgresProactiveStore
from app.workflow.models import WorkflowOrigin
from app.workflow.store import PostgresWorkflowStore
from tests.proactive_helpers import Clock, make_service, settle
from tests.workflow_helpers import FakeLLM, build_registry, chain_plan, make_engine

DSN = os.getenv("TEST_DATABASE_URL")
S = ExecutionStatus
UTC = timezone.utc


@unittest.skipUnless(DSN, "TEST_DATABASE_URL is not set")
class PostgresProactiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = PostgresManager(DSN, min_size=1, max_size=4, connect_timeout=5)
        migrator.migrate(self.db)
        with self.db.connection() as conn:
            conn.execute("TRUNCATE notifications, proactive_executions, proactive_tasks RESTART IDENTITY CASCADE")
            conn.execute("TRUNCATE workflows CASCADE")
            conn.execute("TRUNCATE conversations, messages RESTART IDENTITY CASCADE")
        self.addCleanup(self.db.close)
        self.store = PostgresProactiveStore(self.db)
        self.now = datetime.now(UTC).replace(microsecond=0)

    def task(self, **kw) -> ProactiveTask:
        kw.setdefault("name", "t")
        kw.setdefault("kind", TaskKind.SCHEDULED)
        kw.setdefault("instructions", "x")
        kw.setdefault("schedule", Schedule(kind="daily", time="08:00"))
        kw.setdefault("next_run_at", self.now - timedelta(seconds=1))
        return ProactiveTask(**kw)

    def test_migration_003_is_additive(self):
        self.assertIn("003", migrator.applied_versions(self.db))
        self.assertEqual(migrator.migrate(self.db), [])
        with self.db.connection() as conn:
            tables = {r["tablename"] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
            columns = {
                (r["table_name"], r["column_name"]): r["is_nullable"]
                for r in conn.execute(
                    "SELECT table_name, column_name, is_nullable FROM information_schema.columns "
                    "WHERE table_name IN ('messages', 'workflows')"
                )
            }
        self.assertTrue({"proactive_tasks", "proactive_executions", "notifications", "messages", "workflows", "memories"} <= tables)
        for key in (("messages", "submitted_at"), ("messages", "model"), ("workflows", "origin")):
            self.assertEqual(columns[key], "YES")  # nullable: existing rows stay valid

    async def test_task_round_trip_and_runtime_updates(self):
        spec_task = self.task(
            kind=TaskKind.MONITOR, schedule=None, condition=Condition(type="weather", params={"location": "Pune", "threshold": 5}),
            check_interval_seconds=900, condition_state={"met": False},
        )
        created = await self.store.create_task(spec_task)
        self.assertEqual(created.condition.params["location"], "Pune")
        updated = await self.store.update_task_fields(created.id, failure_count=2, condition_state={"met": True}, last_status="x")
        self.assertEqual((updated.failure_count, updated.condition_state, updated.name), (2, {"met": True}, "t"))
        with self.assertRaises(ValueError):
            await self.store.update_task_fields(created.id, name="not a runtime field")
        self.assertEqual(len(await self.store.list_tasks(kind="monitor")), 1)
        self.assertTrue(await self.store.delete_task(created.id))
        self.assertIsNone(await self.store.get_task(created.id))

    async def test_constraints_prevent_duplicate_and_concurrent_runs(self):
        task = await self.store.create_task(self.task())
        first = await self.store.insert_execution(task.id, ExecutionDraft(trigger=Trigger.SCHEDULE, trigger_key="k1", status=S.PENDING))
        self.assertIsNotNone(first)
        self.assertIsNone(await self.store.insert_execution(task.id, ExecutionDraft(trigger=Trigger.SCHEDULE, trigger_key="k1", status=S.SKIPPED)))
        self.assertIsNone(await self.store.insert_execution(task.id, ExecutionDraft(trigger=Trigger.MANUAL, trigger_key="k2", status=S.PENDING)))
        # the partial unique index holds even if the application check were bypassed
        import psycopg

        with self.assertRaises(psycopg.errors.UniqueViolation), self.db.transaction() as conn:
            conn.execute("INSERT INTO proactive_executions (task_id, trigger, trigger_key, status) VALUES (%s, 'manual', 'k3', 'running')", (task.id,))
        await self.store.update_execution(first.id, status=S.COMPLETED, finished_at=self.now)
        self.assertIsNotNone(await self.store.insert_execution(task.id, ExecutionDraft(trigger=Trigger.MANUAL, trigger_key="k4", status=S.PENDING)))

    async def test_two_schedulers_never_claim_the_same_occurrence(self):
        task = await self.store.create_task(self.task())
        results = []

        def decide(t, active):
            time.sleep(0.3)  # hold the row lock while the other scheduler looks for due tasks
            t = t.model_copy(update={"next_run_at": self.now + timedelta(days=1)})
            return Claim(task=t, execution=ExecutionDraft(trigger=Trigger.SCHEDULE, trigger_key=f"schedule:{task.next_run_at.isoformat()}", status=S.PENDING))

        def claim():
            results.append(self.store._claim_due(self.now, 10, decide))  # noqa: SLF001 - two threads, two connections

        threads = [threading.Thread(target=claim) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        claimed = [c for batch in results for c in batch]
        self.assertEqual(len(claimed), 1)
        self.assertEqual(len(await self.store.list_executions(task_id=task.id)), 1)

    async def test_notifications_dedupe_ack_and_survive_task_deletion(self):
        task = await self.store.create_task(self.task())
        draft = NotificationDraft(kind="task_completed", title="Done", body="b", task_id=task.id, dedupe_key="exec:1:completed")
        note = await self.store.add_notification(draft)
        self.assertIsNotNone(note)
        self.assertIsNone(await self.store.add_notification(draft))
        orphan = await self.store.add_notification(draft.model_copy(update={"dedupe_key": "x", "task_id": "f" * 32, "execution_id": 999}))
        self.assertIsNone(orphan.task_id)
        self.assertIsNone(orphan.execution_id)
        self.assertEqual((await self.store.counts())["unread"], 2)
        self.assertEqual(await self.store.acknowledge([note.id], self.now), 1)
        await self.store.delete_task(task.id)
        [kept, _] = await self.store.list_notifications()
        self.assertIsNone(kept.task_id)
        self.assertEqual(len(await self.store.list_notifications(unread_only=True)), 1)
        # the delivery cursor: newer than an id, oldest first
        self.assertEqual([n.id for n in await self.store.list_notifications(after_id=0)], [note.id, orphan.id])
        self.assertEqual([n.id for n in await self.store.list_notifications(after_id=note.id)], [orphan.id])
        self.assertEqual(await self.store.list_notifications(after_id=orphan.id), [])
        self.assertEqual([n.id for n in await self.store.list_notifications(after_id=0, unread_only=True)], [orphan.id])

    async def test_service_end_to_end_with_postgres(self):
        clock = Clock()
        service, _, _ = make_service(FakeLLM(), store=self.store, clock=clock)
        task = await service.create_task(TaskSpec(name="pg", instructions="x", schedule=Schedule(kind="once", at=clock.now)))
        await service.tick()
        await settle(service)
        [execution] = await service.executions(task.id)
        self.assertEqual(execution.status, S.COMPLETED)
        self.assertEqual((await service.get_task(task.id)).state.value, "completed")
        await service.tick()
        self.assertEqual(len(await service.executions(task.id)), 1)
        self.assertEqual([n.kind for n in await service.notifications()], ["task_completed"])

    async def test_workflow_origin_is_persisted(self):
        workflows = PostgresWorkflowStore(self.db)
        engine = make_engine(FakeLLM(), build_registry(), store=workflows)
        origin = WorkflowOrigin(task_id="a" * 32, task_name="pg", trigger="schedule", execution_id=1, excluded_tools=["computer"])
        wf = await engine.create_from_plan("r", chain_plan(1), origin=origin)
        plain = await engine.create_from_plan("r", chain_plan(1))
        loaded = await PostgresWorkflowStore(self.db).get(wf.id)
        self.assertEqual(loaded.origin, origin)
        self.assertIsNone((await PostgresWorkflowStore(self.db).get(plain.id)).origin)

    def test_messages_keep_submission_time_and_model(self):
        conversations = ConversationManager(self.db)
        submitted = datetime(2026, 11, 30, 18, 42, 5, tzinfo=UTC)
        conversations.add_message("c1", "user", "hello", submitted_at=submitted, model="claude-opus-5.5")
        conversations.add_message("c1", "assistant", "Good evening, Sir.", model="claude-opus-5.5")
        conversations.add_message("c1", "user", "an old-style call")  # existing callers still work
        rows = conversations.messages("c1")
        self.assertEqual([r["role"] for r in rows], ["user", "assistant", "user"])
        self.assertEqual(rows[0]["submitted_at"], submitted)
        self.assertEqual(rows[0]["model"], "claude-opus-5.5")
        self.assertIsNone(rows[1]["submitted_at"])
        self.assertIsNone(rows[2]["submitted_at"])
        self.assertIsNone(rows[2]["model"])
