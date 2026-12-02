/**
 * Notification delivery: turns the notifications the backend stores (Phase 8) into alerts the user actually sees —
 * an in-app toast, optionally a desktop notification (browser Notification API) and a subtle sound.
 *
 * Everything here is free of React and of browser globals (they are passed in), so it runs under `node --test`.
 *
 * Lifecycle of one notification, as far as this browser is concerned:
 *   created (backend row) -> retrieved (fetched past the cursor) -> presented (toast queued) ->
 *   desktop shown | skipped | failed -> dismissed (toast closed). It stays in Activity until acknowledged there.
 */
import type { ProactiveNotification } from "../types";

// ---- preferences -------------------------------------------------------------------------------------------

export interface NotificationPrefs {
  inApp: boolean;
  desktop: boolean;
  sound: boolean;
  /** Say reminders aloud (the notification still appears when this is off). */
  speak: boolean;
}

export const PREF_KEYS = {
  inApp: "alfred.notifications.inApp",
  desktop: "alfred.notifications.desktop",
  sound: "alfred.notifications.sound",
  speak: "alfred.notifications.speak",
} as const;

export const DEFAULT_PREFS: NotificationPrefs = { inApp: true, desktop: false, sound: false, speak: true };

// ---- the delivery cursor -------------------------------------------------------------------------------------

/** The highest notification id any ALFRED tab of this browser has delivered: where a newly loaded page starts. */
export const CURSOR_KEY = "alfred.notifications.cursor";
/** The highest notification id a desktop notification / sound was already given for (once per browser, not per tab). */
export const ALERTED_KEY = "alfred.notifications.alerted";
/** The highest notification id whose reminder this browser has spoken aloud (see utils/speech.ts). */
export const SPOKEN_KEY = "alfred.speech.spoken";

export interface KeyValueStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export function readCursor(storage: KeyValueStorage | null | undefined, key: string = CURSOR_KEY): number | null {
  try {
    const raw = storage?.getItem(key);
    if (raw == null) return null;
    const n = Number(raw);
    return Number.isInteger(n) && n >= 0 ? n : null;
  } catch {
    return null;
  }
}

export function writeCursor(storage: KeyValueStorage | null | undefined, id: number, key: string = CURSOR_KEY): void {
  try {
    storage?.setItem(key, String(id));
  } catch {
    /* storage unavailable (private mode): the cursor lasts for this page only */
  }
}

export type SyncPlan = { action: "none" } | { action: "baseline"; cursor: number } | { action: "fetch"; after: number };

/**
 * What a polled `latest_notification` means for a browser whose cursor is `cursor`:
 * no cursor yet (first visit) -> remember the latest id without alerting (that is history, already in Activity);
 * the backend went backwards (database reset) -> re-baseline; newer notifications exist -> fetch them.
 */
export function planSync(cursor: number | null, latest: number): SyncPlan {
  if (cursor === null || latest < cursor) return { action: "baseline", cursor: latest };
  return latest > cursor ? { action: "fetch", after: cursor } : { action: "none" };
}

export type DeliveryStage = "retrieved" | "presented" | "desktop_shown" | "desktop_skipped" | "desktop_failed" | "dismissed";

export interface SyncResult {
  fresh: ProactiveNotification[];
  /** False for the first sync of this page (a catch-up after loading): no desktop notification, no sound. */
  live: boolean;
  /** More arrived than one request returns; `fresh` holds the oldest of them. */
  overflow: boolean;
}

export interface SyncDeps {
  fetchAfter: (afterId: number, limit: number) => Promise<ProactiveNotification[]>;
  storage?: KeyValueStorage | null;
  limit?: number;
  /** Diagnostics (the hook logs to the browser console). */
  log?: (message: string, detail?: unknown) => void;
}

const SEEN_LIMIT = 300;

/**
 * Detects new notifications from the polled `latest_notification`, fetches exactly those (unread, oldest first, from
 * the cursor), and never returns the same id twice — across re-renders, repeated polls, reconnects and reloads.
 *
 * Each tab detects with its own cursor, so every open ALFRED tab shows the toast (the one the user is looking at
 * must never be skipped because a background tab fetched first). The stored cursor is only where a newly loaded
 * page starts (so a reload does not repeat), and `claimAlerts` keeps desktop notifications and sound to one per
 * browser.
 */
export class NotificationSync {
  private cursor: number | null = null;
  private synced = false;
  private inflight = false;
  private readonly seen = new Set<number>();
  private readonly stages = new Map<number, DeliveryStage[]>();
  private readonly deps: SyncDeps;
  private readonly limit: number;

  constructor(deps: SyncDeps) {
    this.deps = deps;
    this.limit = deps.limit ?? 50;
  }

  get position(): number | null {
    return this.cursor;
  }

  /** Resolves to the newly arrived notifications, or null when there are none (or the backend is unreachable). */
  async sync(latest: number): Promise<SyncResult | null> {
    if (this.inflight || !Number.isInteger(latest) || latest < 0) return null;
    // Only a page that has not synced yet starts from the stored cursor; afterwards this tab's own cursor decides.
    const current = this.cursor ?? readCursor(this.deps.storage);
    const plan = planSync(current, latest);
    if (plan.action !== "fetch") {
      if (plan.action === "baseline") {
        this.deps.log?.(`baseline at notification ${latest} (earlier ones stay in Activity, no alert)`);
        this.cursor = latest;
        writeCursor(this.deps.storage, latest); // also lowers it after a database reset
        if (current !== null) {
          writeCursor(this.deps.storage, latest, ALERTED_KEY);
          writeCursor(this.deps.storage, latest, SPOKEN_KEY); // a database reset must not silence later reminders
        }
      } else {
        this.cursor = current;
      }
      this.synced = true;
      return null;
    }
    this.deps.log?.(`status reports latest notification ${latest}; fetching after_id=${plan.after}`);
    this.inflight = true;
    try {
      const notes = await this.deps.fetchAfter(plan.after, this.limit);
      const live = this.synced;
      const overflow = notes.length >= this.limit;
      const fresh: ProactiveNotification[] = [];
      for (const n of [...notes].sort((a, b) => a.id - b.id)) {
        if (n.id <= plan.after || this.seen.has(n.id)) continue;
        this.remember(n.id);
        fresh.push(n);
      }
      // Everything up to `latest` is now handled: delivered, acknowledged meanwhile (not returned), or, past a full
      // page, summarised. One created after the status poll may already be in `notes`, hence the max.
      this.advance(Math.max(latest, ...notes.map((n) => n.id)));
      this.synced = true;
      this.deps.log?.(`fetched ${notes.length}, new: [${fresh.map((n) => n.id).join(", ")}]${live ? "" : " (catch-up after loading)"}`);
      return fresh.length > 0 ? { fresh, live, overflow } : null;
    } catch (error) {
      this.deps.log?.(`fetch after_id=${plan.after} failed; retrying on the next poll`, error);
      return null; // keep the cursor: the next poll retries
    } finally {
      this.inflight = false;
    }
  }

  /** Of these, the ones no tab has alerted for yet (desktop notification, sound); records them as alerted. */
  claimAlerts(notes: ProactiveNotification[]): ProactiveNotification[] {
    const done = readCursor(this.deps.storage, ALERTED_KEY) ?? 0;
    const mine = notes.filter((n) => n.id < 0 || n.id > done); // negative ids: local test notifications
    const top = Math.max(done, ...mine.map((n) => n.id));
    if (top > done) writeCursor(this.deps.storage, top, ALERTED_KEY);
    return mine;
  }

  mark(id: number, stage: DeliveryStage): void {
    const list = this.stages.get(id);
    if (list) {
      if (!list.includes(stage)) list.push(stage);
    } else {
      this.stages.set(id, [stage]);
    }
    this.trim(this.stages);
  }

  stagesOf(id: number): DeliveryStage[] {
    return [...(this.stages.get(id) ?? [])];
  }

  private remember(id: number): void {
    this.seen.add(id);
    this.mark(id, "retrieved");
    this.trim(this.seen);
  }

  private trim(collection: Set<number> | Map<number, unknown>): void {
    while (collection.size > SEEN_LIMIT) {
      const oldest = collection.keys().next().value;
      if (oldest === undefined) break;
      collection.delete(oldest);
    }
  }

  /** Move this tab's cursor; the stored one only ever moves forward here (another tab may be ahead). */
  private advance(id: number): void {
    this.cursor = id;
    writeCursor(this.deps.storage, Math.max(id, readCursor(this.deps.storage) ?? 0));
  }
}

// ---- toasts ----------------------------------------------------------------------------------------------------

export interface ToastItem {
  key: string;
  /** The notification id (null for a summary of several). Negative ids are local test notifications. */
  id: number | null;
  kind: string;
  severity: ProactiveNotification["severity"];
  label: string;
  title: string;
  body: string;
  /** Auto-dismiss after this long; null stays until dismissed. */
  durationMs: number | null;
}

export const KIND_LABEL: Record<string, string> = {
  task_notice: "Reminder",
  task_completed: "Task completed",
  task_failed: "Task failed",
  task_stopped: "Task stopped",
  task_missed: "Missed run",
  task_disabled: "Task turned off",
  approval_required: "Approval needed",
  condition_triggered: "Alert",
  monitor_check_failed: "Monitor check failed",
  monitor_disabled: "Monitor turned off",
  test: "Test",
  summary: "Notifications",
};

/** Ordinary notifications leave after a few seconds; warnings and errors stay longer; approvals stay until closed. */
export const TOAST_MS = { info: 7_000, success: 7_000, warning: 12_000, error: 20_000 } as const;

export function isImportant(n: Pick<ProactiveNotification, "kind" | "severity">): boolean {
  return n.kind === "approval_required" || n.severity === "error";
}

export function toastDuration(n: Pick<ProactiveNotification, "kind" | "severity">): number | null {
  if (n.kind === "approval_required") return null;
  return TOAST_MS[n.severity] ?? TOAST_MS.info;
}

export function toToast(n: ProactiveNotification): ToastItem {
  return {
    key: `n${n.id}`,
    id: n.id,
    kind: n.kind,
    severity: n.severity,
    label: KIND_LABEL[n.kind] ?? "Notification",
    title: n.title,
    body: clip(n.body, 280),
    durationMs: toastDuration(n),
  };
}

/** Up to `threshold` arrivals get a toast each; beyond that, the important ones plus one summary (no flood). */
export function toastsFor(fresh: ProactiveNotification[], overflow = false, threshold = 4): ToastItem[] {
  if (fresh.length <= threshold && !overflow) return fresh.map(toToast);
  const important = fresh.filter(isImportant).slice(-3);
  const rest = fresh.length - important.length;
  const summary: ToastItem = {
    key: `summary${fresh[fresh.length - 1]?.id ?? 0}`,
    id: null,
    kind: "summary",
    severity: "info",
    label: KIND_LABEL.summary,
    title: `${rest}${overflow ? "+" : ""} new notification${rest === 1 && !overflow ? "" : "s"}`,
    body: "Open Activity to see them all.",
    durationMs: TOAST_MS.warning,
  };
  return [...important.map(toToast), summary];
}

export interface Timers {
  setTimeout: (fn: () => void, ms: number) => unknown;
  clearTimeout: (id: never) => void;
}

/**
 * Start a toast's auto-dismiss timer; returns the cancel function. Nothing runs for a toast that stays, or while it
 * cannot be seen (`active` false: tab hidden, window not focused, pointer over it): it waits for the user instead of
 * expiring unseen, and gets its full time once they are back.
 */
export function startAutoDismiss(
  toast: Pick<ToastItem, "key" | "durationMs">, onDismiss: (key: string) => void, timers: Timers, active = true
): () => void {
  if (toast.durationMs === null || !active) return () => undefined;
  const id = timers.setTimeout(() => onDismiss(toast.key), toast.durationMs);
  return () => timers.clearTimeout(id as never);
}

export interface ToastQueue {
  visible: ToastItem[];
  queued: ToastItem[];
}

export const EMPTY_QUEUE: ToastQueue = { visible: [], queued: [] };

/** Add toasts (ignoring keys already showing or waiting), showing at most `maxVisible` at once. */
export function enqueueToasts(queue: ToastQueue, items: ToastItem[], maxVisible: number): ToastQueue {
  const known = new Set([...queue.visible, ...queue.queued].map((t) => t.key));
  const added = items.filter((t) => !known.has(t.key) && known.add(t.key));
  if (added.length === 0) return queue;
  return fillQueue({ visible: queue.visible, queued: [...queue.queued, ...added] }, maxVisible);
}

export function dismissToast(queue: ToastQueue, key: string, maxVisible: number): ToastQueue {
  const next = { visible: queue.visible.filter((t) => t.key !== key), queued: queue.queued.filter((t) => t.key !== key) };
  if (next.visible.length === queue.visible.length && next.queued.length === queue.queued.length) return queue;
  return fillQueue(next, maxVisible);
}

/** Move waiting toasts up (or extra visible ones back to the front of the queue) to show exactly `maxVisible`. */
export function fillQueue(queue: ToastQueue, maxVisible: number): ToastQueue {
  const max = Math.max(1, maxVisible);
  const all = [...queue.visible, ...queue.queued];
  if (queue.visible.length === Math.min(max, all.length)) return queue;
  return { visible: all.slice(0, max), queued: all.slice(max) };
}

// ---- desktop notifications ------------------------------------------------------------------------------------

export type DesktopPermission = "granted" | "denied" | "default" | "unsupported";

/** What the OS shows. Agent output (results, errors, search titles) stays inside ALFRED: notification centres keep
 * a history and can show it on the lock screen. A reminder's own text is the point of the reminder, so it is shown. */
const DESKTOP_TEXT: Record<string, string> = {
  task_completed: "A task finished. Open ALFRED to see the result.",
  task_failed: "A task failed. Open ALFRED for details.",
  task_stopped: "A task was stopped. Open ALFRED for details.",
  task_missed: "A scheduled run was missed.",
  task_disabled: "A task was turned off after repeated failures.",
  approval_required: "A task is waiting for your approval in ALFRED.",
  condition_triggered: "A watched condition was met. Open ALFRED for details.",
  monitor_check_failed: "A monitor check failed.",
  monitor_disabled: "A monitor was turned off after repeated failures.",
};

export interface DesktopContent {
  title: string;
  body: string;
  tag: string;
  requireInteraction: boolean;
}

export function desktopContent(n: Pick<ProactiveNotification, "id" | "kind" | "title" | "body">): DesktopContent {
  const passthrough = n.kind === "task_notice" || n.kind === "test";
  return {
    title: clip(n.title, 80) || "ALFRED",
    body: passthrough ? clip(n.body, 140) || KIND_LABEL[n.kind] : DESKTOP_TEXT[n.kind] ?? "Open ALFRED for details.",
    // The same tag replaces rather than repeats (also when two ALFRED tabs race).
    tag: `alfred-notification-${n.id}`,
    requireInteraction: n.kind === "approval_required",
  };
}

/** Several at once become one desktop notification. */
export function desktopBatch(fresh: ProactiveNotification[], overflow = false): DesktopContent[] {
  if (fresh.length <= 2 && !overflow) return fresh.map(desktopContent);
  const last = fresh[fresh.length - 1];
  return [{
    title: `ALFRED: ${fresh.length}${overflow ? "+" : ""} new notifications`,
    body: fresh.some(isImportant) ? "Some need your attention. Open ALFRED to see them." : "Open ALFRED to see them.",
    tag: `alfred-notification-batch-${last?.id ?? 0}`,
    requireInteraction: fresh.some((n) => n.kind === "approval_required"),
  }];
}

export interface DesktopContext {
  /** ALFRED's tab is visible and its window has focus (the toast is enough then). */
  focused: boolean;
  /** An explicit test from Settings: show it even while focused. */
  forced?: boolean;
}

/** Desktop notifications are for when ALFRED is not in front (or when they are the only alert left switched on). */
export function shouldShowDesktop(prefs: NotificationPrefs, permission: DesktopPermission, ctx: DesktopContext): boolean {
  return prefs.desktop && permission === "granted" && (ctx.forced === true || !ctx.focused || !prefs.inApp);
}

/** The subset of the browser's `Notification` constructor this module uses (injected; a fake in tests). */
export interface NotificationApi {
  readonly permission: NotificationPermission | string;
  requestPermission(): Promise<NotificationPermission | string>;
  new (title: string, options?: NotificationOptions): DesktopHandle;
}

export interface DesktopHandle {
  onclick: ((ev: Event) => unknown) | null;
  onclose: ((ev: Event) => unknown) | null;
  onerror: ((ev: Event) => unknown) | null;
  close(): void;
}

export function readPermission(api: NotificationApi | null | undefined): DesktopPermission {
  if (!api) return "unsupported";
  try {
    const p = api.permission;
    return p === "granted" || p === "denied" ? p : "default";
  } catch {
    return "unsupported";
  }
}

/** Ask the browser; only ever called from a user action (turning desktop notifications on). */
export async function requestDesktopPermission(api: NotificationApi | null | undefined): Promise<DesktopPermission> {
  if (!api) return "unsupported";
  if (readPermission(api) !== "default") return readPermission(api);
  try {
    const answer = await api.requestPermission();
    return answer === "granted" || answer === "denied" ? answer : "default";
  } catch {
    return readPermission(api);
  }
}

export class DesktopNotifier {
  private readonly open = new Set<DesktopHandle>();
  private readonly api: NotificationApi | null;
  private readonly onActivate: () => void;

  constructor(api: NotificationApi | null | undefined, onActivate: () => void) {
    this.api = api ?? null;
    this.onActivate = onActivate;
  }

  get openCount(): number {
    return this.open.size;
  }

  /** Never throws: an unavailable or failing Notification API leaves the in-app toast as the alert. */
  show(content: DesktopContent): "shown" | "failed" {
    if (!this.api || readPermission(this.api) !== "granted") return "failed";
    try {
      const handle = new this.api(content.title, {
        body: content.body,
        tag: content.tag,
        requireInteraction: content.requireInteraction,
      });
      this.open.add(handle);
      handle.onclick = () => {
        this.onActivate();
        handle.close();
      };
      handle.onclose = () => this.open.delete(handle);
      handle.onerror = () => this.open.delete(handle);
      return "shown";
    } catch {
      return "failed"; // e.g. Android Chrome only allows notifications from a service worker
    }
  }

  /** Detach the handlers and close what is still open (on unmount). */
  dispose(): void {
    for (const handle of this.open) {
      handle.onclick = null;
      handle.onclose = null;
      try {
        handle.close();
      } catch {
        /* already gone */
      }
    }
    this.open.clear();
  }
}

export function permissionHelp(permission: DesktopPermission): string {
  switch (permission) {
    case "granted":
      return "Allowed. Desktop notifications appear when ALFRED's window is not in focus.";
    case "denied":
      return "Blocked by the browser. To allow: click the site icon left of the address bar, set Notifications to Allow, then reload ALFRED. On Windows also check Settings > System > Notifications (your browser must be allowed; Do not disturb / Focus assist hides them).";
    case "unsupported":
      return "Not available here (the browser has no Notification API, or ALFRED is not opened from a secure address such as http://localhost or https). In-app notifications still work.";
    default:
      return "Not requested yet. Turning this on asks the browser for permission.";
  }
}

export const PERMISSION_LABEL: Record<DesktopPermission, string> = {
  granted: "Allowed",
  denied: "Blocked",
  default: "Not requested",
  unsupported: "Not supported",
};

// ---- sound -------------------------------------------------------------------------------------------------------

export const SOUND_GAP_MS = 3_000;

/** A sound only for live arrivals (never for history or a catch-up after loading), at most once per few seconds. */
export function shouldPlaySound(prefs: NotificationPrefs, live: boolean, lastPlayedAt: number | null, now: number): boolean {
  return prefs.sound && live && (lastPlayedAt === null || now - lastPlayedAt >= SOUND_GAP_MS);
}

/** The subset of AudioContext the chime needs (injected; a fake in tests). */
export interface AudioLike {
  readonly state: string;
  readonly currentTime: number;
  readonly destination: unknown;
  resume(): Promise<void>;
  close?(): Promise<void>;
  createOscillator(): {
    type: string;
    frequency: { setValueAtTime(v: number, t: number): unknown };
    connect(node: unknown): unknown;
    start(t?: number): void;
    stop(t?: number): void;
  };
  createGain(): {
    gain: { setValueAtTime(v: number, t: number): unknown; exponentialRampToValueAtTime(v: number, t: number): unknown };
    connect(node: unknown): unknown;
  };
}

/**
 * A short, quiet two-note chime (no audio file). Browsers only let audio start after a user gesture, so the context
 * is created and resumed from one (`unlock`, e.g. on the first click); until then `play` quietly does nothing.
 */
export class Chime {
  private ctx: AudioLike | null = null;
  private readonly factory: (() => AudioLike) | null;

  constructor(factory: (() => AudioLike) | null | undefined) {
    this.factory = factory ?? null;
  }

  unlock(): void {
    try {
      if (!this.ctx && this.factory) this.ctx = this.factory();
      if (this.ctx && this.ctx.state === "suspended") void this.ctx.resume().catch(() => undefined);
    } catch {
      this.ctx = null;
    }
  }

  get ready(): boolean {
    return this.ctx !== null && this.ctx.state === "running";
  }

  play(): boolean {
    const ctx = this.ctx;
    if (!ctx || ctx.state !== "running") return false;
    try {
      const t = ctx.currentTime;
      [880, 1320].forEach((freq, i) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        const start = t + i * 0.12;
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, start);
        gain.gain.setValueAtTime(0.0001, start);
        gain.gain.exponentialRampToValueAtTime(0.05, start + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.18);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(start);
        osc.stop(start + 0.2);
      });
      return true;
    } catch {
      return false;
    }
  }

  dispose(): void {
    void this.ctx?.close?.().catch(() => undefined);
    this.ctx = null;
  }
}

// ---- helpers ---------------------------------------------------------------------------------------------------

export function clip(text: string | null | undefined, max: number): string {
  const s = (text ?? "").replace(/\s+/g, " ").trim();
  return s.length > max ? `${s.slice(0, max - 1).trimEnd()}…` : s;
}

/** A local notification for the Settings "Send test notification" button (never stored by the backend). */
export function testNotification(now: number): ProactiveNotification {
  return {
    id: -now,
    kind: "test",
    severity: "info",
    title: "ALFRED test notification",
    body: "Notifications from ALFRED will look like this.",
    task_id: null,
    execution_id: null,
    workflow_id: null,
    speak: true,
    created_at: new Date(now).toISOString(),
    acknowledged_at: null,
  };
}
