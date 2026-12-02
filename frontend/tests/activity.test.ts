import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { applyTrace } from "../src/utils/activity.ts";

describe("applyTrace", () => {
  it("tracks a tool from selection to completion", () => {
    const ev = applyTrace([], [
      { stage: "input", detail: "Request received" },
      { stage: "tool_selected", detail: "Selected tool: web_search" },
      { stage: "tool_result", detail: "'web_search' completed successfully" },
    ], "t1");
    assert.equal(ev.length, 1);
    assert.equal(ev[0].status, "completed");
  });

  it("walks the approval flow across two responses", () => {
    let ev = applyTrace([], [
      { stage: "tool_selected", detail: "Selected tool: notes" },
      { stage: "confirmation_required", detail: "'notes' needs your confirmation" },
    ], "t1");
    assert.equal(ev[0].status, "waiting");
    assert.equal(ev[0].approval, "required");
    ev = applyTrace(ev, [
      { stage: "confirmed", detail: "You approved 'notes'" },
      { stage: "tool_result", detail: "'notes' failed: disk full" },
    ], "t2");
    assert.equal(ev[0].approval, "approved");
    assert.equal(ev[0].status, "failed");
    assert.equal(ev[0].detail, "disk full");
  });

  it("marks a declined action as failed/declined and records memory notes", () => {
    let ev = applyTrace([], [
      { stage: "tool_selected", detail: "Selected tool: notes" },
      { stage: "confirmation_required", detail: "'notes' needs your confirmation" },
    ], "t1");
    ev = applyTrace(ev, [{ stage: "declined", detail: "You declined 'notes'" }, { stage: "memory_retrieved", detail: "Recalled 2 memories and 0 tasks" }], "t2");
    assert.equal(ev[0].approval, "declined");
    assert.equal(ev[1].kind, "memory");
  });
});

import { formatDuration } from "../src/utils/activity.ts";

describe("durations", () => {
  it("formats readable durations", () => {
    assert.equal(formatDuration(240), "240ms");
    assert.equal(formatDuration(1400), "1.4s");
    assert.equal(formatDuration(3200), "3.2s");
    assert.equal(formatDuration(12_400), "12s");
    assert.equal(formatDuration(65_000), "1m 05s");
  });

  it("keeps the backend-measured duration, and none when it is missing", () => {
    const timed = applyTrace([], [
      { stage: "tool_selected", detail: "Selected tool: calculator" },
      { stage: "tool_result", detail: "'calculator' completed successfully", duration_ms: 12 },
    ], "t1");
    assert.equal(timed[0].durationMs, 12);
    const untimed = applyTrace([], [
      { stage: "tool_selected", detail: "Selected tool: calculator" },
      { stage: "tool_result", detail: "'calculator' completed successfully" },
    ], "t2");
    assert.equal(untimed[0].durationMs, undefined);
  });
});
<<<<<<< HEAD

import { formatClock, groupActivity, isLongDetail, summarizeGroup, applyTrace as applyTraceForGrouping } from "../src/utils/activity.ts";

describe("Activity presentation helpers", () => {
  const steps = [
    { stage: "tool_selected", detail: "Selected tool: weather" },
    { stage: "tool_result", detail: "'weather' completed", duration_ms: 1400 },
    { stage: "tool_selected", detail: "Selected tool: notes" },
    { stage: "tool_result", detail: "'notes' failed: disk full", duration_ms: 20 },
  ];

  it("stamps new steps only when a time is given, so existing events are unchanged", () => {
    const plain = applyTraceForGrouping([], steps as never, "turn-1");
    assert.ok(plain.every((e) => !("at" in e)));
    const stamped = applyTraceForGrouping([], steps as never, "turn-1", "2026-12-02T10:00:00.000Z");
    assert.ok(stamped.every((e) => e.at === "2026-12-02T10:00:00.000Z"));
    assert.deepEqual(stamped.map(({ at: _at, ...rest }) => rest), plain);
  });

  it("groups consecutive steps by request without dropping or reordering any", () => {
    const first = applyTraceForGrouping([], steps as never, "turn-1", "2026-12-02T10:00:00.000Z");
    const all = applyTraceForGrouping(first, [{ stage: "error", detail: "boom" }] as never, "turn-2", "2026-12-02T10:05:00.000Z");
    const groups = groupActivity(all);
    assert.deepEqual(groups.map((g) => [g.key, g.label, g.events.length]), [["turn-1", "Request 1", 2], ["turn-2", "Request 2", 1]]);
    assert.deepEqual(groups.flatMap((g) => g.events), all);
    assert.equal(groups[0].durationMs, 1420);
    assert.equal(groups[0].failed, 1);
    assert.equal(groups[0].at, "2026-12-02T10:00:00.000Z");
  });

  it("summarises a request in one line", () => {
    const [g] = groupActivity(applyTraceForGrouping([], steps as never, "turn-1"));
    assert.equal(summarizeGroup(g), "2 steps · 1.4s · 1 failed");
    assert.equal(summarizeGroup({ events: [{} as never], durationMs: 0, failed: 0, open: 1 }), "1 step · 1 in progress");
  });

  it("labels a cancellation, formats a clock time, and folds only long or multi-line details", () => {
    assert.equal(groupActivity([{ id: "cancel-3-0", name: "computer", kind: "tool", status: "failed" }])[0].label, "Cancelled");
    assert.equal(formatClock("2026-11-30T13:12:05.000Z", { locale: "en-GB", timeZone: "Asia/Kolkata" }), "18:42:05");
    assert.equal(formatClock(undefined), null);
    assert.equal(formatClock("x"), null);
    assert.equal(isLongDetail("short"), false);
    assert.equal(isLongDetail("a\nb"), true);
    assert.equal(isLongDetail("x".repeat(200)), true);
    assert.equal(isLongDetail(undefined), false);
  });
});

describe("scheduling in Activity", () => {
  it("records a saved reminder as a schedule event with the spoken sentence", () => {
    const ev = applyTrace([], [
      { stage: "tool_selected", detail: "Selected tool: reminders" },
      { stage: "tool_result", detail: "'reminders' completed successfully" },
      { stage: "scheduled", detail: "Certainly. I've set a reminder for 7 PM to call the doctor." },
    ], "t1");
    assert.equal(ev.length, 2);
    assert.equal(ev[1].kind, "schedule");
    assert.equal(ev[1].status, "completed");
    assert.equal(ev[1].detail, "Certainly. I've set a reminder for 7 PM to call the doctor.");
  });
});
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
