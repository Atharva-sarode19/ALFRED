import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { ScheduledConfirmation } from "../src/types.ts";
import { AudioBlockedError } from "../src/utils/speech.ts";
import {
  CONFIRMATION_STALE_MS,
  ConfirmationSpeaker,
  SPOKEN_CONFIRMATIONS_KEY,
  problemNote,
  replyDuplicatesConfirmation,
  successfulToolCount,
  type ConfirmationProblem,
  type ConfirmationSpeakerDeps,
} from "../src/utils/scheduling.ts";

const item = (id: number, text = `Certainly. I've set a reminder number ${id}.`): ScheduledConfirmation => ({
  key: `reminder:${id}`, kind: "reminder", id: String(id), text, when: null,
});

class Store {
  data = new Map<string, string>();
  getItem(k: string) { return this.data.get(k) ?? null; }
  setItem(k: string, v: string) { this.data.set(k, v); }
}
const tick = () => new Promise<void>((r) => setImmediate(r));

function speaker(over: Partial<ConfirmationSpeakerDeps> = {}) {
  const said: string[] = [];
  const problems: ConfirmationProblem[] = [];
  const state = { busy: false, now: 1_000_000, failWith: null as Error | null };
  const storage = (over.storage as Store | undefined) ?? new Store();
  const s = new ConfirmationSpeaker({
    play: async (t) => { if (state.failWith) throw state.failWith; said.push(t); },
    canSpeak: () => !state.busy,
    storage,
    now: () => state.now,
    onProblem: (p) => problems.push(p),
    ...over,
  });
  return { s, said, problems, state, storage };
}

describe("spoken scheduling confirmations", () => {
  it("says a confirmation once it is delivered", async () => {
    const { s, said } = speaker();
    s.enqueue([item(1)]);
    await tick();
    assert.deepEqual(said, ["Certainly. I've set a reminder number 1."]);
    assert.equal(s.pending, 0);
  });

  it("says nothing for an empty or malformed delivery", async () => {
    const { s, said } = speaker();
    s.enqueue(undefined);
    s.enqueue([]);
    s.enqueue([{ key: "", kind: "reminder", id: "1", text: "x" }, { key: "reminder:2", kind: "reminder", id: "2", text: "  " }]);
    await tick();
    assert.deepEqual(said, []);
  });

  it("never repeats a key: a retried or re-delivered response is said once", async () => {
    const { s, said } = speaker();
    s.enqueue([item(1)]);
    await tick();
    s.enqueue([item(1)]);
    s.enqueue([item(1), item(1)]);
    await tick();
    assert.equal(said.length, 1);
  });

  it("does not repeat after a reload or in a second tab (shared storage)", async () => {
    const first = speaker();
    first.s.enqueue([item(5)]);
    await tick();
    const second = speaker({ storage: first.storage as never });
    second.s.enqueue([item(5)]);
    await tick();
    assert.equal(first.said.length, 1);
    assert.deepEqual(second.said, []);
    assert.ok(first.storage.getItem(SPOKEN_CONFIRMATIONS_KEY)?.includes("reminder:5"));
  });

  it("two tabs racing for the same key: only one speaks", async () => {
    const storage = new Store();
    const a = speaker({ storage: storage as never });
    const b = speaker({ storage: storage as never });
    a.state.busy = true;
    b.state.busy = true;
    a.s.enqueue([item(9)]);
    b.s.enqueue([item(9)]);
    a.state.busy = false;
    a.s.resume();
    await tick();
    b.state.busy = false;
    b.s.resume();
    await tick();
    assert.equal(a.said.length + b.said.length, 1);
  });

  it("different items are each said, in order", async () => {
    const { s, said } = speaker();
    s.enqueue([item(2, "second"), item(1, "first")]);
    await tick();
    assert.deepEqual(said, ["second", "first"]); // delivery order is kept
  });

  it("waits during a voice interaction and speaks when it ends", async () => {
    const { s, said, state } = speaker();
    state.busy = true;
    s.enqueue([item(1)]);
    await tick();
    assert.deepEqual(said, []);
    assert.equal(s.pending, 1);
    state.busy = false;
    s.resume();
    await tick();
    assert.equal(said.length, 1);
  });

  it("blocked audio: reports once, keeps it saved for the next click, then speaks it", async () => {
    const { s, said, problems, state, storage } = speaker();
    state.failWith = new AudioBlockedError();
    s.enqueue([item(3)]);
    await tick();
    assert.equal(s.blocked, true);
    assert.equal(s.pending, 1);
    assert.deepEqual(problems.map((p) => p.kind), ["blocked"]);
    assert.ok(!(storage.getItem(SPOKEN_CONFIRMATIONS_KEY) ?? "").includes("reminder:3")); // claim given back
    s.resume();
    await tick();
    assert.equal(problems.length, 1); // not reported again
    state.failWith = null;
    s.unblock();
    await tick();
    assert.equal(said.length, 1);
    assert.equal(s.pending, 0);
  });

  it("a NotAllowedError from the browser counts as blocked", async () => {
    const { s, problems, state } = speaker();
    state.failWith = Object.assign(new Error("play() failed"), { name: "NotAllowedError" });
    s.enqueue([item(4)]);
    await tick();
    assert.equal(problems[0]?.kind, "blocked");
  });

  it("a playback failure is reported and not retried or repeated", async () => {
    const { s, said, problems, state } = speaker();
    state.failWith = new Error("synthesis failed");
    s.enqueue([item(6)]);
    await tick();
    assert.deepEqual(problems.map((p) => p.kind), ["failed"]);
    assert.equal(s.pending, 0);
    state.failWith = null;
    s.enqueue([item(6)]); // the same response arrives again
    await tick();
    assert.deepEqual(said, []);
    assert.equal(problems.length, 1);
  });

  it("a failure on one item does not stop the next", async () => {
    let calls = 0;
    const { s, said, problems } = speaker({ play: async (t) => { if (calls++ === 0) throw new Error("boom"); said.push(t); } });
    s.enqueue([item(1, "one"), item(2, "two")]);
    await tick();
    assert.equal(problems.length, 1);
    assert.deepEqual(said, ["two"]);
  });

  it("drops a confirmation that waited too long", async () => {
    const { s, said, state } = speaker();
    state.busy = true;
    s.enqueue([item(7)]);
    state.now += CONFIRMATION_STALE_MS + 1;
    state.busy = false;
    s.resume();
    await tick();
    assert.deepEqual(said, []);
    assert.equal(s.pending, 0);
  });

  it("survives unusable storage", async () => {
    const broken = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } };
    const { s, said } = speaker({ storage: broken });
    s.enqueue([item(1)]);
    s.enqueue([item(1)]);
    await tick();
    assert.equal(said.length, 1); // in-memory dedupe still holds
  });
});

describe("the normal reply and the confirmation", () => {
  const ok = (tool: string) => ({ stage: "tool_result", detail: `'${tool}' completed successfully` });
  const failed = { stage: "tool_result", detail: "'reminders' failed: nope" };

  it("counts successful tool runs only", () => {
    assert.equal(successfulToolCount([ok("reminders"), failed, { stage: "tool_selected", detail: "Selected tool: x" }]), 1);
  });

  it("skips reading the reply aloud only when it would just repeat the confirmation", () => {
    const scheduled = [item(1)];
    assert.equal(replyDuplicatesConfirmation({ scheduled, trace: [ok("reminders")] }), true);
    // another tool also succeeded: the reply may carry that information, so it is still spoken
    assert.equal(replyDuplicatesConfirmation({ scheduled, trace: [ok("weather"), ok("reminders")] }), false);
    assert.equal(replyDuplicatesConfirmation({ scheduled: [], trace: [ok("weather")] }), false);
    assert.equal(replyDuplicatesConfirmation({ trace: [] }), false);
    // an open question is always spoken
    assert.equal(replyDuplicatesConfirmation({ scheduled, pending_confirmation: { tool_name: "x" }, trace: [ok("reminders")] }), false);
  });

  it("describes a problem without suggesting anything was undone", () => {
    const blocked = problemNote({ kind: "blocked", item: item(1) });
    const failedNote = problemNote({ kind: "failed", item: { ...item(2), kind: "task" } });
    assert.match(blocked, /reminder is saved/);
    assert.match(failedNote, /task is saved/);
  });
});
