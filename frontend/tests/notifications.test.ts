import assert from "node:assert/strict";
import { describe, it, mock } from "node:test";
import type { ProactiveNotification } from "../src/types.ts";
import {
  ALERTED_KEY,
  CURSOR_KEY,
  Chime,
  DEFAULT_PREFS,
  DesktopNotifier,
  EMPTY_QUEUE,
  NotificationSync,
  TOAST_MS,
  desktopBatch,
  desktopContent,
  dismissToast,
  enqueueToasts,
  fillQueue,
  permissionHelp,
  planSync,
  readCursor,
  readPermission,
  requestDesktopPermission,
  shouldPlaySound,
  shouldShowDesktop,
  startAutoDismiss,
  testNotification,
  toToast,
  toastDuration,
  toastsFor,
  type AudioLike,
  type DesktopHandle,
  type KeyValueStorage,
  type NotificationApi,
} from "../src/utils/notifications.ts";
import { sortNotifications } from "../src/utils/proactive.ts";

const note = (id: number, extra: Partial<ProactiveNotification> = {}): ProactiveNotification => ({
  id,
  kind: "task_notice",
  severity: "info",
  title: `Reminder ${id}`,
  body: `Body ${id}`,
  task_id: "a".repeat(32),
  execution_id: id,
  workflow_id: null,
  created_at: "2026-12-01T09:00:00Z",
  acknowledged_at: null,
  ...extra,
});

class MemoryStorage implements KeyValueStorage {
  data = new Map<string, string>();
  getItem(key: string) {
    return this.data.get(key) ?? null;
  }
  setItem(key: string, value: string) {
    this.data.set(key, value);
  }
}

/** A fake backend: notifications by id; `down` simulates a disconnected frontend. */
function backend(initial: ProactiveNotification[] = []) {
  const state = { notes: [...initial], down: false, calls: [] as number[] };
  const fetchAfter = async (after: number, limit: number) => {
    state.calls.push(after);
    if (state.down) throw new Error("Could not reach the backend");
    return state.notes.filter((n) => n.id > after && !n.acknowledged_at).sort((a, b) => a.id - b.id).slice(0, limit);
  };
  const latest = () => Math.max(0, ...state.notes.map((n) => n.id));
  return { state, fetchAfter, latest };
}

describe("planSync", () => {
  it("baselines on a first visit and after a database reset, fetches only when something is newer", () => {
    assert.deepEqual(planSync(null, 7), { action: "baseline", cursor: 7 });
    assert.deepEqual(planSync(9, 3), { action: "baseline", cursor: 3 });
    assert.deepEqual(planSync(7, 7), { action: "none" });
    assert.deepEqual(planSync(7, 9), { action: "fetch", after: 7 });
  });
});

describe("NotificationSync: detection, duplicates, reconnects", () => {
  it("does not alert for history on a first visit, then detects a new notification", async () => {
    const api = backend([note(1), note(2)]);
    const storage = new MemoryStorage();
    const sync = new NotificationSync({ fetchAfter: api.fetchAfter, storage });
    assert.equal(await sync.sync(api.latest()), null);
    assert.deepEqual(api.state.calls, []); // history: no fetch, no alert
    assert.equal(readCursor(storage), 2);

    api.state.notes.push(note(3));
    const result = await sync.sync(api.latest());
    assert.deepEqual(result?.fresh.map((n) => n.id), [3]);
    assert.equal(result?.live, true);
    assert.deepEqual(sync.stagesOf(3), ["retrieved"]);
    assert.equal(storage.getItem(CURSOR_KEY), "3");
  });

  it("never returns the same notification twice (repeated polls, stale server pages, re-renders)", async () => {
    const api = backend([note(1)]);
    const sync = new NotificationSync({ fetchAfter: api.fetchAfter, storage: new MemoryStorage() });
    await sync.sync(0); // baseline at 0: note 1 arrives "live" next
    const first = await sync.sync(1);
    assert.deepEqual(first?.fresh.map((n) => n.id), [1]);
    api.state.calls.length = 0;
    assert.equal(await sync.sync(1), null);
    assert.equal(await sync.sync(1), null);
    assert.deepEqual(api.state.calls, []); // nothing new: no request at all

    const stale = new NotificationSync({ fetchAfter: async () => [note(1), note(2), note(2)], storage: new MemoryStorage() });
    await stale.sync(0);
    assert.deepEqual((await stale.sync(2))?.fresh.map((n) => n.id), [1, 2]);
    assert.equal(await stale.sync(3), null); // the server repeats 1 and 2: already delivered
  });

  it("asks only once while a request is in flight", async () => {
    let release: (v: ProactiveNotification[]) => void = () => undefined;
    let calls = 0;
    const sync = new NotificationSync({
      fetchAfter: () => {
        calls += 1;
        return new Promise((resolve) => (release = resolve));
      },
      storage: new MemoryStorage(),
    });
    await sync.sync(0);
    const pending = sync.sync(1);
    assert.equal(await sync.sync(1), null);
    release([note(1)]);
    assert.deepEqual((await pending)?.fresh.map((n) => n.id), [1]);
    assert.equal(calls, 1);
  });

  it("keeps notifications created while disconnected and delivers them on reconnect", async () => {
    const api = backend([note(1)]);
    const storage = new MemoryStorage();
    const sync = new NotificationSync({ fetchAfter: api.fetchAfter, storage });
    await sync.sync(api.latest());
    api.state.notes.push(note(2), note(3));
    api.state.down = true;
    assert.equal(await sync.sync(api.latest()), null); // polling failed: nothing lost
    assert.equal(readCursor(storage), 1);
    api.state.down = false;
    const result = await sync.sync(api.latest());
    assert.deepEqual(result?.fresh.map((n) => n.id), [2, 3]);
    assert.equal(result?.live, true);
  });

  it("after a reload, delivers what arrived while closed as a catch-up (not live)", async () => {
    const api = backend([note(1)]);
    const storage = new MemoryStorage();
    await new NotificationSync({ fetchAfter: api.fetchAfter, storage }).sync(api.latest());
    api.state.notes.push(note(2), note(3, { acknowledged_at: "2026-12-01T10:00:00Z" }), note(4));

    const reloaded = new NotificationSync({ fetchAfter: api.fetchAfter, storage });
    const result = await reloaded.sync(api.latest());
    assert.deepEqual(result?.fresh.map((n) => n.id), [2, 4]); // the one dismissed elsewhere is not re-announced
    assert.equal(result?.live, false); // toasts only: no desktop notification or sound for history
    assert.equal(readCursor(storage), 4);
    assert.equal(await reloaded.sync(api.latest()), null);
  });

  it("shows a reminder in every open tab, even when a background tab fetched it first (regression)", async () => {
    // Before the fix the tabs shared one cursor: the background tab consumed the notification and the tab the user
    // was looking at never showed it (reproduced in headless Chrome with two tabs).
    const api = backend([note(1)]);
    const storage = new MemoryStorage();
    const background = new NotificationSync({ fetchAfter: api.fetchAfter, storage });
    const watched = new NotificationSync({ fetchAfter: api.fetchAfter, storage });
    await background.sync(1);
    await watched.sync(1);
    api.state.notes.push(note(2));
    const first = await background.sync(2);
    const second = await watched.sync(2);
    assert.deepEqual(first?.fresh.map((n) => n.id), [2]);
    assert.deepEqual(second?.fresh.map((n) => n.id), [2]);
    assert.equal(second?.live, true);
    // ...but the desktop notification and the sound are claimed once per browser
    assert.deepEqual(background.claimAlerts(first!.fresh).map((n) => n.id), [2]);
    assert.deepEqual(watched.claimAlerts(second!.fresh), []);
    assert.equal(watched.claimAlerts([testNotification(5)]).length, 1); // test notifications always alert
    // and a page loaded afterwards does not repeat it
    const reloaded = new NotificationSync({ fetchAfter: api.fetchAfter, storage });
    assert.equal(await reloaded.sync(2), null);
  });

  it("the stored cursor never moves back because one tab is behind another", async () => {
    const api = backend([note(1), note(2), note(3)]);
    const storage = new MemoryStorage();
    const ahead = new NotificationSync({ fetchAfter: api.fetchAfter, storage });
    const behind = new NotificationSync({ fetchAfter: api.fetchAfter, storage });
    await behind.sync(1);
    await ahead.sync(1);
    await ahead.sync(3);
    assert.equal(readCursor(storage), 3);
    api.state.down = true;
    await behind.sync(2); // behind fails to fetch: nothing changes
    api.state.down = false;
    assert.deepEqual((await behind.sync(2))?.fresh.map((n) => n.id), [2, 3]);
    assert.equal(readCursor(storage), 3);
  });

  it("full chain: a reminder created after the page initialised ends up as a visible toast", async () => {
    const api = backend([note(1, { title: "Old", acknowledged_at: "2026-12-01T08:00:00Z" })]);
    const storage = new MemoryStorage();
    const sync = new NotificationSync({ fetchAfter: api.fetchAfter, storage });
    let queue = EMPTY_QUEUE;
    const poll = async () => {
      const result = await sync.sync(api.latest());
      if (result) queue = enqueueToasts(queue, toastsFor(result.fresh, result.overflow), 3);
      return result;
    };
    await poll(); // the page loads: history, no toast
    await poll();
    assert.deepEqual(queue.visible, []);
    // the scheduler runs the reminder and stores its notification (status latest_notification moves to 2)
    api.state.notes.push(note(2, { kind: "task_notice", title: "Call Mum", body: "Time to call" }));
    const result = await poll();
    assert.equal(result?.live, true);
    assert.deepEqual(api.state.calls, [1]); // fetched with after_id = the id seen at load
    assert.deepEqual(queue.visible.map((t) => [t.label, t.title, t.body]), [["Reminder", "Call Mum", "Time to call"]]);
    await poll();
    assert.equal(queue.visible.length, 1); // later polls do not add it again
  });

  it("a database reset re-arms alerts", async () => {
    const storage = new MemoryStorage();
    storage.setItem(CURSOR_KEY, "40");
    storage.setItem(ALERTED_KEY, "40");
    const sync = new NotificationSync({ fetchAfter: async () => [note(1)], storage });
    await sync.sync(0);
    assert.equal(readCursor(storage, ALERTED_KEY), 0);
    const result = await sync.sync(1);
    assert.deepEqual(sync.claimAlerts(result!.fresh).map((n) => n.id), [1]);
  });

  it("re-baselines after a database reset and summarises a backlog larger than one page", async () => {
    const storage = new MemoryStorage();
    storage.setItem(CURSOR_KEY, "50");
    const reset = new NotificationSync({ fetchAfter: async () => assert.fail("no fetch on reset"), storage });
    assert.equal(await reset.sync(3), null);
    assert.equal(readCursor(storage), 3);

    const many = Array.from({ length: 30 }, (_, i) => note(i + 1));
    const api = backend(many);
    const sync = new NotificationSync({ fetchAfter: api.fetchAfter, storage: new MemoryStorage(), limit: 10 });
    await sync.sync(0);
    const result = await sync.sync(30);
    assert.equal(result?.overflow, true);
    assert.equal(result?.fresh.length, 10);
    assert.equal(sync.position, 30); // the rest is summarised ("10+ new"), not announced one by one later
  });

  it("records the delivery lifecycle", async () => {
    const sync = new NotificationSync({ fetchAfter: async () => [note(5)], storage: new MemoryStorage() });
    await sync.sync(4);
    await sync.sync(5);
    sync.mark(5, "presented");
    sync.mark(5, "desktop_skipped");
    sync.mark(5, "presented");
    sync.mark(5, "dismissed");
    assert.deepEqual(sync.stagesOf(5), ["retrieved", "presented", "desktop_skipped", "dismissed"]);
  });

  it("ignores invalid input and unusable storage", async () => {
    const broken: KeyValueStorage = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("denied");
      },
    };
    const sync = new NotificationSync({ fetchAfter: async () => [note(2)], storage: broken });
    assert.equal(await sync.sync(Number.NaN), null);
    assert.equal(await sync.sync(1), null);
    assert.deepEqual((await sync.sync(2))?.fresh.map((n) => n.id), [2]);
  });
});

describe("toasts", () => {
  it("shows title and message, with longer times for important ones", () => {
    const t = toToast(note(1, { title: "Call Mum", body: "Time to call" }));
    assert.equal(t.title, "Call Mum");
    assert.equal(t.body, "Time to call");
    assert.equal(t.label, "Reminder");
    assert.equal(toastDuration({ kind: "task_completed", severity: "success" }), TOAST_MS.success);
    assert.equal(toastDuration({ kind: "task_stopped", severity: "warning" }), TOAST_MS.warning);
    assert.equal(toastDuration({ kind: "task_failed", severity: "error" }), TOAST_MS.error);
    assert.equal(toastDuration({ kind: "approval_required", severity: "warning" }), null);
    assert.ok(TOAST_MS.error > TOAST_MS.warning && TOAST_MS.warning > TOAST_MS.info);
    assert.equal(toToast(note(2, { kind: "approval_required" })).label, "Approval needed");
    assert.equal(toToast(note(3, { kind: "something_new" })).label, "Notification");
  });

  it("does not flood: a burst becomes the important ones plus one summary", () => {
    assert.equal(toastsFor([note(1), note(2)]).length, 2);
    const burst = [note(1), note(2, { kind: "task_failed", severity: "error" }), note(3), note(4), note(5), note(6)];
    const toasts = toastsFor(burst);
    assert.deepEqual(toasts.map((t) => t.key), ["n2", "summary6"]);
    assert.equal(toasts[1].title, "5 new notifications");
    assert.equal(toastsFor([note(1)], true)[0].title, "1+ new notifications");
  });

  it("queues beyond the visible limit, ignores duplicates and promotes on dismissal", () => {
    let q = enqueueToasts(EMPTY_QUEUE, [note(1), note(2), note(3), note(4)].map(toToast), 3);
    assert.deepEqual(q.visible.map((t) => t.id), [1, 2, 3]);
    assert.deepEqual(q.queued.map((t) => t.id), [4]);
    assert.equal(enqueueToasts(q, [toToast(note(2)), toToast(note(4))], 3), q); // already showing or waiting
    q = dismissToast(q, "n2", 3);
    assert.deepEqual(q.visible.map((t) => t.id), [1, 3, 4]);
    assert.equal(q.queued.length, 0);
    assert.equal(dismissToast(q, "missing", 3), q);
    q = fillQueue(q, 1); // a short screen or a prompt on screen
    assert.deepEqual([q.visible.map((t) => t.id), q.queued.map((t) => t.id)], [[1], [3, 4]]);
  });

  it("dismisses automatically after its duration, and never for approvals", () => {
    mock.timers.enable({ apis: ["setTimeout"] });
    try {
      const dismissed: string[] = [];
      const timers = { setTimeout, clearTimeout } as unknown as Parameters<typeof startAutoDismiss>[2];
      startAutoDismiss(toToast(note(1)), (k) => dismissed.push(k), timers);
      const cancel = startAutoDismiss(toToast(note(2)), (k) => dismissed.push(k), timers);
      startAutoDismiss(toToast(note(3, { kind: "approval_required", severity: "warning" })), (k) => dismissed.push(k), timers);
      mock.timers.tick(TOAST_MS.info - 1);
      assert.deepEqual(dismissed, []);
      cancel(); // hovered: the timer stops (restarted when the pointer leaves)
      mock.timers.tick(1);
      assert.deepEqual(dismissed, ["n1"]);
      mock.timers.tick(10 * 60_000);
      assert.deepEqual(dismissed, ["n1"]);
    } finally {
      mock.timers.reset();
    }
  });

  it("does not expire unseen: no countdown while ALFRED is hidden or unfocused, full time once back (regression)", () => {
    mock.timers.enable({ apis: ["setTimeout"] });
    try {
      const dismissed: string[] = [];
      const timers = { setTimeout, clearTimeout } as unknown as Parameters<typeof startAutoDismiss>[2];
      const toast = toToast(note(1));
      startAutoDismiss(toast, (k) => dismissed.push(k), timers, false); // user is in another window
      mock.timers.tick(10 * 60_000);
      assert.deepEqual(dismissed, []);
      startAutoDismiss(toast, (k) => dismissed.push(k), timers, true); // user is back
      mock.timers.tick(TOAST_MS.info - 1);
      assert.deepEqual(dismissed, []);
      mock.timers.tick(1);
      assert.deepEqual(dismissed, ["n1"]);
    } finally {
      mock.timers.reset();
    }
  });

  it("closing a toast does not remove the notification from Activity", () => {
    const history = sortNotifications([note(1), note(2)]);
    let q = enqueueToasts(EMPTY_QUEUE, history.map(toToast), 3);
    q = dismissToast(q, "n1", 3);
    assert.deepEqual(history.map((n) => n.id), [2, 1]);
    assert.ok(history.every((n) => n.acknowledged_at === null));
    assert.deepEqual(q.visible.map((t) => t.id), [2]);
  });
});

// ---- desktop ----------------------------------------------------------------------------------------------------

function fakeNotificationApi(permission: string, opts: { answer?: string; throws?: boolean } = {}) {
  const created: (DesktopHandle & { title: string; options?: NotificationOptions; closed: boolean })[] = [];
  let requests = 0;
  class FakeNotification implements DesktopHandle {
    static permission = permission;
    static async requestPermission() {
      requests += 1;
      FakeNotification.permission = opts.answer ?? "granted";
      return FakeNotification.permission;
    }
    onclick: DesktopHandle["onclick"] = null;
    onclose: DesktopHandle["onclose"] = null;
    onerror: DesktopHandle["onerror"] = null;
    closed = false;
    title: string;
    options?: NotificationOptions;
    constructor(title: string, options?: NotificationOptions) {
      if (opts.throws) throw new TypeError("Illegal constructor");
      this.title = title;
      this.options = options;
      created.push(this);
    }
    close() {
      this.closed = true;
      this.onclose?.(new Event("close"));
    }
  }
  return { api: FakeNotification as unknown as NotificationApi, created, requests: () => requests, cls: FakeNotification };
}

describe("desktop notifications", () => {
  it("reports permission states", () => {
    assert.equal(readPermission(null), "unsupported");
    assert.equal(readPermission(fakeNotificationApi("granted").api), "granted");
    assert.equal(readPermission(fakeNotificationApi("denied").api), "denied");
    assert.equal(readPermission(fakeNotificationApi("default").api), "default");
    for (const p of ["granted", "denied", "default", "unsupported"] as const) assert.ok(permissionHelp(p).length > 20);
    assert.match(permissionHelp("denied"), /Allow/);
  });

  it("asks the browser only when not yet decided", async () => {
    const fresh = fakeNotificationApi("default", { answer: "granted" });
    assert.equal(await requestDesktopPermission(fresh.api), "granted");
    assert.equal(fresh.requests(), 1);
    const blocked = fakeNotificationApi("denied");
    assert.equal(await requestDesktopPermission(blocked.api), "denied");
    assert.equal(blocked.requests(), 0); // a denied prompt cannot be re-asked: the user has to change site settings
    const refused = fakeNotificationApi("default", { answer: "denied" });
    assert.equal(await requestDesktopPermission(refused.api), "denied");
    assert.equal(await requestDesktopPermission(null), "unsupported");
  });

  it("delivers when granted, focuses ALFRED on click, and cleans up", () => {
    const { api, created } = fakeNotificationApi("granted");
    let activated = 0;
    const notifier = new DesktopNotifier(api, () => (activated += 1));
    assert.equal(notifier.show(desktopContent(note(7, { title: "Call Mum", body: "Time to call" }))), "shown");
    assert.equal(created[0].title, "Call Mum");
    assert.equal(created[0].options?.body, "Time to call");
    assert.equal(created[0].options?.tag, "alfred-notification-7"); // same tag replaces instead of repeating
    created[0].onclick?.(new Event("click"));
    assert.equal(activated, 1);
    assert.equal(created[0].closed, true);
    assert.equal(notifier.openCount, 0);
    notifier.show(desktopContent(note(8)));
    notifier.dispose();
    assert.equal(created[1].closed, true);
    assert.equal(created[1].onclick, null);
  });

  it("falls back to the toast when denied, unsupported or failing", () => {
    const denied = fakeNotificationApi("denied");
    assert.equal(new DesktopNotifier(denied.api, () => undefined).show(desktopContent(note(1))), "failed");
    assert.equal(denied.created.length, 0);
    assert.equal(new DesktopNotifier(null, () => undefined).show(desktopContent(note(1))), "failed");
    const broken = fakeNotificationApi("granted", { throws: true });
    assert.equal(new DesktopNotifier(broken.api, () => undefined).show(desktopContent(note(1))), "failed");
  });

  it("follows the toggle, the permission and the window focus", () => {
    const on = { ...DEFAULT_PREFS, desktop: true };
    assert.equal(DEFAULT_PREFS.desktop, false);
    assert.equal(shouldShowDesktop(DEFAULT_PREFS, "granted", { focused: false }), false); // toggle off
    assert.equal(shouldShowDesktop(on, "granted", { focused: false }), true);
    assert.equal(shouldShowDesktop(on, "granted", { focused: true }), false); // the toast is enough
    assert.equal(shouldShowDesktop(on, "granted", { focused: true, forced: true }), true); // the test button
    assert.equal(shouldShowDesktop({ ...on, inApp: false }, "granted", { focused: true }), true); // the only alert left
    assert.equal(shouldShowDesktop(on, "denied", { focused: false }), false);
    assert.equal(shouldShowDesktop(on, "default", { focused: false, forced: true }), false);
    assert.equal(shouldShowDesktop(on, "unsupported", { focused: false }), false);
  });

  it("keeps task results out of the OS notification centre", () => {
    const done = desktopContent(note(1, { kind: "task_completed", title: "Done: Inbox", body: "Your bank PIN is 1234" }));
    assert.equal(done.title, "Done: Inbox");
    assert.doesNotMatch(done.body, /1234/);
    const watched = desktopContent(note(2, { kind: "condition_triggered", body: "secret search result" }));
    assert.doesNotMatch(watched.body, /secret/);
    assert.equal(desktopContent(note(3, { kind: "approval_required" })).requireInteraction, true);
    assert.equal(desktopContent(note(4, { body: "" })).body, "Reminder");
    assert.equal(desktopContent(note(5, { body: "x".repeat(500) })).body.length, 140);
  });

  it("sends one desktop notification for a burst", () => {
    assert.equal(desktopBatch([note(1), note(2)]).length, 2);
    const [one] = desktopBatch([note(1), note(2), note(3, { kind: "approval_required" })]);
    assert.equal(one.title, "ALFRED: 3 new notifications");
    assert.equal(one.requireInteraction, true);
  });
});

// ---- the test notification and sound -------------------------------------------------------------------------

describe("test notification", () => {
  it("is local, recognisable and goes through the same presentation", () => {
    const t = testNotification(1_000);
    assert.ok(t.id < 0);
    assert.equal(t.kind, "test");
    assert.equal(toToast(t).label, "Test");
    assert.equal(desktopContent(t).body, t.body);
    const { api, created } = fakeNotificationApi("granted");
    assert.equal(new DesktopNotifier(api, () => undefined).show(desktopContent(t)), "shown");
    assert.equal(created[0].title, "ALFRED test notification");
  });
});

function fakeAudio(initial = "suspended") {
  const oscillators: { freq: number; started: boolean }[] = [];
  const ctx = {
    state: initial,
    currentTime: 0,
    destination: {},
    resumed: 0,
    async resume() {
      ctx.resumed += 1;
      ctx.state = "running";
    },
    async close() {
      ctx.state = "closed";
    },
    createOscillator() {
      const o = { freq: 0, started: false };
      oscillators.push(o);
      return {
        type: "sine",
        frequency: { setValueAtTime: (v: number) => (o.freq = v) },
        connect: () => undefined,
        start: () => (o.started = true),
        stop: () => undefined,
      };
    },
    createGain() {
      return { gain: { setValueAtTime: () => undefined, exponentialRampToValueAtTime: () => undefined }, connect: () => undefined };
    },
  };
  return { ctx, oscillators };
}

describe("sound", () => {
  it("is off by default, only for live arrivals and not repeated in quick succession", () => {
    assert.equal(DEFAULT_PREFS.sound, false);
    assert.equal(DEFAULT_PREFS.inApp, true);
    const on = { ...DEFAULT_PREFS, sound: true };
    assert.equal(shouldPlaySound(DEFAULT_PREFS, true, null, 0), false);
    assert.equal(shouldPlaySound(on, false, null, 0), false); // history / catch-up after loading
    assert.equal(shouldPlaySound(on, true, null, 10_000), true);
    assert.equal(shouldPlaySound(on, true, 10_000, 11_000), false);
    assert.equal(shouldPlaySound(on, true, 10_000, 13_000), true);
  });

  it("waits for a user gesture before it can play (browser autoplay rules)", async () => {
    const { ctx, oscillators } = fakeAudio();
    let made = 0;
    const chime = new Chime(() => {
      made += 1;
      return ctx as unknown as AudioLike;
    });
    assert.equal(chime.play(), false); // nothing created before a gesture
    assert.equal(made, 0);
    chime.unlock();
    await Promise.resolve();
    assert.equal(ctx.resumed, 1);
    assert.equal(chime.ready, true);
    assert.equal(chime.play(), true);
    assert.equal(oscillators.length, 2);
    assert.ok(oscillators.every((o) => o.started));
    chime.unlock();
    assert.equal(made, 1);
    chime.dispose();
    assert.equal(chime.play(), false);
    assert.equal(new Chime(null).play(), false);
  });
});
