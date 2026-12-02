/**
 * Spoken reminders: which notifications are said aloud, what is said, and a queue that says each one once.
 *
 * Free of React and browser globals (they are injected) so it runs under `node --test`. The browser side that
 * actually plays audio (existing `/api/voice/synthesize` endpoint) is `audio/reminderVoice.ts`.
 *
 * Rules:
 *  - Only notifications the backend flagged `speak` (reminders and notify-only alerts) are ever spoken; task
 *    results, errors, approvals and every other notification stay silent.
 *  - One at a time, oldest first. Nothing is spoken while the user is in a voice interaction; the queue waits.
 *  - Each notification id is spoken once per browser: remembered in memory and in localStorage, so polling,
 *    reconnecting, re-rendering, a reload or a second tab cannot repeat it.
 *  - A browser that has not allowed audio yet (autoplay policy) keeps the reminder pending and says it after the
 *    next click or key press; a reminder that is far too old by then is dropped (the toast and Activity keep it).
 */
import type { ProactiveNotification } from "../types";
import { SPOKEN_KEY, readCursor, writeCursor, type KeyValueStorage } from "./notifications.ts";

/** The highest notification id this browser has spoken (shared by tabs, like the desktop-alert cursor). */
export { SPOKEN_KEY };
/** A reminder not said within this long of arriving is dropped: saying it late is worse than saying nothing. */
export const STALE_MS = 10 * 60_000;
/** After loading the page, only reminders this fresh are said (older ones were missed while ALFRED was closed). */
export const CATCH_UP_MS = 2 * 60_000;
const MAX_TEXT = 220;

// ---- what is said ---------------------------------------------------------------------------------------------

const VERBS = new Set(
  (
    "submit send call text email message buy get pick take bring pay book cancel renew check review finish complete " +
    "write read study practice practise prepare print sign fill file upload download return clean wash cook eat drink " +
    "walk run exercise stretch meditate sleep wake water feed charge update backup back reply respond follow remember " +
    "schedule plan join attend visit meet leave go start stop turn lock order post publish share ask tell drop collect " +
    "water fix test deploy push pull merge refill ring watch pack set"
  ).split(" ")
);

const PRONOUNS: Array<[RegExp, string]> = [
  [/\bI'm\b/gi, "you're"],
  [/\bI'll\b/gi, "you'll"],
  [/\bI've\b/gi, "you've"],
  [/\bmyself\b/gi, "yourself"],
  [/\bmine\b/gi, "yours"],
  [/\bmy\b/gi, "your"],
  [/\bme\b/gi, "you"],
  [/\bI\b/g, "you"],
];

function collapse(text: string | null | undefined): string {
  return (text ?? "").replace(/\s+/g, " ").trim();
}

function trimEnd(text: string): string {
  return text.replace(/[\s.!?,;:]+$/u, "");
}

function lowerFirst(text: string): string {
  return text.charAt(0).toLowerCase() + text.slice(1);
}

/** Speak to the user: "submit my assignment" -> "submit your assignment". */
export function secondPerson(text: string): string {
  return PRONOUNS.reduce((t, [pattern, replacement]) => t.replace(pattern, replacement), text);
}

/**
 * The sentence ALFRED says for a notification. A title that is an action becomes "Hey, it's time to submit your
 * assignment."; one that is already a sentence about time stays as it is; anything else is introduced as a
 * reminder. A reminder's own notes follow in one extra short sentence.
 */
export function reminderSpeech(n: Pick<ProactiveNotification, "kind" | "title" | "body" | "task_id">): string {
  if (n.kind === "test") return "This is a test of spoken reminders from ALFRED.";

  // A notify-only task carries its message in the instructions (the body); a plain reminder in its title.
  const fromTask = n.task_id != null && collapse(n.body) !== "";
  const message = collapse(fromTask ? n.body : n.title);
  const notes = fromTask ? "" : collapse(n.body);

  let core = trimEnd(message).replace(/^(please\s+)?remind me\s+(to\s+|about\s+|that\s+)?/i, "").replace(/^(reminder:\s*|to\s+)/i, "");
  core = secondPerson(core);

  const first = core.split(" ")[0]?.toLowerCase() ?? "";
  let sentence: string;
  if (core === "") {
    sentence = "Hey, you have a reminder";
  } else if (/^(it's time|time to|don't forget|do not forget|remember|you (need|have|should|must)|you're|your )/i.test(core)) {
    sentence = `Hey, ${/^time to/i.test(core) ? `it's ${lowerFirst(core)}` : lowerFirst(core)}`;
  } else if (VERBS.has(first)) {
    sentence = `Hey, it's time to ${lowerFirst(core)}`;
  } else {
    sentence = `Hey, this is your reminder: ${core}`;
  }
  const extra = notes ? ` ${trimEnd(secondPerson(notes))}.` : "";
  const text = `${sentence}.${extra}`;
  return text.length > MAX_TEXT ? `${text.slice(0, MAX_TEXT - 1).trimEnd()}…` : text;
}

// ---- who is eligible --------------------------------------------------------------------------------------------

/**
 * Whether a freshly detected notification should be spoken. `live` is false for the first sync after the page
 * loaded (a catch-up): those are only spoken when they arrived moments ago, so a reload right after a reminder
 * still says it, but a morning's backlog does not.
 */
export function shouldSpeak(n: Pick<ProactiveNotification, "speak" | "created_at">, live: boolean, now: number): boolean {
  if (n.speak !== true) return false;
  const created = Date.parse(n.created_at);
  if (!Number.isFinite(created)) return live;
  const age = now - created;
  return live ? age < STALE_MS : age < CATCH_UP_MS;
}

// ---- the queue ---------------------------------------------------------------------------------------------------

export interface SpeechItem {
  id: number;
  text: string;
  /** When it was queued (ms); reminders older than STALE_MS are dropped instead of said. */
  queuedAt: number;
}

/** Playback failed because the browser has not allowed audio yet (needs a user gesture). */
export class AudioBlockedError extends Error {
  constructor(message = "The browser has not allowed audio yet.") {
    super(message);
    this.name = "AudioBlockedError";
  }
}

export interface SpeechDeps {
  /** Say the text and resolve when it has finished. Reject with AudioBlockedError when audio is not allowed yet. */
  play: (text: string) => Promise<void>;
  /** False while a voice interaction is in progress or the user switched speaking off: the queue waits. */
  canSpeak: () => boolean;
  storage?: KeyValueStorage | null;
  now?: () => number;
  log?: (message: string, detail?: unknown) => void;
  /** Called when the set of pending items or the blocked state changes (drives the small hint). */
  onChange?: (state: { pending: number; blocked: boolean }) => void;
  /** Extra attempts after a playback error that is not "blocked" (a failed synthesis, a network error). */
  retries?: number;
  retryDelayMs?: number;
  wait?: (ms: number) => Promise<void>;
}

export class SpeechQueue {
  private readonly items: SpeechItem[] = [];
  private readonly known = new Set<number>();
  private running = false;
  private blockedFlag = false;
  private readonly deps: SpeechDeps;
  private readonly now: () => number;

  constructor(deps: SpeechDeps) {
    this.deps = deps;
    this.now = deps.now ?? Date.now;
  }

  get pending(): number {
    return this.items.length;
  }

  get blocked(): boolean {
    return this.blockedFlag;
  }

  /** Queue notifications' speech (ids already queued or already spoken are ignored). Starts speaking when it can. */
  enqueue(notes: Array<{ id: number; text: string }>): void {
    const done = readCursor(this.deps.storage, SPOKEN_KEY) ?? 0;
    let added = 0;
    for (const { id, text } of [...notes].sort((a, b) => a.id - b.id)) {
      if (this.known.has(id) || (id > 0 && id <= done)) continue;
      this.known.add(id);
      this.items.push({ id, text, queuedAt: this.now() });
      added++;
    }
    if (added > 0) {
      this.deps.log?.(`speech queued: ${added}`);
      this.changed();
    }
    void this.pump();
  }

  /** Try again (voice interaction ended, the user clicked, the setting changed). Safe to call at any time. */
  resume(): void {
    void this.pump();
  }

  /** The browser allowed audio (a click or key press): clear the blocked state and continue. */
  unblock(): void {
    if (this.blockedFlag) {
      this.blockedFlag = false;
      this.changed();
    }
    void this.pump();
  }

  /** Forget everything waiting (speaking turned off). Already-spoken ids stay remembered. */
  clear(): void {
    if (this.items.length === 0) return;
    this.items.length = 0;
    this.changed();
  }

  private changed(): void {
    this.deps.onChange?.({ pending: this.items.length, blocked: this.blockedFlag });
  }

  /** Whether another tab has already said this id (and so this one must not); claims it otherwise. */
  private claim(id: number): { claimed: boolean; previous: number } {
    const previous = readCursor(this.deps.storage, SPOKEN_KEY) ?? 0;
    if (id < 0) return { claimed: true, previous }; // local test notifications: never shared
    if (id <= previous) return { claimed: false, previous };
    writeCursor(this.deps.storage, id, SPOKEN_KEY);
    return { claimed: true, previous };
  }

  private async pump(): Promise<void> {
    if (this.running) return;
    this.running = true;
    try {
      while (this.items.length > 0 && !this.blockedFlag && this.deps.canSpeak()) {
        const item = this.items[0];
        if (this.now() - item.queuedAt > STALE_MS) {
          this.deps.log?.(`speech for notification ${item.id} dropped: too old`);
          this.items.shift();
          this.changed();
          continue;
        }
        const { claimed, previous } = this.claim(item.id);
        if (!claimed) {
          this.deps.log?.(`speech for notification ${item.id} skipped: already spoken`);
          this.items.shift();
          this.changed();
          continue;
        }
        const outcome = await this.say(item);
        if (outcome === "blocked") {
          if (item.id > 0) writeCursor(this.deps.storage, previous, SPOKEN_KEY); // not spoken: release the claim
          this.blockedFlag = true;
          this.deps.log?.("audio is not allowed yet; reminder speech waits for a click or key press");
          this.changed();
          return;
        }
        this.items.shift();
        this.changed();
      }
    } finally {
      this.running = false;
    }
  }

  private async say(item: SpeechItem): Promise<"spoken" | "blocked" | "failed"> {
    const attempts = 1 + (this.deps.retries ?? 1);
    for (let attempt = 1; attempt <= attempts; attempt++) {
      try {
        await this.deps.play(item.text);
        this.deps.log?.(`spoke notification ${item.id}`);
        return "spoken";
      } catch (error) {
        if (error instanceof AudioBlockedError || (error as { name?: string } | null)?.name === "NotAllowedError") return "blocked";
        this.deps.log?.(`speaking notification ${item.id} failed (attempt ${attempt}/${attempts})`, error);
        if (attempt < attempts) await (this.deps.wait ?? ((ms) => new Promise<void>((r) => setTimeout(r, ms))))(this.deps.retryDelayMs ?? 1500);
      }
    }
    return "failed"; // the toast and Activity still carry the reminder
  }
}
