/**
 * Spoken confirmations for reminders and scheduled tasks ALFRED has just created.
 *
 * The backend attaches a confirmation (`scheduled`) to a response only after the item has been saved, with a
 * `key` that is the same every time that item is reported. This module decides what is said, once:
 *
 *  - Each key is said at most once: remembered in memory and in storage, so a retried or re-delivered response,
 *    a re-render or a reload cannot repeat it.
 *  - Speech is a separate channel from the conversation: it never touches the voice state, and it waits (does not
 *    interrupt) while the user is in a voice interaction.
 *  - When audio is blocked or fails, the item stays saved; the problem is reported through `onProblem` and the
 *    confirmation is kept for the next click only when the browser merely needs a gesture.
 *
 * Free of React and browser globals (they are injected) so it runs under `node --test`.
 */
import type { ScheduledConfirmation, TraceStep } from "../types.ts";
import type { KeyValueStorage } from "./notifications.ts";
import { AudioBlockedError } from "./speech.ts";

export const SPOKEN_CONFIRMATIONS_KEY = "alfred.scheduleConfirmationsSpoken";
/** How many confirmations (and for how long) are remembered as already said. */
const REMEMBER_MAX = 60;
const REMEMBER_MS = 24 * 60 * 60_000;
/** A confirmation that could not be said within this long (blocked audio) is dropped: the moment has passed. */
export const CONFIRMATION_STALE_MS = 5 * 60_000;

// ---- remembering what was said ---------------------------------------------------------------------------------

type Remembered = Record<string, number>;

function readRemembered(storage: KeyValueStorage | null | undefined, now: number): Remembered {
  try {
    const raw = storage?.getItem(SPOKEN_CONFIRMATIONS_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    const out: Remembered = {};
    for (const [key, at] of Object.entries(parsed as Record<string, unknown>)) {
      if (typeof at === "number" && Number.isFinite(at) && now - at < REMEMBER_MS) out[key] = at;
    }
    return out;
  } catch {
    return {};
  }
}

function writeRemembered(storage: KeyValueStorage | null | undefined, map: Remembered): void {
  try {
    const entries = Object.entries(map).sort((a, b) => b[1] - a[1]).slice(0, REMEMBER_MAX);
    storage?.setItem(SPOKEN_CONFIRMATIONS_KEY, JSON.stringify(Object.fromEntries(entries)));
  } catch {
    /* storage unavailable (private mode): duplicates are still prevented for this page's lifetime */
  }
}

// ---- the speaker -------------------------------------------------------------------------------------------------

export interface ConfirmationProblem {
  /** `blocked`: the browser needs a click first (it will be said then). `failed`: it could not be said. */
  kind: "blocked" | "failed";
  item: ScheduledConfirmation;
  error?: unknown;
}

export interface ConfirmationSpeakerDeps {
  /** Say the text and resolve when finished. Reject with AudioBlockedError when the browser has not allowed audio. */
  play: (text: string) => Promise<void>;
  /** False while the user is in a voice interaction: confirmations wait, they never talk over it. */
  canSpeak: () => boolean;
  storage?: KeyValueStorage | null;
  now?: () => number;
  log?: (message: string, detail?: unknown) => void;
  /** Called when a confirmation could not be said (the reminder or task itself is untouched). */
  onProblem?: (problem: ConfirmationProblem) => void;
}

interface Waiting {
  item: ScheduledConfirmation;
  queuedAt: number;
  /** Already reported as blocked: not reported again on every retry. */
  reported: boolean;
}

export class ConfirmationSpeaker {
  private readonly waiting: Waiting[] = [];
  private readonly known = new Set<string>();
  private running = false;
  private blockedFlag = false;
  private readonly now: () => number;
  private readonly deps: ConfirmationSpeakerDeps;

  constructor(deps: ConfirmationSpeakerDeps) {
    this.deps = deps;
    this.now = deps.now ?? Date.now;
  }

  get pending(): number {
    return this.waiting.length;
  }

  get blocked(): boolean {
    return this.blockedFlag;
  }

  /** Queue confirmations. A key already queued, said or attempted (here, in another tab, before a reload) is ignored. */
  enqueue(items: ScheduledConfirmation[] | null | undefined): void {
    const said = readRemembered(this.deps.storage, this.now());
    for (const item of items ?? []) {
      if (!item || typeof item.key !== "string" || item.key === "" || typeof item.text !== "string" || item.text.trim() === "") continue;
      if (this.known.has(item.key) || item.key in said) {
        this.deps.log?.(`schedule confirmation ${item.key} skipped: already handled`);
        continue;
      }
      this.known.add(item.key);
      this.waiting.push({ item, queuedAt: this.now(), reported: false });
    }
    void this.pump();
  }

  /** Try again: the voice interaction ended. Safe at any time. */
  resume(): void {
    void this.pump();
  }

  /** The browser allowed audio (a click or key press). */
  unblock(): void {
    this.blockedFlag = false;
    void this.pump();
  }

  /** Whether another tab (or an earlier attempt) already has this key; claims it otherwise. */
  private claim(key: string): boolean {
    const now = this.now();
    const said = readRemembered(this.deps.storage, now);
    if (key in said) return false;
    said[key] = now;
    writeRemembered(this.deps.storage, said);
    return true;
  }

  private release(key: string): void {
    const said = readRemembered(this.deps.storage, this.now());
    delete said[key];
    writeRemembered(this.deps.storage, said);
  }

  private async pump(): Promise<void> {
    if (this.running) return;
    this.running = true;
    try {
      while (this.waiting.length > 0 && !this.blockedFlag && this.deps.canSpeak()) {
        const entry = this.waiting[0];
        if (this.now() - entry.queuedAt > CONFIRMATION_STALE_MS) {
          this.deps.log?.(`schedule confirmation ${entry.item.key} dropped: too old`);
          this.waiting.shift();
          continue;
        }
        if (!this.claim(entry.item.key)) {
          this.deps.log?.(`schedule confirmation ${entry.item.key} skipped: already said`);
          this.waiting.shift();
          continue;
        }
        try {
          await this.deps.play(entry.item.text);
          this.deps.log?.(`said schedule confirmation ${entry.item.key}`);
          this.waiting.shift();
        } catch (error) {
          if (error instanceof AudioBlockedError || (error as { name?: string } | null)?.name === "NotAllowedError") {
            // Not said: give the claim back and keep it for the next click or key press.
            this.release(entry.item.key);
            this.blockedFlag = true;
            if (!entry.reported) {
              entry.reported = true;
              this.deps.onProblem?.({ kind: "blocked", item: entry.item, error });
            }
            return;
          }
          // Playback failed after the item was saved: report it once and move on; the claim stays, so a repeat
          // delivery of the same response does not try again.
          this.deps.log?.(`schedule confirmation ${entry.item.key} could not be said`, error);
          this.waiting.shift();
          this.deps.onProblem?.({ kind: "failed", item: entry.item, error });
        }
      }
    } finally {
      this.running = false;
    }
  }
}

// ---- the reply ----------------------------------------------------------------------------------------------------

/** How many tool calls in a turn's trace finished successfully ("'reminders' completed successfully"). */
export function successfulToolCount(trace: Pick<TraceStep, "stage" | "detail">[]): number {
  return trace.filter((step) => step.stage === "tool_result" && /completed successfully\s*$/.test(step.detail)).length;
}

/**
 * Whether ALFRED's normal spoken reply would only repeat the scheduling confirmation: items were saved, nothing
 * else succeeded in the turn (so the reply carries no other information) and no question is open. The reply stays
 * in the History either way; this only decides whether it is also read aloud, so the user hears one confirmation.
 */
export function replyDuplicatesConfirmation(result: {
  scheduled?: ScheduledConfirmation[] | null;
  pending_confirmation?: unknown;
  trace: Pick<TraceStep, "stage" | "detail">[];
}): boolean {
  const scheduled = result.scheduled?.length ?? 0;
  if (scheduled === 0 || result.pending_confirmation) return false;
  return successfulToolCount(result.trace) === scheduled;
}

/** A short ledger note for a confirmation that could not be said. The reminder or task itself is saved. */
export function problemNote(problem: Pick<ConfirmationProblem, "kind" | "item">): string {
  const what = problem.item.kind === "task" ? "task" : "reminder";
  return problem.kind === "blocked"
    ? `Your ${what} is saved. The browser blocked audio, so I will say the confirmation after your next click or key press.`
    : `Your ${what} is saved, but I couldn't say the confirmation aloud.`;
}
