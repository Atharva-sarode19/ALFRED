import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { applyTrace } from "../src/utils/activity.ts";
import { eventTone } from "../src/utils/workflow.ts";

describe("Phase 7: computer actions in the Activity panel", () => {
  it("shows what a computer action did on its existing tool row, with the measured duration", () => {
    const ev = applyTrace([], [
      { stage: "tool_selected", detail: "Selected tool: computer" },
      { stage: "tool_result", detail: "'computer' completed successfully", duration_ms: 812 },
      { stage: "tool_activity", detail: "'computer' Click 'Cart' (link) · shop.example.com · low risk · Verified" },
    ], "t1");
    assert.equal(ev.length, 1);
    assert.equal(ev[0].name, "computer");
    assert.equal(ev[0].status, "completed");
    assert.equal(ev[0].durationMs, 812);
    assert.equal(ev[0].detail, "Click 'Cart' (link) · shop.example.com · low risk · Verified");
  });

  it("keeps the approval history and marks an ineffective action as failed", () => {
    let ev = applyTrace([], [
      { stage: "tool_selected", detail: "Selected tool: computer" },
      { stage: "confirmation_required", detail: "'computer' needs your confirmation" },
    ], "t1");
    assert.equal(ev[0].status, "waiting");
    ev = applyTrace(ev, [
      { stage: "confirmed", detail: "You approved 'computer'" },
      { stage: "tool_result", detail: "'computer' failed: The click was carried out but did not take effect: ..." },
      { stage: "tool_activity", detail: "'computer' Click 'Save' (button) · app.example.com · medium risk · Did not take effect" },
    ], "t2");
    assert.equal(ev[0].approval, "approved");
    assert.equal(ev[0].status, "failed");
    assert.equal(ev[0].detail, "Click 'Save' (button) · app.example.com · medium risk · Did not take effect");
  });

  it("updates only the latest computer row when there are several", () => {
    const ev = applyTrace([], [
      { stage: "tool_selected", detail: "Selected tool: computer" },
      { stage: "tool_result", detail: "'computer' completed successfully" },
      { stage: "tool_activity", detail: "'computer' Observe shop.example.com · 8 elements" },
      { stage: "tool_selected", detail: "Selected tool: computer" },
      { stage: "tool_result", detail: "'computer' completed successfully" },
      { stage: "tool_activity", detail: "'computer' Scroll down · shop.example.com · low risk · Verified" },
    ], "t1");
    assert.deepEqual(ev.map((e) => e.detail), ["Observe shop.example.com · 8 elements", "Scroll down · shop.example.com · low risk · Verified"]);
  });

  it("records a cancellation reported by the server", () => {
    const ev = applyTrace([], [{ stage: "computer_cancelled", detail: "Computer actions stopped at your request" }], "c1");
    assert.equal(ev.length, 1);
    assert.equal(ev[0].status, "failed");
    assert.equal(ev[0].detail, "Computer actions stopped at your request");
  });

  it("leaves other tools exactly as before", () => {
    const ev = applyTrace([], [
      { stage: "tool_selected", detail: "Selected tool: web_search" },
      { stage: "tool_result", detail: "'web_search' completed successfully" },
    ], "t1");
    assert.equal(ev[0].detail, undefined);
  });

  it("shows computer activity in a workflow trace as information", () => {
    assert.equal(eventTone("tool_activity"), "info");
  });
});
