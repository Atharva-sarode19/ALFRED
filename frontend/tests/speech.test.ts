import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { ProactiveNotification } from "../src/types.ts";
import { CURSOR_KEY } from "../src/utils/notifications.ts";
import {
  AudioBlockedError,
  CATCH_UP_MS,
  SPOKEN_KEY,
  STALE_MS,
  SpeechQueue,
  reminderSpeech,
  secondPerson,
  shouldSpeak,
  type SpeechDeps,
} from "../src/utils/speech.ts";

const note = (over: Partial<ProactiveNotification> = {}): ProactiveNotification => ({
  id: 1, kind: "task_notice", severity: "info", title: "Submit my assignment", body: "", task_id: null,
  execution_id: null, workflow_id: null, speak: true, created_at: new Date(0).toISOString(), acknowledged_at: null, ...over,
});

class Store {
  data = new Map<string, string>();
  getItem(k: string) { return this.data.get(k) ?? null; }
  setItem(k: string, v: string) { this.data.set(k, v); }
}

const tick = () => new Promise<void>((r) => setImmediate(r));

function queue(over: Partial<SpeechDeps> = {}) {
  const said: string[] = [];
  let busy = false;
  let now = 1_000_000;
  const storage = (over.storage as Store) ?? new Store();
  const q = new SpeechQueue({
    play: async (t) => { said.push(t); },
    canSpeak: () => !busy,
    storage,
    now: () => now,
    wait: async () => undefined,
    ...over,
  });
  return { q, said, storage, setBusy: (b: boolean) => { busy = b; }, advance: (ms: number) => { now += ms; } };
}

describe("what is said", () => {
  it("turns an action into a natural sentence addressed to the user", () => {
    assert.equal(reminderSpeech(note()), "Hey, it's time to submit your assignment.");
    assert.equal(reminderSpeech(note({ title: "Remind me to call mom" })), "Hey, it's time to call mom.");
    assert.equal(reminderSpeech(note({ title: "take my medicine!" })), "Hey, it's time to take your medicine.");
  });
  it("keeps a sentence that already speaks about time, and introduces anything else as a reminder", () => {
    assert.equal(reminderSpeech(note({ title: "Time to stretch" })), "Hey, it's time to stretch.");
    assert.equal(reminderSpeech(note({ title: "Don't forget the keys" })), "Hey, don't forget the keys.");
    assert.equal(reminderSpeech(note({ title: "Team standup" })), "Hey, this is your reminder: Team standup.");
  });
  it("uses a notify-only task's instructions as the message and a plain reminder's notes as an extra sentence", () => {
    assert.equal(reminderSpeech(note({ task_id: "t1", title: "Evening routine", body: "Time to stretch" })), "Hey, it's time to stretch.");
    assert.equal(reminderSpeech(note({ body: "The portal closes at 10" })), "Hey, it's time to submit your assignment. The portal closes at 10.");
  });
  it("never reads out a blank or huge message", () => {
    assert.equal(reminderSpeech(note({ title: "  " })), "Hey, you have a reminder.");
    assert.ok(reminderSpeech(note({ title: `walk ${"far ".repeat(200)}` })).length <= 220);
    assert.equal(reminderSpeech(note({ kind: "test" })), "This is a test of spoken reminders from ALFRED.");
    assert.equal(secondPerson("I'll pay my bill myself"), "you'll pay your bill yourself");
  });
});

describe("which notifications are spoken", () => {
  const now = Date.parse("2026-12-02T20:00:00Z");
  it("only ones flagged speak", () => {
    assert.equal(shouldSpeak({ speak: false, created_at: new Date(now).toISOString() }, true, now), false);
    assert.equal(shouldSpeak({ created_at: new Date(now).toISOString() }, true, now), false);
    assert.equal(shouldSpeak({ speak: true, created_at: new Date(now).toISOString() }, true, now), true);
  });
  it("live arrivals unless stale; a catch-up after loading only when moments old", () => {
    const at = (ms: number) => new Date(now - ms).toISOString();
    assert.equal(shouldSpeak({ speak: true, created_at: at(STALE_MS + 1000) }, true, now), false);
    assert.equal(shouldSpeak({ speak: true, created_at: at(30_000) }, false, now), true);
    assert.equal(shouldSpeak({ speak: true, created_at: at(CATCH_UP_MS + 1000) }, false, now), false);
  });
});

describe("the speech queue", () => {
  it("speaks one at a time, oldest first, and never the same id twice", async () => {
    const { q, said } = queue();
    q.enqueue([{ id: 3, text: "three" }, { id: 2, text: "two" }]);
    q.enqueue([{ id: 2, text: "two again" }, { id: 3, text: "three again" }]);
    await tick();
    assert.deepEqual(said, ["two", "three"]);
    q.enqueue([{ id: 2, text: "again" }]);
    await tick();
    assert.deepEqual(said, ["two", "three"]);
  });

  it("does not overlap: a second reminder waits for the first to finish", async () => {
    let release: () => void = () => undefined;
    const events: string[] = [];
    const q = new SpeechQueue({
      play: (t) => { events.push(`start ${t}`); return new Promise<void>((r) => { release = () => { events.push(`end ${t}`); r(); }; }); },
      canSpeak: () => true, storage: new Store(),
    });
    q.enqueue([{ id: 1, text: "a" }, { id: 2, text: "b" }]);
    await tick();
    assert.deepEqual(events, ["start a"]);
    release();
    await tick();
    assert.deepEqual(events, ["start a", "end a", "start b"]);
  });

  it("waits while a voice interaction is busy and speaks when it ends", async () => {
    const { q, said, setBusy } = queue();
    setBusy(true);
    q.enqueue([{ id: 1, text: "wait for me" }]);
    await tick();
    assert.deepEqual(said, []);
    assert.equal(q.pending, 1);
    setBusy(false);
    q.resume();
    await tick();
    assert.deepEqual(said, ["wait for me"]);
  });

  it("keeps a reminder when the browser blocks audio and says it after the next gesture", async () => {
    let allowed = false;
    const said: string[] = [];
    const changes: Array<{ pending: number; blocked: boolean }> = [];
    const storage = new Store();
    const q = new SpeechQueue({
      play: async (t) => { if (!allowed) throw new AudioBlockedError(); said.push(t); },
      canSpeak: () => true, storage, onChange: (s) => changes.push(s),
    });
    q.enqueue([{ id: 5, text: "hello" }]);
    await tick();
    assert.equal(q.blocked, true);
    assert.equal(q.pending, 1);
    assert.equal(storage.getItem(SPOKEN_KEY) === "5", false, "the claim is released while it is unspoken");
    q.enqueue([{ id: 6, text: "second" }]);
    await tick();
    assert.deepEqual(said, [], "nothing is retried in a loop while blocked");
    allowed = true;
    q.unblock();
    await tick();
    assert.deepEqual(said, ["hello", "second"]);
    assert.equal(q.blocked, false);
    assert.equal(changes.at(-1)?.pending, 0);
  });

  it("treats a NotAllowedError from the browser as blocked, not as a failure", async () => {
    const err = Object.assign(new Error("play() failed"), { name: "NotAllowedError" });
    const q = new SpeechQueue({ play: async () => { throw err; }, canSpeak: () => true, storage: new Store() });
    q.enqueue([{ id: 1, text: "x" }]);
    await tick();
    assert.equal(q.blocked, true);
  });

  it("retries a failed playback once, then gives up quietly and carries on with the next one", async () => {
    let calls = 0;
    const said: string[] = [];
    const q = new SpeechQueue({
      play: async (t) => { calls++; if (t === "bad") throw new Error("tts down"); said.push(t); },
      canSpeak: () => true, storage: new Store(), wait: async () => undefined,
    });
    q.enqueue([{ id: 1, text: "bad" }, { id: 2, text: "good" }]);
    await tick();
    assert.equal(calls, 3); // bad twice, good once
    assert.deepEqual(said, ["good"]);
    assert.equal(q.pending, 0);
  });

  it("does not speak what another tab (or an earlier page) already said", async () => {
    const storage = new Store();
    storage.setItem(SPOKEN_KEY, "10");
    const { q, said } = queue({ storage });
    q.enqueue([{ id: 9, text: "old" }, { id: 10, text: "same" }, { id: 11, text: "new" }]);
    await tick();
    assert.deepEqual(said, ["new"]);
    assert.equal(storage.getItem(SPOKEN_KEY), "11");
  });

  it("two tabs sharing storage say a reminder once", async () => {
    const storage = new Store();
    const a = queue({ storage });
    const b = queue({ storage });
    a.q.enqueue([{ id: 4, text: "r" }]);
    b.q.enqueue([{ id: 4, text: "r" }]);
    await tick();
    assert.equal(a.said.length + b.said.length, 1);
  });

  it("drops a reminder that waited too long", async () => {
    const { q, said, setBusy, advance } = queue();
    setBusy(true);
    q.enqueue([{ id: 1, text: "late" }]);
    advance(STALE_MS + 1);
    setBusy(false);
    q.resume();
    await tick();
    assert.deepEqual(said, []);
    assert.equal(q.pending, 0);
  });

  it("local test notifications (negative ids) are spoken every time and do not move the shared cursor", async () => {
    const { q, said, storage } = queue();
    storage.setItem(SPOKEN_KEY, "50");
    q.enqueue([{ id: -111, text: "test" }]);
    await tick();
    q.enqueue([{ id: -222, text: "test" }]);
    await tick();
    assert.deepEqual(said, ["test", "test"]);
    assert.equal(storage.getItem(SPOKEN_KEY), "50");
    assert.equal(storage.getItem(CURSOR_KEY), null);
  });

  it("clear() forgets what is waiting", async () => {
    const { q, said, setBusy } = queue();
    setBusy(true);
    q.enqueue([{ id: 1, text: "x" }]);
    q.clear();
    setBusy(false);
    q.resume();
    await tick();
    assert.deepEqual(said, []);
  });
});
