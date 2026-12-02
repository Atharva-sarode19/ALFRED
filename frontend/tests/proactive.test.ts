import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { ProactiveNotification, ProactiveTask, Workflow } from "../src/types.ts";
import {
  buildBody,
  emptyForm,
  filterTasks,
  formFromTask,
  formatLocal,
  hasFailed,
  notificationTone,
  originLabel,
  patchBody,
  sortNotifications,
  summaryLine,
  taskGroup,
  taskStatusLabel,
  toZonedInput,
  workflowDurationMs,
} from "../src/utils/proactive.ts";

const task = (extra: Partial<ProactiveTask> = {}): ProactiveTask => ({
  id: "t" + Math.random().toString(16).slice(2),
  name: "Brief",
  kind: "scheduled",
  instructions: "weather",
  mode: "agent",
  schedule: { kind: "daily", time: "08:00", days: [] },
  condition: null,
  check_interval_seconds: null,
  timezone: "Asia/Kolkata",
  permissions: { read_only: true, allow_computer: false },
  enabled: true,
  state: "active",
  max_runs: null,
  cooldown_seconds: 0,
  max_failures: 3,
  run_count: 0,
  failure_count: 0,
  next_run_at: "2026-12-01T02:30:00Z",
  last_run_at: null,
  last_status: null,
  last_error: null,
  last_checked_at: null,
  last_triggered_at: null,
  created_at: "2026-11-30T10:00:00Z",
  updated_at: "2026-11-30T10:00:00Z",
  description: "Daily at 08:00 (Asia/Kolkata)",
  active_execution: null,
  ...extra,
});

describe("proactive task lists", () => {
  const once = task({ schedule: { kind: "once", at: "2026-12-01T03:30:00Z" } });
  const daily = task();
  const monitor = task({ kind: "monitor", schedule: null, condition: { type: "weather", params: {} }, check_interval_seconds: 900 });
  const broken = task({ state: "failed", enabled: false });
  const all = [once, daily, monitor, broken];

  it("groups and filters", () => {
    assert.deepEqual([once, daily, monitor].map(taskGroup), ["once", "recurring", "monitor"]);
    assert.deepEqual(filterTasks(all, "once"), [once]);
    assert.deepEqual(filterTasks(all, "recurring"), [daily, broken]);
    assert.deepEqual(filterTasks(all, "monitor"), [monitor]);
    assert.deepEqual(filterTasks(all, "failed"), [broken]);
    assert.equal(filterTasks(all, "all").length, 4);
    assert.ok(hasFailed(task({ last_status: "timed_out" })) && hasFailed(task({ last_status: "check_failed" })));
    assert.ok(!hasFailed(task({ last_status: "completed" })));
    assert.equal(summaryLine(all), "3 scheduled, 1 monitor");
  });

  it("labels what is happening now first", () => {
    const running = { id: 1, status: "running" } as ProactiveTask["active_execution"];
    const waiting = { id: 2, status: "waiting_for_approval" } as ProactiveTask["active_execution"];
    assert.equal(taskStatusLabel(task({ active_execution: waiting })), "Waiting for approval");
    assert.equal(taskStatusLabel(task({ active_execution: running, enabled: false })), "Running");
    assert.equal(taskStatusLabel(broken), "Failed");
    assert.equal(taskStatusLabel(task({ enabled: false })), "Disabled");
    assert.equal(taskStatusLabel(task({ state: "completed" })), "Completed");
    assert.equal(taskStatusLabel(monitor), "Watching");
    assert.equal(taskStatusLabel(daily), "Scheduled");
  });

  it("formats times locally", () => {
    assert.equal(formatLocal("2026-12-01T02:30:00Z", "Asia/Kolkata", "en-GB"), "Tue 1 Dec, 08:00");
    assert.equal(formatLocal(null), "—");
    assert.equal(toZonedInput("2026-12-01T03:30:00Z", "Asia/Kolkata"), "2026-12-01T09:00");
  });
});

describe("the task form", () => {
  it("builds each schedule kind", () => {
    const form = { ...emptyForm("Asia/Kolkata"), name: " Brief ", instructions: "weather in Pune" };
    const daily = buildBody(form);
    assert.ok("body" in daily);
    assert.deepEqual(daily.body.schedule, { kind: "daily", time: "08:00" });
    assert.equal(daily.body.name, "Brief");
    assert.deepEqual(daily.body.permissions, { read_only: true, allow_computer: false });

    const weekly = buildBody({ ...form, type: "weekly", days: [4, 0] });
    assert.ok("body" in weekly && weekly.body.schedule?.kind === "weekly");
    assert.deepEqual("body" in weekly && weekly.body.schedule?.days, [0, 4]);

    const once = buildBody({ ...form, type: "once", at: "2026-12-01T09:00" });
    assert.deepEqual("body" in once && once.body.schedule, { kind: "once", at: "2026-12-01T09:00:00" });

    const interval = buildBody({ ...form, type: "interval", everyMinutes: "30" });
    assert.deepEqual("body" in interval && interval.body.schedule, { kind: "interval", every_minutes: 30 });
  });

  it("builds a monitor with typed parameters", () => {
    const form = {
      ...emptyForm("UTC"), name: "Cold", mode: "notify" as const, type: "monitor" as const, instructions: "",
      conditionType: "weather", conditionParams: { location: "Pune", metric: "temperature", operator: "below", threshold: "5", units: "metric" },
      checkMinutes: "30", cooldownMinutes: "120",
    };
    const built = buildBody(form);
    assert.ok("body" in built);
    assert.equal(built.body.kind, "monitor");
    assert.deepEqual(built.body.condition, { type: "weather", params: { location: "Pune", metric: "temperature", operator: "below", threshold: 5, units: "metric" } });
    assert.equal(built.body.check_interval_minutes, 30);
    assert.equal(built.body.cooldown_minutes, 120);
    const multi = buildBody({ ...form, conditionType: "workflow_status", conditionParams: { workflow_id: "a".repeat(32), statuses: "completed, failed" } });
    assert.deepEqual("body" in multi && multi.body.condition?.params.statuses, ["completed", "failed"]);
  });

  it("explains what is missing", () => {
    const form = emptyForm("UTC");
    assert.deepEqual(buildBody(form), { error: "Give the task a name." });
    assert.deepEqual(buildBody({ ...form, name: "x" }), { error: "Say what ALFRED should do, or choose Notify only." });
    assert.ok("body" in buildBody({ ...form, name: "x", mode: "notify" }));
    assert.deepEqual(buildBody({ ...form, name: "x", mode: "notify", type: "once", at: "" }), { error: "Choose the date and time to run." });
    assert.deepEqual(buildBody({ ...form, name: "x", mode: "notify", type: "weekly", days: [] }), { error: "Choose at least one day." });
    assert.deepEqual(buildBody({ ...form, name: "x", mode: "notify", type: "monitor", conditionParams: { location: "", threshold: "" } }), {
      error: "Place is required.",
    });
    assert.deepEqual(buildBody({ ...form, name: "x", mode: "notify", maxRuns: "1.5" }), { error: "Maximum runs must be a whole number." });
  });

  it("never allows the computer on a read-only task", () => {
    const built = buildBody({ ...emptyForm("UTC"), name: "x", mode: "notify", readOnly: true, allowComputer: true });
    assert.ok("body" in built && built.body.permissions.allow_computer === false);
  });

  it("round-trips an existing task for editing, without changing its kind", () => {
    const original = task({ schedule: { kind: "once", at: "2026-12-01T03:30:00Z" }, max_runs: 3, cooldown_seconds: 600 });
    const form = formFromTask(original);
    assert.equal(form.type, "once");
    assert.equal(form.at, "2026-12-01T09:00");
    assert.equal(form.maxRuns, "3");
    const built = buildBody(form);
    assert.ok("body" in built);
    assert.equal("kind" in patchBody(built.body), false);
    const monitorForm = formFromTask(task({ kind: "monitor", schedule: null, check_interval_seconds: 1800,
      condition: { type: "web_results", params: { query: "alfred", max_results: 5 } } }));
    assert.equal(monitorForm.type, "monitor");
    assert.deepEqual(monitorForm.conditionParams, { query: "alfred", max_results: "5" });
    assert.equal(monitorForm.checkMinutes, "30");
  });
});

describe("notifications and Activity", () => {
  const note = (id: number, kind: string, severity: ProactiveNotification["severity"]): ProactiveNotification => ({
    id, kind, severity, title: "t", body: "", task_id: null, execution_id: null, workflow_id: null,
    created_at: "2026-11-30T10:00:00Z", acknowledged_at: null,
  });

  it("puts approvals first, then newest", () => {
    const sorted = sortNotifications([note(1, "task_completed", "success"), note(2, "approval_required", "warning"), note(3, "task_failed", "error")]);
    assert.deepEqual(sorted.map((n) => n.id), [2, 3, 1]);
    assert.deepEqual(sorted.map(notificationTone), ["wait", "fail", "ok"]);
    assert.equal(notificationTone(note(4, "task_notice", "info")), "info");
  });

  it("labels workflows started by proactive tasks, and only those", () => {
    const base = { created_at: "2026-11-30T10:00:00Z", completed_at: "2026-11-30T10:01:05Z" } as Workflow;
    const proactive = { ...base, origin: { kind: "proactive", task_id: "x", task_name: "Morning brief", trigger: "schedule", execution_id: 1, strict: true, excluded_tools: [] } };
    assert.equal(originLabel(proactive), "Proactive · Morning brief · Schedule");
    assert.equal(originLabel({ ...proactive, origin: { ...proactive.origin, trigger: "condition" } }), "Proactive · Morning brief · Condition");
    assert.equal(originLabel(base), null);
    assert.equal(originLabel({ ...base, origin: null }), null);
    assert.equal(workflowDurationMs(proactive), 65_000);
    assert.equal(workflowDurationMs({ ...base, completed_at: null }), null);
  });
});
