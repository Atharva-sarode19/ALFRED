import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { CONFIRMATION_PHRASE, describeAction, looksSerialized, permissionPrompt, replyText, stripSerialized } from "../src/utils/permission.ts";
import type { PendingConfirmation } from "../src/types.ts";

const pending = (over: Partial<PendingConfirmation> = {}): PendingConfirmation => ({
  tool_name: "reminders",
  call_id: "c1",
  description: "I can set a reminder to call the doctor for Friday 05 December at 19:00",
  arguments: { action: "create", title: "Call the doctor", due_at: "2026-12-05T19:00:00" },
  ...over,
});

describe("permission prompt", () => {
  it("uses the exact confirmation wording", () => {
    assert.equal(CONFIRMATION_PHRASE, "Shall I go ahead, Sir?");
    assert.equal(permissionPrompt(pending()).question, "Shall I go ahead, Sir?");
  });

  it("summarises the action in words and never from the arguments", () => {
    const { summary } = permissionPrompt(pending());
    assert.equal(summary, "I can set a reminder to call the doctor for Friday 05 December at 19:00");
    assert.ok(!summary.includes("{") && !summary.includes("due_at") && !summary.includes('"'));
  });

  it("falls back to a plain sentence when the description is missing or serialized", () => {
    assert.equal(describeAction(pending({ description: undefined })), "I can run the reminders tool");
    assert.equal(describeAction(pending({ description: '{"action":"create","title":"x"}' })), "I can run the reminders tool");
    assert.equal(describeAction(pending({ tool_name: "web_search", description: "" })), "I can run the web search tool");
  });

  it("drops a trailing full stop so the question can follow", () => {
    assert.equal(describeAction(pending({ description: "I can save that note." })), "I can save that note");
  });
});

describe("serialized data detection", () => {
  it("recognises JSON objects, arrays and key/value dumps", () => {
    assert.ok(looksSerialized('{"a": 1}'));
    assert.ok(looksSerialized("[1, 2]"));
    assert.ok(looksSerialized('reminders {"action":"create"}'));
    assert.ok(!looksSerialized("I can set a reminder for 7 PM"));
    assert.ok(!looksSerialized(""));
  });

  it("removes JSON from a reply and keeps the sentences", () => {
    const dirty = 'I can set a reminder for 7 PM. Shall I go ahead, Sir?\n\nreminders {"action":"create","title":"Call","nested":{"a":[1,2]}}';
    assert.equal(stripSerialized(dirty), "I can set a reminder for 7 PM. Shall I go ahead, Sir?\n\nreminders");
  });

  it("leaves ordinary text, brackets and braces that are not JSON alone", () => {
    for (const text of ["Meet at [the cafe] at 5", "Use {curly} words", "Cost is 5 [approx.]", "Shall I go ahead, Sir?"]) {
      assert.equal(stripSerialized(text), text);
    }
  });

  it("replyText only touches replies that carry a permission prompt", () => {
    const withJson = 'I can save that note. Shall I go ahead, Sir? {"content":"x"}';
    assert.equal(replyText(withJson, pending()), "I can save that note. Shall I go ahead, Sir?");
    assert.equal(replyText(withJson, null), withJson);
    assert.equal(replyText('{"a":1}', pending()), `I can set a reminder to call the doctor for Friday 05 December at 19:00. ${CONFIRMATION_PHRASE}`);
    assert.equal(replyText("I beg your pardon, Sir. Shall I go ahead, Sir?", pending()), "I beg your pardon, Sir. Shall I go ahead, Sir?");
  });
});
